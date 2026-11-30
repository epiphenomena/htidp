// My card: entries grouped by property, and views as columns of toggles (entry by view).
import { h, icon, toast, sheet, confirmSheet, field } from "../ui.js";
import { PROPS, PROP_LABEL, ADR_PARTS, ADR_LABEL, entryText, showEntry } from "../card.js";
import { top } from "../parts.js";
import { policyPanel } from "../policy.js";

const INPUT = { tel: "tel", email: "email", url: "url", photo: "url", impp: "url" };
const HINT = { tel: "+15555550100", email: "name@example.org", url: "https://", photo: "https://", impp: "xmpp:name@example.org", bday: "YYYY-MM-DD or --MM-DD" };

export default async function mycard(ctx) {
  const [card, views] = await Promise.all([ctx.list("card"), ctx.list("views")]);
  const entries = (card.entries || []).filter((e) => e && e.id);
  // The list holds summaries (12 §2); each view's update and remove are at its self.
  const vs = await Promise.all((views.views || []).filter((v) => v && v.id)
    .map((v) => (v.links?.self?.href ? ctx.get(v.links.self.href).catch(() => v) : v)));
  const run = async (p, done) => {
    try { await p; if (done) toast(done); } catch (e) { toast(e.message, "error"); }
    ctx.redraw();
  };

  const add = card.actions?.["add-entry"]
    ? h("button", { type: "button", class: "btn primary", onclick: () => entrySheet(card.actions["add-entry"], null).then((b) => b && run(ctx.host.act(card.actions["add-entry"], b))) }, icon("plus"), "Add")
    : null;
  const newView = views.actions?.create
    ? h("button", { type: "button", class: "btn quiet", onclick: () => viewSheet(null).then((r) => r?.name && run(ctx.host.act(views.actions.create, { name: r.name }))) }, icon("plus"), "New view")
    : null;

  // The grid: one row per entry, one column per view.
  const head = h("tr", null, h("th", { scope: "col" }, h("span", { class: "visually-hidden" }, "Entry")),
    vs.map((v) => h("th", { scope: "col" }, h("button", { type: "button", title: "Rename or remove", onclick: () => viewSheet(v).then((r) => {
      if (!r) return;
      if (r.remove) confirmSheet(`Remove the view ${v.name}?`, "Remove").then((yes) => yes && run(ctx.host.act(v.actions.remove), "Removed"));
      else run((async () => {
        if (r.name && r.name !== v.name) await ctx.host.act(v.actions.update, { name: r.name });
        if (r.policy && v.actions?.policy) await ctx.host.act(v.actions.policy, r.policy);
      })(), r.policy ? "Saved" : null);
    }) }, v.name))));
  const order = [...PROPS, ...[...new Set(entries.map((e) => e.property))].filter((p) => !PROPS.includes(p))];
  const body = [];
  for (const prop of order) {
    const group = entries.filter((e) => e.property === prop);
    if (!group.length) continue;
    body.push(h("tr", { class: "group" }, h("td", { colspan: vs.length + 1 }, h("h3", null, PROP_LABEL[prop] || prop))));
    for (const e of group) {
      const text = showEntry(e);
      body.push(h("tr", null,
        h("td", { class: "entry" }, h("button", { type: "button", onclick: () => entrySheet(e.actions?.update, e).then((b) => {
          if (!b) return;
          if (b.remove) confirmSheet(`Remove ${text}?`, "Remove").then((yes) => yes && run(ctx.host.act(e.actions.remove), "Removed"));
          else run(ctx.host.act(e.actions.update, b));
        }) }, h("span", { class: "val" }, breakable(text) || "(empty)"), e.label ? h("span", { class: "lab" }, e.label) : null)),
        vs.map((v) => {
          const on = (v.entries || []).includes(e.id);
          const box = h("input", { type: "checkbox", checked: on, "aria-label": `${v.name}: ${PROP_LABEL[e.property] || e.property} ${text}`, disabled: !v.actions?.update });
          box.addEventListener("change", () => {
            const ids = entries.map((x) => x.id);
            const set = new Set(v.entries || []);
            if (box.checked) set.add(e.id); else set.delete(e.id);
            box.disabled = true;
            run(ctx.host.act(v.actions.update, { entries: ids.filter((i) => set.has(i)) }));
          });
          return h("td", { class: "toggle" }, h("label", { class: "check" }, box, h("i", null, icon("check"))));
        })));
    }
  }
  const grid = entries.length
    ? h("div", { class: "panel grid-wrap" }, h("table", { class: "grid-card", style: { minWidth: `${170 + vs.length * 58}px` } }, h("thead", null, head), h("tbody", null, body)))
    : h("div", { class: "panel empty" }, icon("card"), h("h2", null, "No entries"), add?.cloneNode(true));
  if (!entries.length && add) grid.querySelector(".btn").addEventListener("click", () => add.click());

  const page = h("div", null, top("My card", { actions: add }),
    h("div", { class: "section-head" }, h("h3", null, `Views · ${vs.length}`), newView),
    grid);
  page.dataset.title = "My card";
  page.dataset.wide = String(vs.length > 3);
  return page;
}

// Let an address or link wrap after "@" or "/" before it wraps mid-word.
function breakable(text) {
  if (text) text = text.replace(/-/g, "‑"); // no break at a hyphen: "Co-op", "512-555"
  if (!text || !/[@/]/.test(text)) return text;
  return text.split(/(?<=[@/])/).flatMap((part, i) => (i ? [h("wbr"), part] : [part]));
}

// Add or edit an entry. Answers the body to post, { remove: true }, or null.
function entrySheet(action, entry) {
  const fields = action?.fields || {};
  return sheet(entry ? PROP_LABEL[entry.property] || entry.property : "Add entry", (form, close) => {
    const prop = h("select", { name: "property", "aria-label": "Property" },
      PROPS.map((p) => h("option", { value: p }, PROP_LABEL[p])));
    const label = h("input", { type: "text", name: "label", list: "labels", value: entry?.label || "", maxlength: fields.label?.max || 40 });
    const labels = h("datalist", { id: "labels" }, ["mobile", "home", "work"].map((l) => h("option", { value: l })));
    const value = h("input", { type: "text", name: "value", maxlength: fields.value?.max || 1024 });
    const parts = Object.fromEntries(ADR_PARTS.map((p) => [p, h("input", { type: "text", name: p, maxlength: fields[p]?.max || 200, autocomplete: { "street-address": "street-address", locality: "address-level2", region: "address-level1", "postal-code": "postal-code", "country-name": "country-name" }[p] })]));
    const adrBox = h("div", null,
      field(ADR_LABEL["street-address"], parts["street-address"]),
      h("div", { class: "fields-2" }, field(ADR_LABEL.locality, parts.locality), field(ADR_LABEL.region, parts.region)),
      h("div", { class: "fields-2" }, field(ADR_LABEL["postal-code"], parts["postal-code"]), field(ADR_LABEL["country-name"], parts["country-name"])));
    const valueBox = field("Value", value);
    const shape = () => {
      const p = entry ? entry.property : prop.value;
      const isAdr = p === "adr";
      adrBox.hidden = !isAdr;
      valueBox.hidden = isAdr;
      value.type = INPUT[p] || "text";
      value.placeholder = HINT[p] || "";
      value.inputMode = p === "tel" ? "tel" : "";
    };
    if (entry) {
      if (entry.value && typeof entry.value === "object") for (const p of ADR_PARTS) parts[p].value = entry.value[p] || "";
      else value.value = entry.value ?? "";
    } else {
      prop.addEventListener("change", shape);
    }
    shape();
    const err = h("p", { class: "error-text", role: "alert", hidden: true });
    const save = h("button", { type: "submit", class: "btn primary" }, entry ? "Save" : "Add");
    save.addEventListener("click", (e) => {
      e.preventDefault();
      const p = entry ? entry.property : prop.value;
      const body = { label: label.value.trim() };
      if (!entry) body.property = p;
      if (p === "adr") {
        for (const k of ADR_PARTS) body[k] = parts[k].value.trim();
        if (!ADR_PARTS.some((k) => body[k])) { err.textContent = "Address is empty."; err.hidden = false; return; }
      } else {
        body.value = value.value.trim();
        if (!body.value) { err.textContent = "Value is empty."; err.hidden = false; return; }
      }
      close(body);
    });
    form.append(h("div", null,
      entry ? null : field("Property", prop),
      valueBox, adrBox,
      h("div", { style: { marginTop: "14px" } }, field("Label", label)), labels, err),
      h("div", { class: "sheet-foot" },
        entry?.actions?.remove ? h("button", { type: "button", class: "btn danger", onclick: async () => {
          close({ remove: true });
        } }, "Remove") : null,
        h("span", { class: "spacer" }),
        h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), save));
  });
}

function viewSheet(view) {
  return sheet(view ? view.name : "New view", (form, close) => {
    const name = h("input", { type: "text", name: "name", value: view?.name || "", maxlength: 40, required: true });
    const save = h("button", { type: "submit", class: "btn primary" }, view ? "Save" : "Make view");
    let policy = null;
    save.addEventListener("click", (e) => { e.preventDefault(); if (name.value.trim()) close({ name: name.value.trim(), policy }); });
    const pol = view?.actions?.policy
      ? h("div", { class: "sheet-policy" }, h("h4", null, "Messages"), policyPanel(view.actions.policy, view, (b) => { policy = b; }, { live: false }))
      : null;
    form.append(field("Name", name), pol, h("div", { class: "sheet-foot" },
      view?.actions?.remove ? h("button", { type: "button", class: "btn danger", onclick: async () => {
        close({ remove: true });
      } }, "Remove view") : null,
      h("span", { class: "spacer" }),
      h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), save));
  });
}
