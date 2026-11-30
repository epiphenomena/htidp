// Level 2 keys: key sets, signed requests and responses, safety numbers, vouch shapes.
//
// Pure: bytes and strings in, bytes and strings out, no store and no clock of its own.
// Ed25519 and SHA-256 come from WebCrypto (crypto.subtle) and nothing else. The RFC 9421
// signature base is written by hand, since only the few components of 20 section 9 are used.
// The same rules as hosts/python/src/htidp_host/keys.py, in the same order.

export const MAX_JWS = 16382; // 20 section 7.4
export const MAX_SEQ = 2 ** 53 - 1;
export const MAX_VOUCH = 2048; // 21 section 4.2
export const MOST_LINKS = 3;
export const YEAR = 366 * 86400;
export const SKEW = 300; // 20 section 9.2, rule 3
export const LABEL = "htidp";
export const PEER_REQUESTS = "peer-requests";
export const CARD = "card";

const B64U_RE = /^[A-Za-z0-9_-]*$/;
const B64_RE = /^[A-Za-z0-9+/]*={0,2}$/;
const TIME_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/;
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const DNS = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?";
const DOMAIN_RE = new RegExp(`^(?=.{1,253}$)${DNS}(?:\\.${DNS})+$`);

/** PKCS #8 for an Ed25519 private key is this prefix and then the 32-byte seed (RFC 8410). */
const PKCS8_PREFIX = hex("302e020100300506032b657004220420");

/** A key set or vouch refused, with the reason name of 20 section 7.3 or 21 section 4.3. */
export class Refused extends Error {
  reason: string;
  constructor(reason: string, why = "") {
    super(why ? `${reason}: ${why}` : reason);
    this.reason = reason;
  }
}

// --- encodings (20 section 3) ----------------------------------------------------------------

export type Bytes = Uint8Array<ArrayBuffer>;

export function hex(s: string): Bytes {
  const out = new Uint8Array(s.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(s.slice(i * 2, i * 2 + 2), 16);
  return out;
}

function binary(raw: Uint8Array): string {
  let s = "";
  for (const b of raw) s += String.fromCharCode(b);
  return s;
}

function unbinary(s: string): Bytes {
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

export function b64u(raw: Uint8Array): string {
  return btoa(binary(raw)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Standard base64 with padding, as RFC 9421 and RFC 9530 headers carry it. */
export function b64(raw: Uint8Array): string {
  return btoa(binary(raw));
}

/** Strict base64url: no padding, and it must encode back to the same text. */
export function unb64u(text: unknown): Bytes {
  if (typeof text !== "string" || !B64U_RE.test(text) || text.length % 4 === 1) throw new Error("not base64url");
  const raw = unbinary(atob(text.replace(/-/g, "+").replace(/_/g, "/")));
  if (b64u(raw) !== text) throw new Error("not strict base64url");
  return raw;
}

/** Standard base64 with its padding; null when it is not. */
export function unb64(text: string): Bytes | null {
  if (!B64_RE.test(text) || text.length % 4 !== 0) return null;
  try {
    return unbinary(atob(text));
  } catch {
    return null;
  }
}

export async function sha256(raw: Uint8Array): Promise<Bytes> {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", raw as Bytes));
}

const utf8 = (s: string): Bytes => new TextEncoder().encode(s) as Bytes;

export async function kidOf(key: Uint8Array): Promise<string> {
  return "sha256:" + b64u(await sha256(key));
}

export function isKey(v: unknown): v is string {
  try {
    return typeof v === "string" && unb64u(v).length === 32;
  } catch {
    return false;
  }
}

export function isKid(v: unknown): v is string {
  return typeof v === "string" && v.length === 50 && v.startsWith("sha256:") && isKey(v.slice(7));
}

export function isTime(v: unknown): v is string {
  return typeof v === "string" && TIME_RE.test(v);
}

export function seconds(t: string): number {
  return Math.floor(Date.parse(t) / 1000);
}

function cpLen(s: string): number {
  let n = 0;
  for (const _ of s) n++;
  return n;
}

// --- Ed25519 ---------------------------------------------------------------------------------

export function pkcs8Of(seed: Uint8Array): Bytes {
  const out = new Uint8Array(PKCS8_PREFIX.length + 32);
  out.set(PKCS8_PREFIX);
  out.set(seed, PKCS8_PREFIX.length);
  return out;
}

/** A new host key: the 32-byte seed and the 32-byte public key. */
export async function newKeyPair(): Promise<{ seed: Bytes; key: Bytes }> {
  const pair = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"])) as CryptoKeyPair;
  const pkcs8 = new Uint8Array((await crypto.subtle.exportKey("pkcs8", pair.privateKey)) as ArrayBuffer);
  const key = new Uint8Array((await crypto.subtle.exportKey("raw", pair.publicKey)) as ArrayBuffer);
  return { seed: pkcs8.slice(pkcs8.length - 32), key };
}

export async function signingKey(seed: Uint8Array): Promise<CryptoKey> {
  return crypto.subtle.importKey("pkcs8", pkcs8Of(seed), { name: "Ed25519" }, false, ["sign"]);
}

export async function sign(key: CryptoKey, message: Uint8Array): Promise<Bytes> {
  return new Uint8Array(await crypto.subtle.sign({ name: "Ed25519" }, key, message as Bytes));
}

export async function verifies(key: Uint8Array, message: Uint8Array, signature: Uint8Array): Promise<boolean> {
  try {
    const k = await crypto.subtle.importKey("raw", key as Bytes, { name: "Ed25519" }, false, ["verify"]);
    return await crypto.subtle.verify({ name: "Ed25519" }, k, signature as Bytes, message as Bytes);
  } catch {
    return false;
  }
}

// --- strict JSON (20 section 7.3, step 2) ------------------------------------------------------
//
// JSON.parse keeps the last of two members with one name; the spec refuses both. This reader
// refuses a name twice (compared after unescaping), builds objects without a prototype, and
// reads a number written with a fraction or an exponent as a Fraction, so that `"seq":1.0` is
// not an integer, as in the Python host.

export class Fraction {
  value: number;
  constructor(value: number) {
    this.value = value;
  }
}

class Bad extends Error {}

export function strictJson(text: string): unknown {
  let i = 0;
  const ws = () => {
    while (i < text.length && " \t\n\r".includes(text[i])) i++;
  };
  const fail = (why: string): never => {
    throw new Bad(why);
  };
  const str = (): string => {
    i++; // the opening quote
    let out = "";
    for (;;) {
      if (i >= text.length) fail("unterminated string");
      const ch = text[i];
      const code = ch.charCodeAt(0);
      if (ch === '"') {
        i++;
        return out;
      }
      if (code < 0x20) fail("control character in a string");
      if (ch !== "\\") {
        out += ch;
        i++;
        continue;
      }
      const e = text[i + 1];
      i += 2;
      if (e === "u") {
        const h = text.slice(i, i + 4);
        if (!/^[0-9a-fA-F]{4}$/.test(h)) fail("bad escape");
        out += String.fromCharCode(parseInt(h, 16));
        i += 4;
      } else {
        const m: Record<string, string> = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };
        if (e === undefined || !(e in m)) fail("bad escape");
        out += m[e];
      }
    }
  };
  const value = (): unknown => {
    ws();
    const ch = text[i];
    if (ch === "{") {
      i++;
      const obj: Record<string, unknown> = Object.create(null);
      const seen = new Set<string>();
      ws();
      if (text[i] === "}") {
        i++;
        return obj;
      }
      for (;;) {
        ws();
        if (text[i] !== '"') fail("a name is not a string");
        const k = str();
        if (seen.has(k)) throw new Refused("form", `names ${k} twice`);
        seen.add(k);
        ws();
        if (text[i] !== ":") fail("no colon");
        i++;
        Object.defineProperty(obj, k, { value: value(), enumerable: true, writable: true, configurable: true });
        ws();
        if (text[i] === ",") {
          i++;
          continue;
        }
        if (text[i] === "}") {
          i++;
          return obj;
        }
        fail("bad object");
      }
    }
    if (ch === "[") {
      i++;
      const arr: unknown[] = [];
      ws();
      if (text[i] === "]") {
        i++;
        return arr;
      }
      for (;;) {
        arr.push(value());
        ws();
        if (text[i] === ",") {
          i++;
          continue;
        }
        if (text[i] === "]") {
          i++;
          return arr;
        }
        fail("bad array");
      }
    }
    if (ch === '"') return str();
    for (const [word, v] of [["true", true], ["false", false], ["null", null]] as const) {
      if (text.startsWith(word, i)) {
        i += word.length;
        return v;
      }
    }
    const m = /^-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?/.exec(text.slice(i, i + 400));
    if (!m) return fail("not a value");
    i += m[0].length;
    const n = Number(m[0]);
    return m[1] || m[2] ? new Fraction(n) : n;
  };
  try {
    const v = value();
    ws();
    if (i !== text.length) fail("text after the value");
    return v;
  } catch (e) {
    if (e instanceof Bad || e instanceof RangeError) throw new Refused("form", "not JSON");
    throw e;
  }
}

function strictObject(raw: Uint8Array, part: string): Record<string, unknown> {
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(raw);
  } catch {
    throw new Refused("form", `${part} is not UTF-8`);
  }
  let v: unknown;
  try {
    v = strictJson(text);
  } catch (e) {
    if (e instanceof Refused) throw new Refused("form", `${part}: ${e.message}`);
    throw e;
  }
  if (v === null || typeof v !== "object" || Array.isArray(v) || v instanceof Fraction) {
    throw new Refused("form", `${part} is not an object`);
  }
  return v as Record<string, unknown>;
}

type Compact = { input: Bytes; signature: Bytes; header: Record<string, unknown>; payload: Record<string, unknown> };

/** too-long, form, header parts of a compact JWS. */
export function readCompact(token: unknown, most: number): Compact {
  if (typeof token !== "string") throw new Refused("form", "not a string");
  const size = utf8(token).length;
  if (size > most) throw new Refused("too-long", `${size} bytes, more than ${most}`);
  const parts = token.split(".");
  if (parts.length !== 3) throw new Refused("form", "not three parts");
  let raw: Bytes[];
  try {
    raw = parts.map((p) => unb64u(p));
  } catch (e) {
    throw new Refused("form", (e as Error).message);
  }
  const header = strictObject(raw[0], "header");
  const payload = strictObject(raw[1], "payload");
  return { input: utf8(parts[0] + "." + parts[1]), signature: raw[2], header, payload };
}

// --- key sets (20 section 7) -------------------------------------------------------------------

type Host = { kid: string; key: string; may: string[]; until: string };

export class KeySet {
  jws: string;
  payload: Record<string, unknown>;
  root: Bytes;
  rootKid: string;
  constructor(jws: string, payload: Record<string, unknown>, root: Bytes, rootKid: string) {
    this.jws = jws;
    this.payload = payload;
    this.root = root;
    this.rootKid = rootKid;
  }
  get seq(): number {
    return this.payload.seq as number;
  }
  get rootText(): string {
    return this.payload.root as string;
  }
  get hosts(): Host[] {
    return this.payload.hosts as Host[];
  }
  /** The host key with this kid, if it may do `may` and its `until` is still to come. */
  hostKey(kid: string, may: string, now: number): Bytes | null {
    for (const h of this.hosts) {
      if (h.kid === kid && h.may.includes(may) && seconds(h.until) > now) return unb64u(h.key);
    }
    return null;
  }
  lists(may: string, now: number): boolean {
    return this.hosts.some((h) => h.may.includes(may) && seconds(h.until) > now);
  }
}

const has = (o: Record<string, unknown>, k: string) => Object.prototype.hasOwnProperty.call(o, k);
const isObj = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === "object" && !Array.isArray(v) && !(v instanceof Fraction);

const readCache = new Map<string, KeySet>();

/** 20 section 7.3, in its order. Throws Refused with the reason name. */
export async function readKeySet(jws: unknown): Promise<KeySet> {
  if (typeof jws === "string") {
    const hit = readCache.get(jws);
    if (hit) return hit;
  }
  const { input, signature, header, payload } = readCompact(jws, MAX_JWS);
  if (header.alg !== "EdDSA" || !has(header, "kid") || has(header, "crit")) throw new Refused("header");

  const bad = (why: string): never => {
    throw new Refused("payload", why);
  };
  const key = (v: unknown, what: string) => {
    if (!isKey(v)) bad(`${what} is not a key`);
  };
  const kid = (v: unknown, what: string) => {
    if (!isKid(v)) bad(`${what} is not a kid`);
  };
  const when = (v: unknown, what: string) => {
    if (!isTime(v)) bad(`${what} is not a time`);
  };
  const items = (name: string, most: number): unknown[] => {
    const v = payload[name];
    if (!Array.isArray(v)) return bad(`${name} is not a list`);
    if (v.length > most) bad(`${name} holds ${v.length}, at most ${most}`);
    return v;
  };

  for (const m of ["type", "root", "seq", "issued", "devices", "hosts", "revoked"]) {
    if (!has(payload, m)) bad(`${m} missing`);
  }
  if (payload.type !== "key-set") bad("type");
  key(payload.root, "root");
  const seq = payload.seq;
  if (typeof seq !== "number" || !Number.isInteger(seq) || seq < 1 || seq > MAX_SEQ) bad("seq out of range");
  when(payload.issued, "issued");
  for (const d of items("devices", 16)) {
    if (!isObj(d)) return bad("a device is not an object");
    for (const m of ["kid", "name", "sign", "seal", "added"]) if (!has(d, m)) bad(`device ${m} missing`);
    kid(d.kid, "device kid");
    if (typeof d.name !== "string" || cpLen(d.name) < 1 || cpLen(d.name) > 40) bad("device name");
    key(d.sign, "sign");
    key(d.seal, "seal");
    when(d.added, "added");
  }
  for (const h of items("hosts", 4)) {
    if (!isObj(h)) return bad("a host key is not an object");
    for (const m of ["kid", "key", "may", "until"]) if (!has(h, m)) bad(`host ${m} missing`);
    kid(h.kid, "host kid");
    key(h.key, "host key");
    const may = h.may;
    if (!Array.isArray(may) || may.length < 1 || may.length > 8 || !may.every((x) => typeof x === "string")) bad("may");
    when(h.until, "until");
  }
  for (const r of items("revoked", 32)) kid(r, "revoked kid");

  const root = unb64u(payload.root);
  const rootKid = await kidOf(root);
  if (header.kid !== rootKid) throw new Refused("kid");
  if (!(await verifies(root, input, signature))) throw new Refused("signature");

  const listed: [string, string][] = [
    ...(payload.devices as Record<string, string>[]).map((d) => [d.kid, d.sign] as [string, string]),
    ...(payload.hosts as Record<string, string>[]).map((h) => [h.kid, h.key] as [string, string]),
  ];
  for (const [k, v] of listed) {
    if (k !== (await kidOf(unb64u(v)))) throw new Refused("keys", `${k} is not the kid of its key`);
  }
  const kids = listed.map(([k]) => k);
  if (new Set(kids).size !== kids.length) throw new Refused("keys", "a kid twice");
  if ((payload.revoked as string[]).some((r) => kids.includes(r))) throw new Refused("keys", "a revoked kid is listed");

  const set = new KeySet(jws as string, payload, root, rootKid);
  if (readCache.size > 500) readCache.clear();
  readCache.set(set.jws, set);
  return set;
}

/** 20 section 8.3: accept, same, conflict, lower or new-root. */
export function seqOutcome(held: KeySet | null, next: KeySet): string {
  if (held === null) return "accept";
  if (held.jws === next.jws) return "same";
  if (held.rootText !== next.rootText) return "new-root";
  if (next.seq > held.seq) return "accept";
  if (next.seq === held.seq) return "conflict";
  return "lower";
}

/** 20 section 10.2. */
export async function safetyNumber(a: Uint8Array, b: Uint8Array): Promise<string> {
  const [x, y] = compareBytes(a, b) <= 0 ? [a, b] : [b, a];
  const both = new Uint8Array(x.length + y.length);
  both.set(x);
  both.set(y, x.length);
  const digest = await sha256(both);
  let n = 0n;
  for (const byte of digest) n = (n << 8n) | BigInt(byte);
  const digits = (n % 10n ** 60n).toString().padStart(60, "0");
  const groups: string[] = [];
  for (let i = 0; i < 60; i += 5) groups.push(digits.slice(i, i + 5));
  return groups.join(" ");
}

function compareBytes(a: Uint8Array, b: Uint8Array): number {
  for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return a[i] - b[i];
  return a.length - b.length;
}

// --- signed requests and responses (20 section 9) ----------------------------------------------

export async function contentDigest(body: Uint8Array): Promise<string> {
  return "sha-256=:" + b64(await sha256(body)) + ":";
}

function params(components: string[], created: number, keyid: string): string {
  return "(" + components.join(" ") + `);created=${created};keyid="${keyid}"`;
}

function base(lines: [string, string][], p: string): Bytes {
  return utf8([...lines, ['"@signature-params"', p] as [string, string]].map(([n, v]) => `${n}: ${v}`).join("\n"));
}

async function requestLines(method: string, uri: string, body: Uint8Array | null): Promise<[string, string][]> {
  const lines: [string, string][] = [['"@method"', method.toUpperCase()], ['"@target-uri"', uri]];
  if (body && body.length) lines.push(['"content-digest"', await contentDigest(body)]);
  return lines;
}

async function responseLines(status: number, body: Uint8Array, requestUri: string): Promise<[string, string][]> {
  return [['"@status"', String(status)], ['"content-digest"', await contentDigest(body)], ['"@target-uri";req', requestUri]];
}

/** The signature base of a request and its parameters, as 20 section 9.1 writes them. */
export async function requestBase(method: string, uri: string, body: Uint8Array | null, created: number, keyid: string) {
  const lines = await requestLines(method, uri, body);
  const p = params(lines.map(([n]) => n), created, keyid);
  return { base: base(lines, p), params: p };
}

/** The headers that sign one request (20 section 9.1). */
export async function signRequest(
  key: CryptoKey, keyid: string, method: string, uri: string, body: Uint8Array | null, created: number,
): Promise<Record<string, string>> {
  const { base: b, params: p } = await requestBase(method, uri, body, created, keyid);
  const headers: Record<string, string> = {
    "Signature-Input": `${LABEL}=${p}`,
    Signature: `${LABEL}=:` + b64(await sign(key, b)) + ":",
  };
  if (body && body.length) headers["Content-Digest"] = await contentDigest(body);
  return headers;
}

export async function responseBase(status: number, body: Uint8Array, requestUri: string, created: number, keyid: string) {
  const lines = await responseLines(status, body, requestUri);
  const p = params(lines.map(([n]) => n), created, keyid);
  return { base: base(lines, p), params: p };
}

export async function signResponse(
  key: CryptoKey, keyid: string, status: number, body: Uint8Array, requestUri: string, created: number,
): Promise<Record<string, string>> {
  const { base: b, params: p } = await responseBase(status, body, requestUri, created, keyid);
  return {
    "Content-Digest": await contentDigest(body),
    "Signature-Input": `${LABEL}=${p}`,
    Signature: `${LABEL}=:` + b64(await sign(key, b)) + ":",
  };
}

/** The value of one dictionary member of a structured field, split on top-level commas. */
export function member(header: string | null | undefined, label: string): string | null {
  if (!header) return null;
  let depth = 0;
  let quoted = false;
  let start = 0;
  const out: string[] = [];
  for (let i = 0; i < header.length; i++) {
    const ch = header[i];
    if (ch === '"' && (i === 0 || header[i - 1] !== "\\")) quoted = !quoted;
    else if (!quoted && ch === "(") depth++;
    else if (!quoted && ch === ")") depth--;
    else if (!quoted && depth === 0 && ch === ",") {
      out.push(header.slice(start, i));
      start = i + 1;
    }
  }
  out.push(header.slice(start));
  for (const part of out) {
    const t = part.trim();
    const eq = t.indexOf("=");
    if (eq >= 0 && t.slice(0, eq).trim() === label) return t.slice(eq + 1).trim();
  }
  return null;
}

const INPUT_RE = /^\(((?:"[^"]*"(?:;req)?\s*)*)\)((?:;[a-z0-9_.*-]+(?:=(?:"[^"]*"|[^;]*))?)*)$/;

export type Signature = { components: string[]; params: string; created: number; keyid: string; signature: Bytes };
type HeaderBag = { get(name: string): string | null };

/** Rules 1 and 2 of 20 section 9.2, the form only: the `htidp` member of each header. */
export function readSignature(headers: HeaderBag): Signature | null {
  const si = member(headers.get("signature-input"), LABEL);
  const sv = member(headers.get("signature"), LABEL);
  if (si === null || sv === null) return null;
  const m = INPUT_RE.exec(si);
  if (!m || !(sv.startsWith(":") && sv.endsWith(":") && sv.length > 2)) return null;
  const components = m[1].match(/"[^"]*"(?:;req)?/g) ?? [];
  const ps = new Map<string, string>();
  for (const p of m[2].split(";").slice(1)) {
    const eq = p.indexOf("=");
    if (eq < 0) ps.set(p, "");
    else ps.set(p.slice(0, eq), p.slice(eq + 1));
  }
  const created = ps.get("created");
  const keyid = ps.get("keyid");
  if (created === undefined || keyid === undefined) return null;
  const c = created.trim();
  if (!/^[+-]?[0-9]+$/.test(c)) return null;
  if (!(keyid.startsWith('"') && keyid.endsWith('"') && keyid.length >= 2)) return null;
  const sig = unb64(sv.slice(1, -1));
  if (sig === null) return null;
  return { components, params: si, created: Number(c), keyid: keyid.slice(1, -1), signature: sig };
}

/** 20 section 9.2. Null when signed, or why not. "keyid" means the key was not found (the
 * caller may fetch the peer's keys again and try once more). */
export async function checkRequest(
  headers: HeaderBag, method: string, uri: string, body: Uint8Array | null, now: number, keys: KeySet,
): Promise<string | null> {
  const sig = readSignature(headers);
  if (sig === null) return "no signature";
  const hasBody = body !== null && body.length > 0;
  const want = ['"@method"', '"@target-uri"', ...(hasBody ? ['"content-digest"'] : [])];
  if (sig.components.join("\n") !== want.join("\n")) return "components";
  if (Math.abs(now - sig.created) > SKEW) return "created";
  if (hasBody) {
    const got = member(headers.get("content-digest"), "sha-256");
    if (got === null || "sha-256=" + got !== (await contentDigest(body))) return "digest";
  }
  const key = keys.hostKey(sig.keyid, PEER_REQUESTS, now);
  if (key === null) return "keyid";
  const lines = await requestLines(method, uri, body);
  if (!(await verifies(key, base(lines, sig.params), sig.signature))) return "signature";
  return null;
}

/** 20 section 9.4: signed by a host key of `keys` with `card`. The clock is not checked
 * against `created`, but a host key's `until` still counts. */
export async function checkResponse(
  headers: HeaderBag, status: number, body: Uint8Array, requestUri: string, keys: KeySet, now: number,
): Promise<boolean> {
  const sig = readSignature(headers);
  if (sig === null || sig.components.join("\n") !== ['"@status"', '"content-digest"', '"@target-uri";req'].join("\n")) {
    return false;
  }
  const got = member(headers.get("content-digest"), "sha-256");
  if (got === null || "sha-256=" + got !== (await contentDigest(body))) return false;
  const key = keys.hostKey(sig.keyid, CARD, now);
  if (key === null) return false;
  return verifies(key, base(await responseLines(status, body, requestUri), sig.params), sig.signature);
}

// --- vouches: the shape a host checks (21 section 5.2) -------------------------------------------

/** 21 section 4.3, steps 2 to 6, for one link. */
export async function readVouch(token: unknown): Promise<Record<string, unknown>> {
  const { header, payload: p } = readCompact(token, MAX_VOUCH);
  if (header.alg !== "EdDSA" || !isKid(header.kid) || has(header, "crit")) throw new Refused("header");
  for (const m of ["type", "id", "org", "issuer", "subject", "subject-key", "role", "may-vouch", "issued", "until"]) {
    if (!has(p, m)) throw new Refused("payload", `${m} missing`);
  }
  const role = p.role;
  const ok =
    p.type === "vouch" && typeof p.id === "string" && ID_RE.test(p.id) &&
    typeof p.org === "string" && DOMAIN_RE.test(p.org) && isKid(p.issuer) &&
    isKid(p.subject) && isKey(p["subject-key"]) &&
    typeof role === "string" && cpLen(role) >= 1 && cpLen(role) <= 80 &&
    typeof p["may-vouch"] === "boolean" && isTime(p.issued) && isTime(p.until);
  if (!ok) throw new Refused("payload", "a member has the wrong form");
  const span = seconds(p.until as string) - seconds(p.issued as string);
  if (!(span > 0 && span <= YEAR)) throw new Refused("payload", `until is ${span} s after issued`);
  if (header.kid !== p.issuer || (await kidOf(unb64u(p["subject-key"]))) !== p.subject) throw new Refused("kid");
  return p;
}

export type VouchFacts = { org: string; role: string; until: string; subject: string };

/** Steps 1 to 7 of 21 section 4.3, and that the last subject is rootKid (when given).
 * Returns {org, role, until} as the owner's lists show them, and the last subject. */
export async function vouchShape(chain: unknown, rootKid: string | null): Promise<VouchFacts> {
  if (!Array.isArray(chain) || chain.length < 1 || chain.length > MOST_LINKS) throw new Refused("chain", "count");
  const ps: Record<string, unknown>[] = [];
  for (const t of chain) ps.push(await readVouch(t));
  if (new Set(ps.map((p) => p.org)).size !== 1) throw new Refused("chain", "the links name more than one org");
  for (let i = 1; i < ps.length; i++) {
    if (ps[i].issuer !== ps[i - 1].subject) {
      throw new Refused("chain", "a link's issuer is not the subject of the link before");
    }
  }
  const kids = [ps[0].issuer, ...ps.map((p) => p.subject)];
  if (new Set(kids).size !== kids.length) throw new Refused("chain", "a kid twice");
  const last = ps[ps.length - 1];
  if (rootKid !== null && last.subject !== rootKid) throw new Refused("subject", "the last subject is not the owner's root");
  let until = ps[0].until as string;
  for (const p of ps) if (seconds(p.until as string) < seconds(until)) until = p.until as string;
  return { org: ps[0].org as string, role: last.role as string, until, subject: last.subject as string };
}
