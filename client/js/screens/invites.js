// Invites: the live ones, with uses left, expiry, and revoke.
import { h, icon, toast, sheet, confirmSheet, timeEl } from "../ui.js";
import { top } from "../parts.js";
import { qrSvg } from "../qr.js";

export default async function invites(ctx) {
  const list = await ctx.list("invites");
  const viewName = Object.fromEntries((list.actions?.create?.fields?.view?.options || []).map((o) => [o.value, o.label]));
  const items = (list.invites || []).filter((i) => i && i.id);
  const make = h("a", { class: "btn primary", href: "#/connect/show" }, icon("plus"), "New invite");
  const rows = items.map((inv) => {
    const revoke = inv.actions?.revoke ? h("button", { type: "button", class: "btn danger" }, "Revoke") : null;
    revoke?.addEventListener("click", async () => {
      if (!(await confirmSheet("Revoke this invite?", "Revoke"))) return;
      try { await ctx.host.act(inv.actions.revoke); toast("Revoked"); } catch (e) { toast(e.message, "error"); }
      ctx.redraw();
    });
    const qr = h("button", { type: "button", class: "mini-qr", "aria-label": "Show QR code", onclick: () => showQr(inv) }, qrSvg(inv.url, ""));
    return h("li", { class: "invite-row" }, qr,
      h("div", { class: "text" },
        h("div", { class: "title" }, inv.note || viewName[inv.view] || inv.view),
        h("div", { class: "facts" }, [
          inv.note ? viewName[inv.view] || inv.view : null,
          `${inv["uses-left"]} ${inv["uses-left"] === 1 ? "use" : "uses"} left`,
        ].filter(Boolean).join(" · "), inv.expires ? [" · ", timeEl(inv.expires, "expires")] : null, inv.review ? " · approve each" : null)),
      revoke);
  });
  const page = h("div", null, top("Invites", { actions: make }),
    rows.length ? h("ul", { class: "list panel" }, rows)
      : h("div", { class: "empty" }, icon("invites"), h("h2", null, "No live invites"), h("a", { class: "btn primary big", href: "#/connect/show" }, icon("connect"), "Make invite")));
  page.dataset.title = "Invites";
  return page;
}

function showQr(inv) {
  return sheet("Invite", (form, close) => {
    const copy = h("button", { type: "button", class: "btn" }, icon("copy"), "Copy link");
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(inv.url); toast("Copied"); } catch { toast("Copy failed", "error"); }
    });
    form.append(h("div", { class: "qr-wrap", style: { padding: "0" } }, h("div", { class: "qr" }, qrSvg(inv.url, "Invite QR code")),
      h("p", { class: "link-box" }, inv.url)),
    h("div", { class: "sheet-foot" }, copy, h("button", { type: "button", class: "btn primary", onclick: () => close(null) }, "Done")));
  });
}
