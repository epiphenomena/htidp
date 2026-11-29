// Contacts: everyone I am connected to, in plain states, with search and a large Connect button.
import { h, icon, avatar } from "../ui.js";
import { safeUrl } from "../card.js";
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

// The list holds summaries (12 §2): the name, the petname and the host's one line, not the card.
function matches(c, q) {
  if (!q) return true;
  const hay = [displayName(c), c.theirs?.name, c.theirs?.summary, c.theirs?.note].join(" ").toLowerCase();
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
  const line = c.theirs?.summary || (c.petname && c.theirs?.name !== c.petname ? c.theirs?.name : "") || "";
  const photo = c.theirs?.photo && safeUrl(c.theirs.photo, ["https:"]);
  return h("li", null, h("a", { class: `contact-row${isEnded(c) ? " is-ended" : ""}`, href: `#/c/${encodeURIComponent(c.id)}` },
    avatar(c.theirs?.name || name, photo || null),
    h("span", { class: "text" }, h("span", { class: "name" }, name), line ? h("span", { class: "line" }, line) : null),
    h("span", { class: "hero-badges" }, badgeFor(c))));
}
