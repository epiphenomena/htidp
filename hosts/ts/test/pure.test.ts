// Tests of the pure parts: negotiation, form reading, cards, vCards, markup. `npm test`.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { negotiate } from "../src/negotiate.ts";
import { readBody, readFields, HttpError } from "../src/body.ts";
import type { Fields } from "../src/body.ts";
import { buildCard, cardError, chosenIds, optionLabel, summaryLine } from "../src/card.ts";
import type { Entry } from "../src/card.ts";
import { toVcard, fold } from "../src/vcard.ts";
import { cardHtml, esc, formHtml } from "../src/html.ts";
import { peerDigest, now } from "../src/util.ts";

const EX = new URL("../../../spec/examples/", import.meta.url);
const example = (name: string) => readFileSync(new URL(name, EX), "utf8");

test("negotiation follows 00 section 2", () => {
  assert.equal(negotiate(null, true), "html");
  assert.equal(negotiate("*/*", true), "html");
  assert.equal(negotiate("application/json", true), "json");
  assert.equal(negotiate("text/vcard", true), "vcard");
  assert.equal(negotiate("text/vcard", false), "html");
  assert.equal(negotiate("text/html, application/json", true), "json");
  assert.equal(negotiate("text/html;q=0.9, application/json;q=0.8", true), "html");
  assert.equal(negotiate("application/json;q=0, text/html", true), "html");
  assert.equal(negotiate("text/vcard, text/html", true), "vcard");
  assert.equal(negotiate("text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", true), "html");
  assert.equal(negotiate("text/*, application/*", true), "html");
});

function formReq(body: string, type = "application/x-www-form-urlencoded") {
  return new Request("http://x/", { method: "POST", headers: { "content-type": type }, body });
}

const SHARE: Fields = {
  view: { type: "text", options: [{ value: "v1", label: "One" }, { value: "v2", label: "Two" }] },
  also: { type: "list", options: [{ value: "e1", label: "a" }, { value: "e2", label: "b" }] },
  except: { type: "list", options: [{ value: "e1", label: "a" }, { value: "e2", label: "b" }] },
};

test("form bodies: lists, _lists, repeats", async () => {
  let r = readFields(await readBody(formReq("view=v2&also=e1&also=e1&also=+e2+&_lists=also&_lists=except")), SHARE);
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.values, { view: "v2", also: ["e1", "e2"], except: [] });

  r = readFields(await readBody(formReq("view=v1")), SHARE);
  assert.deepEqual(r.values, { view: "v1" });

  r = readFields(await readBody(formReq("view=v1&view=v2")), SHARE);
  assert.equal(r.errors[0].field, "view");

  r = readFields(await readBody(formReq("also=e9&_lists=also")), SHARE);
  assert.equal(r.errors[0].field, "also");
});

test("json bodies and types", async () => {
  const f: Fields = {
    name: { type: "text", required: true, max: 3 },
    uses: { type: "integer", max: 10 },
    review: { type: "boolean" },
    data: { type: "json" },
  };
  const j = (o: unknown) => new Request("http://x/", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(o) });
  let r = readFields(await readBody(j({ name: " abc ", uses: 4, review: true, data: { a: 1 } })), f);
  assert.deepEqual(r.values, { name: "abc", uses: 4, review: true, data: { a: 1 } });
  r = readFields(await readBody(j({ name: "abcd", uses: 11 })), f);
  assert.deepEqual(r.errors.map((e) => e.field), ["name", "uses"]);
  r = readFields(await readBody(j({})), f);
  assert.deepEqual(r.errors.map((e) => e.field), ["name"]);
  r = readFields(await readBody(formReq("name=ab&uses=&data=%7B%22b%22%3A2%7D")), f);
  assert.deepEqual(r.values, { name: "ab", review: false, data: { b: 2 } });
});

test("bad bodies: 400, 413, 415", async () => {
  const status = async (req: Request, limit?: number) => {
    try {
      await readBody(req, limit);
      return 0;
    } catch (e) {
      return (e as HttpError).status;
    }
  };
  assert.equal(await status(formReq("{bad", "application/json")), 400);
  assert.equal(await status(formReq("[1]", "application/json")), 400);
  assert.equal(await status(formReq("a=b", "text/plain")), 415);
  assert.equal(await status(formReq("a=" + "x".repeat(100)), 50), 413);
  assert.equal(await status(new Request("http://x/", { method: "POST", headers: { "content-type": "text/plain" } })), 0);
});

const ENTRIES: Entry[] = [
  { id: "e1", property: "name", value: "Alice Example" },
  { id: "e2", property: "tel", value: "+15555550100", label: "mobile" },
  { id: "e3", property: "email", value: "alice@a.example" },
  { id: "e4", property: "email", value: "alice@work.example", label: "work" },
  { id: "e5", property: "adr", value: { "street-address": "1 Main Street", locality: "Springfield", region: "IL", "postal-code": "62701", "country-name": "USA" }, label: "home" },
];

test("cards from entries (11 section 6)", () => {
  const card = buildCard(ENTRIES, chosenIds(["e1", "e2", "e3", "e5"], ["e4"], ["e5"]), "Alice");
  assert.deepEqual(Object.keys(card.properties), ["name", "tel", "email"]);
  assert.equal(card.properties.email.length, 2);
  const none = buildCard(ENTRIES, new Set(), "Alice");
  assert.deepEqual(none.properties, { name: ["Alice"] });
  assert.equal(cardError(card), null);
  assert.equal(cardError({ type: ["h-card"], properties: {} }), "a card needs a name");
  assert.match(cardError({ type: ["h-card"], properties: { name: ["x".repeat(1025)] } }) ?? "", /1,024/);
});

test("option labels and the summary line", () => {
  assert.equal(optionLabel(ENTRIES[1]), "tel (mobile): +15555550100");
  assert.equal(optionLabel(ENTRIES[4]), "adr (home): 1 Main Street, Springfield, IL, 62701, USA");
  const card = buildCard(ENTRIES, new Set(["e1", "e2", "e3"]), "A");
  assert.equal(summaryLine(card, null), "+15555550100 · alice@a.example");
  assert.equal(summaryLine({ type: ["h-card"], properties: { name: ["x"] } }, "a note"), "a note");
});

test("vCard of the labelled example matches the spec's file", () => {
  const data = JSON.parse(example("connection.labelled.json"));
  const want = example("connection.labelled.vcf").replace(/\r?\n/g, "\r\n");
  assert.equal(toVcard(data.card, data.name), want);
});

test("vCard escapes and folds", () => {
  const v = toVcard({ type: ["h-card"], properties: { name: ["A"], note: ["a, b; c\\d\ne"], bday: ["--04-12"], "x-shoe": ["44"] } }, "A");
  assert.ok(v.includes("NOTE:a\\, b\\; c\\\\d\\ne\r\n"));
  assert.ok(v.includes("BDAY:--0412\r\n"));
  assert.ok(!v.includes("44"));
  const long = fold("NOTE:" + "é".repeat(60));
  for (const line of long.split("\r\n")) assert.ok(new TextEncoder().encode(line).length <= 75);
});

test("peer digest test vector (10 section 4.2)", async () => {
  assert.equal(await peerDigest("https://b.example/c/Xh5cN1tGy8Wq3ZfB7mKa2Q"), "sha256:ZYI8sYxqDcggYR1-O6cTO82vAL7acHSRD2rWaG8mpok");
  assert.match(now(), /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
});

test("markup escapes and keeps links to safe schemes", () => {
  assert.equal(esc(`<a href="x">&'`), "&lt;a href=&quot;x&quot;&gt;&amp;&#39;");
  const html = cardHtml({ type: ["h-card"], properties: { name: ["<b>"], url: ["javascript:alert(1)", "https://ok.example/"] } }).s;
  assert.ok(html.includes("&lt;b&gt;"));
  assert.ok(!html.includes('href="javascript'));
  assert.ok(html.includes('href="https://ok.example/"'));
  const form = formHtml("share", { href: "https://h/x", fields: { ...SHARE, also: { ...SHARE.also, current: ["e2"] } } }).s;
  assert.ok(form.indexOf('name="_lists" value="also"') < form.indexOf('type="checkbox"'));
  assert.ok(form.includes('value="e2" checked'));
});
