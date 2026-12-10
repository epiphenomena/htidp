// Level 3 with a store: policy (30 §2.1), the inbox and the conversation (30 §3 to §8; 12 §12), the
// contact form (31), and notices by push and by the event stream (32).
//
// A Worker holds nothing between requests, so a notice is a row in `notices` that every open event
// stream of the account polls for (decision 181), and a push is a job like any other.

import type { Body, Fields } from "./body.ts";
import { HttpError, readFields } from "./body.ts";
import type { Res as ResT } from "./html.ts";
import { Res } from "./html.ts";
import type { Policy } from "./inbox.ts";
import { nextDigest, zoneKnown } from "./digest.ts";
import * as I from "./inbox.ts";
import type { H } from "./jobs.ts";
import { enqueue, kick, refetchPeer } from "./jobs.ts";
import { fieldError, ownerKeys, peerKeys, signer } from "./keyed.ts";
import * as K from "./keys.ts";
import { U, digestTimes, policyWith, sideUrl, viewOptions, viewPolicy } from "./model.ts";
import { fetchable, jsonOf, safeFetch } from "./net.ts";
import type { AccountRow, ConnRow, FormRow, JobRow, MessageRow, PushRow, RequestRow, ViewRow } from "./store.ts";
import { all, one, run } from "./store.ts";
import { clock, newId, newSecret, now, sha256 } from "./util.ts";
import * as W from "./webpush.ts";

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
export const DELIVERY_GIVE_UP = 7 * DAY; // 30 §8
export const SIGNAL_GIVE_UP = 60_000; // 40 §6
const FIRST_GAP = 5000;
const MOST_GAP = HOUR;
export const MOST_PUSHES = 20;
export const MOST_REQUESTS = 500;
const NOTES_PER_HOUR = 3; // 31 §6: from one client address
const NOTES_PER_DAY = 50; // for one form
export const POST_MEMBERS = ["id", "kind", "urgency", "sealed", "file", "text", "fields", "retracts"];
const NOTICE_KEEP = HOUR;

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => v !== null && typeof v === "object" && !Array.isArray(v);
const nowSec = () => clock() / 1000;

export const F_FORM_SEND: Fields = {
  name: { type: "text", required: true, max: 80, caption: "Your name" },
  tel: { type: "text", max: 32, caption: "Phone", inputType: "tel" },
  email: { type: "text", max: 254, caption: "Email", inputType: "email" },
  message: { type: "text", required: true, max: 2000, caption: "Message", textarea: true },
};
export const F_FORM_UPDATE: Fields = { on: { type: "boolean" }, renew: { type: "boolean" } };
export const F_PUSH_ADD: Fields = {
  endpoint: { type: "url", required: true, max: 2048 },
  p256dh: { type: "text", required: true, max: 87 },
  auth: { type: "text", required: true, max: 22 },
  name: { type: "text", max: 40 },
};

/** A field's value, or a 422 naming every field that is wrong. */
export function fieldsOf(body: Body, fields: Fields): Obj {
  const { values, errors } = readFields(body, fields);
  if (errors.length) {
    const detail = errors.length === 1 ? `Field ${errors[0].field}: ${errors[0].detail}.` : `${errors.length} fields were rejected.`;
    throw new HttpError(422, detail, { errors });
  }
  return values;
}

function hex(b: Uint8Array): string {
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

// ---- policy (30 §2.1; 12 §5 and §7) ----

export async function policyInForce(h: H, c: ConnRow): Promise<Policy> {
  if (c.policy) return policyWith(c, null);
  return viewPolicy(await one<ViewRow>(h.db, "select * from views where id = ?", c.view));
}

/** 30 §2: the owner has a key set and the host holds one from the peer. */
export async function keyedConn(h: H, c: ConnRow): Promise<boolean> {
  return (await ownerKeys(h, c.account)) !== null && (await peerKeys(c)) !== null;
}

export const shownWith = (c: ConnRow, p: Policy): boolean =>
  c.state === "active" && !c.one_sided && !c.forwarded && p["may-send"];

export async function inboxShown(h: H, c: ConnRow): Promise<boolean> {
  return shownWith(c, await policyInForce(h, c));
}

/** What a side's ETag must follow and its body does not show: the policy. Empty for the default
 *  policy, so a side's tag is as it was before level 3 until the owner changes one. */
export async function level3Marker(p: Policy): Promise<string> {
  if (I.sameBody(p, I.DEFAULT_POLICY)) return "";
  return hex(await sha256(I.sortedJson(p))).slice(0, 20);
}

export async function setViewPolicy(h: H, v: ViewRow, got: Obj): Promise<void> {
  const next = I.policyChange(viewPolicy(v), got);
  if (typeof next === "string") throw fieldError(next, "not among the options");
  await run(h.db, "update views set policy = ? where id = ?", JSON.stringify(next), v.id);
}

/** The own policy `policy` would set, as stored, or null to use the view's; 422 for a value not
 *  among the options. Checked before the 409 of an action not shown (00 §7). */
export async function connPolicyFrom(h: H, c: ConnRow, got: Obj): Promise<string | null> {
  if (got["use-view"]) return null;
  const next = I.policyChange(await policyInForce(h, c), got);
  if (typeof next === "string") throw fieldError(next, "not among the options");
  return JSON.stringify(next);
}

export async function setConnPolicy(h: H, c: ConnRow, value: string | null): Promise<void> {
  await run(h.db, "update connections set policy = ? where id = ?", value, c.id);
}

// ---- the inbox on my side (30 §3 and §5) ----

export const inboxUrl = (base: string, c: ConnRow) => `${sideUrl(base, c)}/inbox`;

async function ownerDevices(h: H, account: string): Promise<Set<string>> {
  const ks = await ownerKeys(h, account);
  return deviceKids(ks);
}

function deviceKids(ks: K.KeySet | null): Set<string> {
  const devices = (ks?.payload as { devices?: { kid: string }[] } | undefined)?.devices ?? [];
  return new Set(devices.map((d) => d.kid));
}

/** A page's send form starts with a fresh id, so a person need not make one up. JSON leaves it out. */
function withId(fields: Fields): Fields {
  return fields.id ? { ...fields, id: { ...fields.id, prefill: newSecret() } } : fields;
}

export async function inboxRes(h: H, c: ConnRow): Promise<ResT> {
  const url = inboxUrl(h.base, c);
  const fields = withId(I.sendFields(await policyInForce(h, c), await keyedConn(h, c)));
  return new Res("inbox", {}, { self: url, connection: sideUrl(h.base, c) }, { send: { href: url, fields, button: "Send" } }, "Send a message");
}

/** The members of a post: from a JSON body as sent, or from a form read by the fields. */
export function postOf(body: Body, fields: Fields): Obj {
  if (body.kind === "json") {
    const out: Obj = {};
    for (const k of POST_MEMBERS) if (k in body.obj) out[k] = body.obj[k];
    return out;
  }
  const got = fieldsOf(body, fields);
  const out: Obj = {};
  for (const [k, v] of Object.entries(got)) {
    if (v === "" || v === null || v === undefined || (Array.isArray(v) && v.length === 0)) continue;
    out[k] = v;
  }
  return out;
}

function refuse(r: I.Refusal): never {
  const [status, name, why] = r;
  if (status === 422) throw fieldError(name, why);
  throw new HttpError(status, why);
}

/** 30 §5, from 422 on: stores the message, or finds it already stored. */
export async function takeMessage(h: H, c: ConnRow, post: Obj): Promise<void> {
  const p = await policyInForce(h, c);
  const refused = I.checkInbox({ kinds: p.kinds, urgency: p.urgency, keyed: await keyedConn(h, c) }, post, await ownerDevices(h, c.account));
  if (refused) refuse(refused);
  const held = await messageOf(h, c, post.id as string);
  if (held) {
    if (held.direction === "in" && I.sameBody(await fullBody(h, held), post)) return;
    throw new HttpError(409, "A message with this id is already held, with another body.");
  }
  const m = await storeMessage(h, c, post, "in");
  await messageCame(h, c, m);
}

export const messageOf = (h: H, c: ConnRow, id: string) =>
  one<MessageRow>(h.db, "select * from messages where conn = ? and id = ?", c.id, id);

export async function fileOf(h: H, m: MessageRow): Promise<unknown> {
  if (!m.has_file) return null;
  const r = await one<{ file: string }>(h.db, "select file from message_files where conn = ? and id = ?", m.conn, m.id);
  return r ? JSON.parse(r.file) : null;
}

async function fullBody(h: H, m: MessageRow): Promise<Obj> {
  const body = JSON.parse(m.body) as Obj;
  if (m.has_file) body.file = await fileOf(h, m);
  return body;
}

/** One statement takes the next seq, so two posts at once cannot take the same one. Every value
 *  is a bound parameter: D1 refuses a statement over 100,000 bytes, not a value of 1.5 MB. */
async function storeMessage(h: H, c: ConnRow, post: Obj, direction: "in" | "out"): Promise<MessageRow> {
  const body: Obj = {};
  for (const [k, v] of Object.entries(post)) if (k !== "file") body[k] = v;
  const hasFile = "file" in post && post.file !== undefined;
  const stmts = [
    h.db
      .prepare(
        `insert into messages (account, conn, seq, id, direction, kind, urgency, at, body, has_file, delivery, reason)
         select ?, ?, coalesce(max(seq), 0) + 1, ?, ?, ?, ?, ?, ?, ?, ?, null from messages where conn = ?`,
      )
      .bind(c.account, c.id, post.id, direction, post.kind, post.urgency, clock(), JSON.stringify(body), hasFile ? 1 : 0,
        direction === "out" ? "sent" : null, c.id),
  ];
  if (hasFile) {
    stmts.push(h.db.prepare("insert or replace into message_files (conn, id, file) values (?, ?, ?)").bind(c.id, post.id, JSON.stringify(post.file)));
  }
  await h.db.batch(stmts);
  return (await messageOf(h, c, post.id as string))!;
}

// ---- the peer's inbox, as held (30 §3) ----

interface HeldInbox {
  url: string;
  href: string;
  etag: string | null;
  fields: Obj;
}

const heldInbox = (c: ConnRow): HeldInbox | null => (c.peer_inbox ? (JSON.parse(c.peer_inbox) as HeldInbox) : null);

async function saveInbox(h: H, c: ConnRow, v: HeldInbox | null): Promise<void> {
  c.peer_inbox = v ? JSON.stringify(v) : null;
  await run(h.db, "update connections set peer_inbox = ? where id = ?", c.peer_inbox, c.id);
}

export async function fetchInbox(h: H, c: ConnRow, href: string | null): Promise<void> {
  const held = heldInbox(c);
  if (!href) {
    if (held) await saveInbox(h, c, null);
    return;
  }
  const etag = held && held.url === href ? held.etag : null;
  const f = await safeFetch(h.net, href, { etag, signer: await signer(h, c.account) });
  if (!f || f.status === 304) return; // a failed fetch keeps what was held
  if (f.status === 404 || f.status === 410) return saveInbox(h, c, null);
  const o = f.status === 200 ? jsonOf(f) : null;
  const send = isObj(o) && isObj(o.actions) ? o.actions.send : null;
  if (!(o && o.type === "inbox" && isObj(send) && typeof send.href === "string" && isObj(send.fields))) return;
  const keys = await peerKeys(c);
  // 30 §3: an unsigned inbox is a failed fetch once their key set lists a card host key
  if (keys && keys.lists(K.CARD, nowSec()) && !(await K.checkResponse(f.headers, 200, f.raw, f.finalUrl, keys, nowSec()))) return;
  if (fetchable(send.href, h.dev)) return;
  await saveInbox(h, c, { url: href, href: send.href, etag: f.headers.get("etag"), fields: send.fields });
}

/** After a 304 of their side: their inbox may still have changed, since its fields follow whether
 *  their host holds my key set (30 §3). */
export async function inboxAgain(h: H, c: ConnRow): Promise<void> {
  const held = heldInbox(c);
  if (held) await fetchInbox(h, c, held.url);
}

// ---- the conversation (12 §12) ----

export function messageRes(ob: string, c: ConnRow, m: MessageRow): ResT {
  const url = `${U.messages(ob, c.id)}/${m.id}`;
  const body = JSON.parse(m.body) as Obj;
  const members: Obj = { id: m.id, seq: m.seq, direction: m.direction, kind: m.kind, urgency: m.urgency, at: now(m.at) };
  if (m.direction === "out") {
    members.delivery = m.delivery;
    if (m.delivery === "failed") members.reason = m.reason;
  }
  for (const k of ["sealed", "text", "fields", "retracts"]) if (k in body) members[k] = body[k];
  const links: Record<string, string> = { self: url, connection: U.conn(ob, c.id) };
  if (m.has_file) links.file = `${url}/file`;
  return new Res("owner-message", members, links, {}, `Message ${m.seq}`);
}

/** 12 §12: the fields of `send`, the held inbox's, or null when not shown. */
export function sendFieldsOf(c: ConnRow): Fields | null {
  const held = heldInbox(c);
  if (!held || c.state !== "active" || c.one_sided || c.forwarded || !c.peer) return null;
  return held.fields as unknown as Fields;
}

/** Fields as another host wrote them, ready for readFields and for a page. */
function asFields(raw: Obj): Fields {
  const out: Fields = {};
  for (const [name, f] of Object.entries(raw)) {
    if (!isObj(f)) continue;
    const type = ["text", "url", "json", "boolean", "integer", "list"].includes(f.type as string) ? (f.type as Fields[string]["type"]) : "text";
    const field: Fields[string] = { type };
    if (f.required === true) field.required = true;
    if (typeof f.max === "number") field.max = f.max;
    if (Array.isArray(f.options)) {
      field.options = f.options.filter(isObj).map((o) => ({ value: String(o.value), label: String(o.label ?? o.value) }));
    }
    if (name === "text") field.textarea = true;
    out[name] = field;
  }
  return out;
}

export async function messagesRes(h: H, ob: string, c: ConnRow, before: number | null, after: number | null): Promise<ResT> {
  let rows: MessageRow[];
  let query = "";
  if (after !== null) {
    rows = await all<MessageRow>(h.db, "select * from messages where conn = ? and seq > ? order by seq limit ?", c.id, after, I.PAGE);
    query = `?after=${after}`;
  } else {
    if (before !== null) {
      rows = await all<MessageRow>(h.db, "select * from messages where conn = ? and seq < ? order by seq desc limit ?", c.id, before, I.PAGE);
      query = `?before=${before}`;
    } else {
      rows = await all<MessageRow>(h.db, "select * from messages where conn = ? order by seq desc limit ?", c.id, I.PAGE);
    }
    rows.reverse();
  }
  const url = U.messages(ob, c.id);
  const links: Record<string, string> = { self: url + query, connection: U.conn(ob, c.id) };
  const anyPast = async (op: "<" | ">", seq: number) => !!(await one(h.db, `select seq from messages where conn = ? and seq ${op} ? limit 1`, c.id, seq));
  let newest = true;
  if (rows.length) {
    const first = rows[0].seq;
    const last = rows[rows.length - 1].seq;
    if (await anyPast("<", first)) links.earlier = `${url}?before=${first}`;
    if (await anyPast(">", last)) {
      links.later = `${url}?after=${last}`;
      newest = false;
    }
  } else if (before !== null || after !== null) {
    newest = after !== null && !(await anyPast(">", after));
  }
  const actions: ResT["actions"] = {};
  const fields = sendFieldsOf(c);
  if (newest && fields) actions.send = { href: `${url}/send`, fields: withId(asFields(fields as unknown as Obj)), button: "Send" };
  return new Res("owner-messages", { messages: rows.map((m) => messageRes(ob, c, m)) }, links, actions, "Messages");
}

/** The members of an owner's send, from JSON as sent or from a form read by the held fields. */
export function ownerPostOf(body: Body, c: ConnRow): Obj {
  const fields = sendFieldsOf(c);
  if (!fields) throw new HttpError(409, "Their host takes no messages from you now.");
  return postOf(body, asFields(fields as unknown as Obj));
}

/** 12 §12, send: [200 or 201, the message]. */
export async function ownerSend(h: H, c: ConnRow, post: Obj): Promise<[number, MessageRow]> {
  const fields = sendFieldsOf(c);
  if (!fields) throw new HttpError(409, "Their host takes no messages from you now.");
  const refused = I.check(I.policyOfFields(fields as unknown as Obj), post, deviceKids(await peerKeys(c)));
  if (refused) refuse(refused);
  const held = await messageOf(h, c, post.id as string);
  if (held) {
    if (held.direction === "out" && I.sameBody(await fullBody(h, held), post)) return [200, held];
    throw new HttpError(409, "A message with this id is already held, with another body.");
  }
  const m = await storeMessage(h, c, post, "out");
  if (m.kind !== "signal") {
    // As before level 4: a new message sets off a try of the one ahead of it at once. A signal
    // keeps its own lane's schedule of tries (40 §6).
    await run(h.db, "update messages set next_try = null where conn = ? and direction = 'out' and delivery = 'sent' and kind != 'signal'", c.id);
  }
  await notice(h, c.account, messageNotice(c, m, "hold"));
  await queueDeliver(h, c.id);
  return [201, m];
}

async function queueDeliver(h: H, conn: string): Promise<void> {
  await enqueue(h, conn, "deliver", "", clock());
  kick(h, conn, "deliver", "", [0]);
}

async function setDelivery(h: H, c: ConnRow, m: MessageRow, delivery: string, reason: string | null = null): Promise<void> {
  await run(h.db, "update messages set delivery = ?, reason = ? where conn = ? and seq = ?", delivery, reason, m.conn, m.seq);
  m.delivery = delivery;
  m.reason = reason;
  await notice(h, c.account, messageNotice(c, m, "hold"));
}

/** 30 §8: when the connection ends, every message still sent is failed, 410. */
export async function endMessages(h: H, c: ConnRow): Promise<void> {
  const sent = await all<MessageRow>(h.db, "select * from messages where conn = ? and direction = 'out' and delivery = 'sent' order by seq", c.id);
  for (const m of sent) await setDelivery(h, c, m, "failed", "410");
  await run(h.db, "delete from jobs where conn = ? and kind = 'deliver'", c.id);
}

export async function forgetMessages(h: H, conn: string): Promise<void> {
  await h.db.batch([
    h.db.prepare("delete from messages where conn = ?").bind(conn),
    h.db.prepare("delete from message_files where conn = ?").bind(conn),
  ]);
}

type Lane = "signal" | "other";
const LANES: Lane[] = ["signal", "other"];
const laneWhere = (lane: Lane) => (lane === "signal" ? "kind = 'signal'" : "kind != 'signal'");

const firstSent = (h: H, conn: string, lane: Lane) =>
  one<MessageRow>(
    h.db,
    `select * from messages where conn = ? and direction = 'out' and delivery = 'sent' and ${laneWhere(lane)} order by seq limit 1`,
    conn,
  );

/**
 * 30 §8 and 40 §6: post each message still sent, in seq order, in two lanes. Signals go one at a
 * time and are tried for 60 seconds; every other kind goes one at a time and is tried for 7 days.
 * Neither lane waits on the other (decision 221). Each message keeps its own tries and next try.
 */
export async function runDeliver(h: H, j: JobRow): Promise<void> {
  const wake: number[] = [];
  for (const lane of LANES) {
    const when = await deliverLane(h, j.conn, lane);
    if (when === "gone") return;
    if (when !== null) wake.push(when);
  }
  if (wake.length) {
    await run(h.db, "update jobs set due = ? where conn = ? and kind = 'deliver' and action = ''", Math.min(...wake), j.conn);
    return;
  }
  await run(h.db, "delete from jobs where conn = ? and kind = 'deliver'", j.conn);
  // A send stored while this ran would otherwise wait with no job.
  for (const lane of LANES) {
    const m = await firstSent(h, j.conn, lane);
    if (m && (m.next_try === null || m.next_try <= clock())) return queueDeliver(h, j.conn);
  }
}

/** Post the lane's messages until one must wait: the time it waits for, null, or "gone". */
async function deliverLane(h: H, conn: string, lane: Lane): Promise<number | null | "gone"> {
  const giveUp = lane === "signal" ? SIGNAL_GIVE_UP : DELIVERY_GIVE_UP;
  for (;;) {
    const c = await one<ConnRow>(h.db, "select * from connections where id = ?", conn);
    if (!c) {
      await run(h.db, "delete from jobs where conn = ?", conn);
      return "gone";
    }
    if (c.state === "ended") {
      await endMessages(h, c);
      return "gone";
    }
    const m = await firstSent(h, c.id, lane);
    if (!m) return null;
    if (clock() - m.at >= giveUp) {
      await setDelivery(h, c, m, "failed", "timeout");
      continue;
    }
    if (m.next_try !== null && m.next_try > clock()) return m.next_try;
    const [status, wait] = await postMessage(h, c, m);
    if (status !== null && status >= 200 && status < 300) {
      await setDelivery(h, c, m, "delivered");
      continue;
    }
    if (status === null || status === 401 || status === 429 || status >= 500) {
      const gap = wait ?? Math.min(FIRST_GAP * 2 ** m.tries, MOST_GAP);
      // Never past the give-up time, so that a signal is failed at 60 seconds, not later.
      const when = Math.min(clock() + gap, m.at + giveUp);
      await run(h.db, "update messages set tries = ?, next_try = ? where conn = ? and seq = ?", m.tries + 1, when, m.conn, m.seq);
      return when;
    }
    await setDelivery(h, c, m, "failed", String(status));
    await refetchPeer(h, c);
  }
}

/** One try: [the peer's status, or null for no answer; the wait it asked for, in ms]. */
async function postMessage(h: H, c: ConnRow, m: MessageRow): Promise<[number | null, number | null]> {
  const body = JSON.stringify(await fullBody(h, m));
  for (const again of [false, true]) {
    const href = heldInbox(c)?.href;
    if (!href) return [404, null];
    const f = await safeFetch(h.net, href, { method: "POST", body, signer: await signer(h, c.account) });
    if (!f) return [null, null];
    if (f.status === 401 && !again) {
      await refetchPeer(h, c); // 20 §9.3: their keys, or ours reached them late
      c = (await one<ConnRow>(h.db, "select * from connections where id = ?", c.id)) ?? c;
      continue;
    }
    if (f.status === 429) {
      const after = (f.headers.get("retry-after") ?? "").trim();
      return [429, /^\d+$/.test(after) ? Math.min(Number(after) * 1000, MOST_GAP) : null];
    }
    return [f.status, null];
  }
  return [401, null];
}

// ---- notices (32 §2 and §4) ----

export const messageNotice = (c: ConnRow, m: MessageRow, urgency: string): Obj => ({
  type: "notice", connection: c.id, urgency, seq: m.seq, kind: m.kind, at: now(),
});

/** Every open event stream of the account reads it from here (decision 181). */
export async function notice(h: H, account: string, n: Obj): Promise<void> {
  const at = clock();
  await h.db.batch([
    h.db.prepare("insert into notices (account, body, at) values (?, ?, ?)").bind(account, JSON.stringify(n), at),
    h.db.prepare("delete from notices where at < ?").bind(at - NOTICE_KEEP),
  ]);
}

async function messageCame(h: H, c: ConnRow, m: MessageRow): Promise<void> {
  const n = messageNotice(c, m, m.urgency);
  await notice(h, c.account, n);
  if (m.urgency === "interrupt") await queuePush(h, c.account, n);
  else if (m.urgency === "digest") {
    const a = (await accountRow(h, c.account))!;
    const next = a.next_digest ?? nextDigest(digestTimes(a), a.zone ?? "UTC", clock());
    await run(h.db, "update accounts set digest_count = digest_count + 1, next_digest = ? where name = ?", next, c.account);
  }
}

export interface StreamOpts {
  waitMs: number;
  pollMs?: number;
  keepMs?: number;
}

/** 32 §4: the notices from now on, as server-sent events, for up to `waitMs` (a long poll). */
export function eventStream(h: H, account: string, o: StreamOpts): ReadableStream {
  const { readable, writable } = new TransformStream();
  const w = writable.getWriter();
  const enc = new TextEncoder();
  const poll = o.pollMs ?? 500;
  const keep = o.keepMs ?? 15000;
  const work = (async () => {
    const end = clock() + o.waitMs;
    try {
      const top = await one<{ n: number | null }>(h.db, "select max(id) as n from notices where account = ?", account);
      let last = top?.n ?? 0;
      await w.write(enc.encode("retry: 1000\n: open\n\n"));
      let quiet = clock();
      while (clock() < end) {
        await new Promise((r) => setTimeout(r, Math.min(poll, Math.max(0, end - clock()))));
        const rows = await all<{ id: number; body: string }>(h.db, "select id, body from notices where account = ? and id > ? order by id", account, last);
        for (const r of rows) {
          last = r.id;
          await w.write(enc.encode(`event: notice\ndata: ${r.body}\n\n`));
          quiet = clock();
        }
        if (clock() - quiet >= keep) {
          await w.write(enc.encode(": still here\n\n"));
          quiet = clock();
        }
      }
      await w.close();
    } catch {
      try {
        await w.abort();
      } catch {
        // the reader has gone
      }
    }
  })();
  h.later(work);
  return readable;
}

// ---- push (32 §1 and §2.1) ----

const PUSH_CONN = (account: string) => `push:${account}`;

export async function queuePush(h: H, account: string, n: Obj, pushId: string | null = null, attempt = 0, due: number | null = null): Promise<void> {
  if (pushId === null && !(await one(h.db, "select id from pushes where account = ? limit 1", account))) return;
  const action = newId("j");
  const when = due ?? clock();
  await enqueue(h, PUSH_CONN(account), "push", action, when, null, JSON.stringify({ notice: n, push: pushId, attempt }));
  if (due === null) kick(h, PUSH_CONN(account), "push", action, [0]);
}

export async function runPush(h: H, j: JobRow): Promise<void> {
  const account = j.conn.slice(PUSH_CONN("").length);
  const data = JSON.parse(j.body) as { notice: Obj; push: string | null; attempt: number };
  try {
    let rows = await all<PushRow>(h.db, "select * from pushes where account = ? order by added, rowid", account);
    if (data.push) rows = rows.filter((r) => r.id === data.push);
    const body = new TextEncoder().encode(JSON.stringify(data.notice));
    const vapid = await vapidKey(h);
    const sub = h.vapidSub ?? "mailto:operator@htidp.invalid";
    for (const r of rows) {
      let status: number | null;
      try {
        if (fetchable(r.endpoint, h.dev)) continue;
        const sealed = await W.encrypt(body, K.unb64u(r.p256dh), K.unb64u(r.auth));
        const ttl = data.notice.kind === "signal" ? W.SIGNAL_TTL : W.TTL; // 32 §2.1: a call is over before a day is
        const headers = await W.headers(vapid, r.endpoint, data.notice.urgency as string, sub, undefined, ttl);
        status = await postBytes(r.endpoint, sealed, headers);
      } catch {
        continue;
      }
      if (status === 404 || status === 410) {
        await run(h.db, "delete from pushes where account = ? and id = ?", account, r.id);
      } else if ((status === null || status === 429 || status >= 500) && data.attempt === 0) {
        await queuePush(h, account, data.notice, r.id, 1, clock() + 10_000);
      }
    }
  } finally {
    await run(h.db, "delete from jobs where id = ?", j.id);
  }
}

/** A push: bytes as they are, no redirect followed, only the status kept. */
async function postBytes(url: string, body: Uint8Array, headers: Record<string, string>): Promise<number | null> {
  try {
    const res = await fetch(url, {
      method: "POST", body: body as Uint8Array<ArrayBuffer>, redirect: "manual", signal: AbortSignal.timeout(10000),
      headers: { "User-Agent": "htidp-ts/1 (Cloudflare Workers)", ...headers },
    });
    await res.body?.cancel();
    return res.status;
  } catch {
    return null;
  }
}

/** The host's VAPID key (RFC 8292), a private JWK, made on first use. */
export async function vapidKey(h: H): Promise<JsonWebKey> {
  let row = await one<{ value: string }>(h.db, "select value from host_values where name = 'vapid'");
  if (!row) {
    const { jwk } = await W.newKeyPair();
    await run(h.db, "insert or ignore into host_values (name, value) values ('vapid', ?)", JSON.stringify(jwk));
    row = (await one<{ value: string }>(h.db, "select value from host_values where name = 'vapid'"))!;
  }
  return JSON.parse(row.value) as JsonWebKey;
}

export function pushRes(ob: string, p: PushRow): ResT {
  const url = U.push(ob, p.id);
  const members: Obj = { id: p.id };
  if (p.name) members.name = p.name;
  members.endpoint = p.endpoint;
  members.added = now(p.added);
  return new Res("owner-push", members, { self: url }, { remove: { href: `${url}/remove`, fields: {} } }, p.name || p.id);
}

export async function pushesRes(h: H, ob: string, account: string): Promise<ResT> {
  const rows = await all<PushRow>(h.db, "select * from pushes where account = ? order by added, rowid", account);
  const vapid = K.b64u(W.publicOf(await vapidKey(h)));
  return new Res(
    "owner-pushes",
    { vapid, pushes: rows.map((p) => pushRes(ob, p)) },
    { self: U.pushes(ob), owner: U.owner(ob) },
    { add: { href: `${U.pushes(ob)}/add`, fields: F_PUSH_ADD } },
    "Devices for notifications",
  );
}

export const pushOf = (h: H, account: string, id: string) =>
  one<PushRow>(h.db, "select * from pushes where account = ? and id = ?", account, id);

function bytesOr(s: unknown): Uint8Array {
  try {
    return K.unb64u(s);
  } catch {
    return new Uint8Array(0);
  }
}

export async function addPush(h: H, account: string, got: Obj): Promise<PushRow> {
  const endpoint = got.endpoint as string;
  if (!(endpoint.startsWith("https://") || h.dev) || fetchable(endpoint, h.dev)) throw fieldError("endpoint", "an https URL this host may fetch");
  if (!(await W.pointOk(bytesOr(got.p256dh)))) throw fieldError("p256dh", "not a point on P-256");
  if (bytesOr(got.auth).length !== 16) throw fieldError("auth", "not 16 bytes");
  const held = await one<{ id: string }>(h.db, "select id from pushes where account = ? and endpoint = ?", account, endpoint);
  if (held) await run(h.db, "delete from pushes where account = ? and id = ?", account, held.id);
  else {
    const n = await one<{ n: number }>(h.db, "select count(*) as n from pushes where account = ?", account);
    if ((n?.n ?? 0) >= MOST_PUSHES) throw new HttpError(409, `At most ${MOST_PUSHES} push subscriptions. Remove one first.`);
  }
  const id = newId("p");
  await run(
    h.db,
    "insert into pushes (account, id, name, endpoint, p256dh, auth, added) values (?, ?, ?, ?, ?, ?, ?)",
    account, id, (got.name as string | undefined) || null, endpoint, got.p256dh, got.auth, clock(),
  );
  return (await pushOf(h, account, id))!;
}

// ---- digest times (32 §3) ----

export const accountRow = (h: H, account: string) => one<AccountRow>(h.db, "select * from accounts where name = ?", account);

export { nextDigest, zoneKnown };

export async function setDigest(h: H, a: AccountRow, got: Obj): Promise<void> {
  let times = digestTimes(a);
  let zone = a.zone ?? "UTC";
  if ("digest-times" in got && got["digest-times"] !== undefined) {
    const t = got["digest-times"] as string[];
    if (!t.length) throw fieldError("digest-times", "at least one time");
    if (t.length > 4) throw fieldError("digest-times", "at most 4 times");
    times = [...new Set(t)].sort();
  }
  if (got.zone) {
    if (!zoneKnown(got.zone as string)) throw fieldError("zone", "not a time zone this host knows");
    zone = got.zone as string;
  }
  await run(
    h.db,
    "update accounts set digest_times = ?, zone = ?, next_digest = ? where name = ?",
    JSON.stringify(times), zone, nextDigest(times, zone, clock()), a.name,
  );
}

export async function runDigests(h: H): Promise<number> {
  const at = clock();
  let done = 0;
  for (const a of await all<AccountRow>(h.db, "select * from accounts where next_digest is not null and next_digest <= ?", at)) {
    const next = nextDigest(digestTimes(a), a.zone ?? "UTC", at);
    const count = a.digest_count ?? 0;
    // only the run that clears the count sends it
    const took = await run(
      h.db,
      "update accounts set digest_count = 0, next_digest = ? where name = ? and next_digest = ? and digest_count = ?",
      count ? next : null, a.name, a.next_digest, count,
    );
    if (took && count) {
      const n = { type: "notice", urgency: "digest", count, at: now(at) };
      await notice(h, a.name, n);
      await queuePush(h, a.name, n);
      done++;
    }
  }
  return done;
}

// ---- the contact form (31) ----

export const formUrl = (base: string, secret: string) => `${base}/f/${secret}`;

export async function formRow(h: H, account: string): Promise<FormRow> {
  return (await one<FormRow>(h.db, "select * from contact_forms where account = ?", account)) ?? { account, secret: null, is_on: 0 };
}

export async function ownerFormRes(h: H, ob: string, account: string): Promise<ResT> {
  const row = await formRow(h, account);
  const members: Obj = { on: !!row.is_on };
  if (row.is_on && row.secret) members.url = formUrl(h.base, row.secret);
  const fields: Fields = { on: { ...F_FORM_UPDATE.on, current: row.is_on ? "true" : "" }, renew: F_FORM_UPDATE.renew };
  return new Res(
    "owner-contact-form",
    members,
    { self: U.contactForm(ob), owner: U.owner(ob), requests: U.requests(ob) },
    { update: { href: `${U.contactForm(ob)}/update`, fields } },
    "Contact form",
  );
}

export async function updateForm(h: H, account: string, got: Obj): Promise<void> {
  const row = await formRow(h, account);
  const isOn = "on" in got && got.on !== undefined ? !!got.on : !!row.is_on;
  let secret = row.secret;
  if (got.renew && secret) {
    await run(h.db, "insert or ignore into dead_secrets (secret) values (?)", secret);
    await run(h.db, "delete from form_hits where form = ?", secret);
    secret = null;
  }
  if (secret === null && (isOn || got.renew)) secret = newSecret();
  await run(h.db, "insert or replace into contact_forms (account, secret, is_on) values (?, ?, ?)", account, secret, isOn ? 1 : 0);
}

/** 404 while off or unknown; 410 once renewed (31 §2). */
export async function formBySecret(h: H, secret: string): Promise<FormRow> {
  const row = await one<FormRow>(h.db, "select * from contact_forms where secret = ?", secret);
  if (!row) {
    if (await one(h.db, "select secret from dead_secrets where secret = ?", secret)) throw new HttpError(410, "This form has a new address now.");
    throw new HttpError(404, "Nothing here.");
  }
  if (!row.is_on) throw new HttpError(404, "Nothing here.");
  return row;
}

const ownerName = async (h: H, account: string) => (await accountRow(h, account))?.owner_name ?? account;

export async function formRes(h: H, row: FormRow): Promise<ResT> {
  const url = formUrl(h.base, row.secret!);
  const name = await ownerName(h, row.account);
  return new Res("contact-form", { name }, { self: url }, { send: { href: `${url}/send`, fields: F_FORM_SEND, button: "Send" } }, name);
}

export async function formSentRes(h: H, row: FormRow): Promise<ResT> {
  const url = formUrl(h.base, row.secret!);
  return new Res("contact-sent", { name: await ownerName(h, row.account) }, { self: `${url}/sent`, form: url }, {}, "Sent");
}

async function who(client: string, secret: string): Promise<string> {
  return hex(await sha256(`${client} ${secret}`));
}

/** 31 §6: 429 past 3 notes an hour from one address or 50 a day for the form, or while 500
 *  requests are held. */
export async function formLimit(h: H, row: FormRow, client: string): Promise<void> {
  const at = clock();
  const secret = row.secret!;
  await run(h.db, "delete from form_hits where at <= ?", at - DAY);
  const hour = await all<{ at: number }>(h.db, "select at from form_hits where form = ? and who = ? and at > ? order by at", secret, await who(client, secret), at - HOUR);
  if (hour.length >= NOTES_PER_HOUR) {
    const wait = Math.floor((hour[0].at + HOUR - at) / 1000) + 1;
    throw new HttpError(429, "Too many notes from here. Try later.", {}, { "Retry-After": String(wait) });
  }
  const day = await all<{ at: number }>(h.db, "select at from form_hits where form = ? order by at", secret);
  if (day.length >= NOTES_PER_DAY) {
    const wait = Math.floor((day[0].at + DAY - at) / 1000) + 1;
    throw new HttpError(429, "This form has taken all it takes today.", {}, { "Retry-After": String(wait) });
  }
  const held = await one<{ n: number }>(h.db, "select count(*) as n from requests where account = ?", row.account);
  if ((held?.n ?? 0) >= MOST_REQUESTS) throw new HttpError(429, "This form is full.", {}, { "Retry-After": "3600" });
}

export async function takeNote(h: H, row: FormRow, client: string, got: Obj): Promise<void> {
  if (!got.tel && !got.email) throw fieldError("tel", "a phone number or an email address");
  if (got.email && !(got.email as string).includes("@")) throw fieldError("email", "must contain @");
  const at = clock();
  const account = row.account;
  await h.db.batch([
    h.db.prepare("insert into form_hits (form, who, at) values (?, ?, ?)").bind(row.secret, await who(client, row.secret!), at),
    h.db
      .prepare("insert into requests (account, id, name, tel, email, message, received) values (?, ?, ?, ?, ?, ?, ?)")
      .bind(account, newId("r"), got.name, (got.tel as string) || null, (got.email as string) || null, got.message, at),
  ]);
  const n = await one<{ n: number }>(h.db, "select count(*) as n from requests where account = ?", account);
  await notice(h, account, { type: "notice", urgency: "hold", requests: n?.n ?? 0, at: now(at) });
}

export const requestOf = (h: H, account: string, id: string) =>
  one<RequestRow>(h.db, "select * from requests where account = ? and id = ?", account, id);

export function requestRes(ob: string, r: RequestRow, views: ViewRow[]): ResT {
  const url = U.request(ob, r.id);
  const members: Obj = { id: r.id, name: r.name };
  if (r.tel) members.tel = r.tel;
  if (r.email) members.email = r.email;
  members.message = r.message;
  members.received = now(r.received);
  return new Res(
    "owner-request",
    members,
    { self: url, requests: U.requests(ob) },
    {
      invite: { href: `${url}/invite`, fields: { view: { type: "text", required: true, options: viewOptions(views) } } },
      delete: { href: `${url}/delete`, fields: {} },
    },
    r.name,
  );
}

export async function requestsRes(h: H, ob: string, account: string): Promise<ResT> {
  const rows = await all<RequestRow>(h.db, "select * from requests where account = ? order by received desc, rowid desc", account);
  const items = rows.map((r) => new Res("owner-request-summary", { id: r.id, name: r.name, received: now(r.received) }, { self: U.request(ob, r.id) }, {}, r.name));
  return new Res("owner-requests", { requests: items }, { self: U.requests(ob), owner: U.owner(ob), "contact-form": U.contactForm(ob) }, {}, "Requests");
}

export const deleteRequest = (h: H, r: RequestRow) => run(h.db, "delete from requests where account = ? and id = ?", r.account, r.id);
