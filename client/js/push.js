// Notifications (32): push on this device, the account's subscriptions, digest times, and the
// names the service worker puts in a notice. A notice carries only a connection id; the worker
// names the contact from the map kept here, in IndexedDB "htidp-push", for the one account that
// turned push on in this browser.
import { h, icon, sheet, confirmSheet, field, busy, timeEl } from "./ui.js";
import { unb64u, b64u } from "./jose.js";
import { deviceName } from "./mykeys.js";
import { displayName } from "./parts.js";

const PUSH_ACCT = "htidp.push";

function idb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("htidp-push", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("kv");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function put(key, value) {
  const d = await idb();
  await new Promise((resolve, reject) => {
    const tx = d.transaction("kv", "readwrite");
    tx.objectStore("kv").put(value, key);
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  d.close();
}

const pushAcct = () => { try { return localStorage.getItem(PUSH_ACCT); } catch { return null; } };

// The names the worker shows, for the account that has push on in this browser.
export function keepNames(ctx, conns) {
  if (pushAcct() !== ctx.host.acct.id) return;
  const names = Object.fromEntries(conns.filter((c) => c?.id).map((c) => [c.id, displayName(c)]));
  put("names", { acct: ctx.host.acct.id, names }).catch(() => { /* the notice falls back to "New message" */ });
}

async function registration() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  return navigator.serviceWorker.ready;
}

// getRegistration, not ready: ready never settles when the worker did not register.
async function currentSub() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return reg ? reg.pushManager.getSubscription() : null;
}

// Turn push on: permission is asked here, on the tap, and nowhere else.
async function turnOn(ctx, list) {
  const reg = await registration();
  if (!reg) throw new Error("This browser has no push.");
  const perm = await Notification.requestPermission();
  if (perm !== "granted") throw new Error("Notifications are blocked.");
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: unb64u(list.vapid) });
  const key = (n) => { const k = sub.getKey(n); return k ? b64u(new Uint8Array(k)) : ""; };
  await ctx.host.act(list.actions.add, { endpoint: sub.endpoint, p256dh: key("p256dh"), auth: key("auth"), name: deviceName() });
  try { localStorage.setItem(PUSH_ACCT, ctx.host.acct.id); } catch { /* full */ }
  const conns = await ctx.list("connections").catch(() => null);
  if (conns) keepNames(ctx, conns.connections || []);
}

// The Notifications section of Account.
export async function notifications(ctx, owner, after) {
  if (!owner.links?.pushes) return null;
  const list = await ctx.get(owner.links.pushes.href);
  const sub = await currentSub().catch(() => null);
  const pushes = list.pushes || [];
  const here = sub && pushes.find((p) => p.endpoint === sub.endpoint);

  const rows = pushes.map((p) => {
    const remove = p.actions?.remove ? h("button", { type: "button", class: "btn danger" }, "Remove") : null;
    remove?.addEventListener("click", async () => {
      if (!(await confirmSheet(`Remove ${p.name || "this subscription"}?`, "Remove"))) return;
      after((async () => {
        await ctx.host.act(p.actions.remove);
        if (p === here) await sub.unsubscribe().catch(() => false);
      })(), "Removed");
    });
    return h("li", { class: "push-row", "data-push": p.id },
      icon("impp", "lead"),
      h("div", { class: "text" }, h("div", { class: "title" }, p.name || new URL(p.endpoint).host, p === here ? h("span", { class: "tag" }, "This device") : null),
        h("div", { class: "facts" }, new URL(p.endpoint).host, " · ", timeEl(p.added, "added"))),
      remove);
  });

  let on = null;
  if (!here && list.actions?.add && list.vapid) {
    on = h("button", { type: "button", class: "btn primary" }, icon("plus"), "Turn on push");
    on.addEventListener("click", busy(on, () => after(turnOn(ctx, list), "Push on")));
  }

  const dig = owner.actions?.digest;
  const times = owner["digest-times"] || [];
  const edit = dig ? h("button", { type: "button", class: "btn quiet" }, "Change") : null;
  edit?.addEventListener("click", async () => {
    const v = await digestSheet(dig, times, owner.zone);
    if (v) after(ctx.host.act(dig, v), "Saved");
  });

  return h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Notifications"), on),
    rows.length ? h("ul", { class: "list panel" }, rows) : null,
    h("div", { class: "panel", style: { marginTop: rows.length ? "14px" : "0" } },
      h("div", { class: "kv" }, h("span", { class: "k" }, "Digest"), h("span", { class: "v", "data-digest": times.join(" ") }, times.length ? times.join(", ") : "Off", " ", edit)),
      h("div", { class: "kv" }, h("span", { class: "k" }, "Zone"), h("span", { class: "v" }, owner.zone || "UTC"))));
}

function digestSheet(action, times, zone) {
  const opts = action.fields?.["digest-times"]?.options || [];
  return sheet("Digest", (form, close) => {
    const boxes = opts.map((o) => h("input", { type: "checkbox", name: "t", value: o.value, checked: times.includes(o.value) }));
    const z = h("input", { type: "text", name: "zone", value: zone || Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", maxlength: action.fields?.zone?.max || 64 });
    const save = h("button", { type: "submit", class: "btn primary" }, "Save");
    save.addEventListener("click", (e) => {
      e.preventDefault();
      close({ "digest-times": boxes.filter((b) => b.checked).map((b) => b.value), zone: z.value.trim() });
    });
    form.append(h("div", { class: "hours" }, opts.map((o, i) => h("label", { class: "hour" }, boxes[i], h("span", null, o.label)))),
      h("div", { style: { marginTop: "14px" } }, field("Zone", z)),
      h("div", { class: "sheet-foot" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), save));
  });
}
