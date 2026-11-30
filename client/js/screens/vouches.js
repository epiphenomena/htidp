// My vouches (12 section 10): add a chain by pasting it or opening a file, choose the views that
// show it, remove it.
import { h, icon, toast, sheet, confirmSheet, field, busy, timeEl } from "../ui.js";
import { top } from "../parts.js";
import { HostError } from "../api.js";

export default async function vouches(ctx) {
  const page = h("div", null, top("Vouches", { back: "#/account" }));
  page.dataset.title = "Vouches";
  let list;
  try {
    list = await ctx.list("vouches");
  } catch (e) {
    if (!(e instanceof HostError && e.status === 404)) throw e;
    page.append(h("div", { class: "empty" }, icon("shield"), h("h2", null, "No vouches on this host")));
    return page;
  }
  const add = list.actions?.add;
  const viewOptions = add?.fields?.views?.options || [];
  const viewName = Object.fromEntries(viewOptions.map((o) => [o.value, o.label]));
  const items = await Promise.all((list.vouches || []).map((s) => ctx.get(s.links.self.href)));

  const rows = items.map((v) => {
    const views = h("button", { type: "button", class: "btn" }, "Views");
    views.addEventListener("click", async () => {
      const opts = v.actions?.update?.fields?.views?.options || viewOptions;
      const picked = await sheet("Views", (form, close) => {
        const boxes = opts.map((o) => [o.value, h("input", { type: "checkbox", value: o.value, checked: (v.views || []).includes(o.value) })]);
        form.append(h("div", { class: "check-list" }, boxes.map(([val, b]) => h("label", { class: "check-row" },
          h("span", { class: "check" }, b, h("i", null, icon("check"))), viewName[val] || val))),
        h("div", { class: "sheet-foot" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"),
          h("button", { type: "submit", class: "btn primary", onclick: (e) => { e.preventDefault(); close(boxes.filter(([, b]) => b.checked).map(([val]) => val)); } }, "Save")));
      });
      if (!picked) return;
      try { await ctx.host.act(v.actions.update, { views: picked }); } catch (e) { toast(e.message, "error"); }
      ctx.redraw();
    });
    const remove = h("button", { type: "button", class: "btn danger" }, "Remove");
    remove.addEventListener("click", async () => {
      if (!(await confirmSheet(`Remove ${v.org}: ${v.role}?`, "Remove"))) return;
      try { await ctx.host.act(v.actions.remove); ctx.host.forget(v.links.self.href); } catch (e) { toast(e.message, "error"); }
      ctx.redraw();
    });
    return h("li", { class: "vouch-row", "data-org": v.org },
      icon("shield", "ico"),
      h("div", { class: "text" },
        h("div", { class: "val" }, h("b", null, v.org), ` · ${v.role}`),
        h("div", { class: "lab" }, timeEl(v.until, "until"), ` · ${v.chain.length} ${v.chain.length === 1 ? "link" : "links"}`),
        h("div", { class: "chips" }, (v.views || []).length ? v.views.map((id) => h("span", { class: "chip" }, viewName[id] || id)) : h("span", { class: "chip off" }, "No view"))),
      h("div", { class: "row-actions" }, v.actions?.update ? views : null, v.actions?.remove ? remove : null));
  });
  page.append(h("div", { class: "panel" }, rows.length ? h("ul", { class: "vouch-rows" }, rows) : h("p", { class: "panel-pad empty-line" }, "None")));

  if (add) page.append(addForm(ctx, add, viewOptions));
  return page;
}

// A chain as pasted: a JSON list, an object with `chain`, or JWSs one after another.
function chainOf(text) {
  const t = text.trim();
  if (t.startsWith("[") || t.startsWith("{")) {
    const v = JSON.parse(t);
    return Array.isArray(v) ? v : v.chain;
  }
  return t.split(/[\s,]+/).filter(Boolean);
}

function addForm(ctx, add, viewOptions) {
  const text = h("textarea", { name: "chain", rows: 4, class: "mono", spellcheck: "false", autocapitalize: "off" });
  const file = h("input", { type: "file", accept: ".json,.txt,application/json,text/plain", class: "visually-hidden", tabindex: "-1" });
  const open = h("button", { type: "button", class: "btn quiet" }, icon("upload"), "Open file");
  open.addEventListener("click", () => file.click());
  file.addEventListener("change", async () => { const f = file.files?.[0]; if (f) text.value = await f.text(); });
  const boxes = viewOptions.map((o) => [o.value, h("input", { type: "checkbox", name: "views", value: o.value })]);
  const go = h("button", { type: "submit", class: "btn primary" }, icon("plus"), "Add");
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const form = h("form", { class: "panel panel-pad" },
    h("div", { class: "field" }, h("span", { class: "field-head" }, "Chain", open, file), text),
    boxes.length ? h("div", { class: "field" }, h("span", null, "Views"), h("div", { class: "check-list" }, boxes.map(([, b], i) => h("label", { class: "check-row" },
      h("span", { class: "check" }, b, h("i", null, icon("check"))), viewOptions[i].label)))) : null,
    err, h("div", { style: { marginTop: "16px" } }, go));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      err.hidden = true;
      let chain;
      try { chain = chainOf(text.value); } catch { err.textContent = "Not a chain"; err.hidden = false; return; }
      try {
        await ctx.host.act(add, { chain, views: boxes.filter(([, b]) => b.checked).map(([v]) => v) });
        toast("Added");
        ctx.redraw();
      } catch (x) {
        const fe = x instanceof HostError ? x.fieldErrors() : {};
        err.textContent = fe.chain || Object.values(fe)[0] || x.message;
        err.hidden = false;
      }
    })();
  });
  return h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Add a vouch")), form);
}
