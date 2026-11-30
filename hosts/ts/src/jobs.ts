// Work done after an answer: the check of 10 §3 step 5, fetches of the peer (10 §5), and the
// posts of changed, end and moved (10 §5.1, §6, §7).
//
// Each job is a row in `jobs`, one per (connection, kind, action), with the time it is due. The
// cron trigger runs what is due; a request that makes work also runs the first try at once, inside
// ctx.waitUntil, so nothing waits for the next minute. A job is claimed by moving its due time a
// minute on (a lease), so the cron and a waitUntil never run the same try twice.

import type { Json } from "./card.ts";
import { cardError } from "./card.ts";
import type { Level2 } from "./keyed.ts";
import { afterSide200, answerSigned, fetchKeys, level2, peerKeys, sideMarker, signer } from "./keyed.ts";
import { endMessages, fetchInbox, inboxAgain, level3Marker, runDeliver, runPush } from "./messaging.ts";
import { policyWith, sideCard, sideKey, sideUrl } from "./model.ts";
import type { NetCtx } from "./net.ts";
import { jsonOf, maxAgeOf, safeFetch } from "./net.ts";
import type { ConnRow, JobRow, ViewRow } from "./store.ts";
import { all, entriesOf, list, one, run } from "./store.ts";
import { clock, cpSlice, peerDigest, sleep } from "./util.ts";

export interface H {
  db: D1Database;
  base: string;
  dev: boolean;
  net: NetCtx;
  later(p: Promise<unknown>): void;
  /** The VAPID subject (RFC 8292): a mailto: or https: URL for push services to reach the operator. */
  vapidSub?: string;
}

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

export const CHECK_FOR = DAY;

const getConn = (h: H, id: string) => one<ConnRow>(h.db, "select * from connections where id = ?", id);

/** The digests a peer may show for this side: its URL now and every URL it had (10 §5). */
export async function ownDigests(h: H, c: ConnRow): Promise<string[]> {
  return Promise.all([sideUrl(h.base, c), ...list(c.was)].map(peerDigest));
}

export async function enqueue(h: H, conn: string, kind: string, action: string, due: number, until: number | null = null, body = "{}"): Promise<void> {
  await run(
    h.db,
    `insert into jobs (conn, kind, action, body, due, tries, until) values (?, ?, ?, ?, ?, 0, ?)
     on conflict (conn, kind, action) do update set due = min(jobs.due, excluded.due), body = excluded.body,
       until = coalesce(excluded.until, jobs.until)`,
    conn,
    kind,
    action,
    body,
    due,
    until,
  );
}

async function reschedule(h: H, conn: string, kind: string, action: string, gap: (tries: number) => number): Promise<void> {
  const j = await one<JobRow>(h.db, "select * from jobs where conn = ? and kind = ? and action = ?", conn, kind, action);
  const tries = (j?.tries ?? 0) + 1;
  const due = clock() + gap(tries);
  await run(
    h.db,
    `insert into jobs (conn, kind, action, due, tries) values (?, ?, ?, ?, ?)
     on conflict (conn, kind, action) do update set due = excluded.due, tries = excluded.tries`,
    conn,
    kind,
    action,
    due,
    tries,
  );
}

const dropJob = (h: H, conn: string, kind: string, action = "") =>
  run(h.db, "delete from jobs where conn = ? and kind = ? and action = ?", conn, kind, action);

const checkGap = (t: number) => Math.min(5000 * 3 ** (t - 1), HOUR);
const fetchGap = (t: number) => Math.min(MIN * 2 ** (t - 1), DAY);
const movedGap = (t: number) => Math.min(MIN * 2 ** (t - 1), 6 * HOUR);
const endGap = (t: number) => (t === 1 ? 10 * MIN : 30 * MIN);

/** End my side (10 §6). With `post`, tell the peer. */
export async function endConn(h: H, c: ConnRow, post: boolean, theirsEnded = false): Promise<void> {
  await run(
    h.db,
    "update connections set state = 'ended', theirs_state = case when ? then 'ended' else theirs_state end where id = ?",
    theirsEnded ? 1 : 0,
    c.id,
  );
  await run(h.db, "delete from jobs where conn = ?", c.id);
  await endMessages(h, c); // 30 §8: what was still sent fails, 410
  if (c.peer_inbox) await fetchInbox(h, c, null);
  if (post && c.peer && !c.one_sided && !c.forwarded && c.state !== "ended") {
    await enqueue(h, c.id, "post", "end", clock(), clock() + HOUR);
    kick(h, c.id, "post", "end", [0]);
  }
}

export type Outcome = "ok" | "ended" | "failed";

/** The actions of a fetched side: name to href. */
function actionsOf(o: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {};
  const a = o.actions;
  if (a && typeof a === "object") {
    for (const [k, v] of Object.entries(a as Record<string, unknown>)) {
      const href = v && typeof v === "object" ? (v as Record<string, unknown>).href : undefined;
      if (typeof href === "string") out[k] = href;
    }
  }
  // 20 §9.2: where to read their keys again
  const keys = (o.links as Record<string, { href?: unknown }> | undefined)?.keys?.href;
  if (typeof keys === "string") out.keys = keys;
  return out;
}

/** What to store of a side that passed (10 §5, first row). */
export function copyOf(o: Record<string, unknown>, fallbackName: string) {
  const state = o.state === "active" ? "active" : "pending";
  const name = typeof o.name === "string" && o.name.trim() ? cpSlice(o.name.trim(), 80) : fallbackName;
  let card: string | null = null;
  if (state === "active" && o.card !== undefined && !cardError(o.card as Json, false)) card = JSON.stringify(o.card);
  return { state, name, card, actions: JSON.stringify(actionsOf(o)) };
}

/**
 * Fetch the peer's side and apply what it says: the check of 10 §3 step 5 until it has passed,
 * then the table of 10 §5. Schedules the next try or the next refresh.
 */
export async function fetchPeer(h: H, c: ConnRow, refresh = false): Promise<Outcome> {
  if (!c.peer || c.one_sided || c.forwarded || c.state === "ended") return "failed";
  const kind = c.checked ? "fetch" : "check";
  const f = await safeFetch(h.net, c.peer, { etag: c.checked ? c.theirs_etag : null, signer: await signer(h, c.account) });
  const at = clock();
  const fail = async (): Promise<Outcome> => {
    if (!c.checked) {
      if (c.check_until !== null && at >= c.check_until) {
        await endConn(h, c, false);
        return "ended";
      }
      await reschedule(h, c.id, "check", "", checkGap);
    } else {
      await reschedule(h, c.id, "fetch", "", fetchGap);
    }
    return "failed";
  };
  if (!f) return fail();
  if (f.status === 410) {
    await endConn(h, c, false, true);
    return "ended";
  }
  if (f.status === 304 && c.checked && c.theirs_etag) {
    await run(h.db, "update connections set theirs_fetched = ? where id = ?", at, c.id);
    await setFetchDue(h, c.id, at + maxAgeOf(f.headers) * 1000);
    // 12, refresh: their side is as it was, but their key set may not be
    if (refresh && c.theirs_actions) await fetchKeys(h, c, (JSON.parse(c.theirs_actions) as Record<string, string>).keys);
    await inboxAgain(h, c); // 30 §3: its fields follow their key set's view of mine, which the side does not show
    return "ok";
  }
  const o = f.status === 200 ? jsonOf(f) : null;
  if (!o || o.type !== "connection" || typeof o.peer !== "string") return fail();
  if (!(await answerSigned(h, c, f, o))) return fail(); // 20 §9.4
  if (!(await ownDigests(h, c)).includes(o.peer)) {
    if (!c.checked) {
      await endConn(h, c, false);
      return "ended";
    }
    return fail();
  }
  const copy = copyOf(o, c.theirs_name);
  const peer = f.permanent ? f.finalUrl : c.peer;
  await run(
    h.db,
    `update connections set checked = 1, peer = ?, theirs_state = ?, theirs_name = ?, theirs_card = ?,
       theirs_fetched = ?, theirs_etag = ?, theirs_actions = ? where id = ?`,
    peer,
    copy.state,
    copy.name,
    copy.card,
    at,
    f.headers.get("etag"),
    copy.actions,
    c.id,
  );
  if (kind === "check") await dropJob(h, c.id, "check");
  await setFetchDue(h, c.id, at + maxAgeOf(f.headers) * 1000);
  c.theirs_actions = copy.actions;
  await afterSide200(h, c, o);
  if (peer !== c.peer) await notifyChanged(h, c.account, c.id);
  return "ok";
}

/** The next routine fetch of the peer, after a good one. */
export async function setFetchDue(h: H, conn: string, due: number): Promise<void> {
  await run(
    h.db,
    `insert into jobs (conn, kind, action, due, tries) values (?, 'fetch', '', ?, 0)
     on conflict (conn, kind, action) do update set due = excluded.due, tries = 0`,
    conn,
    due,
  );
}

/** The href of one of the peer's actions: from the last copy, or from a fresh GET. */
/** Read their side again, with its keys and inbox, after they refused a post. */
export const refetchPeer = (h: H, c: ConnRow) => peerHref(h, c, "changed", true);

async function peerHref(h: H, c: ConnRow, action: string, fresh: boolean): Promise<string | null> {
  if (!fresh && c.theirs_actions) {
    const known = (JSON.parse(c.theirs_actions) as Record<string, string>)[action];
    if (known) return known;
  }
  if (!c.peer) return null;
  const f = await safeFetch(h.net, c.peer, { signer: await signer(h, c.account) });
  const o = f && f.status === 200 ? jsonOf(f) : null;
  if (!o || o.type !== "connection") return null;
  const acts = actionsOf(o);
  c.theirs_actions = JSON.stringify(acts);
  await run(h.db, "update connections set theirs_actions = ? where id = ?", c.theirs_actions, c.id);
  await afterSide200(h, c, o);
  return acts[action] ?? null;
}

async function postJob(h: H, c: ConnRow, j: JobRow): Promise<void> {
  const done = () => dropJob(h, c.id, "post", j.action);
  if (!c.peer || c.one_sided || c.forwarded) return void (await done());
  if (j.action !== "end" && c.state === "ended") return void (await done());
  const expired = j.until !== null && clock() > j.until;
  let href = await peerHref(h, c, j.action, false);
  const sign = await signer(h, c.account);
  const send = async (u: string) => safeFetch(h.net, u, { method: "POST", body: j.body, signer: sign });
  let r = href ? await send(href) : null;
  // 401: they hold a key set and want this signed; read their side and keys again, then once more.
  if (r && (r.status === 401 || (r.status === 404 && j.action !== "end"))) {
    href = await peerHref(h, c, j.action, true);
    r = href ? await send(href) : null;
  }
  const status = r?.status ?? 0;
  if (j.action === "changed") return void (await done()); // no retry (10 §5.1)
  if (j.action === "end") {
    if ([204, 410, 404].includes(status) || j.tries + 1 >= 3 || expired) return void (await done());
    return reschedule(h, c.id, "post", "end", endGap);
  }
  // moved
  if (status === 204 || (status >= 200 && status < 300)) return void (await done());
  if (status === 410) {
    await endConn(h, c, false, true);
    return;
  }
  if (expired) return void (await done());
  await reschedule(h, c.id, "post", "moved", movedGap);
}

async function runJob(h: H, j: JobRow): Promise<void> {
  if (j.kind === "push") return runPush(h, j);
  if (j.kind === "deliver") return runDeliver(h, j);
  const c = await getConn(h, j.conn);
  if (!c) return void (await run(h.db, "delete from jobs where conn = ?", j.conn));
  if (j.kind === "post") return postJob(h, c, j);
  if (c.state === "ended" || c.forwarded || !c.peer || c.one_sided) return void (await dropJob(h, c.id, j.kind));
  if (j.kind === "check" && c.checked) return void (await dropJob(h, c.id, "check"));
  if (j.kind === "fetch" && !c.checked) return void (await dropJob(h, c.id, "fetch"));
  await fetchPeer(h, c);
}

async function claim(h: H, j: JobRow): Promise<boolean> {
  return (await run(h.db, "update jobs set due = ? where id = ? and due = ?", clock() + MIN, j.id, j.due)) === 1;
}

async function runClaimed(h: H, j: JobRow): Promise<void> {
  if (!(await claim(h, j))) return;
  try {
    await runJob(h, j);
  } catch (e) {
    console.log(`job ${j.kind} ${j.action} failed: ${e}`);
  }
}

/** Run every job that is due. Called by the cron trigger. */
export async function runDue(h: H): Promise<number> {
  const due = await all<JobRow>(h.db, "select * from jobs where due <= ? order by due limit 50", clock());
  await Promise.allSettled(due.map((j) => runClaimed(h, j)));
  return due.length;
}

/** Try one job soon, inside waitUntil: after each delay, if it is due. */
/** Run a job after each delay while it is still queued: when due, or at every delay with `force`. */
export function kick(h: H, conn: string, kind: string, action: string, delays: number[], force = false): void {
  h.later(
    (async () => {
      for (const d of delays) {
        if (d) await sleep(d);
        const j = await one<JobRow>(h.db, "select * from jobs where conn = ? and kind = ? and action = ?", conn, kind, action);
        if (!j) return;
        if (force || j.due <= clock()) await runClaimed(h, j);
      }
    })(),
  );
}

/** Post `changed` to the peer of every side whose card, state, name or peer changed (10 §5.1). */
export async function notifyChanged(h: H, account: string, onlyConn?: string): Promise<void> {
  const conns = await all<ConnRow>(
    h.db,
    `select * from connections where account = ? and state != 'ended' and forwarded is null and one_sided = 0
       and peer is not null and listed = 1` + (onlyConn ? " and id = ?" : ""),
    ...(onlyConn ? [account, onlyConn] : [account]),
  );
  if (!conns.length) return;
  const entries = await entriesOf(h.db, account);
  const views = new Map((await all<ViewRow>(h.db, "select * from views where account = ?", account)).map((v) => [v.id, v]));
  const stmts: D1PreparedStatement[] = [];
  const at = clock();
  const changed: string[] = [];
  const l2 = await level2(h, account);
  for (const c of conns) {
    const view = views.get(c.view) ?? null;
    const key = await sideKey(c, sideCard(c, entries, view), await shownMarker(l2, c, view));
    if (key === c.side_hash) continue;
    changed.push(c.id);
    stmts.push(h.db.prepare("update connections set side_hash = ? where id = ?").bind(key, c.id));
    stmts.push(
      h.db
        .prepare(
          `insert into jobs (conn, kind, action, body, due, tries, until) values (?, 'post', 'changed', '{}', ?, 0, ?)
           on conflict (conn, kind, action) do update set due = excluded.due, tries = 0`,
        )
        .bind(c.id, at, at + MIN),
    );
  }
  if (stmts.length) await h.db.batch(stmts);
  for (const id of changed) kick(h, id, "post", "changed", [0]);
}

/** The side key to store when a side is made, so that the first real change is noticed. */
export async function freshKey(h: H, c: ConnRow): Promise<string> {
  const entries = await entriesOf(h.db, c.account);
  const view = await one<ViewRow>(h.db, "select * from views where id = ?", c.view);
  return sideKey(c, sideCard(c, entries, view), await shownMarker(await level2(h, c.account), c, view));
}

/**
 * What the peer was last told about: the side's markers, and whether the connection is keyed, since
 * the inbox's send offer follows that (30 §3, decision 224). Not part of the side's ETag.
 */
async function shownMarker(l2: Level2, c: ConnRow, view: ViewRow | null): Promise<string> {
  const marker = await bothMarkers(await sideMarker(l2, c.view), c, view);
  return l2.keys && (await peerKeys(c)) ? marker + "keyed" : marker;
}

/** What a side's ETag and key follow beyond its body: level 2's marker, then the policy's. */
export async function bothMarkers(l2: string, c: ConnRow, view: ViewRow | null): Promise<string> {
  const l3 = await level3Marker(policyWith(c, view));
  return l3 ? `${l2}|${l3}` : l2;
}
