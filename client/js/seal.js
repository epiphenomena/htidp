// Sealed payloads (23): HPKE base mode, single shot, DHKEM(X25519, HKDF-SHA256), HKDF-SHA256,
// AES-128-GCM (RFC 9180 sections 4, 5.1 and 7.1), built from WebCrypto, which has no HPKE.
// Messages (30) are sealed here too: a signed message, the file box, and the receiver's checks.

import { Refused, S, b64u, unb64u, utf8, concat, isObj, isStr, isKid, randomBytes, sha256 } from "./jose.js";
import { readSigned, signStatement, signMessage, MESSAGE_MEMBERS } from "./keys.js";

export const HEAD = "X25519-HKDF-SHA256-AES-128-GCM";
export const SEAL_INFO = utf8("htidp sealed");
const KEM_SUITE = concat(utf8("KEM"), new Uint8Array([0x00, 0x20]));
const HPKE_SUITE = concat(utf8("HPKE"), new Uint8Array([0x00, 0x20, 0x00, 0x01, 0x00, 0x01]));
const V1 = utf8("HPKE-v1");

// WebCrypto will not take an empty HMAC key. HMAC pads a short key with zeros to 64 bytes, so a
// key of zeros gives what the empty key gives.
async function hmac(key, data) {
  const k = await S.importKey("raw", key.length ? key : new Uint8Array(32), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await S.sign("HMAC", k, data));
}

async function expand(prk, info, length) {
  let out = new Uint8Array(0);
  let block = new Uint8Array(0);
  for (let i = 1; out.length < length; i++) {
    block = await hmac(prk, concat(block, info, new Uint8Array([i])));
    out = concat(out, block);
  }
  return out.slice(0, length);
}

export const labeledExtract = (suite, salt, label, ikm) => hmac(salt, concat(V1, suite, utf8(label), ikm));
export const labeledExpand = (suite, prk, label, info, length) =>
  expand(prk, concat(new Uint8Array([length >> 8, length & 0xff]), V1, suite, utf8(label), info), length);

// RFC 9180 sections 4.1 and 5.1, from the Diffie-Hellman output.
export async function schedule(dh, enc, pkR, info) {
  const eaePrk = await labeledExtract(KEM_SUITE, new Uint8Array(0), "eae_prk", dh);
  const shared = await labeledExpand(KEM_SUITE, eaePrk, "shared_secret", concat(enc, pkR), 32);
  const context = concat(new Uint8Array([0]),
    await labeledExtract(HPKE_SUITE, new Uint8Array(0), "psk_id_hash", new Uint8Array(0)),
    await labeledExtract(HPKE_SUITE, new Uint8Array(0), "info_hash", info));
  const secret = await labeledExtract(HPKE_SUITE, shared, "secret", new Uint8Array(0));
  return {
    shared_secret: shared, key_schedule_context: context, secret,
    key: await labeledExpand(HPKE_SUITE, secret, "key", context, 16),
    base_nonce: await labeledExpand(HPKE_SUITE, secret, "base_nonce", context, 12),
  };
}

export async function x25519(privateKey, publicRaw) {
  const pub = await S.importKey("raw", publicRaw, { name: "X25519" }, false, []);
  return new Uint8Array(await S.deriveBits({ name: "X25519", public: pub }, privateKey, 256));
}

export async function aesSeal(key, iv, plaintext, aad) {
  const k = await S.importKey("raw", key, "AES-GCM", false, ["encrypt"]);
  return new Uint8Array(await S.encrypt({ name: "AES-GCM", iv, additionalData: aad }, k, plaintext));
}

export async function aesOpen(key, iv, ct, aad) {
  if (key.length !== 16 || ct.length < 16) return null;
  try {
    const k = await S.importKey("raw", key, "AES-GCM", false, ["decrypt"]);
    return new Uint8Array(await S.decrypt({ name: "AES-GCM", iv, additionalData: aad }, k, ct));
  } catch {
    return null;
  }
}

// RFC 9180 SealBase, single shot: {enc, ct}. eph is for the RFC's vector; otherwise fresh.
export async function hpkeSeal(pkR, pt, info, aad, eph = null) {
  const e = eph || (await S.generateKey({ name: "X25519" }, true, ["deriveBits"]));
  const enc = new Uint8Array(await S.exportKey("raw", e.publicKey));
  const dh = await x25519(e.privateKey, pkR);
  const s = await schedule(dh, enc, pkR, info);
  return { enc, ct: await aesSeal(s.key, s.base_nonce, pt, aad) };
}

// RFC 9180 OpenBase, single shot. skR is a CryptoKey, pkR its public half.
export async function hpkeOpen(skR, pkR, enc, ct, info, aad) {
  let dh;
  try {
    dh = await x25519(skR, enc); // WebCrypto refuses a low-order point, as libsodium does
  } catch {
    return null;
  }
  const s = await schedule(dh, enc, pkR, info);
  return aesOpen(s.key, s.base_nonce, ct, aad);
}

// 23 section 5: a statement by this device, sealed to every device of every key set given
// (recipients' and the sender's own). keySets are payloads read by readKeySet.
export async function seal(device, signerKid, text, toRoots, keySets) {
  return sealToken(await signStatement(device, signerKid, text, { to: toRoots }), keySets);
}

// 23 section 5 for any signed JWS: one wrap per device of the key sets, each device once.
export async function sealToken(token, keySets) {
  const contentKey = randomBytes(16);
  const iv = randomBytes(12);
  const ct = await aesSeal(contentKey, iv, utf8(token), utf8(HEAD));
  const to = [];
  const seen = new Set();
  for (const ks of keySets) {
    for (const d of ks.devices) {
      if (seen.has(d.kid)) continue;
      seen.add(d.kid);
      const w = await hpkeSeal(unb64u(d.seal), contentKey, SEAL_INFO, new Uint8Array(0));
      to.push({ kid: d.kid, enc: b64u(w.enc), key: b64u(w.ct) });
    }
  }
  contentKey.fill(0);
  return { type: "sealed", head: HEAD, to, iv: b64u(iv), ct: b64u(ct) };
}

// 23 section 6, in its order. sealPrivate is a CryptoKey and sealPublic its raw public half.
export async function openSealed(s, kid, sealPrivate, sealPublic, openerRoot, held, checkHead = true) {
  const got = await openSealedAs(s, kid, sealPrivate, sealPublic, openerRoot, held, "statement", checkHead);
  return { signer: got.signer, device: got.device, type: got.payload.type, text: got.payload.text };
}

// 23 section 6, reading the plaintext as the given kind of signed payload (22 section 6).
export async function openSealedAs(s, kid, sealPrivate, sealPublic, openerRoot, held, kind, checkHead = true) {
  const raw = (v, n = null, least = 0) => {
    let out;
    try { out = unb64u(v); } catch { throw new Refused("form", "not base64url"); }
    if ((n != null && out.length !== n) || out.length < least) throw new Refused("form", "wrong length");
    return out;
  };
  if (!isObj(s) || s.type !== "sealed" || !isStr(s.head)) throw new Refused("form");
  const to = s.to;
  if (!(Array.isArray(to) && to.length >= 1 && to.length <= 64 && to.every(isObj))) throw new Refused("form", "to");
  for (const e of to) {
    if (!isKid(e.kid)) throw new Refused("form", "to kid");
    raw(e.enc, 32);
    raw(e.key, 32);
  }
  if (new Set(to.map((e) => e.kid)).size !== to.length) throw new Refused("form", "a kid twice in to");
  const iv = raw(s.iv, 12);
  const ct = raw(s.ct, null, 16);
  if (checkHead && s.head !== HEAD) throw new Refused("head");
  const mine = to.find((e) => e.kid === kid);
  if (!mine) throw new Refused("not-for-me");
  const contentKey = await hpkeOpen(sealPrivate, sealPublic, unb64u(mine.enc), unb64u(mine.key), SEAL_INFO, new Uint8Array(0));
  if (!contentKey || contentKey.length !== 16) throw new Refused("open");
  const plaintext = await aesOpen(contentKey, iv, ct, utf8(s.head));
  if (!plaintext) throw new Refused("content");
  if (plaintext.some((b) => b > 0x7f)) throw new Refused("form", "the plaintext is not a compact JWS");
  return readSigned(new TextDecoder().decode(plaintext), kind, held, null, openerRoot);
}

// -- messages (30)

export const FILE_AAD = utf8("htidp file");
export const MAX_WRAPS = 32;
export const MAX_FILE = 1048576;

// A fresh message id: 16 random bytes, base64url (30 section 4.1).
export const newId = () => b64u(randomBytes(16));

// 30 section 4.3: the file box and the file member of the message, under a fresh file key.
export async function sealFile(bytes, name, mediaType) {
  if (bytes.length > MAX_FILE) throw new Error("1 MiB at most");
  const key = randomBytes(16);
  const iv = randomBytes(12);
  const ct = await aesSeal(key, iv, bytes, FILE_AAD);
  const file = { name, "media-type": mediaType || "application/octet-stream", size: bytes.length, sha256: b64u(await sha256(bytes)), key: b64u(key) };
  return { file, box: { iv: b64u(iv), ct: b64u(ct) } };
}

// 30 section 6: the bytes of a box, or Refused("file") unless they open, are size long and hash right.
export async function openFile(file, box) {
  let bytes = null;
  try {
    const iv = unb64u(box.iv);
    if (iv.length === 12) bytes = await aesOpen(unb64u(file.key), iv, unb64u(box.ct), FILE_AAD);
  } catch { bytes = null; }
  if (!bytes || bytes.length !== file.size || b64u(await sha256(bytes)) !== file.sha256) throw new Refused("file");
  return bytes;
}

// 30 section 4.2: sign a message and seal it to every device of the key sets (the peer's and my
// own), 32 wraps at most. body is {id, kind, text?, file?, fields?, retracts?}.
export async function sealMessage(device, signerKid, toRoot, body, keySets) {
  const n = new Set(keySets.flatMap((ks) => ks.devices.map((d) => d.kid))).size;
  if (n > MAX_WRAPS) throw new Error(`${n} devices: 32 at most`);
  const token = await signMessage(device, signerKid, [toRoot], body);
  return sealToken(token, keySets);
}

// 30 section 6, in its order: open the seal, read a message signed by held's root, then the id,
// the kind and, for a file, the box (given as {iv, ct}, or a function that fetches it). With box
// LATER the file member comes back as signed, for openFile when the box is fetched.
export const LATER = "later";
export async function openMessage(post, kid, sealPrivate, sealPublic, openerRoot, held, box = null) {
  const got = await openSealedAs(post.sealed, kid, sealPrivate, sealPublic, openerRoot, held, "message");
  const p = got.payload;
  if (p.id !== post.id) throw new Refused("id");
  if (p.kind !== post.kind) throw new Refused("kind");
  const out = { signer: got.signer, device: got.device, kid: got.kid, id: p.id, kind: p.kind, signed: p.signed, to: p.to };
  for (const k of MESSAGE_MEMBERS) if (k !== "file" && k in p) out[k] = p[k];
  if (p.file && box === LATER) {
    out.file = { ...p.file };
  } else if (p.file) {
    const b = typeof box === "function" ? await box() : box;
    if (!b) throw new Refused("file");
    out.file = { name: p.file.name, "media-type": p.file["media-type"], size: p.file.size, bytes: await openFile(p.file, b) };
  }
  return out;
}
