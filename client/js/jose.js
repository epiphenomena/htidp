// The ground floor of level 2: bytes, strict base64url, strict JSON, kids, Ed25519 and compact
// JWS (20, sections 3 and 7). Everything here runs on WebCrypto; nothing is vendored.

export const S = crypto.subtle;
export const MAX_JWS = 16382;
export const MAX_SEQ = 2 ** 53 - 1;
export const ED_PKCS8 = hex("302e020100300506032b657004220420");
export const X_PKCS8 = hex("302e020100300506032b656e04220420");
const TIME_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/;
const B64U_RE = /^[A-Za-z0-9_-]*$/;

// A refusal with the reason name the spec gives it.
export class Refused extends Error {
  constructor(reason, why = "") {
    super(why ? `${reason}: ${why}` : reason);
    this.reason = reason;
  }
}

// -- bytes

export function hex(s) {
  const out = new Uint8Array(s.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(s.slice(2 * i, 2 * i + 2), 16);
  return out;
}

export function toHex(b) {
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}

export function concat(...parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let i = 0;
  for (const p of parts) { out.set(p, i); i += p.length; }
  return out;
}

export function equal(a, b) {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a[i] ^ b[i];
  return d === 0;
}

export function compare(a, b) {
  for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return a[i] - b[i];
  return a.length - b.length;
}

export const utf8 = (s) => new TextEncoder().encode(s);
export const ascii = utf8;
export const codePoints = (s) => [...s].length;

export function randomBytes(n) {
  return crypto.getRandomValues(new Uint8Array(n));
}

// -- base64

export function b64u(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function b64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

// Strict base64url (20 section 3, rule 3): no padding, and it must encode back to itself.
export function unb64u(text) {
  if (typeof text !== "string" || !B64U_RE.test(text) || text.length % 4 === 1) throw new Refused("form", "not base64url");
  const bin = atob(text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  if (b64u(out) !== text) throw new Refused("form", "not strict base64url");
  return out;
}

// -- strict JSON

// A number written with a fraction or an exponent. It is never an integer member, whatever its value.
export class JsonFloat {
  constructor(v) { this.value = v; }
}

// JSON.parse would take a member named twice and read 1.0 as an integer. This reader refuses the
// first and keeps the second apart, so the checks below read the text as Python's json does.
export function parseStrict(text, part = "JSON") {
  let i = 0;
  const fail = (why) => { throw new Refused("form", `${part}: ${why}`); };
  const ws = () => { while (i < text.length && " \t\n\r".includes(text[i])) i++; };
  const value = () => {
    ws();
    const c = text[i];
    if (c === "{") {
      i++;
      const obj = {};
      const seen = new Set();
      ws();
      if (text[i] === "}") { i++; return obj; }
      for (;;) {
        ws();
        if (text[i] !== '"') fail("a member name is not a string");
        const k = string();
        if (seen.has(k)) fail(`names ${k} twice`);
        seen.add(k);
        ws();
        if (text[i++] !== ":") fail("no colon");
        Object.defineProperty(obj, k, { value: value(), enumerable: true, writable: true, configurable: true });
        ws();
        if (text[i] === ",") { i++; continue; }
        if (text[i] === "}") { i++; return obj; }
        fail("bad object");
      }
    }
    if (c === "[") {
      i++;
      const arr = [];
      ws();
      if (text[i] === "]") { i++; return arr; }
      for (;;) {
        arr.push(value());
        ws();
        if (text[i] === ",") { i++; continue; }
        if (text[i] === "]") { i++; return arr; }
        fail("bad list");
      }
    }
    if (c === '"') return string();
    if (text.startsWith("true", i)) { i += 4; return true; }
    if (text.startsWith("false", i)) { i += 5; return false; }
    if (text.startsWith("null", i)) { i += 4; return null; }
    const m = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?/.exec(text.slice(i, i + 400));
    if (!m || !m[0]) fail("bad value");
    i += m[0].length;
    return m[2] || m[3] ? new JsonFloat(Number(m[0])) : Number(m[0]);
  };
  const string = () => {
    i++;
    let out = "";
    for (;;) {
      if (i >= text.length) fail("unended string");
      const c = text[i++];
      if (c === '"') return out;
      if (c < " ") fail("a control character in a string");
      if (c !== "\\") { out += c; continue; }
      const e = text[i++];
      const simple = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" }[e];
      if (simple !== undefined) { out += simple; continue; }
      if (e !== "u" || !/^[0-9a-fA-F]{4}$/.test(text.slice(i, i + 4))) fail("bad escape");
      out += String.fromCharCode(parseInt(text.slice(i, i + 4), 16));
      i += 4;
    }
  };
  const v = value();
  ws();
  if (i !== text.length) fail("text after the value");
  return v;
}

// 20 section 7.3: a part that is not UTF-8, not JSON, not an object, or names a member twice.
export function strictObject(raw, part) {
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(raw);
  } catch {
    throw new Refused("form", `${part} is not UTF-8`);
  }
  const v = parseStrict(text, part);
  if (!v || typeof v !== "object" || Array.isArray(v) || v instanceof JsonFloat) throw new Refused("form", `${part} is not an object`);
  return v;
}

// Compact JSON as a writer must make it (20 section 7.2): no spaces, no \u escapes but the ones
// JSON requires.
export function compact(value) {
  return JSON.stringify(value);
}

// -- member checks

export const isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v) && !(v instanceof JsonFloat);
export const isInt = (v) => typeof v === "number" && Number.isInteger(v);
export const isStr = (v) => typeof v === "string";
export const isTime = (v) => isStr(v) && TIME_RE.test(v) && !Number.isNaN(seconds(v));
export const isText = (v, most, least = 1) => isStr(v) && codePoints(v) >= least && codePoints(v) <= most;

export function isKey(v) {
  try { return isStr(v) && unb64u(v).length === 32; } catch { return false; }
}

export function isKid(v) {
  return isStr(v) && v.length === 50 && v.startsWith("sha256:") && isKey(v.slice(7));
}

// A time of the spec to seconds since 1970, or NaN.
export function seconds(t) {
  const m = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z$/.exec(t);
  if (!m) return NaN;
  const [y, mo, d, hh, mm, ss] = m.slice(1).map(Number);
  const ms = Date.UTC(y, mo - 1, d, hh, mm, ss);
  const back = new Date(ms);
  if (back.getUTCMonth() !== mo - 1 || back.getUTCDate() !== d || hh > 23 || mm > 59 || ss > 59) return NaN;
  return ms / 1000;
}

export function stamp(t = Date.now() / 1000) {
  return new Date(Math.floor(t) * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

export const nowStamp = () => stamp();

// -- hashing and keys

export async function sha256(bytes) {
  return new Uint8Array(await S.digest("SHA-256", bytes));
}

export async function kidOf(raw) {
  return "sha256:" + b64u(await sha256(raw));
}

export async function edVerify(publicRaw, message, signature) {
  try {
    const key = await S.importKey("raw", publicRaw, { name: "Ed25519" }, false, ["verify"]);
    return await S.verify({ name: "Ed25519" }, key, signature, message);
  } catch {
    return false;
  }
}

export async function edSign(privateKey, message) {
  return new Uint8Array(await S.sign({ name: "Ed25519" }, privateKey, message));
}

// An Ed25519 key from its 32-byte seed: the public half, and a private key that cannot be read
// back out (20 section 4: the seed goes in as PKCS#8 with the fixed prefix).
export async function edFromSeed(seed, extractable = false) {
  const pkcs8 = concat(ED_PKCS8, seed);
  const open = await S.importKey("pkcs8", pkcs8, { name: "Ed25519" }, true, ["sign"]);
  const pub = unb64u((await S.exportKey("jwk", open)).x);
  const key = extractable ? open : await S.importKey("pkcs8", pkcs8, { name: "Ed25519" }, false, ["sign"]);
  return { privateKey: key, public: pub };
}

export async function xFromPrivate(priv, extractable = false) {
  const pkcs8 = concat(X_PKCS8, priv);
  const open = await S.importKey("pkcs8", pkcs8, { name: "X25519" }, true, ["deriveBits"]);
  const pub = unb64u((await S.exportKey("jwk", open)).x);
  const key = extractable ? open : await S.importKey("pkcs8", pkcs8, { name: "X25519" }, false, ["deriveBits"]);
  return { privateKey: key, public: pub };
}

// -- compact JWS

// Make one: the header exactly {"alg":"EdDSA","kid":kid}, the payload compact, signed by key.
export async function makeJws(privateKey, kid, payload) {
  const head = b64u(utf8(compact({ alg: "EdDSA", kid })));
  const body = b64u(utf8(typeof payload === "string" ? payload : compact(payload)));
  const sig = await edSign(privateKey, ascii(`${head}.${body}`));
  return `${head}.${body}.${b64u(sig)}`;
}

// 20 section 7.3, steps 1 to 4, as every JWS of the spec starts: too-long, form, header.
export function readCompact(token, most, kidMustBeKid = true) {
  if (!isStr(token)) throw new Refused("form", "not a string");
  if (utf8(token).length > most) throw new Refused("too-long", `${utf8(token).length} bytes`);
  const parts = token.split(".");
  if (parts.length !== 3) throw new Refused("form", "not three parts");
  const raw = parts.map(unb64u);
  const header = strictObject(raw[0], "header");
  const payload = strictObject(raw[1], "payload");
  const kidOk = kidMustBeKid ? isKid(header.kid) : "kid" in header;
  if (header.alg !== "EdDSA" || !kidOk || "crit" in header) throw new Refused("header");
  return { signingInput: ascii(`${parts[0]}.${parts[1]}`), signature: raw[2], header, payload };
}

// The payload of a JWS, read without any check, for showing what a refused one claimed.
export function peek(token) {
  try { return parseStrict(new TextDecoder().decode(unb64u(token.split(".")[1]))); } catch { return null; }
}
