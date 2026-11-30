// Web Push for notices (32 section 2.1): RFC 8291 message encryption and the RFC 8292 VAPID header,
// with WebCrypto alone, so every step can be checked against spec/vectors/push.json.

import { b64u, unb64u, type Bytes } from "./keys.ts";

export const RECORD_SIZE = 4096;
export const TTL = 86400;
export const SIGNAL_TTL = 60; // 32 §2.1: a call is over before a day is

const subtle = crypto.subtle;
const utf8 = (s: string): Bytes => new TextEncoder().encode(s) as Bytes;

function concat(...parts: Uint8Array[]): Bytes {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}

async function hmac(key: Uint8Array, data: Uint8Array): Promise<Bytes> {
  const k = await subtle.importKey("raw", key as Bytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await subtle.sign("HMAC", k, data as Bytes));
}

/** A P-256 private key as a JWK, from its scalar and its public point. */
export function jwkOf(priv: Uint8Array, pub: Uint8Array): JsonWebKey {
  return { kty: "EC", crv: "P-256", d: b64u(priv), x: b64u(pub.slice(1, 33)), y: b64u(pub.slice(33, 65)), ext: true };
}

/** A new P-256 key pair: the private JWK (d, x and y) and the 65-byte public point. */
export async function newKeyPair(): Promise<{ jwk: JsonWebKey; pub: Bytes }> {
  const pair = (await subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"])) as CryptoKeyPair;
  const jwk = (await subtle.exportKey("jwk", pair.privateKey)) as JsonWebKey;
  return { jwk, pub: publicOf(jwk) };
}

export function publicOf(jwk: JsonWebKey): Bytes {
  return concat(new Uint8Array([4]), unb64u(jwk.x), unb64u(jwk.y));
}

/** A 65-byte uncompressed P-256 point that lies on the curve. */
export async function pointOk(raw: Uint8Array): Promise<boolean> {
  if (raw.length !== 65 || raw[0] !== 4) return false;
  try {
    await subtle.importKey("raw", raw as Bytes, { name: "ECDH", namedCurve: "P-256" }, false, []);
    return true;
  } catch {
    return false;
  }
}

export async function ecdh(privJwk: JsonWebKey, pub: Uint8Array): Promise<Bytes> {
  const priv = await subtle.importKey("jwk", { ...privJwk, key_ops: ["deriveBits"] }, { name: "ECDH", namedCurve: "P-256" }, false, ["deriveBits"]);
  const p = await subtle.importKey("raw", pub as Bytes, { name: "ECDH", namedCurve: "P-256" }, false, []);
  // workers-types names the member `$public`; the runtime, like the WebCrypto standard, reads `public`.
  const params = { name: "ECDH", public: p } as unknown as Parameters<typeof subtle.deriveBits>[0];
  return new Uint8Array(await subtle.deriveBits(params, priv, 256));
}

export interface PushKeys {
  PRK_key: Bytes;
  IKM: Bytes;
  PRK: Bytes;
  CEK: Bytes;
  NONCE: Bytes;
}

/** RFC 8291 section 3.4: the content key and nonce, with the steps between. */
export async function keys(secret: Uint8Array, auth: Uint8Array, uaPublic: Uint8Array, asPublic: Uint8Array, salt: Uint8Array): Promise<PushKeys> {
  const PRK_key = await hmac(auth, secret);
  const IKM = await hmac(PRK_key, concat(utf8("WebPush: info\0"), uaPublic, asPublic, new Uint8Array([1])));
  const PRK = await hmac(salt, IKM);
  const CEK = (await hmac(PRK, utf8("Content-Encoding: aes128gcm\0\x01"))).slice(0, 16);
  const NONCE = (await hmac(PRK, utf8("Content-Encoding: nonce\0\x01"))).slice(0, 12);
  return { PRK_key, IKM, PRK, CEK, NONCE };
}

async function gcm(op: "encrypt" | "decrypt", key: Uint8Array, iv: Uint8Array, data: Uint8Array): Promise<Bytes> {
  const k = await subtle.importKey("raw", key as Bytes, { name: "AES-GCM" }, false, [op]);
  return new Uint8Array(await subtle[op]({ name: "AES-GCM", iv: iv as Bytes }, k, data as Bytes));
}

/** One aes128gcm record (RFC 8188) for one subscription. The sender key and the salt are fresh for
 *  each push; the tests pass them in to meet the vectors. */
export async function encrypt(
  plaintext: Uint8Array, uaPublic: Uint8Array, auth: Uint8Array,
  as: { jwk: JsonWebKey; pub: Uint8Array } | null = null, salt: Uint8Array | null = null,
): Promise<Bytes> {
  const sender = as ?? (await newKeyPair());
  const s = salt ?? crypto.getRandomValues(new Uint8Array(16));
  const k = await keys(await ecdh(sender.jwk, uaPublic), auth, uaPublic, sender.pub, s);
  const ct = await gcm("encrypt", k.CEK, k.NONCE, concat(plaintext, new Uint8Array([2])));
  const rs = new Uint8Array([(RECORD_SIZE >>> 24) & 255, (RECORD_SIZE >>> 16) & 255, (RECORD_SIZE >>> 8) & 255, RECORD_SIZE & 255]);
  return concat(s, rs, new Uint8Array([sender.pub.length]), sender.pub, ct);
}

/** What the browser does with one push; the tests use it. */
export async function decrypt(body: Uint8Array, ua: { jwk: JsonWebKey; pub: Uint8Array }, auth: Uint8Array): Promise<Bytes> {
  const salt = body.slice(0, 16);
  const idlen = body[20];
  const asPublic = body.slice(21, 21 + idlen);
  const ct = body.slice(21 + idlen);
  const k = await keys(await ecdh(ua.jwk, asPublic), auth, ua.pub, asPublic, salt);
  const padded = await gcm("decrypt", k.CEK, k.NONCE, ct);
  let end = padded.length;
  while (end > 0 && padded[end - 1] === 0) end--;
  if (end === 0 || padded[end - 1] !== 2) throw new Error("no last-record delimiter");
  return padded.slice(0, end - 1);
}

/** RFC 8292 section 2: an ES256 JWT for the endpoint's origin, good for twelve hours. WebCrypto's
 *  ECDSA signature is already r || s, as a JWS wants it. */
export async function vapidJwt(vapid: JsonWebKey, endpoint: string, sub: string, nowSec = Date.now() / 1000): Promise<string> {
  const aud = new URL(endpoint).origin;
  const header = b64u(utf8(JSON.stringify({ typ: "JWT", alg: "ES256" })));
  const claims = b64u(utf8(JSON.stringify({ aud, exp: Math.floor(nowSec) + 12 * 3600, sub })));
  const key = await subtle.importKey("jwk", { ...vapid, key_ops: ["sign"] }, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const sig = new Uint8Array(await subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, utf8(`${header}.${claims}`)));
  return `${header}.${claims}.${b64u(sig)}`;
}

/** The check a push service makes; the tests use it. The claims, or null. */
export async function vapidVerifies(pub: Uint8Array, token: string): Promise<Record<string, unknown> | null> {
  try {
    const [header, claims, sig] = token.split(".");
    const key = await subtle.importKey("raw", pub as Bytes, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
    if (!(await subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key, unb64u(sig), utf8(`${header}.${claims}`)))) return null;
    const h = JSON.parse(new TextDecoder().decode(unb64u(header)));
    if (h.typ !== "JWT" || h.alg !== "ES256" || Object.keys(h).length !== 2) return null;
    return JSON.parse(new TextDecoder().decode(unb64u(claims)));
  } catch {
    return null;
  }
}

/** 32 section 2.1, step 2. */
export async function headers(
  vapid: JsonWebKey, endpoint: string, urgency: string, sub: string, nowSec?: number, ttl: number = TTL,
): Promise<Record<string, string>> {
  const token = await vapidJwt(vapid, endpoint, sub, nowSec);
  return {
    "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
    TTL: String(ttl), Urgency: urgency === "interrupt" ? "high" : "normal",
    Authorization: `vapid t=${token}, k=${b64u(publicOf(vapid))}`,
  };
}
