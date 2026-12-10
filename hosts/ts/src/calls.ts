// Level 4 relay servers (40 §9), the parts with no storage: the TURN credential of
// draft-uberti-behave-turn-rest-00, the ports of stun: and turn: URLs, and Cloudflare's answer.
// relay.ts keeps an account's list. `npm test` runs these against spec/vectors/call.json.

export const TURN_TTL = 86400; // 40 §9: the draft's own suggestion, in seconds
export const CF_API = (key: string) =>
  `https://rtc.live.cloudflare.com/v1/turn/keys/${encodeURIComponent(key)}/credentials/generate-ice-servers`;
const URL_RE = /^(stun|turns?):[^\s]{1,2040}$/;

export interface IceServer {
  urls: string[];
  username?: string;
  credential?: string;
}

/** draft-uberti-behave-turn-rest-00 §2.2: [username, credential, expiry in Unix seconds]. */
export async function turnCredential(secret: string, ident: string, nowSec: number, ttl = TURN_TTL): Promise<[string, string, number]> {
  const expires = Math.floor(nowSec) + ttl;
  const username = `${expires}:${ident}`;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-1" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(username)));
  let s = "";
  for (const b of mac) s += String.fromCharCode(b);
  return [username, btoa(s), expires];
}

/** An id for the account that names nothing: 12 random characters of base64url. */
export function newTurnId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(9));
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_");
}

/** The port of a stun:, turn: or turns: URL (RFC 7064, RFC 7065), or null when none is given. */
export function portOf(url: string): number | null {
  const at = url.indexOf(":");
  let rest = at < 0 ? "" : url.slice(at + 1);
  rest = rest.split("?", 1)[0];
  if (rest.startsWith("[")) rest = rest.slice(rest.indexOf("]") + 1);
  const colon = rest.lastIndexOf(":");
  if (colon < 0) return null;
  const tail = rest.slice(colon + 1);
  return /^\d+$/.test(tail) ? Number(tail) : null;
}

/** The `iceServers` of Cloudflare's answer, one object or a list, with the URLs on port 53 left out
 *  (browsers block them) and any server left with no URL dropped. */
export function fromCloudflare(data: unknown): IceServer[] {
  let found = data && typeof data === "object" ? (data as Record<string, unknown>).iceServers : undefined;
  if (found && typeof found === "object" && !Array.isArray(found)) found = [found];
  const out: IceServer[] = [];
  for (const s of Array.isArray(found) ? found : []) {
    if (!s || typeof s !== "object" || Array.isArray(s)) continue;
    const o = s as Record<string, unknown>;
    const raw = typeof o.urls === "string" ? [o.urls] : Array.isArray(o.urls) ? o.urls : [];
    const urls = raw.filter((u): u is string => typeof u === "string" && URL_RE.test(u) && portOf(u) !== 53);
    if (!urls.length) continue;
    const server: IceServer = { urls };
    if (typeof o.username === "string" && typeof o.credential === "string") {
      server.username = o.username;
      server.credential = o.credential;
    }
    out.push(server);
  }
  return out;
}

/** Cloudflare's relay (40 §9), or null when its API did not answer: no response, a status other
 *  than 200 or 201, or a body with no `iceServers` object or list (decision 238). `fetchFn` is
 *  fetch, or a fake. */
export async function cloudflareServers(
  keyId: string, token: string, fetchFn: (url: string, init: RequestInit) => Promise<Response> = fetch,
): Promise<IceServer[] | null> {
  let res: Response;
  try {
    res = await fetchFn(CF_API(keyId), {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ ttl: TURN_TTL }),
      signal: AbortSignal.timeout(10000),
    });
  } catch {
    return null;
  }
  if (res.status !== 200 && res.status !== 201) {
    await res.body?.cancel();
    return null;
  }
  let data: unknown;
  try {
    data = await res.json();
  } catch {
    return null;
  }
  const found = data && typeof data === "object" ? (data as Record<string, unknown>).iceServers : undefined;
  if (!found || typeof found !== "object") return null;
  return fromCloudflare(data);
}
