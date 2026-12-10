// 12 §7: notes on a connection, the owner's alone; §8: they go with export and import
// (decisions 239 to 246). The app runs in this process on node:sqlite behind a small D1 shim; the
// connection is a row put in directly, and fetch is a fake that records and refuses, so no test
// reaches another host. `npm test`.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import { App } from "../src/app.ts";
import type { Env } from "../src/store.ts";

const fetched: string[] = [];
globalThis.fetch = async (input: RequestInfo | URL) => {
  fetched.push(String(input instanceof Request ? input.url : input));
  throw new Error("a real fetch in notes.test.ts");
};

const BASE = "https://h.example";
const REPLY = "Rk3vT9qLm2Wx8Zc4Np6Hd1";
const MIGRATIONS = fileURLToPath(new URL("../migrations/", import.meta.url).href);

function d1(): D1Database {
  const db = new DatabaseSync(":memory:");
  for (const f of readdirSync(MIGRATIONS).filter((f) => f.endsWith(".sql")).sort()) db.exec(readFileSync(MIGRATIONS + f, "utf8"));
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

type J = Record<string, any>;

let hosts = 0;

class Host {
  db = d1();
  // setup() runs once per isolate for one HTIDP_ACCOUNTS; a new database needs a new value.
  app = new App({ DB: this.db, HTIDP_BASE_URL: BASE, HTIDP_ACCOUNTS: `alice:tok-a,carol:tok-c,h${++hosts}:tok-h` } as unknown as Env, null);

  async req(method: string, path: string, opts: { json?: unknown; form?: string; html?: boolean; who?: string } = {}): Promise<Response> {
    const headers: Record<string, string> = {
      Accept: opts.html ? "text/html" : "application/json",
      Authorization: `Bearer tok-${opts.who === "carol" ? "c" : "a"}`,
    };
    let body: string | undefined;
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(opts.json);
    } else if (opts.form !== undefined) {
      headers["Content-Type"] = "application/x-www-form-urlencoded";
      body = opts.form;
    } else if (method === "POST") {
      headers["Content-Type"] = "application/json";
      body = "{}";
    }
    return this.app.handle(new Request(path.startsWith("http") ? path : BASE + path, { method, headers, body }));
  }
  async get(path: string, who?: string): Promise<J> {
    const r = await this.req("GET", path, { who });
    assert.equal(r.status, 200, `GET ${path}: ${r.status}`);
    return (await r.json()) as J;
  }
  post(path: string, json?: unknown) {
    return this.req("POST", path, { json });
  }

  /** An active connection of alice's, put in as a row: nothing in these tests talks to its peer. */
  async conn(id = "k1", secret = "s".repeat(21) + id.slice(-1)): Promise<J> {
    await this.get("/u/alice"); // the accounts and their views are made on the first request
    const view = (await this.db.prepare("select id from views where account = 'alice' order by pos").bind().first<{ id: string }>())!.id;
    await this.db
      .prepare(
        `insert into connections (id, account, secret, state, name, view, created, peer, theirs_name)
         values (?, 'alice', ?, 'active', 'Alice', ?, ?, ?, 'Bob')`,
      )
      .bind(id, secret, view, Date.now(), `https://b.example/c/${"p".repeat(21)}${id.slice(-1)}`)
      .run();
    return this.get(`/u/alice/connections/${id}`);
  }
}

const strip = (n: J) => Object.fromEntries(Object.entries(n).filter(([k]) => !["type", "links", "actions"].includes(k)));

test("add, update and remove a note; nothing the peer reads changes", async () => {
  const h = new Host();
  const a = await h.conn();
  assert.ok(!("notes" in a) && "add-note" in a.actions);
  assert.deepEqual(Object.keys(a.actions).slice(Object.keys(a.actions).indexOf("rename"), Object.keys(a.actions).indexOf("rename") + 2), ["rename", "add-note"]);
  const side = a.links.side.href;
  const before = await h.req("GET", side);
  const seen = fetched.length;

  let r = await h.post(a.actions["add-note"].href, { property: "email", value: "bob@home.example", from: REPLY });
  assert.equal(r.status, 201);
  const n1 = (await r.json()) as J;
  assert.equal(r.headers.get("Location"), n1.links.self.href);
  assert.equal(n1.type, "owner-note");
  assert.ok(n1.id.startsWith("n"));
  assert.deepEqual(Object.keys(n1), ["type", "id", "property", "value", "from", "at", "links", "actions"]);
  assert.match(n1.at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
  r = await h.post(a.actions["add-note"].href, { property: "adr", "street-address": "4 Elm Street", label: "flat" });
  assert.equal(r.status, 201);
  const n2 = (await r.json()) as J;
  assert.deepEqual(n2.value, { "street-address": "4 Elm Street" });
  assert.ok(!("from" in n2));

  const c = await h.get(a.links.self.href);
  assert.deepEqual(c.notes.map((n: J) => n.id), [n1.id, n2.id]);
  assert.deepEqual(await h.get(n1.links.self.href), c.notes[0]);

  const after = await h.req("GET", side);
  assert.equal(after.headers.get("ETag"), before.headers.get("ETag"));
  const text = await after.text();
  assert.ok(!text.includes("home.example") && !text.includes("Elm"));
  assert.equal(fetched.length, seen, "nothing was posted to the peer");
  const list = await h.get("/u/alice/connections");
  assert.ok(!("notes" in list.connections[0]));

  r = await h.post(n1.actions.update.href, { label: "home" });
  assert.equal(r.status, 200);
  assert.deepEqual([((await r.json()) as J).label, n1.value], ["home", "bob@home.example"]);
  assert.equal((await h.post(n1.actions.update.href, { value: "" })).status, 422);
  r = await h.post(n2.actions.update.href, { "street-address": "", locality: "Springfield" });
  assert.deepEqual(((await r.json()) as J).value, { locality: "Springfield" });

  assert.equal((await h.post(n1.actions.remove.href)).status, 204);
  assert.deepEqual((await h.get(a.links.self.href)).notes.map((n: J) => n.id), [n2.id]);
  assert.equal((await h.req("GET", n1.links.self.href)).status, 404);
  r = await h.post(a.actions["add-note"].href, { property: "note", value: "x" });
  assert.ok(![n1.id, n2.id].includes(((await r.json()) as J).id), "ids are never reused");
});

test("HTML: forms on the connection page, 303 back to it", async () => {
  const h = new Host();
  const a = await h.conn();
  const url = a.links.self.href;
  let r = await h.req("POST", a.actions["add-note"].href, { form: "property=tel&value=%2B15555550199&from=", html: true });
  assert.equal(r.status, 303);
  assert.equal(r.headers.get("Location"), url);
  const note = (await h.get(url)).notes[0];
  assert.ok(!("from" in note), "an empty from is a from left out");
  const page = await (await h.req("GET", url, { html: true })).text();
  assert.match(page, /data-action="add-note"/);
  assert.match(page, /<li data-member="notes" data-type="owner-note">/);
  assert.match(page, new RegExp(`action="${note.actions.update.href}" data-action="update"`));
  const own = await (await h.req("GET", note.links.self.href, { html: true })).text();
  assert.match(own, /<body data-type="owner-note">/);
  r = await h.req("POST", note.actions.remove.href, { form: "", html: true });
  assert.equal(r.status, 303);
  assert.equal(r.headers.get("Location"), url);
});

test("checks: 422 for a bad note, 409 past 100", async () => {
  const h = new Host();
  const a = await h.conn();
  const add = a.actions["add-note"].href;
  for (const body of [
    { property: "email", value: "nope" },
    { property: "Bad", value: "x" },
    { property: "adr" },
    { property: "note", value: "x", from: "short" },
    { property: "note", value: "x", from: "has spaces in it, twenty-two" },
    { property: "note", value: "x".repeat(1025) },
  ]) {
    assert.equal((await h.post(add, body)).status, 422, JSON.stringify(body));
  }
  for (let i = 0; i < 100; i++) assert.equal((await h.post(add, { property: "note", value: `n${i}` })).status, 201);
  assert.equal((await h.post(add, { property: "note", value: "one too many" })).status, 409);
  assert.equal((await h.get(a.links.self.href)).notes.length, 100);
});

test("ended: add-note shown; forwarded: no add-note and notes without actions", async () => {
  const h = new Host();
  const a = await h.conn();
  await h.post(a.actions["add-note"].href, { property: "note", value: "keep" });
  await h.db.prepare("update connections set state = 'ended' where id = 'k1'").bind().run();
  const ended = await h.get(a.links.self.href);
  assert.deepEqual(Object.keys(ended.actions).sort(), ["add-note", "remove", "rename"]);
  assert.ok(Object.keys(ended.notes[0].actions).length);
  assert.equal((await h.post(ended.actions["add-note"].href, { property: "note", value: "after" })).status, 201);

  const b = await h.conn("k2");
  await h.post(b.actions["add-note"].href, { property: "note", value: "kept" });
  await h.db.prepare("update connections set forwarded = 'https://elsewhere.example/c/x' where id = 'k2'").bind().run();
  const fwd = await h.get(b.links.self.href);
  assert.deepEqual(Object.keys(fwd.actions).sort(), ["remove", "rename"]);
  assert.deepEqual(fwd.notes[0].actions, {});
  assert.equal((await h.post(b.actions["add-note"].href, { property: "note", value: "no" })).status, 409);
  assert.equal((await h.post(fwd.notes[0].links.self.href + "/remove")).status, 409);
  assert.equal((await h.post(fwd.notes[0].links.self.href + "/update", { value: "no" })).status, 409);
});

test("export carries the notes; import checks them and keeps their ids", async () => {
  const h = new Host();
  const a = await h.conn();
  await h.post(a.actions["add-note"].href, { property: "email", value: "bob@home.example", from: REPLY });
  await h.post(a.actions["add-note"].href, { property: "adr", "street-address": "4 Elm Street", label: "flat" });
  const dump = (await (await h.post("/u/alice/export")).json()) as J;
  const notes = dump.connections[0].notes;
  assert.deepEqual(notes.map((n: J) => n.property), ["email", "adr"]);
  assert.equal(notes[0].from, REPLY);

  const bad = { ...dump, connections: [{ ...dump.connections[0], notes: [{ ...notes[0], value: "no at sign" }] }] };
  assert.equal((await h.req("POST", "/u/carol/import", { json: { data:bad }, who: "carol" })).status, 422);
  const many = { ...dump, connections: [{ ...dump.connections[0], notes: Array.from({ length: 101 }, (_, i) => ({ ...notes[0], id: `x${i}` })) }] };
  assert.equal((await h.req("POST", "/u/carol/import", { json: { data:many }, who: "carol" })).status, 422);
  const noAt = { ...dump, connections: [{ ...dump.connections[0], notes: [{ ...notes[0], at: "yesterday" }] }] };
  assert.equal((await h.req("POST", "/u/carol/import", { json: { data:noAt }, who: "carol" })).status, 422);

  // carol's account is empty; the connection ids are taken by alice's, the notes' are kept.
  const r = await h.req("POST", "/u/carol/import", { json: { data: dump }, who: "carol" });
  assert.equal(r.status, 200, await r.clone().text());
  const listed = await h.get("/u/carol/connections", "carol");
  const moved = await h.get(listed.connections[0].links.self.href, "carol");
  assert.deepEqual(moved.notes.map(strip), notes);
});
