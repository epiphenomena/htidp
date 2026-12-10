// The owner's ice-servers list (40 §9) as a unit: kept until half its life is gone (222), made
// again when the settings change, Cloudflare's API asked the way its documentation says and its
// failures not kept (238), and the page sent no-store (223). The database is node:sqlite behind a
// small D1 shim, the clock is a fake Date.now, and fetch is a fake: no test reaches Cloudflare or
// any STUN or TURN server. `npm test`.

import { mock, test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import { App } from "../src/app.ts";
import type { H } from "../src/jobs.ts";
import { iceServers, relayOf } from "../src/relay.ts";
import type { AccountRow, Env } from "../src/store.ts";

// Any fetch a test did not fake fails loudly instead of leaving the machine.
globalThis.fetch = async () => {
  throw new Error("a real fetch in relay.test.ts");
};

let at = 1_800_000_000_000; // ms, the fake clock
mock.method(Date, "now", () => at);

const TTL = 86400;
const REUSE = (TTL / 2) * 1000; // ms, decision 222

// ---- a D1 database in memory ----

const MIGRATIONS = ["0001_init.sql", "0002_keys.sql", "0003_messages.sql", "0004_calls.sql"];

function d1(): D1Database {
  const db = new DatabaseSync(":memory:");
  for (const f of MIGRATIONS) db.exec(readFileSync(fileURLToPath(new URL(`../migrations/${f}`, import.meta.url).href), "utf8"));
  type Arg = string | number | null;
  const stmt = (sql: string, args: Arg[] = []) => ({
    bind: (...a: Arg[]) => stmt(sql, a),
    first: async () => db.prepare(sql).get(...args) ?? null,
    run: async () => ({ meta: { changes: Number(db.prepare(sql).run(...args).changes) } }),
    all: async () => ({ results: db.prepare(sql).all(...args) }),
  });
  return {
    prepare: (sql: string) => stmt(sql),
    batch: async (ss: { run(): Promise<unknown> }[]) => {
      const out = [];
      for (const s of ss) out.push(await s.run());
      return out;
    },
  } as unknown as D1Database;
}

function host(): H {
  const db = d1();
  db.prepare("insert into accounts (name, token_hash, owner_name) values ('alice', 'x', 'alice')").bind().run();
  return { db } as unknown as H;
}

/** The account row as a request reads it: the held list comes from here, not from the database. */
async function row(h: H): Promise<AccountRow> {
  return (await h.db.prepare("select * from accounts where name = 'alice'").bind().first<AccountRow>())!;
}

// ---- settings and a fake Cloudflare ----

interface Settings {
  stun?: string;
  turn?: string;
  secret?: string;
  key?: string;
  token?: string;
}

const relay = (s: Settings) =>
  relayOf({
    HTIDP_STUN_URLS: s.stun, HTIDP_TURN_URLS: s.turn, HTIDP_TURN_SECRET: s.secret,
    HTIDP_CF_TURN_KEY_ID: s.key, HTIDP_CF_TURN_TOKEN: s.token,
  } as Env);

const STUN = "stun:stun.a.example:3478";
const TURN = "turn:turn.a.example:3478?transport=udp turns:turn.a.example:5349?transport=tcp";
const CF_OK = {
  iceServers: [
    { urls: ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:53"] },
    { urls: ["turn:turn.cloudflare.com:3478?transport=udp", "turn:turn.cloudflare.com:53?transport=udp"], username: "cfu", credential: "cfc" },
  ],
};
const CF_READ = [
  { urls: ["stun:stun.cloudflare.com:3478"] },
  { urls: ["turn:turn.cloudflare.com:3478?transport=udp"], username: "cfu", credential: "cfc" },
];

interface Seen {
  url: string;
  init: RequestInit;
}

/** A fake fetch for Cloudflare's API: `answer` makes each response, or throws as a network does. */
function cloudflare(answer: () => Response = () => json(201, CF_OK)) {
  const seen: Seen[] = [];
  const fn = async (url: string, init: RequestInit) => {
    seen.push({ url, init });
    return answer();
  };
  return { seen, fn };
}

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

async function ice(h: H, s: Settings, fn?: (url: string, init: RequestInit) => Promise<Response>) {
  return iceServers(h, relay(s), await row(h), fn);
}

const sec = () => Math.floor(at / 1000);

// ---- 1. reuse until half its life is gone (222) ----

test("a list is given again until half its life is gone, and made again at that moment", async () => {
  const h = host();
  const s = { stun: STUN, turn: TURN, secret: "s1" };
  const t0 = at;
  const [first, exp] = await ice(h, s);
  assert.equal(first.length, 2);
  assert.equal(exp, sec() + TTL);
  assert.equal(first[1].username, `${exp}:${(await row(h)).turn_id}`);

  at = t0 + REUSE - 1;
  assert.deepEqual(await ice(h, s), [first, exp], "1 ms before half its life: the same list");

  at = t0 + REUSE;
  const [again, exp2] = await ice(h, s);
  assert.equal(exp2, Math.floor((t0 + REUSE) / 1000) + TTL, "at half its life: a new list");
  assert.notEqual(again[1].credential, first[1].credential);
  assert.equal(again[1].username!.split(":")[1], first[1].username!.split(":")[1], "the same id");

  // The new list is held from its own making, not from the first one's.
  at = t0 + 2 * REUSE - 1;
  assert.deepEqual(await ice(h, s), [again, exp2]);
  at = t0 + 2 * REUSE;
  assert.notEqual((await ice(h, s))[1], exp2);
});

test("Cloudflare is asked once per list, not once per read", async () => {
  const h = host();
  const cf = cloudflare();
  const s = { key: "k1", token: "t1" };
  const t0 = at;
  const [first, exp] = await ice(h, s, cf.fn);
  assert.deepEqual(first, CF_READ);
  assert.equal(exp, sec() + TTL);
  at = t0 + REUSE - 1;
  assert.deepEqual(await ice(h, s, cf.fn), [first, exp]);
  assert.equal(cf.seen.length, 1);
  at = t0 + REUSE;
  await ice(h, s, cf.fn);
  assert.equal(cf.seen.length, 2);
});

// ---- 2. a change of settings is not hidden by the held list ----

test("a change of any setting makes a new list at once", async () => {
  const h = host();
  const cf = cloudflare();
  const base: Settings = { stun: STUN, turn: TURN, secret: "s1", key: "k1", token: "t1" };
  const [first] = await ice(h, base, cf.fn);
  assert.equal(cf.seen.length, 1);
  const id = (await row(h)).turn_id;

  const stun = await ice(h, { ...base, stun: "stun:other.example:3478" }, cf.fn);
  assert.deepEqual(stun[0][0], { urls: ["stun:other.example:3478"] }, "STUN URLs");
  assert.equal(cf.seen.length, 2);

  const turn = await ice(h, { ...base, turn: "turn:other.example:3478" }, cf.fn);
  assert.deepEqual(turn[0][1].urls, ["turn:other.example:3478"], "TURN URLs");
  assert.equal(cf.seen.length, 3);

  const secret = await ice(h, { ...base, secret: "s2" }, cf.fn);
  assert.notEqual(secret[0][1].credential, first[1].credential, "the secret");
  assert.equal(secret[0][1].username, first[1].username, "same time, same id: same username");
  assert.equal((await row(h)).turn_id, id);
  assert.equal(cf.seen.length, 4);

  await ice(h, { ...base, key: "k2" }, cf.fn);
  assert.equal(cf.seen.length, 5, "the Cloudflare key id");
  assert.match(cf.seen[4].url, /\/keys\/k2\//);

  const token = await ice(h, { ...base, token: "t2" }, cf.fn);
  assert.equal(cf.seen.length, 6, "the Cloudflare token");
  assert.equal((cf.seen[5].init.headers as Record<string, string>).Authorization, "Bearer t2");

  // The list made for the last settings is the one held, and going back is a change too.
  assert.deepEqual(await ice(h, { ...base, token: "t2" }, cf.fn), token);
  assert.equal(cf.seen.length, 6);
  await ice(h, base, cf.fn);
  assert.equal(cf.seen.length, 7);
});

// ---- 3. what is configured, and what is not ----

test("no credentials: STUN only, and no expires", async () => {
  const h = host();
  assert.deepEqual(await ice(h, { stun: STUN }), [[{ urls: [STUN] }], null]);
  // TURN URLs with no secret, or a secret with no URLs, give no relay.
  assert.deepEqual(await ice(host(), { stun: STUN, turn: TURN }), [[{ urls: [STUN] }], null]);
  assert.deepEqual(await ice(host(), { stun: STUN, secret: "s1" }), [[{ urls: [STUN] }], null]);
  assert.equal((await row(h)).turn_id, null, "no relay, no id made");
});

test("neither STUN nor TURN: an empty list", async () => {
  assert.deepEqual(await ice(host(), {}), [[], null]);
});

test("half a Cloudflare setting asks nothing", async () => {
  const cf = cloudflare();
  assert.deepEqual(await ice(host(), { stun: STUN, key: "k1" }, cf.fn), [[{ urls: [STUN] }], null]);
  assert.deepEqual(await ice(host(), { stun: STUN, token: "t1" }, cf.fn), [[{ urls: [STUN] }], null]);
  assert.equal(cf.seen.length, 0);
});

test("a shared secret and Cloudflare: expires is the sooner of the two", async () => {
  const h = host();
  const [servers, exp] = await ice(h, { stun: STUN, turn: TURN, secret: "s1", key: "k1", token: "t1" }, cloudflare().fn);
  assert.equal(servers.length, 4);
  assert.equal(exp, sec() + TTL);
});

test("Cloudflare with no credentials in its answer: no expires", async () => {
  const cf = cloudflare(() => json(201, { iceServers: { urls: "stun:stun.cloudflare.com:3478" } }));
  assert.deepEqual(await ice(host(), { key: "k1", token: "t1" }, cf.fn), [[{ urls: ["stun:stun.cloudflare.com:3478"] }], null]);
});

// ---- 4. Cloudflare's API ----

test("the request is Cloudflare's generate-ice-servers, as 40 §9 cites it", async () => {
  const cf = cloudflare();
  await ice(host(), { key: "key/1", token: "tok-1" }, cf.fn);
  assert.equal(cf.seen.length, 1);
  const { url, init } = cf.seen[0];
  assert.equal(url, "https://rtc.live.cloudflare.com/v1/turn/keys/key%2F1/credentials/generate-ice-servers");
  assert.equal(init.method, "POST");
  const headers = init.headers as Record<string, string>;
  assert.equal(headers.Authorization, "Bearer tok-1");
  assert.equal(headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(init.body as string), { ttl: 86400 });
  assert.ok(init.signal instanceof AbortSignal, "a request that cannot hang the page");
});

const FAILURES: [string, () => Response][] = [
  ["401", () => json(401, { success: false, errors: [{ code: 10000, message: "Authentication error" }] })],
  ["500", () => json(500, { error: "down" })],
  ["204", () => new Response(null, { status: 204 })],
  ["a network error", () => {
    throw new TypeError("fetch failed");
  }],
  ["a body that is not JSON", () => new Response("<html>oops</html>", { status: 201 })],
  ["JSON with no iceServers", () => json(201, { result: "ok" })],
  ["iceServers of the wrong type", () => json(201, { iceServers: "turn:turn.cloudflare.com:3478" })],
  ["JSON that is not an object", () => json(201, [CF_OK])],
];

for (const [name, answer] of FAILURES) {
  test(`Cloudflare fails (${name}): the rest of the list, and nothing kept`, async () => {
    const h = host();
    let fail = true;
    const cf = cloudflare(() => (fail ? answer() : json(201, CF_OK)));
    const s = { stun: STUN, key: "k1", token: "t1" };
    assert.deepEqual(await ice(h, s, cf.fn), [[{ urls: [STUN] }], null]);
    assert.equal((await row(h)).ice, null, "nothing held");
    // The next read asks again, with no time gone by, and keeps what works.
    fail = false;
    assert.deepEqual(await ice(h, s, cf.fn), [[{ urls: [STUN] }, ...CF_READ], sec() + TTL]);
    assert.equal(cf.seen.length, 2);
    await ice(h, s, cf.fn);
    assert.equal(cf.seen.length, 2);
  });
}

test("Cloudflare fails, with a shared secret: that relay still given, nothing kept", async () => {
  const h = host();
  const cf = cloudflare(() => json(503, {}));
  const [servers, exp] = await ice(h, { stun: STUN, turn: TURN, secret: "s1", key: "k1", token: "t1" }, cf.fn);
  assert.equal(servers.length, 2);
  assert.equal(exp, sec() + TTL);
  assert.equal((await row(h)).ice, null);
});

test("Cloudflare's answer with an empty iceServers list is an answer, and is kept", async () => {
  const h = host();
  const cf = cloudflare(() => json(201, { iceServers: [] }));
  const s = { stun: STUN, key: "k1", token: "t1" };
  assert.deepEqual(await ice(h, s, cf.fn), [[{ urls: [STUN] }], null]);
  await ice(h, s, cf.fn);
  assert.equal(cf.seen.length, 1);
});

// ---- 5. the page: no-store as JSON and HTML (223) ----

test("ice-servers is sent no-store, as JSON and as HTML", async () => {
  const env = {
    DB: d1(), HTIDP_BASE_URL: "https://h.example", HTIDP_ACCOUNTS: "relaytest:tok-relay",
    HTIDP_STUN_URLS: STUN,
  } as unknown as Env;
  const app = new App(env, null);
  const get = (accept: string, auth = true) =>
    app.handle(new Request("https://h.example/u/relaytest/ice-servers", {
      headers: auth ? { Accept: accept, Authorization: "Bearer tok-relay" } : { Accept: accept },
    }));

  const j = await get("application/json");
  assert.equal(j.status, 200);
  assert.equal(j.headers.get("Cache-Control"), "no-store");
  assert.match(j.headers.get("Content-Type") ?? "", /^application\/json/);
  const body = await j.json() as Record<string, unknown>;
  assert.equal(body.type, "owner-ice-servers");
  assert.deepEqual(body["ice-servers"], [{ urls: [STUN] }]);
  assert.ok(!("expires" in body), "no credentials, no expires");

  const p = await get("text/html");
  assert.equal(p.status, 200);
  assert.equal(p.headers.get("Cache-Control"), "no-store");
  assert.match(p.headers.get("Content-Type") ?? "", /^text\/html/);
  assert.match(await p.text(), /stun:stun\.a\.example:3478/);

  // A revalidation answers 304, still no-store.
  const tag = j.headers.get("ETag")!;
  const again = await app.handle(new Request("https://h.example/u/relaytest/ice-servers", {
    headers: { Accept: "application/json", Authorization: "Bearer tok-relay", "If-None-Match": tag },
  }));
  assert.equal(again.status, 304);
  assert.equal(again.headers.get("Cache-Control"), "no-store");

  assert.equal((await get("application/json", false)).status, 401);
});
