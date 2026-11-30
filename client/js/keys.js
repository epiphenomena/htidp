// Level 2 keys: the phrase and the root (20 sections 4-5), device keys, the key set (20 section
// 7), seq outcomes (20 section 8.3), the safety number (20 section 10.2), signed requests (20
// section 9, for the vectors), vouch chains (21) and signed documents and bundles (22). Each
// reader checks in the spec's order and throws Refused with the spec's reason.

import {
  Refused, S, MAX_JWS, MAX_SEQ, b64, b64u, unb64u, utf8, ascii, concat, compare, sha256, kidOf, edVerify, makeJws,
  readCompact, edFromSeed, isObj, isInt, isStr, isKey, isKid, isText, seconds, stamp, toHex, randomBytes, parseStrict, compact,
} from "./jose.js";

export const WORDLIST_SHA256 = "2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda";
const TIME_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/;
const isTime = (v) => isStr(v) && TIME_RE.test(v);

// -- the phrase (20 section 5)

let words = null;

// The BIP-39 English list, from vendor/, refused unless its SHA-256 is the one 20 states.
export async function wordlist() {
  if (words) return words;
  const res = await fetch(new URL("../vendor/bip39-english.txt", import.meta.url));
  const raw = new Uint8Array(await res.arrayBuffer());
  if (toHex(await sha256(raw)) !== WORDLIST_SHA256) throw new Error("The word list is not the one the spec names.");
  words = new TextDecoder().decode(raw).split("\n").slice(0, -1);
  return words;
}

export async function phraseOf(entropy) {
  const list = await wordlist();
  const check = (await sha256(entropy))[0];
  let bits = 0n;
  for (const b of concat(entropy, new Uint8Array([check]))) bits = (bits << 8n) | BigInt(b);
  const out = [];
  for (let i = 0; i < 24; i++) out.push(list[Number((bits >> BigInt(11 * (23 - i))) & 0x7ffn)]);
  return out.join(" ");
}

export async function entropyOf(phrase) {
  const list = await wordlist();
  const given = phrase.toLowerCase().split(/\s+/).filter(Boolean);
  if (given.length !== 24) throw new Refused("count", `${given.length} words`);
  const index = new Map(list.map((w, i) => [w, i]));
  let bits = 0n;
  for (const w of given) {
    if (!index.has(w)) throw new Refused("word", w);
    bits = (bits << 11n) | BigInt(index.get(w));
  }
  const raw = new Uint8Array(33);
  for (let i = 32; i >= 0; i--) { raw[i] = Number(bits & 0xffn); bits >>= 8n; }
  const entropy = raw.slice(0, 32);
  if ((await sha256(entropy))[0] !== raw[32]) throw new Refused("checksum");
  return entropy;
}

// The words that start with what was typed, for completion (20 decision 88: four letters name one).
export async function complete(prefix) {
  const list = await wordlist();
  const p = prefix.toLowerCase().trim();
  if (!p) return [];
  return list.filter((w) => w.startsWith(p)).slice(0, 6);
}

export async function rootSeedOf(entropy) {
  const k = await S.importKey("raw", entropy, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(await S.deriveBits({ name: "HKDF", hash: "SHA-256", salt: utf8("htidp root key"), info: utf8("ed25519") }, k, 256));
}

// The root from the entropy: {privateKey (not extractable), public, kid}.
export async function rootOf(entropy) {
  const seed = await rootSeedOf(entropy);
  const k = await edFromSeed(seed);
  seed.fill(0);
  return { ...k, kid: await kidOf(k.public) };
}

// -- device keys

// A new device: a signing key and a sealing key, private halves not extractable.
export async function newDevice(name) {
  const sign = await S.generateKey({ name: "Ed25519" }, false, ["sign", "verify"]);
  const seal = await S.generateKey({ name: "X25519" }, false, ["deriveBits"]);
  const signPub = new Uint8Array(await S.exportKey("raw", sign.publicKey));
  const sealPub = new Uint8Array(await S.exportKey("raw", seal.publicKey));
  return {
    name, kid: await kidOf(signPub), sign: sign.privateKey, seal: seal.privateKey,
    signPublic: b64u(signPub), sealPublic: b64u(sealPub), added: stamp(),
  };
}

// -- the key set (20 section 7)

export function keySetPayload({ root, seq, devices, hosts, revoked, issued = stamp() }) {
  return {
    type: "key-set", root, seq, issued,
    devices: devices.map((d) => ({ kid: d.kid, name: d.name, sign: d.sign, seal: d.seal, added: d.added })),
    hosts: hosts.map((h) => ({ kid: h.kid, key: h.key, may: h.may, until: h.until })),
    revoked,
  };
}

export async function signKeySet(rootPrivate, rootKid, payload) {
  const jws = await makeJws(rootPrivate, rootKid, payload);
  await readKeySet(jws);
  return jws;
}

// 20 section 7.3, in its order. Returns the payload.
export async function readKeySet(jws) {
  const { signingInput, signature, header, payload } = readCompact(jws, MAX_JWS, false);
  const bad = (why) => { throw new Refused("payload", why); };
  const key = (v, what) => { if (!isKey(v)) bad(`${what} is not a key`); };
  const kid = (v, what) => { if (!isKid(v)) bad(`${what} is not a kid`); };
  const time = (v, what) => { if (!isTime(v)) bad(`${what} is not a time`); };
  const items = (name, most) => {
    const v = payload[name];
    if (!Array.isArray(v)) bad(`${name} is not a list`);
    if (v.length > most) bad(`${name} holds ${v.length}, at most ${most}`);
    return v;
  };
  for (const m of ["type", "root", "seq", "issued", "devices", "hosts", "revoked"]) if (!(m in payload)) bad(`${m} missing`);
  if (payload.type !== "key-set") bad("type");
  key(payload.root, "root");
  if (!isInt(payload.seq) || payload.seq < 1 || payload.seq > MAX_SEQ) bad("seq out of range");
  time(payload.issued, "issued");
  for (const d of items("devices", 16)) {
    if (!isObj(d)) bad("device is not an object");
    for (const m of ["kid", "name", "sign", "seal", "added"]) if (!(m in d)) bad(`device ${m} missing`);
    kid(d.kid, "device kid");
    if (!isText(d.name, 40)) bad("device name");
    key(d.sign, "sign");
    key(d.seal, "seal");
    time(d.added, "added");
  }
  for (const h of items("hosts", 4)) {
    if (!isObj(h)) bad("host key is not an object");
    for (const m of ["kid", "key", "may", "until"]) if (!(m in h)) bad(`host ${m} missing`);
    kid(h.kid, "host kid");
    key(h.key, "host key");
    if (!Array.isArray(h.may) || h.may.length < 1 || h.may.length > 8 || !h.may.every(isStr)) bad("may");
    time(h.until, "until");
  }
  for (const r of items("revoked", 32)) kid(r, "revoked kid");

  const root = unb64u(payload.root);
  if (header.kid !== (await kidOf(root))) throw new Refused("kid");
  if (!(await edVerify(root, signingInput, signature))) throw new Refused("signature");

  const listed = [...payload.devices.map((d) => [d.kid, d.sign]), ...payload.hosts.map((h) => [h.kid, h.key])];
  for (const [k, v] of listed) if (k !== (await kidOf(unb64u(v)))) throw new Refused("keys", `${k} is not the kid of its key`);
  const kids = listed.map(([k]) => k);
  if (new Set(kids).size !== kids.length) throw new Refused("keys", "a kid twice");
  if (payload.revoked.some((r) => kids.includes(r))) throw new Refused("keys", "a revoked kid is listed");
  return payload;
}

// 20 section 8.3: accept, same, new-root, conflict or lower.
export async function seqOutcome(held, offered) {
  const n = await readKeySet(offered);
  if (held == null) return "accept";
  if (held === offered) return "same";
  const h = await readKeySet(held);
  if (n.root !== h.root) return "new-root";
  if (n.seq > h.seq) return "accept";
  if (n.seq === h.seq) return "conflict";
  return "lower";
}

// What changed between two key sets of one root, for the contact screen (20 section 11).
export function keySetChanges(before, after) {
  const was = new Map(before.devices.map((d) => [d.kid, d]));
  const now = new Map(after.devices.map((d) => [d.kid, d]));
  return {
    added: after.devices.filter((d) => !was.has(d.kid)).map((d) => d.name),
    revoked: before.devices.filter((d) => !now.has(d.kid) && after.revoked.includes(d.kid)).map((d) => d.name),
    dropped: before.devices.filter((d) => !now.has(d.kid) && !after.revoked.includes(d.kid)).map((d) => d.name),
  };
}

// -- the safety number (20 section 10.2)

export async function safetyNumber(a, b) {
  const [x, y] = compare(a, b) <= 0 ? [a, b] : [b, a];
  const joined = concat(x, y);
  const digest = await sha256(joined);
  let n = 0n;
  for (const byte of digest) n = (n << 8n) | BigInt(byte);
  const digits = (n % 10n ** 60n).toString().padStart(60, "0");
  return { joined, digest, digits, shown: digits.match(/.{5}/g).join(" ") };
}

// -- signed requests and responses (20 section 9), for the vectors

export async function contentDigest(body) {
  return "sha-256=:" + b64(await sha256(body)) + ":";
}

export function signatureBase(lines, params) {
  return [...lines, ['"@signature-params"', params]].map(([n, v]) => `${n}: ${v}`).join("\n");
}

// -- vouches (21)

export const MAX_VOUCH = 2048;
const MOST_LINKS = 3;
const YEAR = 366 * 86400;
const SKEW = 300;
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?";
export const DOMAIN_RE = new RegExp(`^(?=.{1,253}$)${LABEL}(?:\\.${LABEL})+$`);

// 21 section 4.3, steps 2 to 6, for one link.
export async function readVouch(token) {
  const { signingInput, signature, header, payload: p } = readCompact(token, MAX_VOUCH);
  for (const m of ["type", "id", "org", "issuer", "subject", "subject-key", "role", "may-vouch", "issued", "until"]) {
    if (!(m in p)) throw new Refused("payload", `${m} missing`);
  }
  if (!(p.type === "vouch" && isStr(p.id) && ID_RE.test(p.id) && isStr(p.org) && DOMAIN_RE.test(p.org)
        && isKid(p.issuer) && isKid(p.subject) && isKey(p["subject-key"]) && isText(p.role, 80)
        && typeof p["may-vouch"] === "boolean" && isTime(p.issued) && isTime(p.until))) {
    throw new Refused("payload", "a member has the wrong form");
  }
  const span = seconds(p.until) - seconds(p.issued);
  if (!(span > 0 && span <= YEAR)) throw new Refused("payload", `until is ${span} s after issued`);
  if (header.kid !== p.issuer || (await kidOf(unb64u(p["subject-key"]))) !== p.subject) throw new Refused("kid");
  return { p, signingInput, signature };
}

// 21 section 3.2. Any fault is the one reason org.
export async function readOrgFile(f, domain) {
  if (!isObj(f) || f.type !== "org" || f.domain !== domain) throw new Refused("org", "not the org file of " + domain);
  const r = f.revoked;
  if (!(Array.isArray(r) && r.length <= 512 && r.every((x) => isStr(x) && ID_RE.test(x)))) throw new Refused("org", "revoked");
  let ks;
  try {
    ks = await readKeySet(f.keys);
  } catch (e) {
    throw new Refused("org", `keys: ${e.message}`);
  }
  return { root: unb64u(ks.root), revoked: new Set(r) };
}

// 21 section 4.3, in its order: what the client may show, or Refused.
export async function checkChain(chain, orgFile, now, rootKid) {
  if (!Array.isArray(chain) || chain.length < 1 || chain.length > MOST_LINKS) throw new Refused("chain", "count");
  const links = [];
  for (const t of chain) links.push(await readVouch(t));
  const ps = links.map((l) => l.p);
  if (new Set(ps.map((p) => p.org)).size !== 1) throw new Refused("chain", "the links name more than one org");
  for (let i = 1; i < ps.length; i++) {
    if (ps[i].issuer !== ps[i - 1].subject) throw new Refused("chain", "a link's issuer is not the subject of the link before");
  }
  const kids = [ps[0].issuer, ...ps.map((p) => p.subject)];
  if (new Set(kids).size !== kids.length) throw new Refused("chain", "a kid twice");
  const org = await readOrgFile(orgFile, ps[0].org);
  if (ps[0].issuer !== (await kidOf(org.root))) throw new Refused("org", "the first issuer is not the org's root");
  const keys = [org.root, ...ps.slice(0, -1).map((p) => unb64u(p["subject-key"]))];
  for (let i = 0; i < links.length; i++) {
    if (!(await edVerify(keys[i], links[i].signingInput, links[i].signature))) throw new Refused("signature");
  }
  if (!ps.slice(0, -1).every((p) => p["may-vouch"] === true)) throw new Refused("may-vouch");
  const t = seconds(now);
  for (const p of ps) if (!(seconds(p.issued) - SKEW <= t && t < seconds(p.until))) throw new Refused("time");
  if (ps.some((p) => org.revoked.has(p.id))) throw new Refused("revoked");
  if (ps[ps.length - 1].subject !== rootKid) throw new Refused("subject");
  const until = ps.reduce((a, p) => (seconds(p.until) < seconds(a.until) ? p : a)).until;
  const o = ps[0].org;
  const role = ps[ps.length - 1].role;
  return { org: o, role, until, shown: `${o} vouches: ${role}, until ${until.slice(0, 10)}` };
}

// 21 section 5.1: a flat list into chains, each ending at the link whose subject is rootKid.
export function splitChains(flat, rootKid) {
  const chains = [];
  let current = [];
  for (const token of flat) {
    current.push(token);
    let p = null;
    try { p = parseStrict(new TextDecoder().decode(unb64u(String(token).split(".")[1] ?? ""))); } catch { continue; }
    if (isObj(p) && p.subject === rootKid) { chains.push(current); current = []; }
  }
  return chains;
}

// The org named by a chain, read without checking, for the line said when it does not check.
export function chainOrg(chain) {
  try { return parseStrict(new TextDecoder().decode(unb64u(chain[0].split(".")[1]))).org; } catch { return null; }
}

// 21 section 3.2: the client fetches the file itself, no credentials, no redirect, at most 64 KiB.
export async function fetchOrgFile(domain) {
  if (!DOMAIN_RE.test(domain)) throw new Refused("org", "not a domain");
  let res;
  try {
    res = await fetch(`https://${domain}/.well-known/htidp-org`, {
      redirect: "error", credentials: "omit", cache: "no-store", headers: { Accept: "application/json" },
    });
  } catch {
    throw new Refused("org", "could not be fetched");
  }
  if (res.status !== 200) throw new Refused("org", `answered ${res.status}`);
  const raw = new Uint8Array(await res.arrayBuffer());
  if (raw.length > 65536) throw new Refused("org", "over 65,536 bytes");
  try {
    return parseStrict(new TextDecoder("utf-8", { fatal: true }).decode(raw));
  } catch {
    throw new Refused("org", "not JSON");
  }
}

// Every chain in a flat list that checks against rootKid, with the org file fetched once per
// domain. Returns {shown: [...], failed: [domains]}.
export async function checkVouches(flat, rootKid, now = stamp(), fetchOrg = fetchOrgFile) {
  const files = new Map();
  const shown = [];
  const failed = [];
  for (const chain of splitChains(flat || [], rootKid)) {
    const domain = chainOrg(chain);
    try {
      if (!files.has(domain)) files.set(domain, fetchOrg(domain).catch((e) => e));
      const f = await files.get(domain);
      if (f instanceof Error) throw f;
      shown.push(await checkChain(chain, f, now, rootKid));
    } catch {
      failed.push(domain || "?");
    }
  }
  return { shown, failed };
}

// 21 section 4.4: a vouch, signed by the issuer's root.
export async function issueVouch(issuerPrivate, issuerKid, { org, subject, subjectKey, role, mayVouch = false, days = 90 }) {
  const issued = stamp();
  const until = stamp(seconds(issued) + Math.min(days, 366) * 86400);
  const payload = {
    type: "vouch", id: b64u(randomBytes(16)), org, issuer: issuerKid, subject, "subject-key": subjectKey,
    role, "may-vouch": mayVouch, issued, until,
  };
  const token = await makeJws(issuerPrivate, issuerKid, payload);
  await readVouch(token);
  return token;
}

// -- signed documents and statements (22)

// 22 section 6, in its order. openerRoot is given when the JWS came out of a sealed payload or
// off a data channel (41 section 3); channel says the latter, where a file has no key.
export async function readSigned(token, kind, held, document = null, openerRoot = null, channel = false) {
  const { signingInput, signature, header, payload: p } = readCompact(token, MAX_JWS);
  const bad = (why) => { throw new Refused("payload", why); };
  if (p.type !== kind) bad(`type is ${p.type}, not ${kind}`);
  if (!isKid(p.signer) || !isTime(p.signed)) bad("signer or signed");
  if ("to" in p || openerRoot != null) {
    const to = p.to;
    if (!(Array.isArray(to) && to.length >= 1 && to.length <= 16 && to.every(isKid))) bad("to");
  }
  if (kind === "document") {
    const mt = p["media-type"];
    if (!(isText(p.name, 255) && isStr(mt) && mt.length >= 1 && mt.length <= 255 && /^[\x00-\x7f]*$/.test(mt)
          && isInt(p.size) && p.size >= 0 && p.size <= MAX_SEQ && isKey(p.sha256)
          && (!("statement" in p) || isText(p.statement, 1000)))) bad("a document member has the wrong form");
  } else if (kind === "message") {
    let q = p;
    if (channel && p.kind === "file") {
      if (!checkChannelFile(p.file)) throw new Refused("file");
      q = { ...p, kind: "file-on-the-channel" };
      delete q.file;
    }
    if (!checkMessage(q)) bad("a message member has the wrong form");
  } else {
    const about = p.about;
    if (!isText(p.text, 2000) || ("about" in p && !isText(about, 2048))) bad("a statement member has the wrong form");
    if ("about" in p && !(about.startsWith("https://") || (about.startsWith("sha256:") && isKey(about.slice(7))))) {
      bad("about is neither an https URL nor a hash");
    }
  }
  const ks = await readKeySet(held);
  const found = ks.devices.find((d) => d.kid === header.kid);
  if ((await kidOf(unb64u(ks.root))) !== p.signer || !found) throw new Refused("device");
  if (!(await edVerify(unb64u(found.sign), signingInput, signature))) throw new Refused("signature");
  if (kind === "document") {
    if (document == null || document.length !== p.size || b64u(await sha256(document)) !== p.sha256) throw new Refused("document");
  }
  if (openerRoot != null && !p.to.includes(openerRoot) && openerRoot !== p.signer) throw new Refused("to");
  return { result: "verified", signer: p.signer, device: found.name, kid: header.kid, payload: p, keySet: ks };
}

// 22 section 4: a document JWS by this device.
export async function signDocument(device, signerKid, bytes, { name, mediaType, statement, to }) {
  const payload = { type: "document", signer: signerKid, signed: stamp() };
  if (to) payload.to = to;
  Object.assign(payload, {
    name, "media-type": mediaType || "application/octet-stream", size: bytes.length, sha256: b64u(await sha256(bytes)),
  });
  if (statement) payload.statement = statement;
  return makeJws(device.sign, device.kid, payload);
}

// 22 section 5: a statement JWS by this device.
export async function signStatement(device, signerKid, text, { about, to } = {}) {
  const payload = { type: "statement", signer: signerKid, signed: stamp() };
  if (to) payload.to = to;
  payload.text = text;
  if (about) payload.about = about;
  return makeJws(device.sign, device.kid, payload);
}

// -- messages (30 section 4)

export const MESSAGE_ID_RE = /^[A-Za-z0-9_-]{22,64}$/;
export const KIND_RE = /^[a-z][a-z0-9-]{0,31}$/;
export const CARD_PROPS = ["name", "nickname", "org", "job-title", "tel", "email", "impp", "url", "adr", "bday", "note", "photo"];
export const isId = (v) => isStr(v) && MESSAGE_ID_RE.test(v);

// 30 section 4.2: the members of a message payload, beside 22's.
function checkMessage(p) {
  if (!Array.isArray(p.to) || !isId(p.id) || !isStr(p.kind) || !KIND_RE.test(p.kind)) return false;
  if ("text" in p && !isText(p.text, 2000)) return false;
  if ("file" in p) {
    const f = p.file;
    const mt = isObj(f) ? f["media-type"] : null;
    if (!(isObj(f) && isText(f.name, 255) && isStr(mt) && mt.length >= 1 && mt.length <= 255 && /^[\x00-\x7f]*$/.test(mt)
          && isInt(f.size) && f.size >= 0 && f.size <= 1048576 && isKey(f.sha256) && isStr(f.key))) return false;
    try { if (unb64u(f.key).length !== 16) return false; } catch { return false; }
  }
  if ("fields" in p) {
    const fs = p.fields;
    if (!(Array.isArray(fs) && fs.length >= 1 && fs.length <= 12 && fs.every((x) => CARD_PROPS.includes(x))
          && new Set(fs).size === fs.length)) return false;
  }
  if ("retracts" in p && !isId(p.retracts)) return false;
  if (p.kind === "text" && !("text" in p)) return false;
  if (p.kind === "file" && !("file" in p)) return false;
  if (p.kind === "request" && !("fields" in p)) return false;
  if (p.kind === "retract" && !("retracts" in p)) return false;
  return true;
}

// 41 section 4: a file header on the data channel: no key, up to 64 MiB.
export const MAX_CHANNEL_FILE = 67108864;
function checkChannelFile(f) {
  const mt = isObj(f) ? f["media-type"] : null;
  return isObj(f) && !("key" in f) && isText(f.name, 255) && isStr(mt) && mt.length >= 1 && mt.length <= 255
    && /^[\x00-\x7f]*$/.test(mt) && isInt(f.size) && f.size >= 0 && f.size <= MAX_CHANNEL_FILE && isKey(f.sha256);
}

// The members a message payload may carry beside 22's: 30, 40 section 3 and 41 section 5.
export const MESSAGE_MEMBERS = ["text", "file", "fields", "retracts", "call", "step", "sdp", "media", "seconds", "replies", "properties"];

// 30 section 4.2: a message JWS by this device. body holds id, kind and the members of its kind.
// channel: a frame for the data channel (41), whose file has no key.
export async function signMessage(device, signerKid, to, body, channel = false) {
  const payload = { type: "message", signer: signerKid, to, id: body.id, kind: body.kind, signed: stamp() };
  for (const k of MESSAGE_MEMBERS) if (body[k] != null) payload[k] = body[k];
  let q = payload;
  if (channel && payload.kind === "file") {
    if (!checkChannelFile(payload.file)) throw new Error("A file member has the wrong form.");
    q = { ...payload, kind: "file-on-the-channel" };
    delete q.file;
  }
  if (!checkMessage(q)) throw new Error("A message member has the wrong form.");
  return makeJws(device.sign, device.kid, payload);
}

// 22 section 7.1.
export function makeBundle(signature, keys, vouches = []) {
  const b = { type: "signed-document", signature, keys };
  if (vouches.length) b.vouches = vouches.slice(0, 24);
  return b;
}

// 22 section 7.2. held is the key set held for the expected sender, or null. orgFile is either an
// org file (for the vectors) or a function that fetches one by domain.
export async function verifyBundle(b, document, held, orgFile, now = stamp()) {
  const vs = isObj(b) ? (b.vouches ?? []) : null;
  if (!(isObj(b) && b.type === "signed-document" && isStr(b.signature) && isStr(b.keys)
        && Array.isArray(vs) && vs.every(isStr))) throw new Refused("form");
  const bundled = await readKeySet(b.keys);
  let use = b.keys;
  let result = "root-only";
  if (held != null) {
    const h = await readKeySet(held);
    if (h.root !== bundled.root) throw new Refused("root");
    use = h.seq >= bundled.seq ? held : b.keys;
    result = "verified";
  }
  const got = await readSigned(b.signature, "document", use, document);
  const fetchOrg = typeof orgFile === "function" ? orgFile : async () => orgFile;
  const checked = await checkVouches(vs, got.signer, now, fetchOrg);
  return {
    result, signer: got.signer, device: got.device, vouches: checked.shown.map((c) => c.shown), failed: checked.failed,
    payload: got.payload, root: unb64u(bundled.root), newer: use === b.keys && held != null ? b.keys : null,
  };
}

export { ascii, compact };
