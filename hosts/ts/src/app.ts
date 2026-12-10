// The Worker's requests: routing, signing in, CORS, and one handler per resource and action.

import type { Body, Fields } from "./body.ts";
import { HttpError, parseBody, readBody, readFields, readRaw } from "./body.ts";
import * as L from "./keyed.ts";
import * as K from "./keys.ts";
import type { Card, Json } from "./card.ts";
import { ADR_PARTS, cardError } from "./card.ts";
import type { Ctx } from "./html.ts";
import { Res, page } from "./html.ts";
import type { Kind } from "./http.ts";
import { doneOr303, formOf, kindHeaders, noContent, problem, represent, seeOther, signinForm, vcardResponse } from "./http.ts";
import * as I from "./inbox.ts";
import type { H, Outcome } from "./jobs.ts";
import { CHECK_FOR, bothMarkers, copyOf, endConn, enqueue, fetchPeer, freshKey, kick, notifyChanged, ownDigests, runDue, setFetchDue } from "./jobs.ts";
import * as M from "./messaging.ts";
import {
  U,
  digestFields,
  policyWith,
  ownerBase,
  cardRes,
  connActions,
  connRes,
  connsRes,
  entryRes,
  inviteCard,
  inviteRes,
  invitesRes,
  ownerCtx,
  ownerRes,
  publicInviteRes,
  sideCard,
  sideRes,
  sideUrl,
  viewRes,
  viewsRes,
  MAX_NOTES,
  MESSAGE_ID,
  noteRes,
  notesOf,
  tidyNote,
} from "./model.ts";
import type { Note } from "./model.ts";
import type { NetCtx } from "./net.ts";
import { fetchable, jsonOf, maxAgeOf, rule1, safeFetch } from "./net.ts";
import { iceServersRes } from "./relay.ts";
import type { AccountRow, ConnRow, EntryRow, Env, InviteRow, ViewRow } from "./store.ts";
import { all, cardOf, entriesOf, list, liveInvite, nextPos, one, run, setup, tokenHash, viewsOf } from "./store.ts";
import { b64url, clock, cpLen, cpSlice, newId, newSecret, now, setClockOffset, sha256, sleep } from "./util.ts";
import { toVcard } from "./vcard.ts";

const COOKIE = "htidp_session";
const SIDE_MAX_AGE = 3600;
const IMPORT_LIMIT = 4194304 + 65536;
const PROPERTY = /^[a-z][a-z0-9-]*$/;
const ID = /^[A-Za-z0-9_-]{1,64}$/;

function bad(errors: { field: string; detail: string }[]): HttpError {
  const detail = errors.length === 1 ? `Field ${errors[0].field}: ${errors[0].detail}.` : `${errors.length} fields were rejected.`;
  return new HttpError(422, detail, { errors });
}

/** A field's value, or a 422. */
function check(body: Body, fields: Fields): Record<string, unknown> {
  const { values, errors } = readFields(body, fields);
  if (errors.length) throw bad(errors);
  return values;
}

function vcfName(name: string): string {
  const s = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  return (s || "card") + ".vcf";
}

/** The 422 rules of add-entry (12 §4) for one non-address value. */
function valueError(property: string, v: string): string | null {
  switch (property) {
    case "photo":
      return /^https:\/\/[^\s]+$/i.test(v) && URL.canParse(v) ? null : "must be an https URL";
    case "url":
      return /^https?:\/\/[^\s]+$/i.test(v) && URL.canParse(v) ? null : "must be an http or https URL";
    case "impp":
      return /^[a-z][a-z0-9+.-]*:\S+$/i.test(v) ? null : "must be a URI";
    case "email":
      return v.includes("@") ? null : "must contain @";
    case "bday":
      return /^\d{4}-\d{2}-\d{2}$/.test(v) || /^--\d{2}-\d{2}$/.test(v) ? null : "must be YYYY-MM-DD or --MM-DD";
  }
  return null;
}

type Value = string | Record<string, string>;

/** The value add-entry or add-note was given (12 §4, §7), with the 422 rules of add-entry. */
function newValue(v: Record<string, unknown>): Value {
  const property = v.property as string;
  const errors: { field: string; detail: string }[] = [];
  if (!PROPERTY.test(property)) errors.push({ field: "property", detail: "must be lower-case letters, digits and hyphens, starting with a letter" });
  let value: Value = "";
  if (property === "adr") {
    const parts: Record<string, string> = {};
    for (const p of ADR_PARTS) if (v[p]) parts[p] = v[p] as string;
    if (!Object.keys(parts).length) errors.push({ field: "street-address", detail: "an address needs at least one part" });
    value = parts;
  } else {
    const s = (v.value as string | undefined) ?? "";
    if (!s) errors.push({ field: "value", detail: "required" });
    else {
      const why = valueError(property, s);
      if (why) errors.push({ field: "value", detail: why });
    }
    value = s;
  }
  if (errors.length) throw bad(errors);
  return value;
}

/** The value and label after update on an entry or a note: a field left out stays, an empty
 *  address part goes, an empty value is 422 (12 §4). */
function changedValue(property: string, old: Value, oldLabel: string | null, v: Record<string, unknown>): [Value, string | null] {
  let value = old;
  let label = oldLabel;
  if ("label" in v) label = (v.label as string) || null;
  if (property === "adr") {
    const parts = { ...(value as Record<string, string>) };
    for (const p of ADR_PARTS) {
      if (!(p in v)) continue;
      if (v[p]) parts[p] = v[p] as string;
      else delete parts[p];
    }
    if (!Object.keys(parts).length) throw bad([{ field: "street-address", detail: "an address needs at least one part" }]);
    value = Object.fromEntries(ADR_PARTS.filter((p) => p in parts).map((p) => [p, parts[p]]));
  } else if ("value" in v) {
    const s = v.value as string;
    if (!s) throw bad([{ field: "value", detail: "must not be empty; remove it instead" }]);
    const why = valueError(property, s);
    if (why) throw bad([{ field: "value", detail: why }]);
    value = s;
  }
  return [value, label];
}

function cookieOf(req: Request): string | null {
  for (const part of (req.headers.get("cookie") ?? "").split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === COOKIE) return v.join("=");
  }
  return null;
}

function sideFromBody(body: Body): string | null {
  let raw: unknown;
  if (body.kind === "json") raw = body.obj.side;
  else if (body.kind === "form") raw = body.params.find(([k]) => k === "side")?.[1];
  return typeof raw === "string" ? raw.trim() : null;
}

export class App implements H {
  env: Env;
  ctx: ExecutionContext | null;
  db: D1Database;
  base: string;
  /** The signed-in account's owner base, set by route (model.ts, ownerBase). */
  ob = "";
  dev: boolean;
  net: NetCtx;
  origin: string;
  clientOrigins: string[];
  vapidSub?: string;

  constructor(env: Env, ctx: ExecutionContext | null) {
    this.env = env;
    this.vapidSub = env.HTIDP_VAPID_SUB;
    this.ctx = ctx;
    this.db = env.DB;
    this.base = (env.HTIDP_BASE_URL ?? "").replace(/\/+$/, "");
    this.dev = env.HTIDP_DEV === "1";
    this.origin = new URL(this.base).origin;
    this.clientOrigins = (env.HTIDP_CLIENT_ORIGIN ?? "")
      .split(",")
      .map((s) => s.trim().replace(/\/+$/, ""))
      .filter(Boolean);
    this.net = { base: this.base, dev: this.dev, dispatch: (r) => new App(env, ctx).handle(r) };
  }

  later(p: Promise<unknown>): void {
    const q = p.catch((e) => console.log(`background work failed: ${e}`));
    if (this.ctx) this.ctx.waitUntil(q);
  }

  /** The dev clock's offset, kept in host_values so that every isolate reads the same one. */
  async loadClock(): Promise<void> {
    if (!this.dev) return;
    const row = await one<{ value: string }>(this.db, "select value from host_values where name = 'clock'");
    setClockOffset(row ? Number(row.value) : 0);
  }

  /** POST <base>/dev/clock (hosts/README.md; decision 220): move this host's time forward. */
  async devClock(req: Request): Promise<Response> {
    if (req.method !== "POST") return this.notAllowed(req, "POST", "owner");
    let got: unknown;
    try {
      got = JSON.parse((await req.text()) || "{}");
    } catch {
      throw new HttpError(400, "The body is not JSON.");
    }
    const advance = got && typeof got === "object" ? (got as Record<string, unknown>).advance : undefined;
    if (typeof advance !== "number" || !Number.isFinite(advance) || advance < 0 || advance > 604800) {
      throw L.fieldError("advance", "0 to 604800 seconds.");
    }
    await run(
      this.db,
      `insert into host_values (name, value) values ('clock', ?)
       on conflict (name) do update set value = cast(cast(host_values.value as real) + ? as text)`,
      String(advance * 1000), advance * 1000,
    );
    await this.loadClock();
    return new Response(JSON.stringify({ now: now() }), {
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
    });
  }

  async cron(): Promise<void> {
    await setup(this.env);
    await this.loadClock();
    await runDue(this);
    await M.runDigests(this);
  }

  // ---- the front door ----

  async handle(req: Request): Promise<Response> {
    const url = new URL(req.url);
    const basePath = new URL(this.base).pathname.replace(/\/+$/, "");
    let path = url.pathname;
    if (basePath && path.startsWith(basePath)) path = path.slice(basePath.length) || "/";
    const segs = path.split("/").slice(1);
    const kind: Kind = segs[0] === "i" || segs[0] === "c" || segs[0] === "f" ? "secret" : "owner";
    let res: Response;
    try {
      await setup(this.env);
      await this.loadClock();
      res = await this.route(req, segs, kind);
    } catch (e) {
      if (e instanceof HttpError) res = problem(req, e.status, e.detail, { kind, extra: e.extra, headers: e.headers });
      else {
        console.log(`error: ${e instanceof Error ? e.stack : e}`);
        res = problem(req, 500, "Something went wrong on this host.", { kind });
      }
    }
    return this.cors(req, segs, res);
  }

  cors(req: Request, segs: string[], res: Response): Response {
    const origin = req.headers.get("origin");
    const ownerPath = segs[0] !== "i" && segs[0] !== "c" && segs[0] !== "f";
    if (!ownerPath || !origin || !this.clientOrigins.includes(origin)) return res;
    try {
      res.headers.set("Access-Control-Allow-Origin", origin);
      res.headers.set("Access-Control-Allow-Headers", "Authorization, Content-Type, If-None-Match");
      res.headers.set("Access-Control-Allow-Methods", "GET, HEAD, POST");
      res.headers.set("Access-Control-Expose-Headers", "ETag, Location");
      res.headers.append("Vary", "Origin");
      return res;
    } catch {
      const copy = new Response(res.body, res);
      return this.cors(req, segs, copy);
    }
  }

  async route(req: Request, segs: string[], kind: Kind): Promise<Response> {
    if (req.method === "OPTIONS") {
      const h = new Headers({ Allow: "GET, HEAD, POST, OPTIONS" });
      return new Response(null, { status: 204, headers: h });
    }
    const [a, b] = segs;
    if (a === "healthz" && segs.length === 1) return new Response("ok\n", { headers: { "Content-Type": "text/plain" } });
    if (this.dev && a === "dev" && b === "clock" && segs.length === 2) return this.devClock(req);
    if (a === "i" && b) return this.invitePublic(req, b, segs.slice(2));
    if (a === "c" && b) return this.side(req, b, segs.slice(2));
    if (a === "f" && b) return this.formArea(req, b, segs.slice(2));
    if (a === "signin" && segs.length === 1) return this.signin(req);
    if (a === "" && segs.length === 1) {
      const acct = await this.account(req);
      if (!acct) return this.unauth(req);
      if (!this.isGet(req)) return this.notAllowed(req, "GET, HEAD", kind);
      return seeOther(ownerBase(this.base, acct.name), "owner");
    }
    if (a === "u" && b !== undefined) {
      const acct = await this.account(req);
      if (!acct) return this.unauth(req);
      // Another account's URL answers as any unknown item does.
      if (decodeURIComponent(b) !== acct.name) return this.notFound(req);
      this.ob = ownerBase(this.base, acct.name);
      // a digest that is due goes out on the owner's next request too, not only from cron
      if (acct.next_digest !== null && acct.next_digest <= clock()) this.later(M.runDigests(this));
      return this.owner(req, acct, segs.slice(2));
    }
    return problem(req, 404, "There is nothing here.", { kind: kind === "secret" ? "secret" : "public" });
  }

  isGet(req: Request): boolean {
    return req.method === "GET" || req.method === "HEAD";
  }

  notAllowed(req: Request, allow: string, kind: Kind): Response {
    return problem(req, 405, `This URL takes ${allow}.`, { kind, headers: { Allow: allow } });
  }

  notFound(req: Request, kind: Kind = "owner"): Response {
    return problem(req, 404, "There is nothing here.", { kind });
  }

  // ---- signing in (12 §1) ----

  async account(req: Request): Promise<AccountRow | null> {
    const auth = req.headers.get("authorization");
    if (auth) {
      const m = /^Bearer\s+(\S+)\s*$/i.exec(auth);
      if (!m) return null;
      return one<AccountRow>(this.db, "select * from accounts where token_hash = ?", await tokenHash(m[1]));
    }
    const sid = cookieOf(req);
    if (!sid) return null;
    if (req.method === "POST") {
      const origin = req.headers.get("origin");
      if (origin && origin !== this.origin) return null;
    }
    return one<AccountRow>(this.db, "select a.* from sessions s join accounts a on a.name = s.account where s.id = ?", sid);
  }

  unauth(req: Request): Response {
    return problem(req, 401, "Sign in to reach this page.", {
      kind: "owner",
      headers: { "WWW-Authenticate": 'Bearer realm="htidp"' },
      extraHtml: signinForm(`${this.base}/signin`),
    });
  }

  async signin(req: Request): Promise<Response> {
    if (this.isGet(req)) {
      const r = new Res("sign-in", {}, { self: `${this.base}/signin` }, {}, "Sign in");
      const headers = new Headers({ "Content-Type": "text/html; charset=utf-8", "Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer" });
      return new Response(req.method === "HEAD" ? null : page(r, {}, signinForm(`${this.base}/signin`)), { headers });
    }
    if (req.method !== "POST") return this.notAllowed(req, "GET, HEAD, POST", "owner");
    const origin = req.headers.get("origin");
    if (origin && origin !== this.origin) return this.unauth(req);
    const body = await readBody(req);
    let token: unknown;
    if (body.kind === "form") token = body.params.find(([k]) => k === "token")?.[1];
    else if (body.kind === "json") token = body.obj.token;
    const acct = typeof token === "string" && token ? await one<AccountRow>(this.db, "select * from accounts where token_hash = ?", await tokenHash(token)) : null;
    if (!acct) return this.unauth(req);
    const sid = newSecret();
    await run(this.db, "insert into sessions (id, account, created) values (?, ?, ?)", sid, acct.name, clock());
    const secure = this.base.startsWith("https:") ? "; Secure" : "";
    return seeOther(ownerBase(this.base, acct.name), "owner", { "Set-Cookie": `${COOKIE}=${sid}; Path=/; HttpOnly; SameSite=Lax${secure}` });
  }

  // ---- answers for owner actions (00 §6) ----

  html(req: Request): boolean {
    return formOf(req, false) === "html";
  }

  async show(req: Request, r: Res, acct: AccountRow, entries?: EntryRow[]): Promise<Response> {
    return represent(req, r, { kind: "owner", ctx: ownerCtx(this.ob, entries ?? (await entriesOf(this.db, acct.name))) });
  }

  async changed(req: Request, r: Res, acct: AccountRow, where: string): Promise<Response> {
    if (this.html(req)) return seeOther(where, "owner");
    return this.show(req, r, acct);
  }

  async created(req: Request, r: Res, acct: AccountRow, where: string): Promise<Response> {
    if (this.html(req)) return seeOther(where, "owner");
    const entries = await entriesOf(this.db, acct.name);
    return represent(req, r, { kind: "owner", status: 201, location: r.links.self, ctx: ownerCtx(this.ob, entries) });
  }

  // ---- the owner interface (12) ----

  async owner(req: Request, acct: AccountRow, s: string[]): Promise<Response> {
    const get = this.isGet(req);
    const need = (method: "GET" | "POST"): Response | null => {
      if (method === "GET" && !get) return this.notAllowed(req, "GET, HEAD", "owner");
      if (method === "POST" && req.method !== "POST") return this.notAllowed(req, "POST", "owner");
      return null;
    };
    const [a, b, c, d] = s;
    if (s.length === 0) return need("GET") ?? this.show(req, ownerRes(this.ob, acct), acct);
    if (s.length === 1 && ["update", "export", "import"].includes(a)) return need("POST") ?? this.ownerAction(req, acct, a);
    if (a === "card") {
      if (s.length === 1) return need("GET") ?? this.showCard(req, acct);
      if (s.length === 2 && b === "add-entry") return need("POST") ?? this.addEntry(req, acct);
      const e = await one<EntryRow>(this.db, "select * from entries where id = ? and account = ?", b, acct.name);
      if (!e) return this.notFound(req);
      if (s.length === 2) return need("GET") ?? this.show(req, entryRes(this.ob, e), acct);
      if (s.length === 3 && (c === "update" || c === "remove")) return need("POST") ?? this.entryAction(req, acct, e, c);
      return this.notFound(req);
    }
    if (a === "views") {
      if (s.length === 1) return need("GET") ?? this.showViews(req, acct);
      if (s.length === 2 && b === "create") return need("POST") ?? this.createView(req, acct);
      const v = await one<ViewRow>(this.db, "select * from views where id = ? and account = ?", b, acct.name);
      if (!v) return this.notFound(req);
      if (s.length === 2) {
        const entries = await entriesOf(this.db, acct.name);
        return need("GET") ?? this.show(req, viewRes(this.ob, v, entries), acct, entries);
      }
      if (s.length === 3 && (c === "update" || c === "remove")) return need("POST") ?? this.viewAction(req, acct, v, c);
      if (s.length === 3 && c === "policy") {
        const no = need("POST");
        if (no) return no;
        const entries = await entriesOf(this.db, acct.name);
        const got = check(await readBody(req), viewRes(this.ob, v, entries).actions.policy.fields);
        await M.setViewPolicy(this, v, got);
        await notifyChanged(this, acct.name);
        const fresh = (await one<ViewRow>(this.db, "select * from views where id = ?", v.id))!;
        return this.changed(req, viewRes(this.ob, fresh, entries), acct, U.view(this.ob, v.id));
      }
      return this.notFound(req);
    }
    if (a === "invites") {
      if (s.length === 1) return need("GET") ?? this.showInvites(req, acct);
      if (s.length === 2 && b === "create") return need("POST") ?? this.createInvite(req, acct);
      const i = await one<InviteRow>(this.db, "select * from invites where id = ? and account = ?", b, acct.name);
      if (!i || !liveInvite(i, clock())) return this.notFound(req);
      if (s.length === 2) return need("GET") ?? this.show(req, inviteRes(this.ob, i), acct);
      if (s.length === 3 && c === "revoke") {
        const no = need("POST");
        if (no) return no;
        await run(this.db, "update invites set revoked = 1 where id = ?", i.id);
        return doneOr303(req, U.invites(this.ob), "owner");
      }
      return this.notFound(req);
    }
    if (a === "connections") {
      if (s.length === 1) return need("GET") ?? this.showConns(req, acct);
      if (s.length === 2 && b === "accept") return need("POST") ?? this.accept(req, acct);
      const k = await one<ConnRow>(this.db, "select * from connections where id = ? and account = ? and listed = 1", b, acct.name);
      if (!k) return this.notFound(req);
      if (s.length === 2) return need("GET") ?? this.showConn(req, acct, k);
      if (c === "messages") return this.messagesArea(req, acct, k, s.slice(3), need);
      if (c === "notes" && s.length >= 4) return this.notesArea(req, acct, k, s.slice(3), need);
      const acts = ["approve", "share", "policy", "rename", "add-note", "refresh", "verify", "end", "remove", "forward"];
      if (s.length === 3 && acts.includes(c)) return need("POST") ?? this.connAction(req, acct, k, c);
      return this.notFound(req);
    }
    if (a === "keys") {
      if (s.length === 1) return need("GET") ?? this.show(req, await L.ownerKeysRes(this, this.ob, acct.name), acct);
      if (s.length === 2 && b === "publish") return need("POST") ?? this.publishKeys(req, acct);
      return this.notFound(req);
    }
    if (a === "vouches") return this.vouchArea(req, acct, s.slice(1), need);
    if (a === "digest" && s.length === 1) {
      const no = need("POST");
      if (no) return no;
      const got = check(await readBody(req), digestFields());
      await M.setDigest(this, acct, got);
      const fresh = (await M.accountRow(this, acct.name))!;
      return this.changed(req, ownerRes(this.ob, fresh), fresh, U.owner(this.ob));
    }
    if (a === "contact-form") return this.contactFormArea(req, acct, s.slice(1), need);
    if (a === "requests") return this.requestsArea(req, acct, s.slice(1), need);
    if (a === "pushes") return this.pushesArea(req, acct, s.slice(1), need);
    if (a === "events" && s.length === 1) return need("GET") ?? this.events(req, acct);
    if (a === "ice-servers" && s.length === 1) {
      const no = need("GET");
      if (no) return no;
      // 40 §9, decision 223: a live credential, which no cache should keep.
      const r = await iceServersRes(this, this.env, this.ob, acct);
      return represent(req, r, { kind: "owner", ctx: ownerCtx(this.ob), headers: { "Cache-Control": "no-store" } });
    }
    void d;
    return this.notFound(req);
  }

  // ---- level 3 for the owner (12 §11 and §12) ----

  async messagesArea(req: Request, acct: AccountRow, c: ConnRow, s: string[], need: (m: "GET" | "POST") => Response | null): Promise<Response> {
    if (c.one_sided) return this.notFound(req);
    const notFound = (detail: string) => problem(req, 404, detail, { kind: "owner" });
    if (s.length === 0) {
      const no = need("GET");
      if (no) return no;
      const q = new URL(req.url).searchParams;
      const num = (k: string): number | null | undefined => {
        const raw = q.get(k);
        if (raw === null) return null;
        return /^\d{1,15}$/.test(raw) ? Number(raw) : undefined;
      };
      const before = num("before");
      const after = num("after");
      if (before === undefined || after === undefined) return notFound("No such page.");
      return this.show(req, await M.messagesRes(this, this.ob, c, before, after), acct);
    }
    if (s.length === 1 && s[0] === "send") {
      const no = need("POST");
      if (no) return no;
      const raw = await readRaw(req, I.INBOX_CAP);
      const body = await parseBody(req, raw);
      if (body.kind === "json" && (body.obj === null || typeof body.obj !== "object" || Array.isArray(body.obj))) {
        throw new HttpError(400, "The body is not a JSON object.");
      }
      const post = M.ownerPostOf(body, c);
      const [status, m] = await M.ownerSend(this, c, post);
      const r = M.messageRes(this.ob, c, m);
      if (this.html(req)) return seeOther(U.messages(this.ob, c.id), "owner");
      return represent(req, r, { kind: "owner", status, location: status === 201 ? r.links.self : undefined, ctx: ownerCtx(this.ob) });
    }
    const m = s[0] ? await M.messageOf(this, c, s[0]) : null;
    if (!m || s.length > 2 || (s.length === 2 && s[1] !== "file")) return notFound("No such message.");
    const no = need("GET");
    if (no) return no;
    if (s.length === 1) return this.show(req, M.messageRes(this.ob, c, m), acct);
    const file = await M.fileOf(this, m);
    if (file === null) return notFound("No such message.");
    const text = JSON.stringify(file);
    const tag = `"f-${b64url(await sha256(text)).slice(0, 22)}"`;
    const headers = new Headers({ "Content-Type": "application/json", ETag: tag, "Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer", Vary: "Accept" });
    const inm = req.headers.get("if-none-match");
    if (inm && inm.split(",").some((t) => t.trim().replace(/^W\//, "") === tag)) {
      headers.delete("Content-Type");
      return new Response(null, { status: 304, headers });
    }
    return new Response(req.method === "HEAD" ? null : text, { headers });
  }

  async contactFormArea(req: Request, acct: AccountRow, s: string[], need: (m: "GET" | "POST") => Response | null): Promise<Response> {
    const self = U.contactForm(this.ob);
    if (s.length === 0) return need("GET") ?? this.show(req, await M.ownerFormRes(this, this.ob, acct.name), acct);
    if (s.length === 1 && s[0] === "update") {
      const no = need("POST");
      if (no) return no;
      const got = check(await readBody(req), M.F_FORM_UPDATE);
      await M.updateForm(this, acct.name, got);
      return this.changed(req, await M.ownerFormRes(this, this.ob, acct.name), acct, self);
    }
    return this.notFound(req);
  }

  async requestsArea(req: Request, acct: AccountRow, s: string[], need: (m: "GET" | "POST") => Response | null): Promise<Response> {
    const listUrl = U.requests(this.ob);
    if (s.length === 0) return need("GET") ?? this.show(req, await M.requestsRes(this, this.ob, acct.name), acct);
    const r = await M.requestOf(this, acct.name, s[0]);
    if (!r || s.length > 2 || (s.length === 2 && s[1] !== "invite" && s[1] !== "delete")) {
      return problem(req, 404, "No such request.", { kind: "owner" });
    }
    const views = await viewsOf(this.db, acct.name);
    if (s.length === 1) return need("GET") ?? this.show(req, M.requestRes(this.ob, r, views), acct);
    const no = need("POST");
    if (no) return no;
    if (s[1] === "delete") {
      await readBody(req);
      await M.deleteRequest(this, r);
      return doneOr303(req, listUrl, "owner");
    }
    const got = check(await readBody(req), M.requestRes(this.ob, r, views).actions.invite.fields);
    const i = await this.newInvite(acct, { view: got.view as string, name: acct.owner_name, note: null, review: false, uses: 1, expires: 604800 });
    await M.deleteRequest(this, r);
    const res = inviteRes(this.ob, i);
    return this.created(req, res, acct, res.links.self);
  }

  async pushesArea(req: Request, acct: AccountRow, s: string[], need: (m: "GET" | "POST") => Response | null): Promise<Response> {
    const listUrl = U.pushes(this.ob);
    if (s.length === 0) return need("GET") ?? this.show(req, await M.pushesRes(this, this.ob, acct.name), acct);
    if (s.length === 1 && s[0] === "add") {
      const no = need("POST");
      if (no) return no;
      const got = check(await readBody(req), M.F_PUSH_ADD);
      const p = await M.addPush(this, acct.name, got);
      const r = M.pushRes(this.ob, p);
      if (this.html(req)) return seeOther(listUrl, "owner");
      return represent(req, r, { kind: "owner", status: 201, location: r.links.self, ctx: ownerCtx(this.ob) });
    }
    const p = await M.pushOf(this, acct.name, s[0]);
    if (!p || s.length > 2 || (s.length === 2 && s[1] !== "remove")) return problem(req, 404, "No such subscription.", { kind: "owner" });
    if (s.length === 1) return need("GET") ?? this.show(req, M.pushRes(this.ob, p), acct);
    const no = need("POST");
    if (no) return no;
    await readBody(req);
    await run(this.db, "delete from pushes where account = ? and id = ?", acct.name, p.id);
    return doneOr303(req, listUrl, "owner");
  }

  /** 32 §4: the account's notices as server-sent events, until HTIDP_EVENTS_WAIT (decision 181). */
  events(req: Request, acct: AccountRow): Response {
    const accept = req.headers.get("accept") ?? "";
    const headers = new Headers({ "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Accel-Buffering": "no" });
    if (!/text\/event-stream/i.test(accept)) {
      headers.set("Content-Type", "text/plain; charset=utf-8");
      return new Response(req.method === "HEAD" ? null : "This URL is the event stream of your notices. Ask for text/event-stream.\n", { headers });
    }
    headers.set("Content-Type", "text/event-stream");
    if (req.method === "HEAD") return new Response(null, { headers });
    const wait = Number(this.env.HTIDP_EVENTS_WAIT ?? "25");
    const body = M.eventStream(this, acct.name, { waitMs: (Number.isFinite(wait) && wait > 0 ? wait : 25) * 1000 });
    return new Response(body, { headers });
  }

  // keys and vouches (12 §9 and §10)

  async publishKeys(req: Request, acct: AccountRow): Promise<Response> {
    const v = check(await readBody(req), L.F_PUBLISH);
    await L.publish(this, acct.name, v);
    await notifyChanged(this, acct.name);
    const r = await L.ownerKeysRes(this, this.ob, acct.name);
    return this.changed(req, r, acct, U.keys(this.ob));
  }

  async vouchArea(req: Request, acct: AccountRow, s: string[], need: (m: "GET" | "POST") => Response | null): Promise<Response> {
    const listUrl = U.vouches(this.ob);
    if (s.length === 0) return need("GET") ?? this.show(req, await L.vouchesRes(this, this.ob, acct.name), acct);
    if (s.length === 1 && s[0] === "add") {
      const no = need("POST");
      if (no) return no;
      const v = check(await readBody(req), L.vouchAddFields(await viewsOf(this.db, acct.name)));
      const row = await L.addVouch(this, acct.name, v);
      await notifyChanged(this, acct.name);
      const r = await L.vouchRes(this.ob, row, await viewsOf(this.db, acct.name));
      return this.created(req, r, acct, listUrl);
    }
    const vo = await L.vouchOf(this, acct.name, s[0]);
    if (!vo || s.length > 2 || (s.length === 2 && s[1] !== "update" && s[1] !== "remove")) return this.notFound(req);
    const views = await viewsOf(this.db, acct.name);
    if (s.length === 1) return need("GET") ?? this.show(req, await L.vouchRes(this.ob, vo, views), acct);
    const no = need("POST");
    if (no) return no;
    if (s[1] === "update") {
      const fields = (await L.vouchRes(this.ob, vo, views)).actions.update.fields;
      const v = check(await readBody(req), fields);
      if ("views" in v) {
        vo.views = JSON.stringify(v.views);
        await run(this.db, "update vouches set views = ? where account = ? and id = ?", vo.views, acct.name, vo.id);
        await notifyChanged(this, acct.name);
      }
      return this.changed(req, await L.vouchRes(this.ob, vo, views), acct, listUrl);
    }
    await readBody(req);
    await run(this.db, "delete from vouches where account = ? and id = ?", acct.name, vo.id);
    await notifyChanged(this, acct.name);
    return doneOr303(req, listUrl, "owner");
  }

  // owner

  async ownerAction(req: Request, acct: AccountRow, act: string): Promise<Response> {
    const base = this.ob;
    if (act === "update") {
      const body = await readBody(req);
      const v = check(body, ownerRes(base, acct).actions.update.fields);
      await run(this.db, "update accounts set owner_name = ? where name = ?", v.name, acct.name);
      acct = { ...acct, owner_name: v.name as string };
      return this.changed(req, ownerRes(base, acct), acct, U.owner(base));
    }
    if (act === "export") return this.exportDump(acct);
    return this.importDump(req, acct);
  }

  // card and entries

  async showCard(req: Request, acct: AccountRow): Promise<Response> {
    const entries = await entriesOf(this.db, acct.name);
    return this.show(req, cardRes(this.ob, entries), acct, entries);
  }

  async addEntry(req: Request, acct: AccountRow): Promise<Response> {
    const body = await readBody(req);
    const v = check(body, cardRes(this.ob, []).actions["add-entry"].fields);
    const property = v.property as string;
    const value = newValue(v);
    const id = newId("e");
    const label = (v.label as string | undefined) || null;
    await run(
      this.db,
      "insert into entries (id, account, pos, property, value, label) values (?, ?, ?, ?, ?, ?)",
      id,
      acct.name,
      await nextPos(this.db, "entries", acct.name),
      property,
      JSON.stringify(value),
      label,
    );
    const e = (await one<EntryRow>(this.db, "select * from entries where id = ?", id))!;
    return this.created(req, entryRes(this.ob, e), acct, U.card(this.ob));
  }

  async entryAction(req: Request, acct: AccountRow, e: EntryRow, act: string): Promise<Response> {
    if (act === "remove") {
      await run(this.db, "delete from entries where id = ?", e.id);
      const strip = (s: string) => JSON.stringify(list(s).filter((x) => x !== e.id));
      const views = await viewsOf(this.db, acct.name);
      const conns = await all<ConnRow>(this.db, "select id, also, except_ids from connections where account = ?", acct.name);
      const stmts: D1PreparedStatement[] = [];
      for (const v of views) if (list(v.entries).includes(e.id)) stmts.push(this.db.prepare("update views set entries = ? where id = ?").bind(strip(v.entries), v.id));
      for (const c of conns) {
        if (list(c.also).includes(e.id) || list(c.except_ids).includes(e.id)) {
          stmts.push(this.db.prepare("update connections set also = ?, except_ids = ? where id = ?").bind(strip(c.also), strip(c.except_ids), c.id));
        }
      }
      if (stmts.length) await this.db.batch(stmts);
      await notifyChanged(this, acct.name);
      return doneOr303(req, U.card(this.ob), "owner");
    }
    const body = await readBody(req);
    const v = check(body, entryRes(this.ob, e).actions.update.fields);
    const [value, label] = changedValue(e.property, JSON.parse(e.value) as Value, e.label, v);
    await run(this.db, "update entries set value = ?, label = ? where id = ?", JSON.stringify(value), label, e.id);
    await notifyChanged(this, acct.name);
    const fresh = (await one<EntryRow>(this.db, "select * from entries where id = ?", e.id))!;
    return this.changed(req, entryRes(this.ob, fresh), acct, U.card(this.ob));
  }

  // views

  async showViews(req: Request, acct: AccountRow): Promise<Response> {
    const entries = await entriesOf(this.db, acct.name);
    return this.show(req, viewsRes(this.ob, await viewsOf(this.db, acct.name), entries), acct, entries);
  }

  async createView(req: Request, acct: AccountRow): Promise<Response> {
    const entries = await entriesOf(this.db, acct.name);
    const body = await readBody(req);
    const v = check(body, viewsRes(this.ob, [], entries).actions.create.fields);
    const id = newId("v");
    await run(
      this.db,
      "insert into views (id, account, pos, name, entries) values (?, ?, ?, ?, ?)",
      id,
      acct.name,
      await nextPos(this.db, "views", acct.name),
      v.name,
      JSON.stringify((v.entries as string[] | undefined) ?? []),
    );
    const view = (await one<ViewRow>(this.db, "select * from views where id = ?", id))!;
    return this.created(req, viewRes(this.ob, view, entries), acct, U.views(this.ob));
  }

  async viewAction(req: Request, acct: AccountRow, view: ViewRow, act: string): Promise<Response> {
    if (act === "remove") {
      const at = clock();
      const used =
        (await one(this.db, "select 1 from connections where account = ? and view = ? and state != 'ended' limit 1", acct.name, view.id)) ??
        (await one(this.db, "select 1 from invites where account = ? and view = ? and revoked = 0 and uses_left > 0 and expires > ? limit 1", acct.name, view.id, at));
      if (used) throw new HttpError(409, "A connection or a live invite uses this view. Move them to another view first.");
      await run(this.db, "delete from views where id = ?", view.id);
      for (const vo of await L.vouchesOf(this, acct.name)) {
        const kept = (JSON.parse(vo.views) as string[]).filter((x) => x !== view.id);
        if (kept.length !== JSON.parse(vo.views).length) {
          await run(this.db, "update vouches set views = ? where account = ? and id = ?", JSON.stringify(kept), acct.name, vo.id);
        }
      }
      return doneOr303(req, U.views(this.ob), "owner");
    }
    const entries = await entriesOf(this.db, acct.name);
    const body = await readBody(req);
    const v = check(body, viewRes(this.ob, view, entries).actions.update.fields);
    if ("name" in v && !v.name) throw bad([{ field: "name", detail: "must not be empty" }]);
    const name = (v.name as string | undefined) ?? view.name;
    const ids = "entries" in v ? JSON.stringify(v.entries) : view.entries;
    await run(this.db, "update views set name = ?, entries = ? where id = ?", name, ids, view.id);
    await notifyChanged(this, acct.name);
    const fresh = (await one<ViewRow>(this.db, "select * from views where id = ?", view.id))!;
    return this.changed(req, viewRes(this.ob, fresh, entries), acct, U.views(this.ob));
  }

  // invites

  liveInvites(acct: AccountRow): Promise<InviteRow[]> {
    return all<InviteRow>(
      this.db,
      "select * from invites where account = ? and revoked = 0 and uses_left > 0 and expires > ? order by created desc, rowid desc",
      acct.name,
      clock(),
    );
  }

  async showInvites(req: Request, acct: AccountRow): Promise<Response> {
    return this.show(req, invitesRes(this.ob, await this.liveInvites(acct), await viewsOf(this.db, acct.name)), acct);
  }

  async createInvite(req: Request, acct: AccountRow): Promise<Response> {
    const views = await viewsOf(this.db, acct.name);
    const body = await readBody(req);
    const v = check(body, invitesRes(this.ob, [], views).actions.create.fields);
    const uses = (v.uses as number | undefined) ?? 1;
    const expires = (v.expires as number | undefined) ?? 604800;
    const errors = [];
    if (uses < 1) errors.push({ field: "uses", detail: "at least 1" });
    if (expires < 60) errors.push({ field: "expires", detail: "at least 60" });
    if (errors.length) throw bad(errors);
    const i = await this.newInvite(acct, {
      view: v.view as string, name: (v.name as string | undefined) || acct.owner_name, note: (v.note as string | undefined) || null,
      review: !!v.review, uses, expires,
    });
    const r = inviteRes(this.ob, i);
    return this.created(req, r, acct, r.links.self);
  }

  async newInvite(acct: AccountRow, o: { view: string; name: string; note: string | null; review: boolean; uses: number; expires: number }): Promise<InviteRow> {
    const id = newId("i");
    const at = clock();
    await run(
      this.db,
      `insert into invites (id, account, secret, name, note, view, review, uses_left, expires, created, revoked)
       values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)`,
      id, acct.name, newSecret(), o.name, o.note, o.view, o.review ? 1 : 0, o.uses, at + o.expires * 1000, at,
    );
    return (await one<InviteRow>(this.db, "select * from invites where id = ?", id))!;
  }

  // connections

  async showConns(req: Request, acct: AccountRow): Promise<Response> {
    const conns = await all<ConnRow>(this.db, "select * from connections where account = ? and listed = 1 order by created desc, rowid desc", acct.name);
    const last = await all<{ conn: string; seq: number; at: number; direction: string }>(this.db,
      "select conn, seq, at, direction from messages m where account = ? and seq = (select max(seq) from messages where conn = m.conn)", acct.name);
    return this.show(req, connsRes(this.ob, conns, await viewsOf(this.db, acct.name), new Map(last.map((m) => [m.conn, m]))), acct);
  }

  async connResOf(acct: AccountRow, id: string): Promise<{ r: Res; entries: EntryRow[] }> {
    const c = (await one<ConnRow>(this.db, "select * from connections where id = ?", id))!;
    const entries = await entriesOf(this.db, acct.name);
    return { r: connRes(this.ob, c, entries, await viewsOf(this.db, acct.name), await L.connLevel2(this, c)), entries };
  }

  async showConn(req: Request, acct: AccountRow, c: ConnRow): Promise<Response> {
    const { r, entries } = await this.connResOf(acct, c.id);
    return this.show(req, r, acct, entries);
  }

  async connAction(req: Request, acct: AccountRow, c: ConnRow, act: string): Promise<Response> {
    const self = U.conn(this.ob, c.id);
    const entries = await entriesOf(this.db, acct.name);
    const views = await viewsOf(this.db, acct.name);
    const full = connRes(this.ob, { ...c, forwarded: null, state: "active" }, entries, views, await L.connLevel2(this, c));
    const shown = connActions(c);
    let v: Record<string, unknown> = {};
    const fields = full.actions[act]?.fields ?? {};
    if (Object.keys(fields).length) v = check(await readBody(req), fields);
    // 00 §7: every field rule, then the 409 of an action not shown or of the limit (decisions 243, 247).
    let noteValue: Value = "";
    let policy: string | null = null;
    if (act === "policy") policy = await M.connPolicyFrom(this, c, v);
    if (act === "add-note") {
      noteValue = newValue(v);
      const from = (v.from as string | undefined) || undefined;
      if (from && !MESSAGE_ID.test(from)) throw bad([{ field: "from", detail: "a message id: 22 to 64 characters of A-Z a-z 0-9 _ -" }]);
    }
    if (!shown.has(act)) throw new HttpError(409, `This connection does not take ${act} now.`);
    const answer = async () => {
      const { r } = await this.connResOf(acct, c.id);
      return this.changed(req, r, acct, self);
    };
    switch (act) {
      case "approve":
        await run(this.db, "update connections set state = 'active' where id = ?", c.id);
        await notifyChanged(this, acct.name, c.id);
        return answer();
      case "share": {
        const view = (v.view as string | undefined) || c.view;
        const also = "also" in v ? JSON.stringify(v.also) : c.also;
        const except = "except" in v ? JSON.stringify(v.except) : c.except_ids;
        await run(this.db, "update connections set view = ?, also = ?, except_ids = ? where id = ?", view, also, except, c.id);
        await notifyChanged(this, acct.name, c.id);
        return answer();
      }
      case "policy":
        await M.setConnPolicy(this, c, policy);
        await notifyChanged(this, acct.name, c.id);
        return answer();
      case "rename":
        await run(this.db, "update connections set petname = ? where id = ?", (v.petname as string | undefined) || null, c.id);
        return answer();
      case "add-note": {
        // 12 §7: the owner's alone, so no changed is posted and the side does not change.
        const notes = notesOf(c);
        if (notes.length >= MAX_NOTES) throw new HttpError(409, `A connection holds at most ${MAX_NOTES} notes.`);
        const from = (v.from as string | undefined) || undefined;
        const note = tidyNote({ id: newId("n"), property: v.property as string, value: noteValue, label: (v.label as string | undefined) || undefined, from, at: now() });
        await this.saveNotes(c, [...notes, note]);
        const r = noteRes(this.ob, c, note);
        if (this.html(req)) return seeOther(self, "owner");
        return represent(req, r, { kind: "owner", status: 201, location: r.links.self, ctx: ownerCtx(this.ob, entries) });
      }
      case "refresh": {
        const out: Outcome = await fetchPeer(this, c, true);
        if (out === "failed") throw new HttpError(502, "Their side could not be fetched.");
        return answer();
      }
      case "verify":
        await L.verify(this, c, v);
        return answer();
      case "end":
        await endConn(this, c, true);
        return answer();
      case "remove":
        await run(this.db, "delete from connections where id = ?", c.id);
        await run(this.db, "delete from jobs where conn = ?", c.id);
        await M.forgetMessages(this, c.id);
        return doneOr303(req, U.conns(this.ob), "owner");
      case "forward": {
        const why = rule1(v.side, this.dev);
        if (why) throw bad([{ field: "side", detail: why }]);
        await run(this.db, "update connections set forwarded = ? where id = ?", v.side, c.id);
        await run(this.db, "delete from jobs where conn = ?", c.id);
        return answer();
      }
    }
    return this.notFound(req);
  }

  // notes (12 §7): the owner's alone; nothing here touches the side or tells the peer

  async saveNotes(c: ConnRow, notes: Note[]): Promise<void> {
    await run(this.db, "update connections set notes = ? where id = ?", notes.length ? JSON.stringify(notes) : null, c.id);
  }

  async notesArea(req: Request, acct: AccountRow, c: ConnRow, s: string[], need: (m: "GET" | "POST") => Response | null): Promise<Response> {
    const notes = notesOf(c);
    const n = notes.find((x) => x.id === s[0]);
    if (!n || s.length > 2) return problem(req, 404, "No such note.", { kind: "owner" });
    const r = noteRes(this.ob, c, n);
    if (s.length === 1) return need("GET") ?? this.show(req, r, acct);
    const act = s[1];
    if (act !== "update" && act !== "remove") return this.notFound(req);
    const no = need("POST");
    if (no) return no;
    const fields = noteRes(this.ob, { ...c, forwarded: null }, n).actions[act].fields;
    const v = Object.keys(fields).length ? check(await readBody(req), fields) : {};
    // 00 §7: a bad field is 422 before the 409 of an action not shown (decision 247).
    const [value, label] = act === "update" ? changedValue(n.property, n.value, n.label ?? null, v) : [n.value, n.label ?? null];
    if (!(act in r.actions)) throw new HttpError(409, `This note does not take ${act} now.`);
    if (act === "remove") {
      await this.saveNotes(c, notes.filter((x) => x.id !== n.id));
      return doneOr303(req, U.conn(this.ob, c.id), "owner");
    }
    const fresh = tidyNote({ ...n, value, label: label ?? undefined });
    await this.saveNotes(c, notes.map((x) => (x.id === n.id ? fresh : x)));
    return this.changed(req, noteRes(this.ob, c, fresh), acct, U.conn(this.ob, c.id));
  }

  /** accept (12 §7): the handshake of 10 §3 as the invited side. */
  async accept(req: Request, acct: AccountRow): Promise<Response> {
    const views = await viewsOf(this.db, acct.name);
    const body = await readBody(req);
    // 20 §8.2: an invite may carry `#k=`, the inviter's root for the client; it is not the host's.
    const strip = (s: unknown) => (typeof s === "string" && s.includes("#") ? s.slice(0, s.indexOf("#")) : s);
    if (body.kind === "form") body.params = body.params.map(([k, x]) => [k, k === "invite" ? (strip(x) as string) : x]);
    else if (body.kind === "json" && "invite" in body.obj) body.obj.invite = strip(body.obj.invite);
    const v = check(body, connsRes(this.ob, [], views).actions.accept.fields);
    const inviteUrl = v.invite as string;
    const sign = await L.signer(this, acct.name);
    const mine = await L.ownerKeys(this, acct.name);
    const why = fetchable(inviteUrl, this.dev);
    if (why) throw bad([{ field: "invite", detail: why }]);
    const name = (v.name as string | undefined) || acct.owner_name;
    const note = (v.note as string | undefined) || null;

    const gateway = (detail: string, status?: number) => new HttpError(502, detail, status ? { "peer-status": status } : {});
    const got = await safeFetch(this.net, inviteUrl, { signer: sign });
    if (!got) throw gateway("The invite could not be fetched.");
    if (got.status !== 200) throw gateway(got.status === 410 ? "The invite has been used up or has expired." : `The invite answered ${got.status}.`, got.status);
    const inv = jsonOf(got);
    const connectHref = (inv?.actions as Record<string, { href?: unknown }> | undefined)?.connect?.href;
    if (!inv || inv.type !== "invite" || typeof connectHref !== "string") throw gateway("That URL is not an invite.", got.status);
    const theirName = typeof inv.name === "string" && inv.name.trim() ? cpSlice(inv.name.trim(), 80) : "Unknown";
    const theirNote = typeof inv.note === "string" && inv.note.trim() ? cpSlice(inv.note.trim(), 240) : null;

    const id = newId("k");
    const secret = newSecret();
    const at = clock();
    await run(
      this.db,
      `insert into connections (id, account, secret, listed, state, name, view, created, theirs_name, theirs_note)
       values (?, ?, ?, 0, 'active', ?, ?, ?, ?, ?)`,
      id,
      acct.name,
      secret,
      name,
      v.view,
      at,
      theirName,
      theirNote,
    );
    const mySide = U.side(this.base, secret);
    const payload: Record<string, unknown> = { side: mySide, name };
    if (note) payload.note = note;
    if (mine) payload.keys = mine.jws; // 20 §8.2
    let r = null;
    for (let t = 0; t < 3; t++) {
      if (t) await sleep(1000);
      r = await safeFetch(this.net, connectHref, { method: "POST", body: JSON.stringify(payload), signer: sign });
      if (r && r.status < 500) break;
    }
    const sideBody = r && r.status === 201 ? jsonOf(r) : null;
    const selfHref = (sideBody?.links as Record<string, { href?: unknown }> | undefined)?.self?.href;
    const loc = r?.headers.get("location") ?? (typeof selfHref === "string" ? selfHref : null);
    if (!r || r.status !== 201 || !loc || rule1(loc, this.dev)) {
      const c = (await one<ConnRow>(this.db, "select * from connections where id = ?", id))!;
      await endConn(this, c, false);
      throw gateway(r ? `The other host answered connect with ${r.status}.` : "The other host did not answer connect.", r?.status);
    }
    const copy = sideBody ? copyOf(sideBody, theirName) : { state: "pending", name: theirName, card: null, actions: "{}" };
    await run(
      this.db,
      `update connections set listed = 1, peer = ?, theirs_state = ?, theirs_name = ?, theirs_card = ?, theirs_fetched = ?,
         theirs_etag = ?, theirs_actions = ? where id = ?`,
      loc,
      copy.state,
      copy.name,
      copy.card,
      clock(),
      r.headers.get("etag"),
      copy.actions,
      id,
    );
    const c = (await one<ConnRow>(this.db, "select * from connections where id = ?", id))!;
    if (sideBody) await L.afterSide200(this, c, sideBody); // 20 §8.2: the inviter's key set
    await run(this.db, "update connections set side_hash = ? where id = ?", await freshKey(this, c), id);
    await setFetchDue(this, id, clock() + maxAgeOf(r.headers) * 1000);
    const { r: res } = await this.connResOf(acct, id);
    return this.created(req, res, acct, res.links.self);
  }

  // export and import (12 §8)

  async exportDump(acct: AccountRow): Promise<Response> {
    const entries = await entriesOf(this.db, acct.name);
    const views = await viewsOf(this.db, acct.name);
    const conns = await all<ConnRow>(
      this.db,
      "select * from connections where account = ? and listed = 1 and state in ('pending', 'active') and forwarded is null order by created, rowid",
      acct.name,
    );
    const mine = await L.ownerKeys(this, acct.name);
    const held = new Map<string, Record<string, unknown>>();
    for (const c of conns) {
      const t = await L.theirsKeys(c);
      if (t) held.set(c.id, t);
    }
    const vouches = await L.vouchesOf(this, acct.name);
    const dump: Record<string, unknown> = {
      type: "export",
      exported: now(),
      name: acct.owner_name,
      keys: mine?.jws,
      entries: entries.map((e) => {
        const o: Record<string, unknown> = { id: e.id, property: e.property, value: JSON.parse(e.value) };
        if (e.label) o.label = e.label;
        return o;
      }),
      views: views.map((v) => ({ id: v.id, name: v.name, entries: list(v.entries) })),
      connections: conns.map((c) => {
        const o: Record<string, unknown> = { id: c.id, state: c.state, name: c.name };
        if (c.petname) o.petname = c.petname;
        Object.assign(o, { view: c.view, also: list(c.also), except: list(c.except_ids), "one-sided": !!c.one_sided, created: now(c.created), side: sideUrl(this.base, c) });
        if (c.peer && !c.one_sided) o.peer = c.peer;
        if (list(c.was).length) o.was = list(c.was);
        const t: Record<string, unknown> = { name: c.theirs_name };
        if (c.theirs_note) t.note = c.theirs_note;
        if (c.theirs_card) t.card = cardOf(c.theirs_card);
        if (c.theirs_fetched) t.fetched = now(c.theirs_fetched);
        const keys = held.get(c.id);
        if (keys) t.keys = keys;
        o.theirs = t;
        if (keys) o.verified = c.verified || "no";
        const notes = notesOf(c);
        if (notes.length) o.notes = notes; // decision 245
        return o;
      }),
    };
    if (vouches.length) dump.vouches = vouches.map((x) => ({ id: x.id, chain: JSON.parse(x.chain), views: JSON.parse(x.views) }));
    const headers = new Headers({
      "Content-Type": "application/json",
      "Content-Disposition": 'attachment; filename="htidp-export.json"',
      "Cache-Control": "private, no-cache",
      "Referrer-Policy": "no-referrer",
    });
    return new Response(JSON.stringify(dump), { status: 200, headers });
  }

  async importDump(req: Request, acct: AccountRow): Promise<Response> {
    const body = await readBody(req, IMPORT_LIMIT);
    const v = check(body, ownerRes(this.ob, acct).actions.import.fields);
    const has =
      (await one(this.db, "select 1 from entries where account = ? limit 1", acct.name)) ??
      (await one(this.db, "select 1 from connections where account = ? limit 1", acct.name));
    if (has) throw new HttpError(409, "Import is for an owner with no entries and no connections.");
    const dump = await parseDump(v.data, this.dev);
    if (typeof dump === "string") throw bad([{ field: "data", detail: dump }]);

    const at = clock();
    const taken = async (table: string, id: string) => !!(await one(this.db, `select 1 from ${table} where id = ?`, id));
    const ids = new Map<string, string>();
    const remap = async (table: string, prefix: string, id: string) => {
      const key = `${table}:${id}`;
      if (!ids.has(key)) ids.set(key, (await taken(table, id)) ? newId(prefix) : id);
      return ids.get(key)!;
    };
    const stmts: D1PreparedStatement[] = [
      this.db.prepare("update invites set revoked = 1 where account = ? and revoked = 0").bind(acct.name),
      this.db.prepare("update accounts set owner_name = ? where name = ?").bind(dump.name, acct.name),
      this.db.prepare("delete from views where account = ?").bind(acct.name),
    ];
    const eid = async (id: string) => remap("entries", "e", id);
    const vid = async (id: string) => remap("views", "v", id);
    let pos = 0;
    for (const e of dump.entries) {
      stmts.push(
        this.db
          .prepare("insert into entries (id, account, pos, property, value, label) values (?, ?, ?, ?, ?, ?)")
          .bind(await eid(e.id), acct.name, ++pos, e.property, JSON.stringify(e.value), e.label ?? null),
      );
    }
    pos = 0;
    for (const w of dump.views) {
      const ents = await Promise.all(w.entries.map(eid));
      stmts.push(this.db.prepare("insert into views (id, account, pos, name, entries) values (?, ?, ?, ?, ?)").bind(await vid(w.id), acct.name, ++pos, w.name, JSON.stringify(ents)));
    }
    const made: { id: string; secret: string; peer: string | null }[] = [];
    for (const k of dump.connections) {
      const id = await remap("connections", "k", k.id);
      const secret = newSecret();
      const t = k.theirs ?? {};
      stmts.push(
        this.db
          .prepare(
            `insert into connections (id, account, secret, listed, state, name, petname, view, also, except_ids, one_sided, created,
               peer, was, checked, theirs_name, theirs_note, theirs_card, theirs_fetched, peer_keys, verified, notes)
             values (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)`,
          )
          .bind(
            id,
            acct.name,
            secret,
            k.state,
            k.name,
            k.petname ?? null,
            await vid(k.view),
            JSON.stringify(await Promise.all(k.also.map(eid))),
            JSON.stringify(await Promise.all(k.except.map(eid))),
            k.oneSided ? 1 : 0,
            k.created ?? at,
            k.oneSided ? null : (k.peer ?? null),
            JSON.stringify([k.side, ...k.was.filter((u) => u !== k.side)]),
            t.name || k.petname || "Unknown",
            t.note ?? null,
            t.card ? JSON.stringify(t.card) : null,
            t.fetched ?? null,
            k.keys ? JSON.stringify(k.keys) : null,
            k.keys ? (k.verified ?? "no") : null,
            k.notes.length ? JSON.stringify(k.notes) : null,
          ),
      );
      made.push({ id, secret, peer: k.oneSided ? null : (k.peer ?? null) });
    }
    if (dump.keys) {
      // 12 §8: a key set already published here stays when it is the dump's root with a higher
      // seq; otherwise the dump's is served at once.
      const published = await L.ownerKeys(this, acct.name);
      const given = await K.readKeySet(dump.keys);
      if (!(published && published.rootText === given.rootText && published.seq > given.seq)) {
        await L.hostRow(this, acct.name);
        stmts.push(this.db.prepare("update account_keys set jws = ? where account = ?").bind(given.jws, acct.name));
      }
    }
    stmts.push(this.db.prepare("delete from vouches where account = ?").bind(acct.name));
    pos = 0;
    for (const w of dump.vouches) {
      const views = await Promise.all(w.views.map(vid));
      stmts.push(
        this.db
          .prepare("insert into vouches (account, id, pos, chain, views) values (?, ?, ?, ?, ?)")
          .bind(acct.name, await remap("vouches", "vo", w.id), ++pos, JSON.stringify(w.chain), JSON.stringify(views)),
      );
    }
    await this.db.batch(stmts);
    for (const m of made) {
      const c = (await one<ConnRow>(this.db, "select * from connections where id = ?", m.id))!;
      await run(this.db, "update connections set side_hash = ? where id = ?", await freshKey(this, c), m.id);
      if (!m.peer) continue;
      await enqueue(this, m.id, "post", "moved", clock(), clock() + 7 * 86400000, JSON.stringify({ side: U.side(this.base, m.secret) }));
      await setFetchDue(this, m.id, clock() + 60000);
      kick(this, m.id, "post", "moved", [300]);
    }
    const fresh = (await one<AccountRow>(this.db, "select * from accounts where name = ?", acct.name))!;
    return this.changed(req, ownerRes(this.ob, fresh), fresh, U.owner(this.ob));
  }

  // ---- invites, to anyone who holds the URL (10 §2, §3, §8) ----

  async invitePublic(req: Request, secret: string, rest: string[]): Promise<Response> {
    const i = await one<InviteRow>(this.db, "select * from invites where secret = ?", secret);
    const sub = rest.join("/");
    if (!i || rest.length > 1 || !["", "card.vcf", "connect", "leave-card"].includes(sub)) return this.notFound(req, "secret");
    const live = liveInvite(i, clock());
    const gone = () => problem(req, 410, "This invite has been used up, has expired or was withdrawn.", { kind: "secret" });
    if (sub === "" || sub === "card.vcf") {
      if (!live) return gone();
      if (!this.isGet(req)) return this.notAllowed(req, "GET, HEAD", "secret");
      const entries = await entriesOf(this.db, i.account);
      const view = await one<ViewRow>(this.db, "select * from views where id = ?", i.view);
      const card = inviteCard(i, entries, view);
      if (sub === "card.vcf") return vcardResponse(req, toVcard(card, i.name), vcfName(i.name));
      const r = publicInviteRes(this.base, i, card);
      return represent(req, r, {
        kind: "secret",
        vcard: () => ({ text: toVcard(card, i.name), filename: vcfName(i.name) }),
        headers: { "Access-Control-Allow-Origin": "*" },
      });
    }
    if (req.method !== "POST") return live ? this.notAllowed(req, "POST", "secret") : gone();
    if (sub === "connect") return this.connect(req, i, live, gone);
    if (!live) return gone();
    return this.leaveCard(req, i);
  }

  async sideAnswer(req: Request, c: ConnRow, status: number): Promise<Response> {
    const self = sideUrl(this.base, c);
    if (this.html(req)) return seeOther(self, "secret");
    const entries = await entriesOf(this.db, c.account);
    const view = await one<ViewRow>(this.db, "select * from views where id = ?", c.view);
    const s = await this.sideLevel2(c);
    const r = await sideRes(this.base, c, sideCard(c, entries, view), s.links);
    return represent(req, r, { kind: "secret", status, location: self, maxAge: SIDE_MAX_AGE, salt: s.salt });
  }

  /** What a side shows of its owner's keys and vouches (20 §8.1; 21 §5.1). */
  async sideLevel2(c: ConnRow) {
    const url = sideUrl(this.base, c);
    const l2 = await L.level2(this, c.account);
    const links = await L.sideLinks(l2, c.view, url);
    const marker = await L.sideMarker(l2, c.view);
    const view = await one<ViewRow>(this.db, "select * from views where id = ?", c.view);
    const policy = policyWith(c, view);
    if (M.shownWith(c, policy)) links.inbox = M.inboxUrl(this.base, c);
    // the side's ETag follows the policy too, which its body shows only as the inbox link
    return { l2, url, links, marker, salt: await bothMarkers(marker, c, view) };
  }

  /** 31 §3 and §4: the contact form, for people with no host. */
  async formArea(req: Request, secret: string, rest: string[]): Promise<Response> {
    const sub = rest.join("/");
    if (rest.length > 1 || !["", "send", "sent"].includes(sub)) throw new HttpError(404, "Nothing here.");
    const row = await M.formBySecret(this, secret);
    if (sub === "" || sub === "sent") {
      if (!this.isGet(req)) return this.notAllowed(req, "GET, HEAD", "secret");
      const r = sub === "" ? await M.formRes(this, row) : await M.formSentRes(this, row);
      return represent(req, r, { kind: "secret" });
    }
    if (req.method !== "POST") return this.notAllowed(req, "POST", "secret");
    const client = req.headers.get("cf-connecting-ip") ?? "";
    await M.formLimit(this, row, client);
    const got = check(await readBody(req), M.F_FORM_SEND);
    await M.takeNote(this, row, client, got);
    return doneOr303(req, `${M.formUrl(this.base, row.secret!)}/sent`, "secret");
  }

  /** 30 §3 and §5: the inbox of a side, where the peer sends messages. */
  async inbox(req: Request, c: ConnRow): Promise<Response> {
    if (!(await M.inboxShown(this, c))) return this.notFound(req, "secret");
    const url = M.inboxUrl(this.base, c);
    if (this.isGet(req)) {
      const s = await this.sideLevel2(c);
      const r = await M.inboxRes(this, c);
      return represent(req, r, { kind: "secret", maxAge: SIDE_MAX_AGE, salt: s.marker, sign: L.responseSigner(this, c.account, url) });
    }
    if (req.method !== "POST") return this.notAllowed(req, "GET, HEAD, POST", "secret");
    const raw = await readRaw(req, I.INBOX_CAP);
    if (await M.keyedConn(this, c)) await L.checkSigned(this, c, "POST", url, req.headers, raw, null);
    const body = await parseBody(req, raw);
    if (body.kind === "json" && (body.obj === null || typeof body.obj !== "object" || Array.isArray(body.obj))) {
      throw new HttpError(400, "The body is not a JSON object.");
    }
    const fields = I.sendFields(await M.policyInForce(this, c), await M.keyedConn(this, c));
    await M.takeMessage(this, c, M.postOf(body, fields));
    if (this.html(req)) return seeOther(sideUrl(this.base, c), "secret");
    const headers = new Headers({ Vary: "Accept" });
    kindHeaders(headers, "secret");
    return new Response(null, { status: 202, headers });
  }

  async connect(req: Request, i: InviteRow, live: boolean, gone: () => Response): Promise<Response> {
    const raw = await readRaw(req);
    const body = await parseBody(req, raw);
    const side = sideFromBody(body);
    const repeat = async () => {
      const k = side ? await one<ConnRow>(this.db, "select * from connections where invite = ? and connect_side = ?", i.id, side) : null;
      if (!k) return null;
      if (k.state === "ended") return problem(req, 410, "This connection has ended.", { kind: "secret" });
      return this.sideAnswer(req, k, 201);
    };
    const again = await repeat();
    if (again) return again;
    if (!live) return gone();
    // 20 §8.2: 422 for a keys field that fails, then 401 for a connect it does not sign.
    const theirKeys = await L.connectKeys(body, U.pub(this.base, i.secret) + "/connect", req.headers, raw);
    const r = publicInviteRes(this.base, i, { type: ["h-card"], properties: {} });
    const v = check(body, r.actions.connect.fields);
    const why = rule1(v.side, this.dev);
    if (why) throw bad([{ field: "side", detail: why }]);
    const at = clock();
    const spent = await run(
      this.db,
      "update invites set uses_left = uses_left - 1 where id = ? and revoked = 0 and uses_left > 0 and expires > ?",
      i.id,
      at,
    );
    if (!spent) return gone();
    const id = newId("k");
    try {
      await run(
        this.db,
        `insert into connections (id, account, secret, listed, state, name, view, created, invite, connect_side, peer, checked,
           check_until, theirs_name, theirs_note)
         values (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)`,
        id,
        i.account,
        newSecret(),
        i.review ? "pending" : "active",
        i.name,
        i.view,
        at,
        i.id,
        v.side,
        v.side,
        at + CHECK_FOR,
        v.name,
        (v.note as string | undefined) || null,
      );
    } catch (e) {
      // A repeat that raced this one: give the use back and answer as the first did.
      await run(this.db, "update invites set uses_left = uses_left + 1 where id = ?", i.id);
      const r2 = await repeat();
      if (r2) return r2;
      throw e;
    }
    const c = (await one<ConnRow>(this.db, "select * from connections where id = ?", id))!;
    if (theirKeys) await L.hold(this, c, theirKeys);
    await run(this.db, "update connections set side_hash = ? where id = ?", await freshKey(this, c), id);
    // The other host stores this side's URL only once this answer reaches it, so the first
    // tries come soon and close together; the cron carries on with the rest (10 §3 step 5).
    await enqueue(this, id, "check", "", at + 5000, at + CHECK_FOR);
    kick(this, id, "check", "", [100, 300, 700, 1500, 3500], true);
    return this.sideAnswer(req, c, 201);
  }

  async leaveCard(req: Request, i: InviteRow): Promise<Response> {
    const body = await readBody(req);
    const r = publicInviteRes(this.base, i, { type: ["h-card"], properties: {} });
    const v = check(body, r.actions["leave-card"].fields);
    const name = v.name as string;
    let card: Card;
    if (v.card !== undefined && v.card !== null) {
      const why = cardError(v.card as Json, false);
      if (why) throw bad([{ field: "card", detail: why }]);
      card = structuredClone(v.card) as Card;
      card.properties = card.properties ?? {};
      if (!card.properties.name || !card.properties.name.length) card.properties.name = [name];
    } else {
      const email = (v.email as string | undefined) || "";
      if (email && !email.includes("@")) throw bad([{ field: "email", detail: "must contain @" }]);
      const tel = (v.tel as string | undefined) || "";
      card = { type: ["h-card"], properties: { name: [name] } };
      if (tel) card.properties.tel = [tel];
      if (email) card.properties.email = [email];
    }
    const at = clock();
    const spent = await run(
      this.db,
      "update invites set uses_left = uses_left - 1 where id = ? and revoked = 0 and uses_left > 0 and expires > ?",
      i.id,
      at,
    );
    if (!spent) return problem(req, 410, "This invite has been used up, has expired or was withdrawn.", { kind: "secret" });
    const id = newId("k");
    await run(
      this.db,
      `insert into connections (id, account, secret, listed, state, name, view, created, invite, one_sided, checked,
         theirs_name, theirs_note, theirs_card, theirs_fetched)
       values (?, ?, ?, 1, ?, ?, ?, ?, ?, 1, 1, ?, ?, ?, ?)`,
      id,
      i.account,
      newSecret(),
      i.review ? "pending" : "active",
      i.name,
      i.view,
      at,
      i.id,
      name,
      (v.note as string | undefined) || null,
      JSON.stringify(card),
      at,
    );
    const c = (await one<ConnRow>(this.db, "select * from connections where id = ?", id))!;
    return this.sideAnswer(req, c, 201);
  }

  // ---- sides (10 §4 to §7) ----

  async side(req: Request, secret: string, rest: string[]): Promise<Response> {
    const c = await one<ConnRow>(this.db, "select * from connections where secret = ?", secret);
    const sub = rest.join("/");
    const known = ["", "card.vcf", "changed", "moved", "end", "keys", "vouches", "inbox"];
    if (!c || rest.length > 1 || !known.includes(sub)) return this.notFound(req, "secret");
    const level2 = sub === "keys" || sub === "vouches";
    if (c.forwarded) {
      // 20 §8.1: keys and vouches answer as the side does; the new side's links lead on.
      if (sub !== "" && !level2) return this.notFound(req, "secret");
      if (!this.isGet(req)) return this.notAllowed(req, "GET, HEAD", "secret");
      return seeOther(c.forwarded, "secret", {}).status === 303 ? this.redirect308(c.forwarded) : this.notFound(req, "secret");
    }
    if (c.state === "ended") return problem(req, 410, "This connection has ended.", { kind: "secret" });
    const hasPeer = !!c.peer && !c.one_sided;
    if ((sub === "changed" || sub === "moved") && !hasPeer) return this.notFound(req, "secret");
    if (sub === "card.vcf" && c.state !== "active") return this.notFound(req, "secret");
    const self = sideUrl(this.base, c);
    if (sub === "" || sub === "card.vcf") {
      if (!this.isGet(req)) return this.notAllowed(req, "GET, HEAD", "secret");
      const entries = await entriesOf(this.db, c.account);
      const view = await one<ViewRow>(this.db, "select * from views where id = ?", c.view);
      const card = sideCard(c, entries, view);
      const vcard = () => ({ text: toVcard(card, c.name), filename: vcfName(c.name) });
      if (sub === "card.vcf") return vcardResponse(req, vcard().text, vcard().filename);
      const s = await this.sideLevel2(c);
      const r = await sideRes(this.base, c, card, s.links);
      return represent(req, r, {
        kind: "secret",
        maxAge: SIDE_MAX_AGE,
        vcard: c.state === "active" ? vcard : undefined,
        salt: s.salt,
        sign: L.responseSigner(this, c.account, self),
      });
    }
    if (level2) {
      const s = await this.sideLevel2(c);
      const href = s.links[sub];
      if (!href) return this.notFound(req, "secret");
      if (!this.isGet(req)) return this.notAllowed(req, "GET, HEAD", "secret");
      const r = sub === "keys" ? L.sideKeysRes(s.l2, self) : await L.sideVouchesRes(s.l2, c.view, self);
      return represent(req, r, { kind: "secret", maxAge: SIDE_MAX_AGE, salt: s.marker, sign: L.responseSigner(this, c.account, href) });
    }
    if (sub === "inbox") return this.inbox(req, c);
    if (req.method !== "POST") return this.notAllowed(req, "POST", "secret");
    // 413 before 401: the digest needs the body (20 §9.3).
    const raw = await readRaw(req);
    const body = await parseBody(req, raw).catch(() => null);
    const movedTo = sub === "moved" && body ? sideFromBody(body) : null;
    await L.checkSigned(this, c, "POST", `${self}/${sub}`, req.headers, raw, movedTo);
    if (sub === "end") {
      // Whoever holds this side ended it; when that is the peer, its side is gone too.
      await endConn(this, c, false, true);
      return doneOr303(req, self, "secret");
    }
    if (sub === "changed") {
      if (c.checked) {
        await enqueue(this, c.id, "fetch", "", clock());
        kick(this, c.id, "fetch", "", [200]);
      } else {
        await enqueue(this, c.id, "check", "", clock(), c.check_until);
        kick(this, c.id, "check", "", [200]);
      }
      return doneOr303(req, self, "secret");
    }
    // moved
    const v = check(body ?? (await parseBody(req, raw)), { side: { type: "url", required: true, max: 2048 } });
    const target = v.side as string;
    const why = rule1(target, this.dev);
    if (why) throw bad([{ field: "side", detail: why }]);
    if (target === c.peer) return doneOr303(req, self, "secret");
    const f = await safeFetch(this.net, target, { signer: await L.signer(this, c.account) });
    const o = f && f.status === 200 ? jsonOf(f) : null;
    const digests = await ownDigests(this, c);
    if (!f || !o || o.type !== "connection" || typeof o.peer !== "string" || !digests.includes(o.peer)) {
      throw new HttpError(409, "The new side does not name this side as its peer.");
    }
    if (!(await L.answerSigned(this, c, f, o))) throw new HttpError(409, "The new side is not signed by a host key of their key set.");
    const copy = copyOf(o, c.theirs_name);
    await run(
      this.db,
      `update connections set peer = ?, checked = 1, theirs_state = ?, theirs_name = ?, theirs_card = ?, theirs_fetched = ?,
         theirs_etag = ?, theirs_actions = ? where id = ?`,
      target,
      copy.state,
      copy.name,
      copy.card,
      clock(),
      f.headers.get("etag"),
      copy.actions,
      c.id,
    );
    await run(this.db, "delete from jobs where conn = ? and kind = 'check'", c.id);
    await setFetchDue(this, c.id, clock() + maxAgeOf(f.headers) * 1000);
    c.theirs_actions = copy.actions;
    await L.afterSide200(this, c, o);
    await notifyChanged(this, c.account, c.id);
    return doneOr303(req, self, "secret");
  }

  redirect308(to: string): Response {
    const headers = new Headers({ Location: to, Vary: "Accept" });
    headers.set("Cache-Control", "private, no-cache");
    headers.set("Referrer-Policy", "no-referrer");
    headers.set("X-Robots-Tag", "noindex");
    return new Response(null, { status: 308, headers });
  }
}

// ---- the dump of 12 §8 ----

interface DumpConn {
  id: string;
  state: string;
  name: string;
  petname?: string;
  view: string;
  also: string[];
  except: string[];
  oneSided: boolean;
  created?: number;
  side: string;
  peer?: string;
  was: string[];
  theirs?: { name?: string; note?: string; card?: Card; fetched?: number };
  keys?: { jws: string; conflict?: string; offered?: string };
  verified?: string;
  notes: Note[];
}

/** 12 §8: a connection's notes in a dump, each checked as add-note does. Returns them with only
 *  their own members, in order, or a reason they fail. */
function dumpNotes(notes: unknown, where: string): Note[] | string {
  if (notes === undefined) return [];
  if (!Array.isArray(notes) || notes.length > MAX_NOTES) return `${where}: notes is a list of at most ${MAX_NOTES}`;
  const out: Note[] = [];
  const seen = new Set<string>();
  for (const n of notes) {
    if (!isObj(n) || typeof n.id !== "string" || seen.has(n.id)) return `${where}: a note without a unique id`;
    seen.add(n.id);
    const at = `${where}, note ${n.id}`;
    const { property, label } = n;
    let value = n.value;
    if (typeof property !== "string" || !PROPERTY.test(property) || cpLen(property) > 64) return `${at}: a bad property`;
    if (property === "adr") {
      if (!isObj(value) || Object.keys(value).some((p) => !(ADR_PARTS as readonly string[]).includes(p)) ||
          !Object.values(value).every((x) => typeof x === "string" && cpLen(x) <= 200)) {
        return `${at}: an address is an object of parts of at most 200 characters`;
      }
      const v = value as Record<string, string>;
      value = Object.fromEntries(ADR_PARTS.filter((p) => v[p]).map((p) => [p, v[p]]));
      if (!Object.keys(value as object).length) return `${at}: an address needs a part`;
    } else {
      if (typeof value !== "string" || cpLen(value) > 1024) return `${at}: the value is a string of at most 1024 characters`;
      if (!value) return `${at}: the value is empty`;
      const why = valueError(property, value);
      if (why) return `${at}: value ${why}`;
    }
    if (label !== undefined && !(typeof label === "string" && cpLen(label) >= 1 && cpLen(label) <= 40)) return `${at}: a label is 1 to 40 characters`;
    if ("from" in n && !(typeof n.from === "string" && MESSAGE_ID.test(n.from))) return `${at}: from is a message id`;
    if (timeMs(n.at) === undefined) return `${at}: at is a time`;
    out.push(tidyNote({ id: n.id, property, value: value as Value, label: label as string | undefined, from: n.from as string | undefined, at: n.at as string }));
  }
  return out;
}
interface Dump {
  name: string;
  keys?: string;
  vouches: { id: string; chain: string[]; views: string[] }[];
  entries: { id: string; property: string; value: string | Record<string, string>; label?: string }[];
  views: { id: string; name: string; entries: string[] }[];
  connections: DumpConn[];
}

const isObj = (x: unknown): x is Record<string, unknown> => !!x && typeof x === "object" && !Array.isArray(x);
const isStrList = (x: unknown): x is string[] => Array.isArray(x) && x.every((s) => typeof s === "string");
const text = (x: unknown, max: number) => typeof x === "string" && x.trim() !== "" && cpLen(x) <= max;
const timeMs = (x: unknown): number | undefined => {
  if (typeof x !== "string") return undefined;
  const t = Date.parse(x);
  return Number.isNaN(t) ? undefined : t;
};

/** Check a dump. Returns it in the shape the import needs, or a reason it is not a dump. */
export async function parseDump(d: unknown, dev: boolean): Promise<Dump | string> {
  if (!isObj(d) || d.type !== "export") return "is not an export dump (type must be export)";
  if (!text(d.name, 80)) return "name must be 1 to 80 characters";
  if (!Array.isArray(d.entries) || !Array.isArray(d.views) || !Array.isArray(d.connections)) return "entries, views and connections must be lists";
  const out: Dump = { name: (d.name as string).trim(), entries: [], views: [], connections: [], vouches: [] };
  const eids = new Set<string>();
  for (const e of d.entries) {
    if (!isObj(e) || typeof e.id !== "string" || !ID.test(e.id) || eids.has(e.id)) return "an entry has a missing or repeated id";
    if (typeof e.property !== "string" || !PROPERTY.test(e.property)) return `entry ${e.id} has a bad property`;
    if (e.label !== undefined && !text(e.label, 40)) return `entry ${e.id} has a bad label`;
    if (e.property === "adr") {
      if (!isObj(e.value)) return `entry ${e.id}: an address is an object`;
      const parts: Record<string, string> = {};
      for (const p of ADR_PARTS) {
        const x = e.value[p];
        if (x === undefined || x === "") continue;
        if (typeof x !== "string" || cpLen(x) > 200) return `entry ${e.id}: ${p} is not text of at most 200 characters`;
        parts[p] = x;
      }
      if (!Object.keys(parts).length) return `entry ${e.id}: an address needs a part`;
      out.entries.push({ id: e.id, property: "adr", value: parts, label: e.label as string | undefined });
    } else {
      if (!text(e.value, 1024)) return `entry ${e.id} has a bad value`;
      out.entries.push({ id: e.id, property: e.property, value: e.value as string, label: e.label as string | undefined });
    }
    eids.add(e.id);
  }
  const vids = new Set<string>();
  for (const w of d.views) {
    if (!isObj(w) || typeof w.id !== "string" || !ID.test(w.id) || vids.has(w.id)) return "a view has a missing or repeated id";
    if (!text(w.name, 40)) return `view ${w.id} has a bad name`;
    if (!isStrList(w.entries) || w.entries.some((x) => !eids.has(x))) return `view ${w.id} names an entry the dump does not hold`;
    vids.add(w.id);
    out.views.push({ id: w.id, name: (w.name as string).trim(), entries: [...new Set(w.entries)] });
  }
  const kids = new Set<string>();
  for (const k of d.connections) {
    if (!isObj(k) || typeof k.id !== "string" || !ID.test(k.id) || kids.has(k.id)) return "a connection has a missing or repeated id";
    kids.add(k.id);
    if (k.state !== "pending" && k.state !== "active") return `connection ${k.id}: state must be pending or active`;
    if (!text(k.name, 80)) return `connection ${k.id} has a bad name`;
    if (k.petname !== undefined && !text(k.petname, 80)) return `connection ${k.id} has a bad petname`;
    if (typeof k.view !== "string" || !vids.has(k.view)) return `connection ${k.id} names a view the dump does not hold`;
    const also = k.also ?? [];
    const except = k.except ?? [];
    if (!isStrList(also) || !isStrList(except) || [...also, ...except].some((x) => !eids.has(x))) return `connection ${k.id} names an entry the dump does not hold`;
    const oneSided = k["one-sided"] === true;
    if (k["one-sided"] !== undefined && typeof k["one-sided"] !== "boolean") return `connection ${k.id}: one-sided must be true or false`;
    if (typeof k.side !== "string" || rule1(k.side, dev)) return `connection ${k.id} has a bad side`;
    if (!oneSided && (typeof k.peer !== "string" || rule1(k.peer, dev))) return `connection ${k.id} has a bad peer`;
    const was = k.was ?? [];
    if (!isStrList(was)) return `connection ${k.id}: was must be a list of URLs`;
    let theirs: DumpConn["theirs"];
    if (k.theirs !== undefined) {
      if (!isObj(k.theirs)) return `connection ${k.id}: theirs must be an object`;
      const t = k.theirs;
      theirs = {};
      if (typeof t.name === "string" && t.name.trim()) theirs.name = cpSlice(t.name.trim(), 80);
      if (typeof t.note === "string" && t.note.trim()) theirs.note = cpSlice(t.note.trim(), 240);
      if (t.card !== undefined && !cardError(t.card as Json, false)) theirs.card = t.card as Card;
      theirs.fetched = timeMs(t.fetched);
    }
    const notes = dumpNotes(k.notes, `connection ${k.id}`);
    if (typeof notes === "string") return notes;
    out.connections.push({
      notes,
      id: k.id,
      state: k.state,
      name: (k.name as string).trim(),
      petname: typeof k.petname === "string" ? k.petname.trim() : undefined,
      view: k.view,
      also: [...new Set(also)],
      except: [...new Set(except)],
      oneSided,
      created: timeMs(k.created),
      side: k.side,
      peer: oneSided ? undefined : (k.peer as string),
      was,
      theirs,
    });
    // Level 2 (12 §8): the key sets held of the peer, each checked as on the wire.
    const held = isObj(k.theirs) ? k.theirs.keys : undefined;
    if (held !== undefined) {
      if (!isObj(held) || typeof held.jws !== "string") return `connection ${k.id}: theirs.keys holds a jws`;
      for (const name of ["jws", "conflict", "offered"]) {
        if (!(name in held)) continue;
        const why = await refusal(held[name]);
        if (why) return `connection ${k.id}: theirs.keys.${name}: the key set fails 20, section 7.3: ${why}`;
      }
      const verified = k.verified ?? "no";
      if (typeof verified !== "string" || !L.VERIFIED_VALUES.has(verified)) return `connection ${k.id}: verified is no, safety-number or in-person`;
      const pk: { jws: string; conflict?: string; offered?: string } = { jws: held.jws };
      if (typeof held.conflict === "string") pk.conflict = held.conflict;
      if (typeof held.offered === "string") pk.offered = held.offered;
      const last = out.connections[out.connections.length - 1];
      last.keys = pk;
      last.verified = verified;
    }
  }
  // The owner's key set, and the vouches, each checked as add does.
  let mine: K.KeySet | null = null;
  if ("keys" in d) {
    const why = await refusal(d.keys);
    if (why) return `keys: the key set fails 20, section 7.3: ${why}`;
    mine = await K.readKeySet(d.keys);
    out.keys = mine.jws;
  }
  const vouches = d.vouches ?? [];
  if (!Array.isArray(vouches) || vouches.length > L.MOST_VOUCHES) return "vouches: a list of at most 8";
  const voids = new Set<string>();
  for (const v of vouches) {
    if (!isObj(v) || typeof v.id !== "string" || voids.has(v.id)) return "a vouch without a unique id";
    voids.add(v.id);
    if (!mine) return `vouch ${v.id}: a vouch needs the dump's keys`;
    try {
      await K.vouchShape(v.chain, mine.rootKid);
    } catch (e) {
      if (e instanceof K.Refused) return `vouch ${v.id}: the chain fails 21, section 4.3: ${e.reason}`;
      throw e;
    }
    if (!isStrList(v.views) || v.views.some((x) => !vids.has(x))) return `vouch ${v.id}: refers to a view the dump does not hold`;
    out.vouches.push({ id: v.id, chain: v.chain as string[], views: [...new Set(v.views)] });
  }
  return out;
}

/** Why a key set fails 20 §7.3, or null when it passes. */
async function refusal(jws: unknown): Promise<string | null> {
  try {
    await K.readKeySet(jws);
    return null;
  } catch (e) {
    if (e instanceof K.Refused) return e.reason;
    throw e;
  }
}
