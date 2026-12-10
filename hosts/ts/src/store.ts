// Rows in D1 and the few queries more than one handler needs.

import type { Card, Entry } from "./card.ts";
import { b64url, sha256 } from "./util.ts";

export interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
  HTIDP_BASE_URL: string;
  HTIDP_DEV?: string;
  HTIDP_CLIENT_ORIGIN?: string;
  HTIDP_ACCOUNTS?: string;
  /** Seconds an event stream stays open (32 §4); 25 by default. */
  HTIDP_EVENTS_WAIT?: string;
  /** The VAPID `sub` claim (RFC 8292): a mailto: or https: URL. */
  HTIDP_VAPID_SUB?: string;
  /** 40 §9, relay servers: space-separated stun: and turn: URLs. */
  HTIDP_STUN_URLS?: string;
  HTIDP_TURN_URLS?: string;
  /** A secret: the TURN shared secret (draft-uberti-behave-turn-rest-00). */
  HTIDP_TURN_SECRET?: string;
  HTIDP_CF_TURN_KEY_ID?: string;
  /** A secret: the Cloudflare TURN API token. */
  HTIDP_CF_TURN_TOKEN?: string;
}

export interface AccountRow {
  name: string;
  token_hash: string;
  owner_name: string;
  digest_times: string | null;
  zone: string | null;
  digest_count: number;
  next_digest: number | null;
  turn_id?: string | null;
  ice?: string | null;
}

export interface MessageRow {
  account: string;
  conn: string;
  seq: number;
  id: string;
  direction: string;
  kind: string;
  urgency: string;
  at: number;
  body: string;
  has_file: number;
  delivery: string | null;
  reason: string | null;
  tries: number;
  next_try: number | null;
}

export interface RequestRow {
  account: string;
  id: string;
  name: string;
  tel: string | null;
  email: string | null;
  message: string;
  received: number;
}

export interface PushRow {
  account: string;
  id: string;
  name: string | null;
  endpoint: string;
  p256dh: string;
  auth: string;
  added: number;
}

export interface FormRow {
  account: string;
  secret: string | null;
  is_on: number;
}

export interface EntryRow {
  id: string;
  account: string;
  pos: number;
  property: string;
  value: string;
  label: string | null;
}

export interface ViewRow {
  id: string;
  account: string;
  pos: number;
  name: string;
  entries: string;
  policy: string | null;
}

export interface InviteRow {
  id: string;
  account: string;
  secret: string;
  name: string;
  note: string | null;
  view: string;
  review: number;
  uses_left: number;
  expires: number;
  created: number;
  revoked: number;
}

export interface ConnRow {
  id: string;
  account: string;
  secret: string;
  listed: number;
  state: string;
  name: string;
  petname: string | null;
  view: string;
  also: string;
  except_ids: string;
  one_sided: number;
  created: number;
  invite: string | null;
  connect_side: string | null;
  peer: string | null;
  was: string;
  forwarded: string | null;
  checked: number;
  check_until: number | null;
  side_hash: string | null;
  theirs_state: string | null;
  theirs_name: string;
  theirs_note: string | null;
  theirs_card: string | null;
  theirs_fetched: number | null;
  theirs_etag: string | null;
  theirs_actions: string | null;
  peer_keys: string | null;
  verified: string | null;
  keys_fetched: number | null;
  policy: string | null;
  peer_inbox: string | null;
  /** 12 §7: the owner's notes, a JSON list of Note (model.ts), or null. */
  notes?: string | null;
}

export interface KeysRow {
  account: string;
  seed: string;
  key: string;
  jws: string | null;
}

export interface VouchRow {
  account: string;
  id: string;
  pos: number;
  chain: string;
  views: string;
}

export interface JobRow {
  id: number;
  conn: string;
  kind: string;
  action: string;
  body: string;
  due: number;
  tries: number;
  until: number | null;
}

export function toEntry(r: EntryRow): Entry {
  const e: Entry = { id: r.id, property: r.property, value: JSON.parse(r.value) };
  if (r.label) e.label = r.label;
  return e;
}

export const list = (s: string | null): string[] => (s ? (JSON.parse(s) as string[]) : []);

export function cardOf(s: string | null): Card | null {
  return s ? (JSON.parse(s) as Card) : null;
}

export async function tokenHash(token: string): Promise<string> {
  return b64url(await sha256("htidp-token:" + token));
}

export async function all<T>(db: D1Database, sql: string, ...args: unknown[]): Promise<T[]> {
  return (await db.prepare(sql).bind(...args).all<T>()).results;
}

export async function one<T>(db: D1Database, sql: string, ...args: unknown[]): Promise<T | null> {
  return await db.prepare(sql).bind(...args).first<T>();
}

export async function run(db: D1Database, sql: string, ...args: unknown[]): Promise<number> {
  return (await db.prepare(sql).bind(...args).run()).meta.changes;
}

export const entriesOf = (db: D1Database, account: string) =>
  all<EntryRow>(db, "select * from entries where account = ? order by pos, id", account);

export const viewsOf = (db: D1Database, account: string) =>
  all<ViewRow>(db, "select * from views where account = ? order by pos, id", account);

export async function nextPos(db: D1Database, table: "entries" | "views", account: string): Promise<number> {
  const r = await one<{ n: number | null }>(db, `select max(pos) as n from ${table} where account = ?`, account);
  return (r?.n ?? 0) + 1;
}

export function liveInvite(i: InviteRow, at: number): boolean {
  return !i.revoked && i.uses_left > 0 && i.expires > at;
}

/** Cut the account's setup down to one round per isolate: create the accounts named in config. */
let setupDone: Promise<void> | null = null;
let setupFor = "";

export function setup(env: Env): Promise<void> {
  const spec = env.HTIDP_ACCOUNTS ?? "";
  if (setupDone && setupFor === spec) return setupDone;
  setupFor = spec;
  setupDone = (async () => {
    for (const part of spec.split(",")) {
      const i = part.indexOf(":");
      if (i <= 0) continue;
      const name = part.slice(0, i).trim();
      const token = part.slice(i + 1).trim();
      if (!name || !token) continue;
      const hash = await tokenHash(token);
      const made = await run(env.DB, "insert or ignore into accounts (name, token_hash, owner_name) values (?, ?, ?)", name, hash, name);
      if (made) {
        const views = ["Everyone", "Friends", "Work"].map((n, k) =>
          env.DB.prepare("insert into views (id, account, pos, name, entries) values (?, ?, ?, ?, '[]')").bind(
            "v" + b64url(crypto.getRandomValues(new Uint8Array(9))),
            name,
            k + 1,
            n,
          ),
        );
        await env.DB.batch(views);
      } else {
        await run(env.DB, "update accounts set token_hash = ? where name = ?", hash, name);
      }
    }
  })().catch((e) => {
    setupDone = null;
    throw e;
  });
  return setupDone;
}
