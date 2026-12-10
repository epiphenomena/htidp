// The app: a hash router, the frame, and polling. The host is the truth; every screen is drawn
// from what the host last said, and drawn again when a poll finds that it changed.
import { Host, HostError, accounts, currentAccount } from "./api.js";
import { h, icon, avatar, toast, ago } from "./ui.js";
import signin from "./screens/signin.js";
import contacts from "./screens/contacts.js";
import contact from "./screens/contact.js";
import connect from "./screens/connect.js";
import mycard from "./screens/mycard.js";
import invites from "./screens/invites.js";
import account from "./screens/account.js";
import keys from "./screens/keys.js";
import sign from "./screens/sign.js";
import vouches from "./screens/vouches.js";
import org from "./screens/org.js";
import messages from "./screens/messages.js";
import conversation from "./screens/conversation.js";
import requests from "./screens/requests.js";
import { watchEvents } from "./events.js";
import { initCalls, scanCall, moveOldNotes } from "./calls.js";

const POLL_MS = 15000;

// A call push was tapped: read the conversation for the offer, which rings, and show it below.
async function callRoute(c, id) {
  await scanCall(decodeURIComponent(id));
  return conversation(c, id);
}

const routes = [
  [/^#\/?$/, contacts, "contacts"],
  [/^#\/c\/([^/]+)$/, contact, "contacts"],
  [/^#\/m$/, messages, "messages"],
  [/^#\/m\/([^/]+)$/, conversation, "messages"],
  [/^#\/call\/([^/]+)$/, callRoute, "messages"],
  [/^#\/requests$/, requests, "messages"],
  [/^#\/connect(?:\/(show|scan))?(?:\?(.*))?$/, connect, "connect"],
  [/^#\/card$/, mycard, "card"],
  [/^#\/invites$/, invites, "invites"],
  [/^#\/account$/, account, "account"],
  [/^#\/keys(?:\/(setup|recover))?$/, keys, "account"],
  [/^#\/sign$/, sign, "account"],
  [/^#\/vouches$/, vouches, "account"],
  [/^#\/org$/, org, "account"],
  [/^#\/signin$/, signin, null],
];

const app = document.getElementById("app");
let host = null;
let used = new Set();      // URLs the screen on show was drawn from
let drawing = 0;           // a counter, so a slow draw never paints over a newer one
let lastHash = null;

function hostFor(acct) {
  if (!acct) return null;
  if (host && host.acct.id === acct.id) return host;
  return new Host(acct);
}

const ctx = {
  get host() { return host; },
  get owner() { return host?.cached(host.ownerUrl); },
  go(hash) { if (location.hash === hash) draw(); else location.hash = hash; },
  // Read a resource for this screen; polling watches it from now on.
  async get(url) {
    used.add(url);
    return host.get(url);
  },
  // A link of the owner resource, read fresh.
  async owner_link(name) {
    const owner = await ctx.get(host.ownerUrl);
    const href = owner?.links?.[name]?.href;
    if (!href) throw new HostError(404, { detail: `The host shows no ${name}.` });
    return href;
  },
  async list(name) { return ctx.get(await ctx.owner_link(name)); },
  redraw: () => draw({ keepScroll: true }),
  signedIn(newHost) { host = newHost; ctx.go("#/"); },
  signOut() { host = hostFor(currentAccount()); ctx.go(host ? "#/" : "#/signin"); },
  switchTo(acct) { host = new Host(acct); ctx.go("#/"); },
};

function navLink(hash, name, label, current, cls) {
  return h("a", { href: hash, class: cls, "aria-current": current === name ? "page" : null }, icon(name === "contacts" ? "contacts" : name), h("span", null, label));
}

function frame(current, content, wide) {
  const owner = ctx.owner;
  const name = owner?.name || host?.acct.name || "";
  const rail = h("header", { class: "rail" },
    h("div", { class: "brand" }, h("img", { src: "icons/icon.svg", alt: "" }), "HTIDP"),
    h("nav", { "aria-label": "Main" },
      navLink("#/", "contacts", "Contacts", current),
      owner?.links?.events ? navLink("#/m", "messages", "Messages", current) : null,
      navLink("#/connect", "connect", "Connect", current),
      navLink("#/card", "card", "My card", current),
      navLink("#/invites", "invites", "Invites", current),
      navLink("#/account", "account", "Account", current, "account-tab")),
    h("a", { class: "who", href: "#/account", "aria-current": current === "account" ? "page" : null },
      avatar(name, null, "sm"), h("span", null, name, h("small", null, host ? new URL(host.acct.base).host : ""))));
  const main = h("main", { id: "main", class: wide ? "wide" : null, tabindex: "-1" });
  if (host?.offline) {
    const at = host.cache[host.ownerUrl]?.at;
    main.appendChild(h("p", { class: "offline", role: "status" }, icon("offline"), "Offline", at ? ` · fetched ${ago(new Date(at).toISOString())}` : ""));
  }
  main.append(...[content].flat());
  return h("div", { class: "app" }, rail, main);
}

async function draw({ keepScroll = false } = {}) {
  const n = ++drawing;
  const hash = location.hash || "#/";
  if (!host && !/^#\/signin/.test(hash)) { location.replace("#/signin"); return; }
  let route = routes.find(([re]) => re.test(hash));
  if (!route) { location.replace("#/"); return; }
  const [re, screen, tab] = route;
  const params = hash.match(re).slice(1);
  used = new Set();
  const changedPage = hash !== lastHash;
  if (changedPage && !app.firstChild?.querySelector?.(".loading")) {
    // keep the old page up until the new one is ready, unless it takes a while
    setTimeout(() => { if (n === drawing && !done) paintLoading(tab); }, 250);
  }
  let done = false;
  let content;
  try {
    content = await screen(ctx, ...params);
  } catch (e) {
    content = errorView(e);
  }
  done = true;
  if (n !== drawing) return;
  const y = window.scrollY;
  if (tab === null) {
    app.replaceChildren(content);
  } else {
    const wide = content?.dataset?.wide === "true";
    const f = frame(tab, content, wide);
    if (content?.dataset?.fill === "true") f.querySelector("main").classList.add("fill");
    app.replaceChildren(f);
  }
  watchEvents(host);
  document.title = (content?.dataset?.title ? content.dataset.title + " · " : "") + "HTIDP";
  if (keepScroll) window.scrollTo(0, y);
  else if (changedPage) {
    window.scrollTo(0, 0);
    if (lastHash !== null) document.getElementById("main")?.focus({ preventScroll: true });
  }
  lastHash = hash;
}

function paintLoading(tab) {
  const spin = h("div", { class: "loading", role: "status", "aria-label": "Loading" }, h("div", { class: "spinner" }));
  app.replaceChildren(tab === null ? spin : frame(tab, spin));
}

function errorView(e) {
  const status = e instanceof HostError ? e.status : 0;
  if (status === 401 || status === 403) {
    return h("div", { class: "empty" }, icon("account"), h("h2", null, "Signed out"),
      h("p", null, `The host answered ${status} to this token.`),
      h("a", { class: "btn primary", href: "#/signin" }, "Sign in"));
  }
  return h("div", { class: "empty" }, icon(status === 0 ? "offline" : "other"),
    h("h2", null, status === 0 ? "Offline" : `Error ${status}`), h("p", null, e.message),
    h("button", { type: "button", class: "btn", onclick: () => draw() }, "Try again"));
}

// -- polling: every 15 s while the page is visible, and on focus

let polling = false;
async function poll() {
  if (!host || polling || document.visibilityState !== "visible") return;
  polling = true;
  try {
    let changed = false;
    for (const url of [...used]) {
      try {
        const r = await host.fetch(url);
        if (r.changed) changed = true;
      } catch { /* the next poll tries again */ }
    }
    if (changed && !busy()) draw({ keepScroll: true });
  } finally { polling = false; }
}

// Not while someone is typing or a sheet is open.
function busy() {
  if (document.querySelector("dialog[open]")) return true;
  const a = document.activeElement;
  return !!a && a.matches("input:not([type=checkbox]):not([type=radio]), textarea, select");
}

setInterval(poll, POLL_MS);
window.addEventListener("focus", poll);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") poll(); });
window.addEventListener("online", poll);
// A notice from the event stream: check now what the screen was drawn from.
window.addEventListener("htidp:notice", () => poll());
window.addEventListener("htidp:open", () => poll());
window.addEventListener("hashchange", () => draw());
window.addEventListener("unhandledrejection", (e) => {
  if (e.reason instanceof HostError) { e.preventDefault(); toast(e.reason.message, "error"); }
});

host = hostFor(currentAccount());
initCalls(ctx);
// Decision 246: notes an older version kept in this browser move to each account's host.
(async () => {
  let moved = 0;
  for (const acct of accounts()) moved += await moveOldNotes(hostFor(acct)).catch(() => 0);
  if (moved && !busy()) draw({ keepScroll: true });
})();
if (!accounts().length && !location.hash.startsWith("#/signin")) location.replace("#/signin");
draw();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => { /* the app works without it, online */ });
}
