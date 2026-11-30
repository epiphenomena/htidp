// Web Push message encryption (RFC 8291 with RFC 8188 aes128gcm), the receiving side. The
// browser decrypts real pushes before the service worker sees them; this is here so the vectors
// can show that what a host sends opens with the subscription's keys.
import { S, unb64u, b64u, utf8, concat } from "./jose.js";

async function hmac(key, data) {
  const k = await S.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await S.sign("HMAC", k, data));
}

// A P-256 private key from its 32-byte scalar and 65-byte uncompressed public point.
async function p256Private(d, pub) {
  const jwk = { kty: "EC", crv: "P-256", d: b64u(d), x: b64u(pub.slice(1, 33)), y: b64u(pub.slice(33, 65)), ext: true };
  return S.importKey("jwk", jwk, { name: "ECDH", namedCurve: "P-256" }, false, ["deriveBits"]);
}

// The plaintext of an aes128gcm body sent to the subscription (uaPrivate, uaPublic, auth), or null.
export async function decryptPush(body, uaPrivate, uaPublic, auth) {
  if (body.length < 21) return null;
  const salt = body.slice(0, 16);
  const rs = new DataView(body.buffer, body.byteOffset + 16, 4).getUint32(0);
  const idlen = body[20];
  const asPublic = body.slice(21, 21 + idlen);
  const ct = body.slice(21 + idlen);
  if (idlen !== 65 || ct.length > rs || ct.length < 17) return null;
  let ecdh;
  try {
    const pub = await S.importKey("raw", asPublic, { name: "ECDH", namedCurve: "P-256" }, false, []);
    ecdh = new Uint8Array(await S.deriveBits({ name: "ECDH", public: pub }, await p256Private(uaPrivate, uaPublic), 256));
  } catch { return null; }
  const prkKey = await hmac(auth, ecdh);
  const ikm = await hmac(prkKey, concat(utf8("WebPush: info\0"), uaPublic, asPublic, new Uint8Array([1])));
  const prk = await hmac(salt, ikm);
  const cek = (await hmac(prk, concat(utf8("Content-Encoding: aes128gcm\0"), new Uint8Array([1])))).slice(0, 16);
  const nonce = (await hmac(prk, concat(utf8("Content-Encoding: nonce\0"), new Uint8Array([1])))).slice(0, 12);
  let padded;
  try {
    const k = await S.importKey("raw", cek, "AES-GCM", false, ["decrypt"]);
    padded = new Uint8Array(await S.decrypt({ name: "AES-GCM", iv: nonce }, k, ct));
  } catch { return null; }
  // One record, the last: the data, then the delimiter 2, then zeros.
  let end = padded.length - 1;
  while (end >= 0 && padded[end] === 0) end--;
  if (end < 0 || padded[end] !== 2) return null;
  return padded.slice(0, end);
}

export const decryptPushB64 = (body, uaPrivate, uaPublic, auth) =>
  decryptPush(unb64u(body), unb64u(uaPrivate), unb64u(uaPublic), unb64u(auth));
