// Requests (31): the contact form, on or off with its link, and the notes strangers left through
// it. Each note is shown as what they said, not as a verified fact. Invite makes a one-use invite
// and shows its link to send to the number or address they gave.
import { h, icon, toast, sheet, confirmSheet, busy, timeEl } from "../ui.js";
import { top } from "../parts.js";
import { qrSvg } from "../qr.js";

export default async function requests(ctx) {
  const owner = await ctx.get(ctx.host.ownerUrl);
  const run = async (p, done) => {
    try { await p; if (done) toast(done); } catch (e) { toast(e.message, "error"); }
    ctx.redraw();
  };
  const sections = [];
  if (owner.links?.["contact-form"]) sections.push(await formSection(ctx, owner.links["contact-form"].href, run));
  if (owner.links?.requests) sections.push(await requestSection(ctx, owner.links.requests.href, run));
  const page = h("div", null, top("Requests", { back: "#/m" }), sections);
  page.dataset.title = "Requests";
  return page;
}

async function formSection(ctx, href, run) {
  const form = await ctx.get(href);
  const upd = form.actions?.update;
  const on = h("input", { type: "checkbox", role: "switch", name: "on", checked: !!form.on, disabled: !upd, "aria-label": "Contact form" });
  on.addEventListener("change", () => { on.disabled = true; run(ctx.host.act(upd, { on: on.checked }), on.checked ? "On" : "Off"); });
  const renew = upd?.fields?.renew && form.on ? h("button", { type: "button", class: "btn quiet" }, icon("refresh"), "New link") : null;
  renew?.addEventListener("click", async () => {
    if (await confirmSheet("Make a new link? The old one stops working.", "New link")) run(ctx.host.act(upd, { on: true, renew: true }), "New link");
  });
  const copy = h("button", { type: "button", class: "btn" }, icon("copy"), "Copy link");
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(form.url); toast("Copied"); } catch { toast("Copy failed", "error"); }
  });
  const qr = form.on && form.url
    ? h("button", { type: "button", class: "mini-qr", "aria-label": "Show QR code", onclick: () => showLink("Contact form", form.url) }, qrSvg(form.url, "")) : null;
  return h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Contact form")),
    h("div", { class: "panel", "data-contact-form": form.on ? "on" : "off" },
      h("ul", { class: "share-rows" }, h("li", null, h("div", { class: "text" }, h("div", { class: "val" }, "Contact form"), h("div", { class: "lab" }, form.on ? "On" : "Off")),
        h("label", { class: "switch" }, on, h("i")))),
      form.on && form.url ? h("div", { class: "form-link" }, qr, h("p", { class: "link-box", "data-form-url": "" }, form.url)) : null,
      form.on && form.url ? h("div", { class: "meta" }, copy, renew) : null));
}

async function requestSection(ctx, href, run) {
  const list = await ctx.get(href);
  const items = await Promise.all((list.requests || []).filter((r) => r?.links?.self)
    .map((r) => ctx.get(r.links.self.href).catch(() => null)));
  const rows = items.filter(Boolean).map((r) => {
    const how = r.tel ? { kind: "tel", text: r.tel } : r.email ? { kind: "email", text: r.email } : null;
    const invite = r.actions?.invite ? h("button", { type: "button", class: "btn primary" }, icon("plus"), "Invite") : null;
    invite?.addEventListener("click", busy(invite, async () => {
      const opts = r.actions.invite.fields?.view?.options || [];
      const view = opts.length === 1 ? opts[0].value : await pickView(opts);
      if (!view) return;
      try {
        const res = await ctx.host.act(r.actions.invite, { view });
        const inv = res.data || {};
        await showLink(`Invite for ${r.name}`, inv.url, how);
      } catch (e) { toast(e.message, "error"); }
      ctx.redraw();
    }));
    const del = r.actions?.delete ? h("button", { type: "button", class: "btn danger" }, "Delete") : null;
    del?.addEventListener("click", async () => {
      if (await confirmSheet(`Delete the request from ${r.name}?`, "Delete")) run(ctx.host.act(r.actions.delete), "Deleted");
    });
    return h("li", { class: "request", "data-request": r.id },
      h("div", { class: "req-head" }, h("b", { class: "name" }, r.name),
        how ? h("span", { class: "how" }, icon(how.kind), how.text) : null,
        timeEl(r.received)),
      h("p", { class: "note-quote" }, r.message),
      h("div", { class: "row-actions" }, invite, del));
  });
  return h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Requests")),
    rows.length ? h("ul", { class: "list panel requests" }, rows) : h("div", { class: "panel" }, h("p", { class: "panel-pad", style: { color: "var(--ink-3)" } }, "No requests")));
}

function pickView(opts) {
  return sheet("Share which view", (form, close) => {
    form.append(h("div", { class: "row-actions stack" },
      opts.map((o) => h("button", { type: "button", class: "btn", onclick: () => close(o.value) }, o.label))),
    h("div", { class: "sheet-foot" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel")));
  });
}

// The link, a QR code, and a way to send it to the number or address the request gave.
function showLink(title, url, how) {
  return sheet(title, (form, close) => {
    const copy = h("button", { type: "button", class: "btn" }, icon("copy"), "Copy link");
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(url); toast("Copied"); } catch { toast("Copy failed", "error"); }
    });
    const send = how?.kind === "tel"
      ? h("a", { class: "btn", href: `sms:${how.text.replace(/[\s().-]/g, "")}?body=${encodeURIComponent(url)}` }, icon("impp"), "Text")
      : how?.kind === "email"
        ? h("a", { class: "btn", href: `mailto:${encodeURIComponent(how.text)}?body=${encodeURIComponent(url)}` }, icon("email"), "Email")
        : null;
    form.append(h("div", { class: "qr-wrap", style: { padding: "0" } }, h("div", { class: "qr" }, qrSvg(url, "QR code")),
      h("p", { class: "link-box", "data-invite-url": "" }, url)),
    h("div", { class: "sheet-foot" }, copy, send, h("button", { type: "button", class: "btn primary", onclick: () => close(null) }, "Done")));
  });
}
