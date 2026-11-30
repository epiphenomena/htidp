// A message policy (30 section 2.1): may send, kinds, highest urgency. One panel serves a
// contact (with "Use the view's") and a view. Blocking is may send off; nothing more is said.
import { h } from "./ui.js";

// action: the policy action; cur: the resource ({ "may-send", kinds, urgency, policy? });
// post(body) sends it. withView: show "Use the view's" (a contact).
// live false: post only records the change (a sheet saves it), so nothing is disabled.
export function policyPanel(action, cur, post, { withView = false, live = true } = {}) {
  const f = action.fields || {};
  const usingView = withView && cur.policy !== "own";
  const kinds = new Set(cur.kinds || ["text"]);
  const lock = (el) => { if (usingView) el.disabled = true; return el; };

  const may = lock(h("input", { type: "checkbox", role: "switch", name: "may-send", checked: cur["may-send"] !== false, "aria-label": "May send" }));
  const kindBoxes = (f.kinds?.options || []).map((o) => {
    const b = lock(h("input", { type: "checkbox", name: "kinds", value: o.value, checked: kinds.has(o.value) || o.value === "text" }));
    if (o.value === "text") b.disabled = true; // text is always in kinds
    return [o, b];
  });
  const urg = lock(h("select", { name: "urgency", "aria-label": "Highest urgency" },
    (f.urgency?.options || []).map((o) => h("option", { value: o.value, selected: o.value === cur.urgency }, o.label))));

  const own = () => {
    const body = { "may-send": may.checked, kinds: kindBoxes.filter(([, b]) => b.checked).map(([o]) => o.value), urgency: urg.value };
    for (const k of Object.keys(body)) if (!f[k]) delete body[k];
    return body;
  };
  const changed = () => {
    if (live) for (const el of [may, urg, ...kindBoxes.map(([, b]) => b)]) el.disabled = true;
    post(own());
  };
  may.addEventListener("change", changed);
  urg.addEventListener("change", changed);
  kindBoxes.forEach(([, b]) => b.addEventListener("change", changed));

  let viewRow = null;
  if (withView && f["use-view"]) {
    const v = h("input", { type: "checkbox", role: "switch", name: "use-view", checked: usingView, "aria-label": "Use the view's" });
    v.addEventListener("change", () => { v.disabled = true; post(v.checked ? { "use-view": true } : own()); });
    viewRow = h("li", null, h("div", { class: "text" }, h("div", { class: "val" }, "Use the view's")), h("label", { class: "switch" }, v, h("i")));
  }

  return h("ul", { class: "share-rows policy", "data-policy": usingView ? "view" : "own" },
    viewRow,
    f["may-send"] ? h("li", null, h("div", { class: "text" }, h("div", { class: "val" }, "May send")), h("label", { class: "switch" }, may, h("i"))) : null,
    kindBoxes.length && (may.checked || !live) ? h("li", { class: "kinds" }, h("div", { class: "text" }, h("div", { class: "val" }, "Kinds"),
      h("div", { class: "checks" }, kindBoxes.map(([o, b]) => h("label", { class: "pick" }, b, h("span", null, o.label)))))) : null,
    f.urgency && (may.checked || !live) ? h("li", null, h("div", { class: "text" }, h("div", { class: "val" }, "Highest urgency")), urg) : null);
}
