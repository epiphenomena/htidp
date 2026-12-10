// Level 3 vectors that need no host: the inbox check (message.json, message-refused.json) and
// Web Push (push.json, RFC 8291 and RFC 8292). `npm test`.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { readKeySet, unb64u, b64u } from "../src/keys.ts";
import * as inbox from "../src/inbox.ts";
import * as webpush from "../src/webpush.ts";
import { nextDigest } from "../src/digest.ts";

const V = new URL("../../../spec/vectors/", import.meta.url);
const vector = (name: string) => JSON.parse(readFileSync(new URL(name, V), "utf8"));

const MESSAGE = vector("message.json");
const REFUSED = vector("message-refused.json");
const PUSH = vector("push.json");
const enc = (s: string) => new TextEncoder().encode(s);

async function aliceDevices(): Promise<Set<string>> {
  const ks = await readKeySet(MESSAGE.held.alice);
  return new Set((ks.payload.devices as { kid: string }[]).map((d) => d.kid));
}

function answer(policy: inbox.InboxPolicy, body: unknown, seen: Record<string, unknown>[], devices: Set<string>): number {
  const got = inbox.check(policy, body, devices);
  if (got) return got[0];
  const id = (body as Record<string, unknown>).id;
  for (const old of seen) if (old.id === id) return inbox.sameBody(old, body) ? 202 : 409;
  return 202;
}

test("message.json posts are taken", async () => {
  const devices = await aliceDevices();
  const policy = { keyed: true, kinds: ["text", "file", "request"], urgency: "interrupt" };
  for (const [name, body] of Object.entries(MESSAGE.posts)) assert.equal(answer(policy, body, [], devices), 202, name);
});

test("message.json plain is taken", async () => {
  assert.equal(answer({ keyed: false, kinds: ["text", "request"], urgency: "digest" }, MESSAGE.plain, [], await aliceDevices()), 202);
});

test("message-refused.json host cases", async () => {
  const devices = await aliceDevices();
  assert.ok(REFUSED.host.length > 0);
  for (const c of REFUSED.host) {
    const policy = { keyed: c.keyed, kinds: c.kinds, urgency: c.urgency };
    assert.equal(answer(policy, c.body, c.seen ?? [], devices), c.status, c.name);
  }
});

test("request fields given twice", () => {
  const body = { id: "yCex7MpQLJO1hlc1FfqEVQ", kind: "request", urgency: "hold", fields: ["tel", "tel"] };
  const policy = { keyed: false, kinds: ["text", "request"], urgency: "digest" };
  assert.deepEqual(inbox.check(policy, body, new Set())?.slice(0, 2), [422, "fields"]);
  body.fields = ["tel", "adr"];
  assert.equal(inbox.check(policy, body, new Set()), null);
});

test("policy: clean, change, and the send fields read back", () => {
  assert.deepEqual(inbox.cleanPolicy(null), inbox.DEFAULT_POLICY);
  assert.deepEqual(inbox.cleanPolicy({ kinds: ["request"] }).kinds, ["text", "request"]);
  assert.equal(inbox.policyChange(inbox.DEFAULT_POLICY, { kinds: ["fax"] }), "kinds");
  assert.equal(inbox.policyChange(inbox.DEFAULT_POLICY, { urgency: "loud" }), "urgency");
  const p = inbox.policyChange(inbox.DEFAULT_POLICY, { urgency: "interrupt", kinds: ["file"] }) as inbox.Policy;
  assert.deepEqual(p, { "may-send": true, kinds: ["text", "file"], urgency: "interrupt" });
  const fields = JSON.parse(JSON.stringify(inbox.sendFields(p, true)));
  // Level 4 (40 §5): a keyed inbox also offers reply.
  assert.deepEqual(inbox.policyOfFields(fields), { kinds: ["text", "file", "reply"], urgency: "interrupt", keyed: true });
  assert.deepEqual(fields.urgency.options.map((o: { value: string }) => o.value), ["interrupt", "digest", "hold"]);
});

test("sorted JSON compares bodies", () => {
  assert.ok(inbox.sameBody({ a: 1, b: { d: [1, { y: 2, x: 1 }], c: "é" } }, { b: { c: "é", d: [1, { x: 1, y: 2 }] }, a: 1 }));
  assert.ok(!inbox.sameBody({ a: 1 }, { a: 2 }));
});

test("RFC 8291 appendix A, byte for byte", async () => {
  const v: Record<string, Uint8Array> = {};
  for (const [k, x] of Object.entries(PUSH.rfc8291)) if (typeof x === "string" && k !== "source") v[k] = unb64u(x);
  const as = { jwk: webpush.jwkOf(v.as_private, v.as_public), pub: v.as_public };
  const secret = await webpush.ecdh(as.jwk, v.ua_public);
  assert.equal(b64u(secret), b64u(v.ecdh_secret), "ecdh_secret");
  const k = await webpush.keys(secret, v.auth_secret, v.ua_public, v.as_public, v.salt);
  for (const name of ["PRK_key", "IKM", "PRK", "CEK", "NONCE"] as const) assert.equal(b64u(k[name]), b64u(v[name]), name);
  const body = await webpush.encrypt(v.plaintext, v.ua_public, v.auth_secret, as, v.salt);
  assert.equal(b64u(body), b64u(v.body));
  const ua = { jwk: webpush.jwkOf(v.ua_private, v.ua_public), pub: v.ua_public };
  assert.equal(b64u(await webpush.decrypt(body, ua, v.auth_secret)), b64u(v.plaintext));
});

test("push.json cases and the headers", async () => {
  for (const c of PUSH.cases) {
    const asPub = unb64u(c["as-public"]);
    const uaPub = unb64u(c["ua-public"]);
    const auth = unb64u(c.auth);
    const as = { jwk: webpush.jwkOf(unb64u(c["as-private"]), asPub), pub: asPub };
    const body = await webpush.encrypt(enc(c.plaintext), uaPub, auth, as, unb64u(c.salt));
    assert.equal(b64u(body), c.body, c.name);
    const ua = { jwk: webpush.jwkOf(unb64u(c["ua-private"]), uaPub), pub: uaPub };
    assert.equal(new TextDecoder().decode(await webpush.decrypt(body, ua, auth)), c.plaintext);
    const { jwk } = await webpush.newKeyPair();
    const h = await webpush.headers(jwk, "https://push.example/send/x", "interrupt", "mailto:a@a.example");
    for (const [name, value] of Object.entries(c.headers)) assert.equal(h[name], value, name);
  }
});

test("VAPID: a JWT the push service accepts", async () => {
  const { jwk, pub } = await webpush.newKeyPair();
  const now = 1_800_000_000;
  const h = await webpush.headers(jwk, "https://push.example:8443/send/x", "digest", "mailto:a@a.example", now);
  assert.equal(h.Urgency, "normal");
  const m = /^vapid t=([^,]+), k=(.+)$/.exec(h.Authorization);
  assert.ok(m);
  assert.equal(m[2], b64u(pub));
  assert.equal(unb64u(m[2]).length, 65);
  const claims = await webpush.vapidVerifies(pub, m[1]);
  assert.deepEqual(claims, { aud: "https://push.example:8443", exp: now + 12 * 3600, sub: "mailto:a@a.example" });
  // Flip one bit inside the signature's bytes; replacing its last characters could leave it as it was.
  const [hd, pl, sg] = m[1].split(".");
  const bad = unb64u(sg);
  bad[10] ^= 1;
  assert.equal(await webpush.vapidVerifies(pub, `${hd}.${pl}.${b64u(bad)}`), null);
});

test("points: on the curve or not", async () => {
  const { pub } = await webpush.newKeyPair();
  assert.ok(await webpush.pointOk(pub));
  assert.ok(!(await webpush.pointOk(unb64u("B" + "A".repeat(86)))));
  assert.ok(!(await webpush.pointOk(pub.slice(1))));
});

test("digest times follow the zone's clock (32 §3)", () => {
  const at = (iso: string) => Date.parse(iso);
  // 18:00 in Chicago, CST, is 00:00 UTC the next day
  assert.equal(nextDigest(["18:00"], "America/Chicago", at("2026-11-30T12:00:00Z")), at("2026-12-01T00:00:00Z"));
  // just after one time, the next
  assert.equal(nextDigest(["08:00", "18:00"], "UTC", at("2026-11-30T08:00:00Z")), at("2026-11-30T18:00:00Z"));
  // 02:00 does not happen in New York on 2026-03-08; the next is the day after, in EDT
  assert.equal(nextDigest(["02:00"], "America/New_York", at("2026-03-07T08:00:00Z")), at("2026-03-09T06:00:00Z"));
  // 01:00 comes twice on 2026-11-01; it counts once, the first (EDT)
  assert.equal(nextDigest(["01:00"], "America/New_York", at("2026-11-01T04:00:00Z")), at("2026-11-01T05:00:00Z"));
  assert.equal(nextDigest(["01:00"], "America/New_York", at("2026-11-01T05:00:00Z")), at("2026-11-02T06:00:00Z"));
  assert.equal(nextDigest(["18:00"], "Not/AZone", Date.now()), null);
  assert.equal(nextDigest([], "UTC", Date.now()), null);
});
