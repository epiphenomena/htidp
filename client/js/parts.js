// Pieces several screens share: the top bar, a view picker, a card laid out as lines.
import { h, icon } from "./ui.js";
import { values, propsOf, linkFor, mapsLink, showText, PROP_LABEL, ADR_PARTS } from "./card.js";

export function top(title, { back, actions } = {}) {
  return h("div", { class: "top" },
    back ? h("a", { class: "back", href: back, "aria-label": "Back" }, icon("back")) : null,
    h("h1", null, title), actions || null);
}

// One choice among views, as a segmented control of radios.
let pickerSeq = 0;
export function viewPicker(options, current, onchange, label = "View") {
  const name = `view-${++pickerSeq}`;
  return h("div", { class: "segmented", role: "radiogroup", "aria-label": label },
    options.map((o) => h("label", null,
      h("input", { type: "radio", name, value: o.value, checked: o.value === current, onchange: (e) => onchange(e.target.value) }),
      h("span", null, o.label))));
}

const ICON = { name: "name", nickname: "nickname", org: "org", "job-title": "job-title", tel: "tel", email: "email",
  impp: "impp", url: "url", adr: "adr", bday: "bday", note: "note" };

// A card from someone else: one line per value, with links only for known schemes.
export function cardLines(card) {
  const rows = [];
  for (const prop of propsOf(card)) {
    if (prop === "photo" || prop === "name") continue;
    for (const v of values(card, prop)) {
      let body;
      if (prop === "adr") {
        const lines = v.adr ? [ADR_PARTS.slice(0, 1), ADR_PARTS.slice(1, 4), ADR_PARTS.slice(4)]
          .map((ps) => ps.map((p) => v.adr[p]).filter(Boolean).join(", ")).filter(Boolean) : [v.text];
        body = h("a", { href: mapsLink(v.text), target: "_blank", rel: "noopener noreferrer" },
          h("address", null, lines.flatMap((l, i) => (i ? [h("br"), l] : [l]))));
      } else {
        const href = linkFor(prop, v.text);
        const text = showText(prop, v);
        body = href ? h("a", { href, rel: prop === "url" ? "noopener noreferrer" : null, target: prop === "url" ? "_blank" : null }, text) : text;
      }
      rows.push(h("li", null, icon(ICON[prop] || "other", "ico"),
        h("div", { class: "val" }, body, h("div", { class: "lab" }, [v.label, PROP_LABEL[prop] || prop].filter(Boolean).join(" · ")))));
    }
  }
  return rows.length ? h("ul", { class: "card-lines" }, rows) : null;
}

export function badgeFor(conn) {
  const out = [];
  if (conn.state === "ended" || conn.theirs?.state === "ended") out.push(h("span", { class: "badge ended" }, "Ended"));
  else if (conn.state === "pending") out.push(h("span", { class: "badge pending" }, "To approve"));
  else if (conn.theirs?.state === "pending") out.push(h("span", { class: "badge pending" }, "Pending"));
  if (conn["one-sided"]) out.push(h("span", { class: "badge one-sided" }, "One-sided"));
  return out;
}

export function displayName(conn) {
  // The same rule in the list (summaries carry no card) and on the contact screen.
  return conn.petname || conn.theirs?.name || values(conn.theirs?.card, "name")[0]?.text || "(no name)";
}

export function isEnded(conn) { return conn.state === "ended" || conn.theirs?.state === "ended"; }

export const EXPIRY = [
  { value: 3600, label: "1 hour" },
  { value: 86400, label: "1 day" },
  { value: 604800, label: "7 days" },
  { value: 2592000, label: "30 days" },
];
