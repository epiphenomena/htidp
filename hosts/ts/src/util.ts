// Small helpers with no storage and no network: times, ids, secrets, digests.

// The dev clock (hosts/README.md, decision 220): how far this host's time is moved forward, in ms.
// Loaded from host_values at the start of each request and cron run with HTIDP_DEV=1; 0 otherwise.
let clockOffset = 0;

/** The host's time in ms: Date.now(), moved by the dev clock. */
export const clock = (): number => Date.now() + clockOffset;

export function setClockOffset(ms: number): void {
  clockOffset = ms;
}

/** RFC 3339, UTC, whole seconds (00 section 13). */
export function now(at: number = clock()): string {
  return new Date(Math.floor(at / 1000) * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

export function b64url(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function randomBytes(n: number): Uint8Array {
  const out = new Uint8Array(n);
  crypto.getRandomValues(out);
  return out;
}

/** A secret path segment: 128 bits, 22 characters of base64url (00 section 10). */
export function newSecret(): string {
  return b64url(randomBytes(16));
}

/** An id (00 section 13): a letter for the kind, then 72 random bits. Never reused. */
export function newId(prefix: string): string {
  return prefix + b64url(randomBytes(9));
}

export async function sha256(text: string): Promise<Uint8Array> {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return new Uint8Array(buf);
}

/** The peer digest of 10 section 4.2. */
export async function peerDigest(url: string): Promise<string> {
  return "sha256:" + b64url(await sha256(url));
}

/** Length in Unicode code points. */
export function cpLen(s: string): number {
  let n = 0;
  for (const _ of s) n++;
  return n;
}

/** The first n code points of s. */
export function cpSlice(s: string, n: number): string {
  return Array.from(s).slice(0, n).join("");
}

export function collapse(s: string): string {
  return s.split(/\s+/).filter(Boolean).join(" ");
}

export function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}
