// Level 2 on the host: the owner's key set and host key, the peer's key set as held, signed
// requests and responses, `verify`, and vouches (20 and 21; 12, sections 7, 9 and 10).
//
// The crypto is in keys.ts. Everything here is async, because WebCrypto is; the model builders
// stay sync and take what is worked out here as arguments.

import type { Body, Fields } from "./body.ts";
import { HttpError } from "./body.ts";
import { Res } from "./html.ts";
import type { H } from "./jobs.ts";
import { notifyChanged } from "./jobs.ts";
import * as K from "./keys.ts";
import type { KeySet } from "./keys.ts";
import { fetchInbox } from "./messaging.ts";
import { Refused } from "./keys.ts";
import { U, viewOptions } from "./model.ts";
import type { Fetched, Signer } from "./net.ts";
import { jsonOf, safeFetch } from "./net.ts";
import type { ConnRow, KeysRow, VouchRow, ViewRow } from "./store.ts";
import { all, one, run, viewsOf } from "./store.ts";
import { clock } from "./util.ts";

export const VERIFIED: [string, string][] = [
  ["no", "Not verified"],
  ["safety-number", "Safety numbers match"],
  ["in-person", "Met in person"],
];
export const VERIFIED_VALUES = new Set(VERIFIED.map(([v]) => v));
export const MOST_VOUCHES = 8;
const REFETCH_GAP = 60_000; // 20 section 9.2: at most once a minute for one connection
export const UNAUTHORIZED: Record<string, string> = {
  "WWW-Authenticate": "Signature",
  "Accept-Signature": 'htidp=("@method" "@target-uri" "content-digest");keyid',
};

export const F_PUBLISH: Fields = {
  jws: { type: "text", required: true, max: K.MAX_JWS, textarea: true },
  "new-root": { type: "boolean" },
};

const nowSec = () => clock() / 1000;

export function fieldError(field: string, detail: string): HttpError {
  return new HttpError(422, `Field ${field}: ${detail}.`, { errors: [{ field, detail }] });
}

/** A key set this host already checked by 20 section 7.3, read again from its JWS. */
export async function keyset(jws: unknown): Promise<KeySet | null> {
  if (typeof jws !== "string" || !jws) return null;
  try {
    return await K.readKeySet(jws);
  } catch {
    return null;
  }
}

export function linkHref(o: Record<string, unknown> | null, name: string): string | null {
  const links = o?.links;
  if (!links || typeof links !== "object") return null;
  const l = (links as Record<string, unknown>)[name];
  const href = l && typeof l === "object" ? (l as Record<string, unknown>).href : undefined;
  return typeof href === "string" ? href : null;
}

function toHex(b: Uint8Array): string {
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}

// ---- the owner's key set and this account's host key (12 §9; 20 §6) ----

export async function ownerKeys(h: H, account: string): Promise<KeySet | null> {
  const r = await one<{ jws: string | null }>(h.db, "select jws from account_keys where account = ?", account);
  return keyset(r?.jws);
}

/** The account's host key, made on first need. */
export async function hostRow(h: H, account: string): Promise<KeysRow> {
  const r = await one<KeysRow>(h.db, "select * from account_keys where account = ?", account);
  if (r) return r;
  const { seed, key } = await K.newKeyPair();
  await run(h.db, "insert or ignore into account_keys (account, seed, key, jws) values (?, ?, ?, null)", account, toHex(seed), K.b64u(key));
  return (await one<KeysRow>(h.db, "select * from account_keys where account = ?", account))!;
}

const kids = new Map<string, string>();
async function kidOfRow(r: KeysRow): Promise<string> {
  let kid = kids.get(r.key);
  if (!kid) {
    kid = await K.kidOf(K.unb64u(r.key));
    kids.set(r.key, kid);
  }
  return kid;
}

const cryptoKeys = new Map<string, CryptoKey>();
async function privateOf(r: KeysRow): Promise<CryptoKey> {
  let k = cryptoKeys.get(r.seed);
  if (!k) {
    k = await K.signingKey(K.hex(r.seed));
    if (cryptoKeys.size > 256) cryptoKeys.clear();
    cryptoKeys.set(r.seed, k);
  }
  return k;
}

export async function hostKid(h: H, account: string): Promise<string> {
  return kidOfRow(await hostRow(h, account));
}

/** The host key, when the owner's current key set lists it for `may` (20 §6). */
async function signingKey(h: H, account: string, may: string): Promise<{ key: CryptoKey; kid: string } | null> {
  const ks = await ownerKeys(h, account);
  if (!ks) return null;
  const r = await hostRow(h, account);
  const kid = await kidOfRow(r);
  if (!ks.hostKey(kid, may, nowSec())) return null;
  return { key: await privateOf(r), kid };
}

/** What signs this account's requests to peers (20 §9.1), or null when nothing may. */
export async function signer(h: H, account: string): Promise<Signer | null> {
  const k = await signingKey(h, account, K.PEER_REQUESTS);
  if (!k) return null;
  return (method, url, body) => K.signRequest(k.key, k.kid, method, url, body, Math.floor(nowSec()));
}

/** 20 §9.4: what signs a 200 JSON answer of a side, keys or vouches resource at `url`. */
export function responseSigner(h: H, account: string, url: string) {
  return async (body: Uint8Array): Promise<Record<string, string>> => {
    const k = await signingKey(h, account, K.CARD);
    if (!k) return {};
    return K.signResponse(k.key, k.kid, 200, body, url, Math.floor(nowSec()));
  };
}

export async function ownerKeysRes(h: H, ob: string, account: string): Promise<Res> {
  const url = U.keys(ob);
  const members: Record<string, unknown> = {};
  const ks = await ownerKeys(h, account);
  if (ks) Object.assign(members, { jws: ks.jws, seq: ks.seq, "root-kid": ks.rootKid });
  const r = await hostRow(h, account);
  members["host-key"] = r.key;
  members["host-kid"] = await kidOfRow(r);
  return new Res("owner-keys", members, { self: url, owner: U.owner(ob) }, { publish: { href: `${url}/publish`, fields: F_PUBLISH } }, "Keys");
}

/** 12, publish. */
export async function publish(h: H, account: string, v: Record<string, unknown>): Promise<void> {
  let ks: KeySet;
  try {
    ks = await K.readKeySet(v.jws);
  } catch (e) {
    if (e instanceof Refused) throw fieldError("jws", `the key set fails 20, section 7.3: ${e.reason}`);
    throw e;
  }
  const held = await ownerKeys(h, account);
  if (held) {
    if (held.rootText !== ks.rootText) {
      if (!v["new-root"]) throw fieldError("jws", "another root; send new-root true to replace the root");
    } else if (ks.seq <= held.seq) {
      throw fieldError("jws", `seq must be higher than ${held.seq}`);
    }
  }
  if (!ks.hostKey(await hostKid(h, account), K.PEER_REQUESTS, nowSec())) {
    throw fieldError("jws", "hosts must list host-key with peer-requests and an until still to come");
  }
  await hostRow(h, account);
  await run(h.db, "update account_keys set jws = ? where account = ?", ks.jws, account);
}

// ---- what a side shows of keys and vouches (20 §8.1; 21 §5.1) ----

/** An account's key set and vouches, read once for every side it serves. */
export interface Level2 {
  keys: KeySet | null;
  vouches: VouchRow[];
}

export async function level2(h: H, account: string): Promise<Level2> {
  const keys = await ownerKeys(h, account);
  const vouches = keys ? await vouchesOf(h, account) : [];
  return { keys, vouches };
}

export const vouchesOf = (h: H, account: string) =>
  all<VouchRow>(h.db, "select * from vouches where account = ? order by pos, id", account);

/** The chains a view shows: in the view, for the current root, not yet run out. */
export async function shownVouches(l2: Level2, view: string | null): Promise<string[][]> {
  if (!l2.keys || view === null) return [];
  const out: string[][] = [];
  for (const v of l2.vouches) {
    if (!(JSON.parse(v.views) as string[]).includes(view)) continue;
    const chain = JSON.parse(v.chain) as string[];
    try {
      const facts = await K.vouchShape(chain, l2.keys.rootKid);
      if (K.seconds(facts.until) > nowSec()) out.push(chain);
    } catch (e) {
      if (!(e instanceof Refused)) throw e; // it names a root the owner has since replaced
    }
  }
  return out;
}

export async function sideLinks(l2: Level2, view: string, url: string): Promise<Record<string, string>> {
  const links: Record<string, string> = {};
  if (l2.keys) links.keys = `${url}/keys`;
  if ((await shownVouches(l2, view)).length) links.vouches = `${url}/vouches`;
  return links;
}

/** What a side's body may not show but its ETag must follow: the key set and vouches. */
export async function sideMarker(l2: Level2, view: string): Promise<string> {
  if (!l2.keys) return "";
  const core = JSON.stringify({ keys: l2.keys.jws, vouches: await shownVouches(l2, view) });
  return toHex(await K.sha256(new TextEncoder().encode(core))).slice(0, 20);
}

export function sideKeysRes(l2: Level2, url: string): Res {
  return new Res("keys", { jws: l2.keys!.jws }, { self: `${url}/keys` }, {}, "Key set");
}

export async function sideVouchesRes(l2: Level2, view: string, url: string): Promise<Res> {
  const flat = (await shownVouches(l2, view)).flat();
  return new Res("vouches", { vouches: flat.slice(0, 24) }, { self: `${url}/vouches` }, {}, "Vouches");
}

// ---- the peer's key set, as held (20 §8.3) ----

interface PeerKeys {
  jws?: string;
  conflict?: string;
  offered?: string;
  href?: string;
  etag?: string | null;
  vouches?: string[];
  "vouches-href"?: string;
  "vouches-etag"?: string | null;
}

export const pkOf = (c: ConnRow): PeerKeys => (c.peer_keys ? (JSON.parse(c.peer_keys) as PeerKeys) : {});
export const peerKeys = (c: ConnRow) => keyset(pkOf(c).jws);

async function savePk(h: H, c: ConnRow, pk: PeerKeys, verified?: string): Promise<void> {
  c.peer_keys = JSON.stringify(pk);
  if (verified !== undefined) {
    c.verified = verified;
    await run(h.db, "update connections set peer_keys = ?, verified = ? where id = ?", c.peer_keys, verified, c.id);
  } else {
    await run(h.db, "update connections set peer_keys = ? where id = ?", c.peer_keys, c.id);
  }
}

async function saveFetched(h: H, c: ConnRow): Promise<void> {
  c.keys_fetched = clock();
  await run(h.db, "update connections set keys_fetched = ? where id = ?", c.keys_fetched, c.id);
}

export async function hold(h: H, c: ConnRow, ks: KeySet): Promise<string> {
  const before = c.peer_keys ?? "{}";
  const pk = pkOf(c);
  const held = await keyset(pk.jws);
  const outcome = K.seqOutcome(held, ks);
  let verified: string | undefined;
  if (outcome === "accept") {
    pk.jws = ks.jws;
    delete pk.conflict;
    if (!held) verified = "no";
  } else if (outcome === "conflict") {
    pk.conflict = ks.jws;
  } else if (outcome === "new-root") {
    const offered = await keyset(pk.offered);
    if (!offered || offered.rootText !== ks.rootText || ks.seq > offered.seq) pk.offered = ks.jws;
  }
  if (JSON.stringify(pk) !== before || verified !== undefined) await savePk(h, c, pk, verified);
  return outcome;
}

export async function theirsKeys(c: ConnRow): Promise<Record<string, unknown> | null> {
  const pk = pkOf(c);
  const held = await keyset(pk.jws);
  if (!held) return null;
  const out: Record<string, unknown> = { jws: held.jws, seq: held.seq, "root-kid": held.rootKid };
  if (pk.conflict) out.conflict = pk.conflict;
  if (pk.offered) out.offered = pk.offered;
  return out;
}

/**
 * GET a peer's keys resource and hold what it serves (20 §8.1 and §9.4). The outcome of 8.3,
 * "same" for a 304, or null when nothing could be read.
 */
export async function fetchKeys(h: H, c: ConnRow, href: string | null | undefined): Promise<string | null> {
  if (!href) return null;
  const pk = pkOf(c);
  const etag = pk.href === href && pk.jws ? (pk.etag ?? null) : null;
  const f = await safeFetch(h.net, href, { etag, signer: await signer(h, c.account) });
  if (!f) return null;
  await saveFetched(h, c);
  if (f.status === 304) return "same";
  const o = f.status === 200 ? jsonOf(f) : null;
  if (!o || o.type !== "keys" || typeof o.jws !== "string") return null;
  let ks: KeySet;
  try {
    ks = await K.readKeySet(o.jws);
  } catch {
    return null;
  }
  // Adopted only when signed by a card host key that this very key set lists.
  if (!(await K.checkResponse(f.headers, 200, f.raw, f.finalUrl, ks, nowSec()))) return null;
  const first = !pk.jws;
  const outcome = await hold(h, c, ks);
  await savePk(h, c, { ...pkOf(c), href, etag: f.headers.get("etag") });
  // The inbox's send offer may turn sealed: tell the peer (30 §3, decision 224).
  if (first && outcome === "accept") await notifyChanged(h, c.account, c.id);
  return outcome;
}

/**
 * 20 §9.4: once the held key set lists a card host key, an unsigned 200 of their side is a failed
 * fetch. A signature by a key the held set does not know may mean a new host key, so their keys
 * are read once more (a key set proves itself) and the check repeated.
 */
export async function answerSigned(h: H, c: ConnRow, f: Fetched, o: Record<string, unknown> | null): Promise<boolean> {
  let held = await peerKeys(c);
  if (!held || !held.lists(K.CARD, nowSec())) return true;
  if (await K.checkResponse(f.headers, 200, f.raw, f.finalUrl, held, nowSec())) return true;
  if ((await fetchKeys(h, c, linkHref(o, "keys"))) === "accept") {
    held = await peerKeys(c);
    return !!held && K.checkResponse(f.headers, 200, f.raw, f.finalUrl, held, nowSec());
  }
  return false;
}

/** 20 §8.1: read `keys` after any 200 of the side; then `vouches` (decision 123). */
export async function afterSide200(h: H, c: ConnRow, o: Record<string, unknown> | null): Promise<void> {
  const href = linkHref(o, "keys");
  if (href) await fetchKeys(h, c, href);
  await fetchVouches(h, c, linkHref(o, "vouches"));
  await fetchInbox(h, c, linkHref(o, "inbox")); // 30 §3, after the keys its check needs
}

const VOUCH_SHAPE = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{86}$/;

/**
 * Decision 123: hold their side's flat list of vouches for the owner's client, which checks every
 * chain itself (21 §5.2). Only once a key set is held; cleared when the side has no `vouches`
 * link. The host checks the shape of the list, not the chains.
 */
export async function fetchVouches(h: H, c: ConnRow, href: string | null | undefined): Promise<void> {
  let pk = pkOf(c);
  const held = await keyset(pk.jws);
  if (!held) return;
  if (!href) {
    if (pk.vouches || pk["vouches-href"] || pk["vouches-etag"]) {
      delete pk.vouches;
      delete pk["vouches-href"];
      delete pk["vouches-etag"];
      await savePk(h, c, pk);
    }
    return;
  }
  const etag = pk["vouches-href"] === href ? (pk["vouches-etag"] ?? null) : null;
  const f = await safeFetch(h.net, href, { etag, signer: await signer(h, c.account) });
  if (!f || f.status === 304) return;
  const o = f.status === 200 ? jsonOf(f) : null;
  if (!o || o.type !== "vouches" || !Array.isArray(o.vouches)) return;
  const flat = o.vouches as unknown[];
  if (flat.length > 24 || !flat.every((v) => typeof v === "string" && v.length <= 2048 && VOUCH_SHAPE.test(v))) return;
  if (held.lists(K.CARD, nowSec()) && !(await K.checkResponse(f.headers, 200, f.raw, f.finalUrl, held, nowSec()))) return;
  pk = { ...pkOf(c), "vouches-href": href, "vouches-etag": f.headers.get("etag") };
  if (flat.length) pk.vouches = flat as string[];
  else delete pk.vouches;
  await savePk(h, c, pk);
}

export async function theirsVouches(c: ConnRow): Promise<string[] | null> {
  const pk = pkOf(c);
  if (!(await keyset(pk.jws))) return null;
  return pk.vouches?.length ? pk.vouches : null;
}

// ---- checking signed requests (20 §8.2, §9.2 and §9.3) ----

/** 20 §8.2, steps 1 to 3: the key set a connect carries, checked against its signature. */
export async function connectKeys(body: Body, uri: string, headers: Headers, raw: Uint8Array): Promise<KeySet | null> {
  let value: unknown;
  if (body.kind === "form") {
    const got = body.params.find(([k]) => k === "keys")?.[1];
    try {
      value = got !== undefined ? JSON.parse(got) : undefined;
    } catch {
      value = undefined; // not JSON: the field check says so, after the 410 and in its turn
    }
  } else if (body.kind === "json") {
    value = body.obj.keys;
  }
  if (typeof value !== "string") return null;
  let ks: KeySet;
  try {
    ks = await K.readKeySet(value);
  } catch (e) {
    if (e instanceof Refused) throw fieldError("keys", `the key set fails 20, section 7.3: ${e.reason}`);
    throw e;
  }
  const why = await K.checkRequest(headers, "POST", uri, raw, nowSec(), ks);
  if (why) throw new HttpError(401, `Sign connect with a host key of this key set (${why}).`, {}, UNAUTHORIZED);
  return ks;
}

/** 20 §9.3: 401 for an unsigned changed, end or moved, once both sides are keyed. */
export async function checkSigned(
  h: H, c: ConnRow, method: string, uri: string, headers: Headers, raw: Uint8Array, movedTo: string | null,
): Promise<void> {
  if (!(await ownerKeys(h, c.account))) return;
  const held = await peerKeys(c);
  if (!held) return;
  let why = await K.checkRequest(headers, method, uri, raw, nowSec(), held);
  if (why === "keyid") {
    const fresh = await keysAgain(h, c, movedTo);
    if (fresh) why = await K.checkRequest(headers, method, uri, raw, nowSec(), fresh);
  }
  if (why) throw new HttpError(401, `Sign this request with your host key (${why}).`, {}, UNAUTHORIZED);
}

/**
 * An unknown keyid: read the peer's keys again (20 §9.2). For moved, from the new side, and only
 * a key set with outcome accept or same counts.
 */
async function keysAgain(h: H, c: ConnRow, movedTo: string | null): Promise<KeySet | null> {
  const sign = await signer(h, c.account);
  if (movedTo) {
    const f = await safeFetch(h.net, movedTo, { signer: sign });
    const o = f && f.status === 200 ? jsonOf(f) : null;
    const outcome = await fetchKeys(h, c, linkHref(o, "keys"));
    return outcome === "accept" || outcome === "same" ? peerKeys(c) : null;
  }
  if (c.keys_fetched !== null && clock() - c.keys_fetched < REFETCH_GAP) return null;
  let href: string | null = c.theirs_actions ? ((JSON.parse(c.theirs_actions) as Record<string, string>).keys ?? null) : null;
  if (!href) {
    const f = c.peer ? await safeFetch(h.net, c.peer, { signer: sign }) : null;
    if (!f) {
      await saveFetched(h, c);
      return null;
    }
    href = linkHref(f.status === 200 ? jsonOf(f) : null, "keys");
  }
  if ((await fetchKeys(h, c, href)) === null) {
    await saveFetched(h, c);
    return null;
  }
  return peerKeys(c);
}

// ---- verify and the safety number (12 §7; 20 §10) ----

export async function verifyFields(c: ConnRow): Promise<Fields> {
  const pk = pkOf(c);
  const held = await keyset(pk.jws);
  const ks = held ? [held.rootKid] : [];
  const offered = await keyset(pk.offered);
  if (offered && !ks.includes(offered.rootKid)) ks.push(offered.rootKid);
  return {
    verified: {
      type: "text",
      required: true,
      options: VERIFIED.map(([value, label]) => ({ value, label })),
      current: c.verified || "no",
    },
    "root-kid": { type: "text", required: true, options: ks.map((k) => ({ value: k, label: k })) },
  };
}

export async function verify(h: H, c: ConnRow, v: Record<string, unknown>): Promise<void> {
  const pk = pkOf(c);
  const held = await keyset(pk.jws);
  const offered = await keyset(pk.offered);
  if (held && v["root-kid"] === held.rootKid) {
    await run(h.db, "update connections set verified = ? where id = ?", v.verified, c.id);
  } else if (offered && v["root-kid"] === offered.rootKid) {
    pk.jws = offered.jws;
    delete pk.offered;
    delete pk.conflict;
    await savePk(h, c, pk, v.verified as string);
  } else {
    throw fieldError("root-kid", "not the root held or offered");
  }
}

export async function safetyNumberOf(h: H, c: ConnRow): Promise<string | null> {
  const mine = await ownerKeys(h, c.account);
  const theirs = await peerKeys(c);
  if (!mine || !theirs) return null;
  return K.safetyNumber(mine.root, theirs.root);
}

/** What the owner's connection resource shows of level 2 (12 §7), worked out ahead. */
export interface ConnLevel2 {
  keys: Record<string, unknown>;
  vouches: string[] | null;
  verified: string;
  safety: string | null;
  verify: Fields;
}

export async function connLevel2(h: H, c: ConnRow): Promise<ConnLevel2 | null> {
  const keys = await theirsKeys(c);
  if (!keys) return null;
  return {
    keys, vouches: await theirsVouches(c), verified: c.verified || "no", safety: await safetyNumberOf(h, c),
    verify: await verifyFields(c),
  };
}

// ---- vouches (12 §10) ----

/** org, role and until of a chain whose shape was checked when it was added. */
async function vouchFacts(v: VouchRow): Promise<{ org: string; role: string; until: string }> {
  const f = await K.vouchShape(JSON.parse(v.chain), null);
  return { org: f.org, role: f.role, until: f.until };
}

const viewsField = (views: ViewRow[]): Fields[string] => ({ type: "list", options: viewOptions(views), caption: "Shown in" });

export async function vouchSummary(ob: string, v: VouchRow): Promise<Res> {
  const facts = await vouchFacts(v);
  return new Res("owner-vouch-summary", { id: v.id, ...facts }, { self: U.vouch(ob, v.id) }, {}, `${facts.org}: ${facts.role}`);
}

export async function vouchRes(ob: string, v: VouchRow, views: ViewRow[]): Promise<Res> {
  const url = U.vouch(ob, v.id);
  const facts = await vouchFacts(v);
  const chosen = new Set(JSON.parse(v.views) as string[]);
  const field = { ...viewsField(views), current: [...chosen] };
  return new Res(
    "owner-vouch",
    { id: v.id, ...facts, chain: JSON.parse(v.chain), views: views.map((w) => w.id).filter((id) => chosen.has(id)) },
    { self: url },
    { update: { href: `${url}/update`, fields: { views: field } }, remove: { href: `${url}/remove`, fields: {} } },
    `${facts.org}: ${facts.role}`,
  );
}

export function vouchAddFields(views: ViewRow[]): Fields {
  return { chain: { type: "json", required: true, max: 8192 }, views: viewsField(views) };
}

export async function vouchesRes(h: H, ob: string, account: string): Promise<Res> {
  const url = U.vouches(ob);
  const views = await viewsOf(h.db, account);
  const items = await Promise.all((await vouchesOf(h, account)).map((v) => vouchSummary(ob, v)));
  return new Res(
    "owner-vouches",
    { vouches: items },
    { self: url, owner: U.owner(ob) },
    { add: { href: `${url}/add`, fields: vouchAddFields(views) } },
    "Vouches",
  );
}

export async function addVouch(h: H, account: string, v: Record<string, unknown>): Promise<VouchRow> {
  const ks = await ownerKeys(h, account);
  if (!ks) throw new HttpError(409, "Publish a key set first: a vouch names your root.");
  const held = await vouchesOf(h, account);
  if (held.length >= MOST_VOUCHES) throw new HttpError(409, `You hold ${MOST_VOUCHES} vouches, the most there may be. Remove one first.`);
  try {
    await K.vouchShape(v.chain, ks.rootKid);
  } catch (e) {
    if (e instanceof Refused) throw fieldError("chain", `the chain fails 21, section 4.3: ${e.reason}`);
    throw e;
  }
  const row: VouchRow = {
    account,
    id: newVouchId(),
    pos: Math.max(0, ...held.map((x) => x.pos)) + 1,
    chain: JSON.stringify(v.chain),
    views: JSON.stringify((v.views as string[] | undefined) ?? []),
  };
  await run(h.db, "insert into vouches (account, id, pos, chain, views) values (?, ?, ?, ?, ?)", row.account, row.id, row.pos, row.chain, row.views);
  return row;
}

export function newVouchId(): string {
  const b = crypto.getRandomValues(new Uint8Array(9));
  return "vo" + K.b64u(b);
}

export const vouchOf = (h: H, account: string, id: string) =>
  one<VouchRow>(h.db, "select * from vouches where account = ? and id = ?", account, id);
