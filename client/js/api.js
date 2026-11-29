// Talking to the owner's host: JSON only, a bearer token, ETags, and a cache that keeps the
// last answer of every resource so the app can open offline. The host is the truth; what is
// kept here is only what it said last.

const ACCOUNTS = "htidp.accounts";
const CURRENT = "htidp.current";

function load(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch { return fallback; }
}

function keep(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; }
}

export class HostError extends Error {
  constructor(status, problem) {
    super((problem && (problem.detail || problem.title)) || (status ? `The host answered ${status}.` : "The host could not be reached."));
    this.status = status;
    this.problem = problem || {};
  }
  get offline() { return this.status === 0; }
  fieldErrors() {
    const out = {};
    for (const e of this.problem.errors || []) if (e && e.field) out[e.field] = e.detail || "Not allowed.";
    return out;
  }
}

// -- accounts kept on this device

export function accounts() { return load(ACCOUNTS, []); }

export function currentAccount() {
  const all = accounts();
  const id = load(CURRENT, null);
  return all.find((a) => a.id === id) || all[0] || null;
}

export function useAccount(id) { keep(CURRENT, id); }

export function forgetAccount(id) {
  keep(ACCOUNTS, accounts().filter((a) => a.id !== id));
  try { localStorage.removeItem(`htidp.cache.${id}`); } catch { /* nothing kept */ }
  if (load(CURRENT, null) === id) keep(CURRENT, accounts()[0]?.id || null);
}

function saveAccount(acct) {
  const all = accounts().filter((a) => a.id !== acct.id);
  all.push(acct);
  keep(ACCOUNTS, all);
}

export function normalBase(input) {
  let s = (input || "").trim();
  if (!s) return "";
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) s = (/^(localhost|127\.|\[::1\])/.test(s) ? "http://" : "https://") + s;
  try {
    const u = new URL(s);
    return (u.origin + u.pathname).replace(/\/+$/, "");
  } catch { return ""; }
}

// Sign in: the base URL answers the owner resource to a bearer token (hosts/README.md).
export async function signIn(baseInput, token) {
  const base = normalBase(baseInput);
  if (!base) throw new HostError(422, { errors: [{ field: "base", detail: "Not a URL." }] });
  const probe = new Host({ id: "probe", base, token: token.trim() });
  const owner = await probe.get(base + "/", { cache: false });
  if (!owner || owner.type !== "owner" || !owner.links?.self?.href) {
    throw new HostError(502, { detail: "That URL does not answer as an HTIDP host." });
  }
  const ownerUrl = owner.links.self.href;
  const existing = accounts().find((a) => a.owner === ownerUrl);
  const acct = { id: existing?.id || crypto.randomUUID(), base, token: token.trim(), owner: ownerUrl, name: owner.name };
  saveAccount(acct);
  useAccount(acct.id);
  const host = new Host(acct);
  host.remember(ownerUrl, owner, null);
  return host;
}

// -- one account's host

export class Host {
  constructor(acct) {
    this.acct = acct;
    this.cacheKey = `htidp.cache.${acct.id}`;
    this.cache = load(this.cacheKey, {});
    this.offline = false;
    this.saveTimer = null;
    addEventListener("pagehide", () => { if (this.saveTimer) this.save(); });
  }

  get ownerUrl() { return this.acct.owner; }

  cached(url) { return this.cache[url]?.data; }

  remember(url, data, etag) {
    this.cache[url] = { data, etag, at: Date.now() };
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.save(), 300);
  }

  save() {
    clearTimeout(this.saveTimer);
    this.saveTimer = null;
    if (!keep(this.cacheKey, this.cache)) {
      // Too large for this device's storage: keep the lists that make the app open offline.
      const slim = {};
      for (const [k, v] of Object.entries(this.cache)) if (/connections$|card$|views$/.test(k) || k === this.ownerUrl) slim[k] = v;
      keep(this.cacheKey, slim);
    }
  }

  forget(url) { delete this.cache[url]; }

  headers(extra) {
    return { Accept: "application/json", Authorization: `Bearer ${this.acct.token}`, ...extra };
  }

  // GET with If-None-Match. Answers { data, changed }. Offline, it answers the cache.
  async fetch(url, { cache = true } = {}) {
    const hit = cache ? this.cache[url] : null;
    const headers = this.headers(hit?.etag ? { "If-None-Match": hit.etag } : {});
    let r;
    try {
      r = await fetch(url, { headers, cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer" });
    } catch {
      this.offline = true;
      if (hit) return { data: hit.data, changed: false, stale: true };
      throw new HostError(0);
    }
    this.offline = false;
    if (r.status === 304 && hit) return { data: hit.data, changed: false };
    if (!r.ok) throw new HostError(r.status, await problem(r));
    const data = await r.json();
    if (cache) this.remember(url, data, r.headers.get("ETag"));
    return { data, changed: true };
  }

  async get(url, opts) { return (await this.fetch(url, opts)).data; }

  // POST an action, as JSON. Answers { status, data, location }.
  async act(action, body = {}) {
    if (!action?.href) throw new HostError(409, { detail: "That is not open now." });
    const fields = action.fields || {};
    const sent = {};
    for (const [k, v] of Object.entries(body)) if (k in fields && v !== undefined) sent[k] = v;
    let r;
    try {
      r = await fetch(action.href, {
        method: "POST", headers: this.headers({ "Content-Type": "application/json" }), body: JSON.stringify(sent),
        cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer",
      });
    } catch {
      this.offline = true;
      throw new HostError(0);
    }
    this.offline = false;
    if (!r.ok) throw new HostError(r.status, await problem(r));
    const type = r.headers.get("Content-Type") || "";
    let data = null;
    if (r.status !== 204 && type.includes("json")) data = await r.json();
    return { status: r.status, data, location: r.headers.get("Location") };
  }

  // An action whose answer is a file (export).
  async download(action) {
    let r;
    try {
      r = await fetch(action.href, { method: "POST", headers: this.headers({ "Content-Type": "application/json" }), body: "{}", cache: "no-store", credentials: "omit" });
    } catch { throw new HostError(0); }
    if (!r.ok) throw new HostError(r.status, await problem(r));
    return r.blob();
  }

  rename(name) {
    this.acct.name = name;
    saveAccount(this.acct);
  }
}

async function problem(r) {
  try {
    const t = r.headers.get("Content-Type") || "";
    if (t.includes("json")) return await r.json();
  } catch { /* not JSON */ }
  return { title: r.statusText };
}

// An invite, read before accepting it. Invites answer GET with CORS for any origin (10, 2.1).
export async function readInvite(url) {
  let r;
  try {
    r = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer" });
  } catch { throw new HostError(0); }
  if (!r.ok) throw new HostError(r.status, await problem(r));
  const data = await r.json();
  if (!data || data.type !== "invite") throw new HostError(422, { detail: "Not an invite." });
  return data;
}
