// One builder per resource type: the members, links and actions of 10 and 12, from rows.

import type { Fields, Option } from "./body.ts";
import type { Card } from "./card.ts";
import { ADR_PARTS, buildCard, chosenIds, firstHttpsPhoto, optionLabel, plainValue, summaryLine } from "./card.ts";
import type { Ctx } from "./html.ts";
import { Res } from "./html.ts";
import type { Policy } from "./inbox.ts";
import { cleanPolicy, policyFields } from "./inbox.ts";
import type { AccountRow, ConnRow, EntryRow, InviteRow, ViewRow } from "./store.ts";
import { cardOf, list, toEntry } from "./store.ts";
import { now, peerDigest } from "./util.ts";

export interface Urls {
  base: string;
}

/**
 * URLs. Owner URLs hang off an owner base, `<base>/u/<account>` (see ownerBase), so that one
 * account's URLs are not another's. Side and invite URLs hang off the host's base; given an
 * owner base, they strip the account part.
 */
export const ownerBase = (base: string, account: string) => `${base}/u/${encodeURIComponent(account)}`;
const root = (b: string) => b.replace(/\/u\/[^/]+$/, "");
export const U = {
  owner: (b: string) => b,
  card: (b: string) => `${b}/card`,
  entry: (b: string, id: string) => `${b}/card/${id}`,
  views: (b: string) => `${b}/views`,
  view: (b: string, id: string) => `${b}/views/${id}`,
  invites: (b: string) => `${b}/invites`,
  invite: (b: string, id: string) => `${b}/invites/${id}`,
  conns: (b: string) => `${b}/connections`,
  conn: (b: string, id: string) => `${b}/connections/${id}`,
  side: (b: string, secret: string) => `${root(b)}/c/${secret}`,
  pub: (b: string, secret: string) => `${root(b)}/i/${secret}`,
  keys: (b: string) => `${b}/keys`,
  vouches: (b: string) => `${b}/vouches`,
  vouch: (b: string, id: string) => `${b}/vouches/${id}`,
  messages: (b: string, id: string) => `${b}/connections/${id}/messages`,
  requests: (b: string) => `${b}/requests`,
  request: (b: string, id: string) => `${b}/requests/${id}`,
  contactForm: (b: string) => `${b}/contact-form`,
  pushes: (b: string) => `${b}/pushes`,
  push: (b: string, id: string) => `${b}/pushes/${id}`,
  events: (b: string) => `${b}/events`,
  iceServers: (b: string) => `${b}/ice-servers`,
  digest: (b: string) => `${b}/digest`,
};

// ---- policy (30 §2.1) ----

const parsedPolicy = (s: string | null | undefined): Partial<Policy> | null => (s ? (JSON.parse(s) as Partial<Policy>) : null);

export const viewPolicy = (v: ViewRow | null | undefined): Policy => cleanPolicy(parsedPolicy(v?.policy));

/** The policy in force: the connection's own, else its view's. */
export function policyWith(c: ConnRow, view: ViewRow | null | undefined): Policy {
  return c.policy ? cleanPolicy(parsedPolicy(c.policy)) : viewPolicy(view);
}

/** The policy fields with the current values ticked, for a page. */
/** `use-view` is never prefilled: a form sent as it stands would otherwise undo every change made
 *  in the other fields, since `use-view` ignores them (12 §7). */
export function policyFieldsFor(p: Policy, useView: boolean): Fields {
  const f = policyFields(useView);
  f["may-send"] = { ...f["may-send"], current: p["may-send"] ? "true" : "" };
  f.kinds = { ...f.kinds, current: p.kinds };
  f.urgency = { ...f.urgency, current: p.urgency };
  return f;
}

const DIGEST_HOURS = Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, "0")}:00`);
export const DEFAULT_DIGEST = ["18:00"];

export function digestTimes(a: AccountRow): string[] {
  const t = a.digest_times ? (JSON.parse(a.digest_times) as string[]) : [];
  return t.length ? t : DEFAULT_DIGEST;
}

export function digestFields(a: AccountRow | null = null): Fields {
  return {
    "digest-times": { type: "list", options: DIGEST_HOURS.map((h) => ({ value: h, label: h })), current: a ? digestTimes(a) : undefined },
    zone: { type: "text", max: 64, prefill: a ? (a.zone ?? "UTC") : undefined },
  };
}

export function ownerCtx(base: string, entries: EntryRow[] = []): Ctx {
  return {
    nav: { home: U.owner(base), card: U.card(base), views: U.views(base), invites: U.invites(base), connections: U.conns(base) },
    idLabels: new Map(entries.map((e) => [e.id, optionLabel(toEntry(e))])),
  };
}

export const entryOptions = (entries: EntryRow[]): Option[] => entries.map((e) => ({ value: e.id, label: optionLabel(toEntry(e)) }));
export const viewOptions = (views: ViewRow[]): Option[] => views.map((v) => ({ value: v.id, label: v.name }));

const ADR_FIELDS: Fields = Object.fromEntries(ADR_PARTS.map((p) => [p, { type: "text", max: 200 }]));

// ---- owner ----

export function ownerRes(base: string, a: AccountRow): Res {
  const o = U.owner(base);
  return new Res(
    "owner",
    { name: a.owner_name, "digest-times": digestTimes(a), zone: a.zone ?? "UTC" },
    {
      self: o, card: U.card(base), views: U.views(base), invites: U.invites(base), connections: U.conns(base),
      keys: U.keys(base), vouches: U.vouches(base), requests: U.requests(base), "contact-form": U.contactForm(base),
      pushes: U.pushes(base), events: U.events(base), "ice-servers": U.iceServers(base),
    },
    {
      update: { href: `${o}/update`, fields: { name: { type: "text", required: true, max: 80, prefill: a.owner_name } } },
      digest: { href: U.digest(base), fields: digestFields(a) },
      export: { href: `${o}/export`, fields: {} },
      import: { href: `${o}/import`, fields: { data: { type: "json", required: true, max: 4194304 } } },
    },
    a.owner_name,
  );
}

// ---- card and entries ----

/** The update fields of an entry or a note (12 §4, §7), filled in with what it holds. */
export function entryFields(property: string, value: string | Record<string, string>, label: string | null | undefined): Fields {
  let fields: Fields;
  if (property === "adr") {
    const v = value as Record<string, string>;
    fields = { label: { type: "text", max: 40, prefill: label ?? "" } };
    for (const p of ADR_PARTS) fields[p] = { ...ADR_FIELDS[p], prefill: v[p] ?? "" };
  } else {
    fields = {
      value: { type: "text", max: 1024, prefill: value as string, textarea: property === "note" },
      label: { type: "text", max: 40, prefill: label ?? "" },
    };
  }
  return fields;
}

export const ADD_ENTRY_FIELDS: Fields = {
  property: { type: "text", required: true, max: 64 },
  value: { type: "text", max: 1024 },
  label: { type: "text", max: 40 },
  ...ADR_FIELDS,
};

export function entryRes(base: string, r: EntryRow): Res {
  const e = toEntry(r);
  const self = U.entry(base, r.id);
  const fields = entryFields(r.property, e.value as string | Record<string, string>, r.label);
  return new Res(
    "owner-entry",
    { id: r.id, property: r.property, value: e.value, label: r.label ?? undefined },
    { self },
    { update: { href: `${self}/update`, fields }, remove: { href: `${self}/remove`, fields: {} } },
    optionLabel(e),
  );
}

export function cardRes(base: string, entries: EntryRow[]): Res {
  const c = U.card(base);
  return new Res(
    "owner-card",
    { entries: entries.map((e) => entryRes(base, e)) },
    { self: c, owner: U.owner(base) },
    {
      "add-entry": { href: `${c}/add-entry`, fields: ADD_ENTRY_FIELDS, groups: ADR_GROUP },
    },
    "Card",
  );
}

// ---- views ----

export function viewSummary(base: string, v: ViewRow): Res {
  return new Res("owner-view-summary", { id: v.id, name: v.name, entries: list(v.entries) }, { self: U.view(base, v.id) }, {}, v.name);
}

export function viewRes(base: string, v: ViewRow, entries: EntryRow[]): Res {
  const self = U.view(base, v.id);
  const p = viewPolicy(v);
  return new Res(
    "owner-view",
    { id: v.id, name: v.name, entries: list(v.entries), "may-send": p["may-send"], kinds: p.kinds, urgency: p.urgency },
    { self },
    {
      update: {
        href: `${self}/update`,
        fields: {
          name: { type: "text", max: 40, prefill: v.name },
          entries: { type: "list", options: entryOptions(entries), current: list(v.entries) },
        },
      },
      policy: { href: `${self}/policy`, fields: policyFieldsFor(p, false) },
      remove: { href: `${self}/remove`, fields: {} },
    },
    v.name,
  );
}

export function viewsRes(base: string, views: ViewRow[], entries: EntryRow[]): Res {
  const self = U.views(base);
  return new Res(
    "owner-views",
    { views: views.map((v) => viewSummary(base, v)) },
    { self, owner: U.owner(base) },
    {
      create: {
        href: `${self}/create`,
        fields: { name: { type: "text", required: true, max: 40 }, entries: { type: "list", options: entryOptions(entries) } },
      },
    },
    "Views",
  );
}

// ---- invites ----

export function inviteRes(base: string, i: InviteRow): Res {
  const self = U.invite(base, i.id);
  return new Res(
    "owner-invite",
    {
      id: i.id,
      url: U.pub(base, i.secret),
      name: i.name,
      note: i.note ?? undefined,
      view: i.view,
      review: !!i.review,
      "uses-left": i.uses_left,
      expires: now(i.expires),
      created: now(i.created),
    },
    { self },
    { revoke: { href: `${self}/revoke`, fields: {} } },
    `Invite as ${i.name}`,
  );
}

export function invitesRes(base: string, invites: InviteRow[], views: ViewRow[]): Res {
  const self = U.invites(base);
  return new Res(
    "owner-invites",
    { invites: invites.map((i) => inviteRes(base, i)) },
    { self, owner: U.owner(base) },
    {
      create: {
        href: `${self}/create`,
        fields: {
          view: { type: "text", required: true, options: viewOptions(views) },
          name: { type: "text", max: 80 },
          uses: { type: "integer", max: 1000 },
          expires: { type: "integer", max: 2592000, caption: "Expires after (seconds)" },
          note: { type: "text", max: 240 },
          review: { type: "boolean" },
        },
      },
    },
    "Invites",
  );
}

/** The card an invite shows (10, section 2.3). */
export function inviteCard(i: InviteRow, entries: EntryRow[], view: ViewRow | null): Card {
  if (i.review) return { type: ["h-card"], properties: { name: [i.name] } };
  return buildCard(entries.map(toEntry), new Set(view ? list(view.entries) : []), i.name);
}

export function publicInviteRes(base: string, i: InviteRow, card: Card): Res {
  const self = U.pub(base, i.secret);
  return new Res(
    "invite",
    { name: i.name, note: i.note ?? undefined, expires: now(i.expires), card },
    { self, vcard: `${self}/card.vcf` },
    {
      connect: {
        href: `${self}/connect`,
        fields: {
          side: { type: "url", required: true, max: 2048, caption: "Your side URL" },
          name: { type: "text", required: true, max: 80, caption: "Your name" },
          note: { type: "text", max: 240 },
          keys: { type: "json", max: 16384, pageOmit: true },
        },
        button: "Connect",
      },
      "leave-card": {
        href: `${self}/leave-card`,
        fields: {
          name: { type: "text", required: true, max: 80, caption: "Your name" },
          tel: { type: "text", max: 32, inputType: "tel" },
          email: { type: "text", max: 254, inputType: "email" },
          note: { type: "text", max: 240 },
          card: { type: "json", max: 16384, pageOmit: true },
        },
        button: "Leave my card",
      },
    },
    i.name,
  );
}

// ---- sides ----

/** The card this side shows (11, section 6). */
export function sideCard(c: ConnRow, entries: EntryRow[], view: ViewRow | null): Card {
  const ids = chosenIds(view ? list(view.entries) : [], list(c.also), list(c.except_ids));
  return buildCard(entries.map(toEntry), ids, c.name);
}

export function sideUrl(base: string, c: ConnRow): string {
  return U.side(base, c.secret);
}

export async function sideRes(base: string, c: ConnRow, card: Card, level2: Record<string, string> = {}): Promise<Res> {
  const self = sideUrl(base, c);
  const active = c.state === "active";
  const members: Record<string, unknown> = { state: c.state, name: c.name };
  if (active) members.card = card;
  if (c.peer && !c.one_sided) members.peer = await peerDigest(c.peer);
  const links: Record<string, string> = { self };
  if (active) links.vcard = `${self}/card.vcf`;
  Object.assign(links, level2);
  const actions: Res["actions"] = {};
  if (c.peer && !c.one_sided) {
    actions.changed = { href: `${self}/changed`, fields: {} };
    actions.moved = { href: `${self}/moved`, fields: { side: { type: "url", required: true, max: 2048 } } };
  }
  actions.end = { href: `${self}/end`, fields: {} };
  return new Res("connection", members, links, actions, c.name);
}

/** What changes on a side that a peer should hear of (10, section 5.1). */
export async function sideKey(c: ConnRow, card: Card, marker = ""): Promise<string> {
  const core: unknown[] = [c.state, c.name, c.state === "active" ? card : null, c.peer];
  if (marker) core.push(marker); // empty for an account without keys: the key is as it was
  return JSON.stringify(core);
}

const holdsKeys = (c: ConnRow): boolean => !!c.peer_keys && !!(JSON.parse(c.peer_keys) as { jws?: string }).jws;

// ---- connections ----

export function displayName(c: ConnRow): string {
  if (c.petname) return c.petname;
  if (c.theirs_name) return c.theirs_name;
  const card = cardOf(c.theirs_card);
  const n = card?.properties.name?.[0];
  return n ? plainValue(n) : c.id;
}

function theirs(c: ConnRow, summary: boolean): Record<string, unknown> {
  const t: Record<string, unknown> = {};
  if (!c.one_sided && c.theirs_state) t.state = c.theirs_state;
  t.name = c.theirs_name;
  if (c.theirs_note) t.note = c.theirs_note;
  const card = cardOf(c.theirs_card);
  if (summary) {
    const s = summaryLine(card, null);
    if (s) t.summary = s;
    const p = firstHttpsPhoto(card);
    if (p) t.photo = p;
  } else if (card) {
    t.card = card;
  }
  if (c.theirs_fetched) t.fetched = now(c.theirs_fetched);
  return t;
}

function connLinks(base: string, c: ConnRow): Record<string, string> {
  const links: Record<string, string> = { self: U.conn(base, c.id) };
  if (c.state !== "ended") links.side = sideUrl(base, c);
  if (c.peer && c.state !== "ended" && !c.one_sided) links.peer = c.peer;
  return links;
}

function connLinksFull(base: string, c: ConnRow): Record<string, string> {
  const links = connLinks(base, c);
  if (!c.one_sided) links.messages = U.messages(base, c.id);
  return links;
}

/** The newest message of a conversation, as `last-message` carries it (decision 182). */
export interface LastMessage { seq: number; at: number; direction: string }

export function connSummary(base: string, c: ConnRow, last?: LastMessage): Res {
  const was = list(c.was);
  return new Res(
    "owner-connection-summary",
    {
      id: c.id, state: c.state, theirs: theirs(c, true), verified: holdsKeys(c) ? c.verified || "no" : undefined,
      petname: c.petname ?? undefined, "one-sided": !!c.one_sided, was: was.length ? was : undefined,
      "last-message": last ? { seq: last.seq, at: now(last.at), direction: last.direction } : undefined,
    },
    connLinksFull(base, c),
    {},
    displayName(c),
  );
}

/** The actions of 12, section 7, by state. */
export function connActions(c: ConnRow): Set<string> {
  if (c.forwarded) return new Set(["rename", "remove"]);
  const live = c.state === "pending" || c.state === "active";
  const s = new Set<string>();
  if (c.state === "pending") s.add("approve");
  if (live) s.add("share");
  if (c.state !== "ended" && !c.one_sided) s.add("policy");
  s.add("rename");
  s.add("add-note"); // in every state but forwarded (decision 244)
  if (c.state !== "ended" && !c.one_sided) s.add("refresh");
  if (c.state !== "ended" && holdsKeys(c)) s.add("verify");
  if (live) s.add("end");
  if (c.state === "ended") s.add("remove");
  if (live) s.add("forward");
  return s;
}

// ---- notes (12 §7): the owner's own, never on the side ----

/** A note as stored and exported, its members in this order. `at` is RFC 3339, UTC. */
export interface Note {
  id: string;
  property: string;
  value: string | Record<string, string>;
  label?: string;
  from?: string;
  at: string;
}

export const MAX_NOTES = 100;
/** A message id, as a note's `from` names it (30 §3). */
export const MESSAGE_ID = /^[A-Za-z0-9_-]{22,64}$/;

export const ADD_NOTE_FIELDS: Fields = { ...ADD_ENTRY_FIELDS, from: { type: "text", max: 64 } };
/** The add-note form's address parts in a fieldset, as on the Python host's page. */
const ADR_GROUP = { "Address (for adr only)": [...ADR_PARTS] };

export const notesOf = (c: ConnRow): Note[] => (c.notes ? (JSON.parse(c.notes) as Note[]) : []);

/** The members in their order: id, property, value, label, from, at. */
export function tidyNote(n: Note): Note {
  const out: Partial<Note> = { id: n.id, property: n.property, value: n.value };
  if (n.label) out.label = n.label;
  if (n.from) out.from = n.from;
  out.at = n.at;
  return out as Note;
}

export const noteUrl = (base: string, c: ConnRow, id: string) => `${U.conn(base, c.id)}/notes/${id}`;

export function noteRes(base: string, c: ConnRow, n: Note): Res {
  const self = noteUrl(base, c, n.id);
  const actions: Res["actions"] = c.forwarded
    ? {}
    : {
        update: { href: `${self}/update`, fields: entryFields(n.property, n.value, n.label), disclose: "Edit" },
        remove: { href: `${self}/remove`, fields: {} },
      };
  return new Res(
    "owner-note",
    { id: n.id, property: n.property, value: n.value, label: n.label, from: n.from, at: n.at },
    { self },
    actions,
    n.label ? `${n.property} (${n.label})` : n.property,
  );
}

/** What the owner's connection shows of level 2, worked out ahead (keyed.ts, connLevel2). */
export interface ConnKeys {
  keys: Record<string, unknown>;
  vouches: string[] | null;
  verified: string;
  safety: string | null;
  verify: Fields;
}

export function connRes(base: string, c: ConnRow, entries: EntryRow[], views: ViewRow[], l2: ConnKeys | null = null): Res {
  const self = U.conn(base, c.id);
  const was = list(c.was);
  const shown = connActions(c);
  const notes = notesOf(c);
  const t = theirs(c, false);
  if (l2) t.keys = l2.keys;
  if (l2?.vouches) t.vouches = l2.vouches;
  const policy = policyWith(c, views.find((v) => v.id === c.view));
  const all: Res["actions"] = {
    approve: { href: `${self}/approve`, fields: {} },
    share: {
      href: `${self}/share`,
      fields: {
        view: { type: "text", options: viewOptions(views), current: c.view },
        also: { type: "list", options: entryOptions(entries), current: list(c.also) },
        except: { type: "list", options: entryOptions(entries), current: list(c.except_ids) },
      },
    },
    policy: { href: `${self}/policy`, fields: policyFieldsFor(policy, true) },
    rename: { href: `${self}/rename`, fields: { petname: { type: "text", max: 80, prefill: c.petname ?? "" } } },
    "add-note": { href: `${self}/add-note`, fields: ADD_NOTE_FIELDS, groups: ADR_GROUP },
    refresh: { href: `${self}/refresh`, fields: {} },
    verify: { href: `${self}/verify`, fields: l2?.verify ?? {} },
    end: { href: `${self}/end`, fields: {} },
    remove: { href: `${self}/remove`, fields: {} },
    forward: { href: `${self}/forward`, fields: { side: { type: "url", required: true, max: 2048, caption: "New side URL" } } },
  };
  const actions: Res["actions"] = {};
  for (const [k, a] of Object.entries(all)) if (shown.has(k)) actions[k] = a;
  const r = new Res(
    "owner-connection",
    {
      id: c.id,
      state: c.state,
      name: c.name,
      theirs: t,
      verified: l2 ? l2.verified : undefined,
      "safety-number": l2?.safety ?? undefined,
      petname: c.petname ?? undefined,
      view: c.view,
      also: list(c.also),
      except: list(c.except_ids),
      "one-sided": !!c.one_sided,
      created: now(c.created),
      was: was.length ? was : undefined,
      ...(c.one_sided
        ? {}
        : { policy: c.policy ? "own" : "view", "may-send": policy["may-send"], kinds: policy.kinds, urgency: policy.urgency }),
      notes: notes.length ? notes.map((n) => noteRes(base, c, n)) : undefined,
    },
    connLinksFull(base, c),
    actions,
    displayName(c),
  );
  r.sections = [{ heading: "Notes", member: "notes", action: "add-note" }];
  return r;
}

export function connsRes(base: string, conns: ConnRow[], views: ViewRow[], last: Map<string, LastMessage> = new Map()): Res {
  const self = U.conns(base);
  return new Res(
    "owner-connections",
    { connections: conns.map((c) => connSummary(base, c, last.get(c.id))) },
    { self, owner: U.owner(base) },
    {
      accept: {
        href: `${self}/accept`,
        fields: {
          invite: { type: "url", required: true, max: 2048 },
          view: { type: "text", required: true, options: viewOptions(views), caption: "View they get" },
          name: { type: "text", max: 80, caption: "Your name on your side" },
          note: { type: "text", max: 240 },
        },
      },
    },
    "Connections",
  );
}
