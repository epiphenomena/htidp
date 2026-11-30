// The level 2 key code against the repository's vectors (spec/vectors). `npm test`.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  checkRequest, checkResponse, hex, kidOf, readKeySet, Refused, safetyNumber, seqOutcome, signingKey,
  signRequest, signResponse, requestBase, strictJson, Fraction, unb64u, b64u, vouchShape, pkcs8Of,
} from "../src/keys.ts";

const V = new URL("../../../spec/vectors/", import.meta.url);
const vector = (name: string) => JSON.parse(readFileSync(new URL(name, V), "utf8"));

const enc = (s: string) => new TextEncoder().encode(s);

async function publicOf(seed: Uint8Array): Promise<Uint8Array> {
  const k = await crypto.subtle.importKey("pkcs8", pkcs8Of(seed), { name: "Ed25519" }, true, ["sign"]);
  const jwk = (await crypto.subtle.exportKey("jwk", k)) as JsonWebKey;
  return unb64u(jwk.x);
}

async function reason(p: Promise<unknown>): Promise<string> {
  try {
    await p;
    return "accepted";
  } catch (e) {
    if (e instanceof Refused) return e.reason;
    throw e;
  }
}

test("the key sets of key-set.json are read", async () => {
  for (const c of vector("key-set.json").cases) {
    const set = await readKeySet(c.jws);
    assert.equal(set.seq, JSON.parse(c.payload).seq, c.name);
    assert.equal(set.rootKid, JSON.parse(c.header).kid, c.name);
  }
});

test("the key sets of key-set-refused.json are refused for their reason", async () => {
  for (const c of vector("key-set-refused.json").cases) {
    assert.equal(await reason(readKeySet(c.jws)), c.reason, c.name);
  }
});

test("seq.json outcomes", async () => {
  for (const c of vector("seq.json").cases) {
    const held = c.held ? await readKeySet(c.held) : null;
    assert.equal(seqOutcome(held, await readKeySet(c.offered)), c.outcome, c.name);
  }
});

test("the strict JSON reader refuses what JSON.parse lets through", () => {
  assert.throws(() => strictJson('{"a":1,"a":2}'), Refused);
  assert.throws(() => strictJson('{"seq":1,"s\\u0065q":2}'), Refused);
  assert.ok((strictJson('{"seq":1.0}') as Record<string, unknown>).seq instanceof Fraction);
  assert.equal((strictJson('{"seq": 7}') as Record<string, unknown>).seq, 7);
  const o = strictJson('{"__proto__":{"x":1}}') as Record<string, unknown>;
  assert.equal(Object.getPrototypeOf(o), null);
  assert.deepEqual(Object.keys(o), ["__proto__"]);
  assert.throws(() => strictJson("[1,]"), Refused);
  assert.throws(() => strictJson("{} x"), Refused);
});

test("the safety number of safety-number.json", async () => {
  for (const c of vector("safety-number.json").cases) {
    assert.equal(await safetyNumber(unb64u(c.a), unb64u(c.b)), c.shown);
    assert.equal(await safetyNumber(unb64u(c.b), unb64u(c.a)), c.shown);
  }
});

async function seeds(): Promise<Map<string, Uint8Array>> {
  const inputs = vector("key-set.json").inputs;
  const out = new Map<string, Uint8Array>();
  for (const name of ["host-key-seed", "bob-host-key-seed"]) {
    const seed = hex(inputs[name]);
    out.set(await kidOf(await publicOf(seed)), seed);
  }
  return out;
}

test("signed requests match signed-request.json byte for byte", async () => {
  const byKid = await seeds();
  for (const c of vector("signed-request.json").cases) {
    const seed = byKid.get(c.keyid);
    assert.ok(seed, c.name);
    const body = c.body ? enc(c.body) : null;
    const created = Number(c.created);
    const { base } = await requestBase(c.method, c["target-uri"], body, created, c.keyid);
    assert.equal(new TextDecoder().decode(base), c["signature-base"], c.name);
    const headers = await signRequest(await signingKey(seed), c.keyid, c.method, c["target-uri"], body, created);
    for (const name of ["Signature-Input", "Signature", "Content-Digest"]) {
      assert.equal(headers[name], c.headers[name], `${c.name} ${name}`);
    }
    assert.equal(b64u(unb64u(c["signature-b64url"])), c["signature-b64url"]);
  }
});

test("a signed request is checked against a key set", async () => {
  const inputs = vector("key-set.json").inputs;
  const seed = hex(inputs["host-key-seed"]);
  const kid = await kidOf(await publicOf(seed));
  let set = null;
  for (const c of vector("key-set.json").cases) {
    const s = await readKeySet(c.jws);
    if (s.hosts.some((h) => h.kid === kid)) set = s;
  }
  assert.ok(set);
  const uri = "https://a.example/c/abc/changed";
  const body = enc("{}");
  const created = Math.floor(Date.parse(set.hosts[0].until) / 1000) - 3600;
  const headers = new Headers(await signRequest(await signingKey(seed), kid, "POST", uri, body, created));
  assert.equal(await checkRequest(headers, "POST", uri, body, created, set), null);
  assert.equal(await checkRequest(headers, "POST", uri + "x", body, created, set), "signature");
  assert.equal(await checkRequest(headers, "POST", uri, enc("{ }"), created, set), "digest");
  assert.equal(await checkRequest(headers, "POST", uri, body, created + 301, set), "created");
  assert.equal(await checkRequest(new Headers(), "POST", uri, body, created, set), "no signature");
  const end = new Headers(await signRequest(await signingKey(seed), kid, "POST", uri, null, created));
  assert.equal(end.get("content-digest"), null);
  assert.equal(await checkRequest(end, "POST", uri, null, created, set), null);
  assert.equal(await checkRequest(end, "POST", uri, body, created, set), "components");
});

test("signed responses match signed-response.json byte for byte", async () => {
  const byKid = await seeds();
  for (const c of vector("signed-response.json").cases) {
    const seed = byKid.get(c.keyid);
    assert.ok(seed, c.name);
    const body = enc(c.body);
    const created = Number(c.created);
    const headers = await signResponse(await signingKey(seed), c.keyid, c.status, body, c["request-target-uri"], created);
    for (const name of ["Signature-Input", "Signature", "Content-Digest"]) {
      assert.equal(headers[name], c.headers[name], `${c.name} ${name}`);
    }
    let set = null;
    for (const k of vector("key-set.json").cases) {
      const s = await readKeySet(k.jws);
      if (s.hosts.some((h) => h.kid === c.keyid)) set = s;
    }
    assert.ok(set);
    const h = new Headers(c.headers);
    assert.equal(await checkResponse(h, c.status, body, c["request-target-uri"], set, created), true);
    assert.equal(await checkResponse(h, c.status + 1, body, c["request-target-uri"], set, created), false);
  }
});

test("vouch chains of vouch.json have the right shape", async () => {
  for (const c of vector("vouch.json").cases) {
    const facts = await vouchShape(c.chain, c.root);
    assert.deepEqual({ org: facts.org, role: facts.role, until: facts.until },
      { org: c.outcome.org, role: c.outcome.role, until: c.outcome.until }, c.name);
  }
});

test("vouch-refused.json: the reasons a host checks", async () => {
  // A host checks the shape only (21 section 5.2); org files, signatures and time are the client's.
  const shape = new Set(["too-long", "payload", "kid", "chain", "subject"]);
  for (const c of vector("vouch-refused.json").cases) {
    const got = await reason(vouchShape(c.chain, c.root));
    if (shape.has(c.reason)) assert.equal(got, c.reason, c.name);
  }
});
