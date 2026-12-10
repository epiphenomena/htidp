// Pages (00, section 4). One resource object gives both forms: toJson() here and page() below
// read the same members, links and actions, so the two cannot disagree.

import type { Fields, Field } from "./body.ts";
import { fieldJson } from "./body.ts";
import type { Card, Json } from "./card.ts";
import { ADR_PARTS, plainValue } from "./card.ts";

// ---- escaping ----

const ESC: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

export class Safe {
  s: string;
  constructor(s: string) {
    this.s = s;
  }
  toString(): string {
    return this.s;
  }
}

export function esc(v: unknown): string {
  if (v instanceof Safe) return v.s;
  if (Array.isArray(v)) return v.map(esc).join("");
  if (v === null || v === undefined || v === false) return "";
  return String(v).replace(/[&<>"']/g, (c) => ESC[c]);
}

/** A template tag: every interpolated value is escaped unless it is already Safe. */
export function h(strings: TemplateStringsArray, ...vals: unknown[]): Safe {
  let out = strings[0];
  for (let i = 0; i < vals.length; i++) out += esc(vals[i]) + strings[i + 1];
  return new Safe(out);
}

export function raw(s: string): Safe {
  return new Safe(s);
}

// ---- the resource model ----

export interface Action {
  href: string;
  fields: Fields;
  button?: string;
  /** Page only: a fieldset around these fields, by its legend. */
  groups?: Record<string, string[]>;
  /** Page only: the form folded in a <details> with this summary. */
  disclose?: string;
}

/** Page only: a member list and the action that adds to it, under a heading of their own. */
export interface Section {
  heading: string;
  member: string;
  action: string;
}

export class Res {
  type: string;
  members: Record<string, unknown>;
  links: Record<string, string>;
  actions: Record<string, Action>;
  title: string;
  sections: Section[] = [];
  constructor(type: string, members: Record<string, unknown>, links: Record<string, string>, actions: Record<string, Action> = {}, title = "") {
    this.type = type;
    this.members = members;
    this.links = links;
    this.actions = actions;
    this.title = title;
  }
}

function jsonValue(v: unknown): unknown {
  if (v instanceof Res) return toJson(v);
  if (Array.isArray(v)) return v.map(jsonValue);
  if (v && typeof v === "object") {
    const o: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(v)) if (x !== undefined && x !== null) o[k] = jsonValue(x);
    return o;
  }
  return v;
}

export function toJson(r: Res): Record<string, unknown> {
  const out: Record<string, unknown> = { type: r.type };
  for (const [k, v] of Object.entries(r.members)) if (v !== undefined && v !== null) out[k] = jsonValue(v);
  out.links = Object.fromEntries(Object.entries(r.links).map(([k, href]) => [k, { href }]));
  out.actions = Object.fromEntries(
    Object.entries(r.actions).map(([k, a]) => [k, { href: a.href, fields: Object.fromEntries(Object.entries(a.fields).map(([n, f]) => [n, fieldJson(f)])) }]),
  );
  return out;
}

// ---- rendering context ----

export interface Ctx {
  /** Labels for ids in id lists (entries, also, except): id to option label. */
  idLabels?: Map<string, string>;
  /** Owner pages get a navigation bar. */
  nav?: { home: string; card: string; views: string; invites: string; connections: string };
}

const TIMES = new Set(["created", "expires", "fetched", "exported", "at", "added", "received"]);
const ID_LISTS = new Set(["entries", "also", "except"]);

const timeFmt = (() => {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: "America/Chicago",
      day: "numeric",
      month: "long",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZoneName: "short",
    });
  } catch {
    return null;
  }
})();

export function timeText(iso: string): string {
  const d = new Date(iso);
  if (!timeFmt || isNaN(d.getTime())) return iso;
  return timeFmt.format(d);
}

const CAPTIONS: Record<string, string> = {
  "street-address": "Street",
  locality: "Town or city",
  region: "Region",
  "postal-code": "Postal code",
  "country-name": "Country",
  "uses-left": "Uses left",
  "one-sided": "One-sided",
  "peer-status": "Peer status",
  petname: "Your name for them",
  also: "Also show",
  except: "Never show",
  tel: "Phone",
  invite: "Invite URL",
  side: "Side URL",
  jws: "Key set",
  "new-root": "New root",
  verified: "Verified",
  "root-kid": "Root",
  chain: "Chain",
  "safety-number": "Safety number",
  from: "From reply",
};

function caption(name: string): string {
  if (CAPTIONS[name]) return CAPTIONS[name];
  const s = name.replace(/-/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// ---- cards ----

function safeHref(prop: string, v: string): string | null {
  if (prop === "url") return /^https?:\/\//i.test(v) ? v : null;
  if (prop === "impp") return /^(xmpp|sips?):/i.test(v) ? v : null;
  if (prop === "email") return /^[^\s@<>"]+@[^\s@<>"]+$/.test(v) ? "mailto:" + v : null;
  if (prop === "tel") return /^\+?[0-9 ().-]{3,32}$/.test(v) ? "tel:" + v.replace(/[^0-9+]/g, "") : null;
  return null;
}

function oneLine(s: string): string {
  return s.replace(/\s+/g, " ").trim();
}

function adrInner(item: Record<string, Json>): Safe {
  const props = (item.properties ?? {}) as Record<string, Json>;
  const parts = ADR_PARTS.filter((p) => Array.isArray(props[p]) && typeof (props[p] as Json[])[0] === "string").map(
    (p) => h`<span class="p-${p}">${oneLine((props[p] as Json[])[0] as string)}</span>`,
  );
  return raw(parts.map((p) => p.s).join(", "));
}

function isType(v: Json, t: string): v is Record<string, Json> {
  return !!v && typeof v === "object" && !Array.isArray(v) && Array.isArray(v.type) && v.type.includes(t);
}

/** The inside of a plain (unlabelled) property: text, or a link the consumer built. */
function plainInner(prop: string, v: string): Safe {
  const href = safeHref(prop, v);
  const text = oneLine(v);
  return href ? h`<a href="${href}">${text}</a>` : h`${text}`;
}

function cardValue(prop: string, v: Json): Safe {
  const cls = /^[a-z]+(-[a-z]+)*$/.test(prop) || /^x-[a-z0-9]+(-[a-z0-9]+)*$/.test(prop) ? prop : "";
  if (isType(v, "h-x-labeled")) {
    const props = (v.properties ?? {}) as Record<string, Json>;
    const label = Array.isArray(props.label) ? plainValue(props.label[0]) : "";
    const inner = Array.isArray(props.value) && props.value.length ? props.value[0] : ((v.value ?? "") as Json);
    let valueHtml: Safe;
    if (isType(inner, "h-adr")) valueHtml = h`<span class="p-value value h-adr">${adrInner(inner)}</span>`;
    else valueHtml = h`<span class="p-value value">${plainInner(prop, plainValue(inner))}</span>`;
    return h`<p class="p-${cls} h-x-labeled"><span class="p-label">${oneLine(label)}</span> ${valueHtml}</p>`;
  }
  if (isType(v, "h-adr")) return h`<p class="p-${cls} h-adr">${adrInner(v)}</p>`;
  if (prop === "photo") {
    const url = plainValue(v);
    const o = v as Json;
    const alt = o && typeof o === "object" && !Array.isArray(o) && typeof o.alt === "string" ? o.alt : null;
    if (/^https:\/\//i.test(url)) {
      return alt === null ? h`<p><img class="u-photo" src="${url}" width="96" height="96"></p>` : h`<p><img class="u-photo" src="${url}" alt="${alt}" width="96" height="96"></p>`;
    }
    return h`<p class="p-photo">${oneLine(url)}</p>`;
  }
  const s = plainValue(v);
  if (prop === "bday" && /^(\d{4}|-)-\d{2}-\d{2}$/.test(s)) return h`<p>Birthday <time class="dt-bday" datetime="${s}">${s}</time></p>`;
  if (prop === "url" && safeHref("url", s)) return h`<p><a class="u-url" href="${s}">${oneLine(s)}</a></p>`;
  if (prop === "impp" && safeHref("impp", s)) return h`<p><a class="u-impp" href="${s}">${oneLine(s)}</a></p>`;
  return h`<p class="p-${cls}">${plainInner(prop, s)}</p>`;
}

/** A card as h-card markup (11, section 5). */
export function cardHtml(card: Card, member: string | null = "card"): Safe {
  const rows: Safe[] = [];
  for (const [prop, values] of Object.entries(card.properties)) for (const v of values) rows.push(cardValue(prop, v));
  return member ? h`<section class="h-card" data-member="${member}">${rows}</section>` : h`<section class="h-card">${rows}</section>`;
}

// ---- members ----

function memberHtml(name: string, v: unknown, ctx: Ctx, tag = "span"): Safe {
  if (v === undefined || v === null) return raw("");
  if (v instanceof Res) return resourceHtml(v, ctx, name);
  if (Array.isArray(v)) {
    if (v.length && v.every((x) => x instanceof Res)) return h`<ul>${v.map((x) => memberHtml(name, x, ctx))}</ul>`;
    if (ID_LISTS.has(name)) {
      return h`<ul class="ids">${v.map((id) => h`<li><data data-member="${name}" value="${id}">${ctx.idLabels?.get(String(id)) ?? String(id)}</data></li>`)}</ul>`;
    }
    return h`<ul>${v.map((x) => h`<li>${memberHtml(name, x, ctx, "code")}</li>`)}</ul>`;
  }
  if (name === "card" && v && typeof v === "object" && "properties" in v) return cardHtml(v as Card, "card");
  if (v && typeof v === "object") {
    const inner = Object.entries(v as Record<string, unknown>).map(([k, x]) => h`<p>${caption(k)}: ${memberHtml(k, x, ctx)}</p>`);
    if (name === "value") return h`<address data-member="value">${inner}</address>`;
    return h`<div data-member="${name}">${inner}</div>`;
  }
  if (typeof v === "string" && TIMES.has(name)) return h`<time data-member="${name}" datetime="${v}">${timeText(v)}</time>`;
  if (name === "peer" || name === "photo") return h`<data data-member="${name}" value="${String(v)}"><code>${String(v)}</code></data>`;
  if (name === "id" || name === "view") tag = "code";
  return raw(`<${tag} data-member="${esc(name)}">${esc(String(v))}</${tag}>`);
}

function membersHtml(r: Res, ctx: Ctx): Safe {
  const out: Safe[] = [];
  const inSection = new Set(r.sections.map((s) => s.member));
  for (const [k, v] of Object.entries(r.members)) {
    if (v === undefined || v === null || inSection.has(k)) continue;
    if (k === "card" || (v instanceof Res) || (Array.isArray(v) && v.length && v[0] instanceof Res)) out.push(memberHtml(k, v, ctx));
    else if (v && typeof v === "object" && !Array.isArray(v)) out.push(h`<h3>${caption(k)}</h3>${memberHtml(k, v, ctx)}`);
    else if (Array.isArray(v)) out.push(h`<div><p>${caption(k)}:</p>${memberHtml(k, v, ctx)}</div>`);
    else out.push(h`<p>${caption(k)}: ${memberHtml(k, v, ctx)}</p>`);
  }
  return raw(out.map((s) => s.s).join("\n"));
}

const LINK_TEXT: Record<string, string> = {
  owner: "Home",
  card: "Card",
  views: "Views",
  invites: "Invites",
  connections: "Connections",
  side: "Your side",
  peer: "Their side",
  vcard: "Save to contacts",
  messages: "Messages",
  requests: "Requests",
  "contact-form": "Contact form",
  pushes: "Devices for notifications",
  "ice-servers": "Relay servers",
  events: "Notices as events",
  inbox: "Send a message",
  connection: "Connection",
  file: "File",
  earlier: "Earlier",
  later: "Later",
  form: "The form",
};

function linksHtml(r: Res, nested: boolean): Safe {
  const out: Safe[] = [];
  for (const [rel, href] of Object.entries(r.links)) {
    if (rel === "self" && !nested) continue;
    if (rel === "self") continue; // nested self links go in the heading
    if (rel === "vcard") out.push(h`<p><a rel="vcard" href="${href}" type="text/vcard" download>${LINK_TEXT.vcard}</a></p>`);
    else out.push(h`<p><a rel="${rel}" href="${href}">${LINK_TEXT[rel] ?? caption(rel)}</a></p>`);
  }
  return raw(out.map((s) => s.s).join("\n"));
}

// ---- forms ----

function fieldHtml(name: string, f: Field): Safe {
  const cap = f.caption ?? caption(name);
  const req = f.required ? raw(" required") : raw("");
  if (f.type === "list") {
    const cur = new Set(Array.isArray(f.current) ? f.current : []);
    return h`<fieldset><legend>${cap}</legend>${(f.options ?? []).map(
      (o) => h`<p><label><input type="checkbox" name="${name}" value="${o.value}"${cur.has(o.value) ? raw(" checked") : ""}> ${o.label}</label></p>`,
    )}</fieldset>`;
  }
  if (f.options && f.type === "text") {
    const cur = typeof f.current === "string" ? f.current : null;
    const blank = !f.required && cur === null ? raw('<option value=""></option>') : raw("");
    return h`<p><label>${cap} <select name="${name}"${req}>${blank}${f.options.map(
      (o) => h`<option value="${o.value}"${o.value === cur ? raw(" selected") : ""}>${o.label}</option>`,
    )}</select></label></p>`;
  }
  const max = f.max !== undefined ? (f.type === "integer" ? h` max="${f.max}"` : h` maxlength="${f.max}"`) : raw("");
  if (f.type === "boolean") {
    return h`<p><label><input type="checkbox" name="${name}" value="true"${f.current === "true" ? raw(" checked") : ""}> ${cap}</label></p>`;
  }
  if (f.type === "json") return h`<p><label>${cap} <textarea name="${name}" data-field-type="json"${req}${max}></textarea></label></p>`;
  if (f.type === "integer") return h`<p><label>${cap} <input type="number" name="${name}" min="1"${req}${max}></label></p>`;
  if (f.type === "url") return h`<p><label>${cap} <input type="url" name="${name}"${req}${max}></label></p>`;
  if (f.textarea) return h`<p><label>${cap} <textarea name="${name}"${req}${max}>${f.prefill ?? ""}</textarea></label></p>`;
  const typ = f.inputType ? h` type="${f.inputType}"` : raw("");
  const val = f.prefill !== undefined && f.prefill !== "" ? h` value="${f.prefill}"` : raw("");
  return h`<p><label>${cap} <input name="${name}"${typ}${req}${max}${val}></label></p>`;
}

const BUTTONS: Record<string, string> = {
  "add-entry": "Add",
  "add-note": "Add a note",
  update: "Save",
  remove: "Remove",
  create: "Create",
  revoke: "Revoke",
  accept: "Accept",
  approve: "Approve",
  share: "Save what they see",
  rename: "Rename",
  refresh: "Fetch their card now",
  end: "End this connection",
  forward: "Forward",
  export: "Export",
  import: "Import",
  publish: "Publish",
  verify: "Save",
  add: "Add",
  connect: "Connect",
  "leave-card": "Send",
  changed: "Tell them your details changed",
  moved: "Tell them you moved",
  policy: "Save",
  digest: "Save",
  send: "Send",
  invite: "Invite",
  delete: "Delete",
};

export function formHtml(name: string, a: Action): Safe {
  const shown = Object.entries(a.fields).filter(([, f]) => !f.pageOmit && !(f.type === "list" && !f.options));
  const lists = shown.filter(([, f]) => f.type === "list").map(([n]) => h`<input type="hidden" name="_lists" value="${n}">`);
  // a run of fields in one group goes in a fieldset with the group's legend
  const groupOf = new Map(Object.entries(a.groups ?? {}).flatMap(([legend, names]) => names.map((n) => [n, legend] as const)));
  const rows: Safe[] = [];
  let open: string | undefined;
  for (const [n, f] of shown) {
    const g = groupOf.get(n);
    if (open !== undefined && g !== open) rows.push(raw("</fieldset>"));
    if (g !== undefined && g !== open) rows.push(h`<fieldset><legend>${g}</legend>`);
    open = g;
    rows.push(fieldHtml(n, f));
  }
  if (open !== undefined) rows.push(raw("</fieldset>"));
  const form = h`<form method="post" action="${a.href}" data-action="${name}">
${lists}${rows}
<p><button>${a.button ?? BUTTONS[name] ?? caption(name)}</button></p>
</form>`;
  return a.disclose ? h`<details><summary>${a.disclose}</summary>
${form}
</details>` : form;
}

function actionsHtml(r: Res): Safe {
  const inSection = new Set(r.sections.map((s) => s.action));
  return raw(Object.entries(r.actions).filter(([n]) => !inSection.has(n)).map(([n, a]) => formHtml(n, a).s).join("\n"));
}

/** Each section: its heading, its list and the form that adds to it, shown when either is. */
function sectionsHtml(r: Res, ctx: Ctx): Safe {
  return raw(r.sections.map((s) => {
    const items = r.members[s.member];
    const has = Array.isArray(items) && items.length > 0;
    const act = r.actions[s.action];
    if (!has && !act) return "";
    return h`<h2>${s.heading}</h2>
${has ? memberHtml(s.member, items, ctx) : ""}
${act ? formHtml(s.action, act) : ""}`.s;
  }).join("\n"));
}

function resourceHtml(r: Res, ctx: Ctx, member: string): Safe {
  const self = r.links.self;
  const head = self ? h`<h3><a rel="self" href="${self}">${r.title || r.type}</a></h3>` : h`<h3>${r.title}</h3>`;
  return h`<li data-member="${member}" data-type="${r.type}">
${head}
${membersHtml(r, ctx)}
${sectionsHtml(r, ctx)}
${linksHtml(r, true)}
${actionsHtml(r)}
</li>`;
}

export function page(r: Res, ctx: Ctx = {}, extra: Safe = raw("")): string {
  const self = r.links.self ? h`<link rel="self" href="${r.links.self}">` : raw("");
  const nav = ctx.nav
    ? h`<nav><a href="${ctx.nav.home}">Home</a> <a href="${ctx.nav.card}">Card</a> <a href="${ctx.nav.views}">Views</a> <a href="${ctx.nav.invites}">Invites</a> <a href="${ctx.nav.connections}">Connections</a></nav>`
    : raw("");
  return h`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${r.title || r.type}</title>
<link rel="stylesheet" href="/htidp.css">
${self}
</head>
<body data-type="${r.type}">
${nav}
<h1>${r.title || r.type}</h1>
${membersHtml(r, ctx)}
${sectionsHtml(r, ctx)}
${linksHtml(r, false)}
${actionsHtml(r)}
${extra}
</body>
</html>
`.s;
}
