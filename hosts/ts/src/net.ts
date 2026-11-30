// Fetching URLs that other people supplied (00, section 11).
//
// A Worker cannot see the address a name resolves to, so rule 2 is checked on the name and on
// address literals only: loopback names, and literal addresses in the refused ranges. The
// rest of rule 2 is left to the platform, which does not let a deployed Worker reach private
// addresses (see README.md). A URL on this host's own base is answered in-process rather than
// fetched, since a Worker may not fetch itself.

export interface Fetched {
  status: number;
  headers: Headers;
  text: string;
  /** The body's bytes as received: a signed answer's content digest is over these (20 §9.4). */
  raw: Uint8Array;
  finalUrl: string;
  /** Every redirect followed was 301 or 308. */
  permanent: boolean;
}

export type Dispatch = (req: Request) => Promise<Response>;

export interface NetCtx {
  base: string;
  dev: boolean;
  dispatch: Dispatch;
}

export const USER_AGENT = "htidp-ts/1 (Cloudflare Workers)";
const LIMIT = 65536;

/** Rule 1 (and 00, section 10, rule 7). Null when the URL passes. */
export function rule1(url: unknown, dev: boolean): string | null {
  if (typeof url !== "string" || url === "") return "is not a URL";
  if ([...url].length > 2048) return "is longer than 2,048 characters";
  if (url.includes("#")) return "has a fragment";
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return "is not an absolute URL";
  }
  if (u.username || u.password) return "holds a user name or password";
  if (u.protocol === "https:") return u.hostname ? null : "has no host";
  if (u.protocol === "http:" && dev && (u.hostname === "localhost" || u.hostname === "127.0.0.1")) return null;
  return dev ? "is neither https nor http on localhost or 127.0.0.1" : "is not https";
}

function v4(host: string): number[] | null {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (!m) return null;
  const parts = m.slice(1).map(Number);
  return parts.every((p) => p <= 255) ? parts : null;
}

function v4Refused(p: number[], dev: boolean): boolean {
  const [a, b] = p;
  if (a === 127) return !dev;
  return (
    a === 0 ||
    a === 10 ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 169 && b === 254) ||
    (a === 100 && b >= 64 && b <= 127) ||
    a >= 224
  );
}

function v6Words(host: string): number[] | null {
  let h = host.replace(/^\[|\]$/g, "");
  if (!h.includes(":")) return null;
  const tail = /(\d+\.\d+\.\d+\.\d+)$/.exec(h);
  if (tail) {
    const p = v4(tail[1]);
    if (!p) return null;
    h = h.slice(0, -tail[1].length) + ((p[0] << 8) | p[1]).toString(16) + ":" + ((p[2] << 8) | p[3]).toString(16);
  }
  const [head, rest] = h.split("::");
  const a = head ? head.split(":") : [];
  const b = rest !== undefined ? (rest ? rest.split(":") : []) : [];
  const fill = h.includes("::") ? 8 - a.length - b.length : 0;
  const words = [...a, ...Array(fill).fill("0"), ...b].map((w) => parseInt(w, 16));
  return words.length === 8 && words.every((w) => w >= 0 && w <= 0xffff) ? words : null;
}

/** Rule 2 as far as a Worker can check it: the name and address literals. Null when allowed. */
export function rule2(url: string, dev: boolean): string | null {
  const host = new URL(url).hostname.toLowerCase();
  if (host === "localhost" || host.endsWith(".localhost")) return dev ? null : "names a loopback host";
  const p4 = v4(host);
  if (p4) return v4Refused(p4, dev) ? "is a refused address" : null;
  const w = v6Words(host);
  if (w) {
    const zero = w.every((x) => x === 0);
    const loop = w.slice(0, 7).every((x) => x === 0) && w[7] === 1;
    if (loop) return dev ? null : "is a loopback address";
    if (w.slice(0, 5).every((x) => x === 0) && w[5] === 0xffff) {
      return v4Refused([w[6] >> 8, w[6] & 255, w[7] >> 8, w[7] & 255], dev) ? "is a refused address" : null;
    }
    if (zero || (w[0] & 0xfe00) === 0xfc00 || (w[0] & 0xffc0) === 0xfe80 || (w[0] & 0xff00) === 0xff00) return "is a refused address";
  }
  return null;
}

/** Both rules: what `accept` checks before it fetches (12, section 7). */
export function fetchable(url: unknown, dev: boolean): string | null {
  return rule1(url, dev) ?? rule2(url as string, dev);
}

/** Headers that sign one request (20 §9.1): for the method, the exact URL and the exact body. */
export type Signer = (method: string, url: string, body: Uint8Array | null) => Promise<Record<string, string>>;

async function readLimited(res: Response, limit: number): Promise<{ text: string; raw: Uint8Array } | null> {
  if (!res.body) return { text: "", raw: new Uint8Array(0) };
  const reader = res.body.getReader();
  const chunks: Uint8Array[] = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.length;
    if (n > limit) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(n);
  let off = 0;
  for (const c of chunks) {
    all.set(c, off);
    off += c.length;
  }
  try {
    return { text: new TextDecoder("utf-8", { fatal: true, ignoreBOM: false }).decode(all), raw: all };
  } catch {
    return null;
  }
}

/** GET or POST a supplied URL by the fetch rules. Null when the fetch failed outright. */
export async function safeFetch(
  net: NetCtx,
  url: string,
  init: { method?: "GET" | "POST"; body?: string; etag?: string | null; signer?: Signer | null } = {},
): Promise<Fetched | null> {
  const method = init.method ?? "GET";
  const body = method === "POST" ? (init.body ?? "{}") : undefined;
  const bytes = body === undefined ? null : new TextEncoder().encode(body);
  let at = url;
  let permanent = true;
  for (let hop = 0; hop <= 3; hop++) {
    if (fetchable(at, net.dev)) return null;
    const headers = new Headers({ Accept: "application/json", "User-Agent": USER_AGENT });
    if (init.etag && method === "GET") headers.set("If-None-Match", init.etag);
    if (method === "POST") headers.set("Content-Type", "application/json");
    let res: Response;
    try {
      // Each hop is signed again: the target URI is part of what is signed (20 §9.1).
      if (init.signer) for (const [k, v] of Object.entries(await init.signer(method, at, bytes))) headers.set(k, v);
      const req = new Request(at, { method, headers, body: bytes ?? undefined, redirect: "manual" });
      if (at.startsWith(net.base + "/")) {
        res = await net.dispatch(req);
      } else {
        res = await fetch(req, { signal: AbortSignal.timeout(10000) });
      }
    } catch {
      return null;
    }
    const loc = res.headers.get("location");
    const redirect = [301, 302, 303, 307, 308].includes(res.status) && loc;
    const follows = method === "GET" ? redirect : redirect && (res.status === 307 || res.status === 308);
    if (follows && loc) {
      await res.body?.cancel();
      if (hop === 3) return null;
      if (res.status !== 301 && res.status !== 308) permanent = false;
      try {
        at = new URL(loc, at).toString();
      } catch {
        return null;
      }
      continue;
    }
    let got: { text: string; raw: Uint8Array } | null;
    try {
      got = await readLimited(res, LIMIT);
    } catch {
      return null;
    }
    if (got === null) return null;
    return { status: res.status, headers: res.headers, text: got.text, raw: got.raw, finalUrl: at, permanent: permanent && at !== url };
  }
  return null;
}

/** The JSON object of a fetched body, or null. */
export function jsonOf(f: Fetched): Record<string, unknown> | null {
  if (!(f.headers.get("content-type") ?? "").toLowerCase().startsWith("application/json")) return null;
  try {
    const o = JSON.parse(f.text);
    return o && typeof o === "object" && !Array.isArray(o) ? o : null;
  } catch {
    return null;
  }
}

/** max-age from Cache-Control, capped at a day (00, section 12). */
export function maxAgeOf(h: Headers): number {
  const m = /max-age=(\d+)/i.exec(h.get("cache-control") ?? "");
  const n = m ? Number(m[1]) : 86400;
  return Math.min(Math.max(n, 60), 86400);
}
