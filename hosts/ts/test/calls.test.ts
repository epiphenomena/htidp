// Level 4 vectors that need no host: the inbox check of call.json and call-refused.json, the
// relay credential of call.json `turn`, and Cloudflare's answer read with port 53 left out, the
// API itself a fake. `npm test`.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { readKeySet } from "../src/keys.ts";
import * as inbox from "../src/inbox.ts";
import * as calls from "../src/calls.ts";

const V = new URL("../../../spec/vectors/", import.meta.url);
const vector = (name: string) => JSON.parse(readFileSync(new URL(name, V), "utf8"));

const CALL = vector("call.json");
const REFUSED = vector("call-refused.json");

async function devices(): Promise<Record<string, Set<string>>> {
  const out: Record<string, Set<string>> = {};
  for (const [name, ks] of Object.entries(CALL.held)) {
    const set = await readKeySet(ks);
    out[name] = new Set((set.payload.devices as { kid: string }[]).map((d) => d.kid));
  }
  return out;
}

const answer = (policy: inbox.InboxPolicy, body: unknown, devs: Set<string>): number => inbox.checkInbox(policy, body, devs)?.[0] ?? 202;

test("call.json posts are taken", async () => {
  const devs = await devices();
  const policy = { keyed: true, kinds: ["text", "signal"], urgency: "interrupt" };
  for (const [name, post] of Object.entries(CALL.posts)) assert.equal(answer(policy, post, devs[CALL["posted-to"][name]]), 202, name);
});

test("call-refused.json host cases", async () => {
  const devs = await devices();
  assert.ok(REFUSED.host.length > 0);
  for (const c of REFUSED.host) {
    const hit = Object.entries(CALL.posts).find(([, p]) => (p as { sealed?: unknown }).sealed === c.body.sealed && c.body.sealed !== undefined);
    const to = hit ? CALL["posted-to"][hit[0]] : "alice";
    const policy = { keyed: c.keyed, kinds: c.kinds, urgency: c.urgency };
    assert.equal(answer(policy, c.body, devs[to]), c.status, c.name);
  }
});

test("a refusal names the kind", async () => {
  const devs = await devices();
  const body = CALL.posts.offer;
  assert.deepEqual(inbox.checkInbox({ keyed: false, kinds: ["text", "signal"], urgency: "interrupt" }, body, new Set())?.slice(0, 2), [422, "kind"]);
  assert.deepEqual(inbox.checkInbox({ keyed: true, kinds: ["text"], urgency: "interrupt" }, body, devs.bob)?.slice(0, 2), [422, "kind"]);
});

test("the id comes before the kind", () => {
  const body = { id: "short", kind: "signal", urgency: "digest", text: "x" };
  assert.deepEqual(inbox.checkInbox({ keyed: false, kinds: ["text"], urgency: "digest" }, body, new Set())?.slice(0, 2), [422, "id"]);
});

test("send fields: signal when listed and keyed, reply on every keyed connection (40 §5)", () => {
  const kinds = (p: inbox.Policy, keyed: boolean) =>
    ((inbox.sendFields(p, keyed).kind as { options: { value: string }[] }).options).map((o) => o.value);
  const listed = { "may-send": true, kinds: ["text", "signal"], urgency: "interrupt" };
  assert.deepEqual(kinds(listed, true), ["text", "signal", "reply", "retract"]);
  assert.deepEqual(kinds(listed, false), ["text", "retract"]);
  const plain = inbox.cleanPolicy(null);
  assert.deepEqual(kinds(plain, true), ["text", "reply", "retract"]);
  assert.ok(!plain.kinds.includes("signal"));
  assert.deepEqual(inbox.cleanPolicy({ kinds: ["signal", "text"] }).kinds, ["text", "signal"]);
  const back = inbox.policyOfFields(inbox.sendFields(listed, true) as unknown as Record<string, unknown>);
  assert.deepEqual(back.kinds, ["text", "signal", "reply"]);
  assert.equal(back.keyed, true);
});

test("call.json turn: the credential, byte for byte", async () => {
  const t = CALL.turn;
  const [username, credential, expires] = await calls.turnCredential(t.secret, t.id, t["now-unix"], t.ttl);
  assert.equal(username, t.username);
  assert.equal(credential, t.credential);
  assert.equal(expires, t["now-unix"] + t.ttl);
  assert.equal(expires, Date.parse(t.expires) / 1000);
  assert.equal(calls.TURN_TTL, t.ttl);
  assert.equal(calls.TURN_TTL, CALL.caps["turn-ttl"]);
});

test("a turn id names nothing", () => {
  for (let i = 0; i < 20; i++) assert.match(calls.newTurnId(), /^[A-Za-z0-9_-]{12}$/);
});

test("ports of stun and turn URLs", () => {
  const cases: [string, number | null][] = [
    ["stun:stun.cloudflare.com:3478", 3478], ["turn:turn.cloudflare.com:53?transport=udp", 53],
    ["turns:turn.cloudflare.com:443?transport=tcp", 443], ["stun:stun.example", null],
    ["turn:[2001:db8::1]:53?transport=udp", 53], ["turn:[2001:db8::1]?transport=udp", null],
  ];
  for (const [url, port] of cases) assert.equal(calls.portOf(url), port, url);
});

const CF_ANSWER = {
  iceServers: [
    { urls: ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:53"] },
    {
      urls: ["turn:turn.cloudflare.com:3478?transport=udp", "turn:turn.cloudflare.com:53?transport=udp",
        "turns:turn.cloudflare.com:443?transport=tcp", "https://example.com/"],
      username: "u1", credential: "c1",
    },
    { urls: ["turn:turn.cloudflare.com:53?transport=tcp"], username: "u2", credential: "c2" },
  ],
};
const CF_READ = [
  { urls: ["stun:stun.cloudflare.com:3478"] },
  { urls: ["turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:443?transport=tcp"], username: "u1", credential: "c1" },
];

test("Cloudflare's answer, port 53 left out", () => {
  assert.deepEqual(calls.fromCloudflare(CF_ANSWER), CF_READ);
  assert.deepEqual(calls.fromCloudflare({ iceServers: { urls: "stun:stun.cloudflare.com:3478" } }), [{ urls: ["stun:stun.cloudflare.com:3478"] }]);
  assert.deepEqual(calls.fromCloudflare({ error: "no" }), []);
});

test("Cloudflare's API, a fake", async () => {
  const seen: { url: string; init: RequestInit }[] = [];
  const fake = (status: number, body: unknown) => async (url: string, init: RequestInit) => {
    seen.push({ url, init });
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };
  assert.deepEqual(await calls.cloudflareServers("key1", "tok1", fake(201, CF_ANSWER)), CF_READ);
  const { url, init } = seen[0];
  assert.equal(url, "https://rtc.live.cloudflare.com/v1/turn/keys/key1/credentials/generate-ice-servers");
  assert.equal(init.method, "POST");
  assert.equal((init.headers as Record<string, string>).Authorization, "Bearer tok1");
  assert.deepEqual(JSON.parse(init.body as string), { ttl: 86400 });
  assert.equal(await calls.cloudflareServers("key1", "tok1", fake(401, { error: "no" })), null);
  assert.equal(await calls.cloudflareServers("key1", "tok1", async () => { throw new Error("down"); }), null);
});
