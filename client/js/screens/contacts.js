// Contacts: everyone I am connected to, in plain states, with search and a large Connect button.
import { h, icon, avatar } from "../ui.js";
import { summary, photoUrl, values } from "../card.js";
import { top, badgeFor, displayName, isEnded } from "../parts.js";

let query = "";

export default async function contacts(ctx) {
  const list = await ctx.list("connections");
  const conns = (list.connections || []).filter((c) => c && c.id);
  const search = h("input", { type: "search", placeholder: "Search", "aria-label": "Search contacts", value: query, autocomplete: "off" });
  const results = h("div");
  const paint = () => results.replaceChildren(...groups(conns, query));
  search.addEventListener("input", () => { query = search.value; paint(); });
  paint();
  const connect = h("a", { class: "btn primary big connect-fab", href: "#/connect" }, icon("connect"), "Connect");
  const page = h("div", null,
    top("Contacts", { actions: conns.length ? connect : null }),
    conns.length ? h("label", { class: "search" }, icon("search"), search) : null,
    conns.length ? results : h("div", { class: "empty" }, icon("contacts"), h("h2", null, "No contacts"),
      h("a", { class: "btn primary big", href: "#/connect" }, icon("connect"), "Connect")));
  page.dataset.title = "Contacts";
  return page;
}

function matches(c, q) {
  if (!q) return true;
  const hay = [displayName(c), c.theirs?.name, c.theirs?.note, ...Object.values(c.theirs?.card?.properties || {})
    .flat().map((v) => (typeof v === "string" ? v : v?.value || ""))].join(" ").toLowerCase();
  return q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
}

function groups(conns, q) {
  const shown = conns.filter((c) => matches(c, q));
  if (!shown.length) return [h("p", { class: "empty" }, "No match")];
  const byName = (a, b) => displayName(a).localeCompare(displayName(b));
  const toApprove = shown.filter((c) => c.state === "pending").sort(byName);
  const ended = shown.filter((c) => c.state !== "pending" && isEnded(c)).sort(byName);
  const rest = shown.filter((c) => !toApprove.includes(c) && !ended.includes(c)).sort(byName);
  const out = [];
  const group = (title, items) => {
    if (!items.length) return;
    if (title) out.push(h("h3", { class: "list-group-title" }, title));
    out.push(h("ul", { class: "list panel" }, items.map(row)));
  };
  group(toApprove.length || ended.length ? "To approve" : null, toApprove);
  group(toApprove.length || ended.length ? (rest.length ? "Connected" : null) : null, rest);
  group("Ended", ended);
  return out;
}

function row(c) {
  const name = displayName(c);
  const line = summary(c.theirs?.card) || c.theirs?.note || (c.petname && c.theirs?.name !== c.petname ? c.theirs?.name : "") || "";
  return h("li", null, h("a", { class: `contact-row${isEnded(c) ? " is-ended" : ""}`, href: `#/c/${encodeURIComponent(c.id)}` },
    avatar(values(c.theirs?.card, "name")[0]?.text || name, photoUrl(c.theirs?.card)),
    h("span", { class: "text" }, h("span", { class: "name" }, name), line ? h("span", { class: "line" }, line) : null),
    h("span", { class: "hero-badges" }, badgeFor(c))));
}
