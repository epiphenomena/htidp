// Connect: show an invite as a QR code, or scan or paste someone else's and accept it.
import { h, icon, avatar, toast, field, busy, timeEl } from "../ui.js";
import { readInvite, HostError } from "../api.js";
import { photoUrl, values } from "../card.js";
import { top, viewPicker, cardLines, EXPIRY } from "../parts.js";
import { qrSvg, scan } from "../qr.js";
import { myKeys } from "../mykeys.js";
import { keepInPerson } from "../contactkeys.js";

// What this screen holds between draws: the invite just made, and the one being previewed.
const state = { made: null, madeFor: null, view: null, preview: null, previewUrl: "", acceptView: null, stop: null };

export default async function connect(ctx, mode, query) {
  state.stop?.();
  state.stop = null;
  const params = new URLSearchParams(query || "");
  if (params.get("invite")) {
    state.previewUrl = params.get("invite");
    state.preview = null;
    mode = "scan";
  }
  mode = mode || "show";
  const tabs = h("div", { class: "tabs", role: "tablist" },
    tab("Show", mode === "show", () => ctx.go("#/connect/show")),
    tab("Scan", mode === "scan", () => ctx.go("#/connect/scan")));
  const body = mode === "scan" ? await scanView(ctx) : await showView(ctx);
  const page = h("div", null, top("Connect"), tabs, body);
  page.dataset.title = "Connect";
  return page;
}

function tab(label, on, go) {
  return h("button", { type: "button", role: "tab", "aria-selected": on ? "true" : "false", onclick: on ? null : go }, label);
}

// -- show

async function showView(ctx) {
  const invites = await ctx.list("invites");
  const create = invites.actions?.create;
  if (!create) return h("p", { class: "empty" }, "Invites are closed");
  const viewOptions = create.fields?.view?.options || [];
  if (state.madeFor !== ctx.host.acct.id) { state.made = null; state.madeFor = ctx.host.acct.id; }
  // The invite made here, as the host shows it now (it may have been used or revoked).
  const live = state.made && (invites.invites || []).find((i) => i.id === state.made.id);
  if (live) return inviteCard(ctx, live, viewOptions, (await myKeys(ctx).catch(() => null))?.res?.["root-kid"]);
  state.made = null;
  state.view = viewOptions.some((o) => o.value === state.view) ? state.view : viewOptions[0]?.value;

  const f = create.fields || {};
  const name = h("input", { type: "text", name: "name", value: ctx.owner?.name || "", maxlength: f.name?.max });
  const note = h("input", { type: "text", name: "note", maxlength: f.note?.max });
  const uses = h("input", { type: "number", name: "uses", min: 1, max: f.uses?.max, value: 1, inputmode: "numeric" });
  const expires = h("select", { name: "expires" }, EXPIRY.filter((e) => !f.expires?.max || e.value <= f.expires.max)
    .map((e) => h("option", { value: e.value, selected: e.value === 604800 }, e.label)));
  const review = h("input", { type: "checkbox", name: "review" });
  const make = h("button", { type: "submit", class: "btn primary big block" }, icon("connect"), "Make invite");
  const form = h("form", { class: "panel panel-pad" },
    h("h3", { style: { marginBottom: "10px" } }, "They see"),
    viewPicker(viewOptions, state.view, (v) => { state.view = v; }, "View for this invite"),
    h("details", { class: "more", style: { marginTop: "16px" } }, h("summary", null, "Options"),
      h("div", { style: { marginTop: "10px" } },
        "name" in f ? field("My name", name) : null,
        "note" in f ? field("Note", note) : null,
        h("div", { class: "fields-2" }, "uses" in f ? field("Uses", uses) : null, "expires" in f ? field("Open for", expires) : null),
        "review" in f ? h("label", { class: "check-row" }, h("span", { class: "check" }, review, h("i", null, icon("check"))), "Approve each one") : null)),
    h("div", { style: { marginTop: "18px" } }, make));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(make, async () => {
      try {
        const body = { view: state.view, name: name.value.trim() || undefined, note: note.value.trim() || undefined,
          uses: Number(uses.value) || 1, expires: Number(expires.value), review: review.checked };
        const r = await ctx.host.act(create, body);
        state.made = r.data;
        ctx.redraw();
      } catch (x) { toast(x.message, "error"); }
    })();
  });
  return form;
}

// rootKid: the owner's published root, which only the drawn code carries (20 section 10.1).
function inviteCard(ctx, inv, viewOptions, rootKid) {
  const viewName = viewOptions.find((o) => o.value === inv.view)?.label || inv.view;
  const copy = h("button", { type: "button", class: "btn" }, icon("copy"), "Copy link");
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(inv.url); toast("Copied"); } catch { toast("Copy failed", "error"); }
  });
  const share = navigator.share ? h("button", { type: "button", class: "btn" }, icon("share"), "Share") : null;
  share?.addEventListener("click", () => navigator.share({ title: inv.name || "Invite", url: inv.url }).catch(() => {}));
  const again = h("button", { type: "button", class: "btn quiet" }, icon("plus"), "New invite");
  again.addEventListener("click", () => { state.made = null; ctx.redraw(); });
  return h("div", { class: "panel qr-wrap" },
    h("div", { class: "qr", "data-keyed": rootKid ? "" : null }, qrSvg(rootKid ? `${inv.url}#k=${rootKid}` : inv.url, "Invite QR code")),
    h("p", { class: "qr-facts" },
      h("span", null, viewName),
      h("span", null, `${inv["uses-left"]} ${inv["uses-left"] === 1 ? "use" : "uses"} left`),
      inv.expires ? h("span", null, timeEl(inv.expires, "Expires")) : null,
      inv.review ? h("span", null, "Approve each") : null),
    h("p", { class: "link-box", "data-invite-url": "" }, inv.url),
    h("div", { class: "row-actions", style: { justifyContent: "center" } }, copy, share, again));
}

// -- scan or paste

async function scanView(ctx) {
  const conns = await ctx.list("connections");
  const accept = conns.actions?.accept;
  const wrap = h("div");
  if (!accept) return h("p", { class: "empty" }, "Accepting is closed");

  if (state.preview && state.preview.url === state.previewUrl) {
    wrap.append(previewCard(ctx, accept, state.preview.invite, state.previewUrl, state.preview.k));
    return wrap;
  }

  const input = h("input", { type: "url", name: "invite", placeholder: "https://", value: state.previewUrl, "aria-label": "Invite link",
    autocomplete: "off", spellcheck: "false", autocapitalize: "off" });
  const go = h("button", { type: "submit", class: "btn primary" }, "Preview");
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const open = async (url) => {
    err.hidden = true;
    const u = url.trim();
    try {
      const parsed = new URL(u);
      // A link to this app carrying an invite: take the invite out of it.
      const inner = new URLSearchParams(parsed.hash.split("?")[1] || "").get("invite");
      // An in-person code: keep its root kid, and send the link without the fragment.
      const target = new URL(inner || u);
      const k = new URLSearchParams(target.hash.slice(1)).get("k");
      target.hash = "";
      const plain = target.href;
      const invite = await readInvite(plain);
      state.previewUrl = plain;
      state.preview = { url: plain, invite, k: k && /^sha256:[A-Za-z0-9_-]{43}$/.test(k) ? k : null };
      ctx.redraw();
    } catch (x) {
      err.textContent = x instanceof TypeError ? "Not a link." : x.status === 410 ? "This invite is used up or expired." : x.status === 404 ? "No invite at that link." : x.message;
      err.hidden = false;
    }
  };
  const paste = h("form", { class: "inline-form" }, input, go);
  paste.addEventListener("submit", (e) => { e.preventDefault(); busy(go, () => open(input.value))(); });

  const video = h("video", { muted: true, playsinline: true, "aria-label": "Camera" });
  const cam = h("div", { class: "scanner", hidden: true }, video, h("div", { class: "frame" }));
  const start = h("button", { type: "button", class: "btn big block" }, icon("camera"), "Scan with camera");
  start.addEventListener("click", async () => {
    try {
      cam.hidden = false;
      start.hidden = true;
      state.stop = await scan(video, (text) => { state.stop = null; input.value = text; open(text); });
      window.addEventListener("hashchange", () => { state.stop?.(); state.stop = null; }, { once: true });
    } catch {
      cam.hidden = true;
      start.hidden = false;
      toast("No camera", "error");
    }
  });
  const hasCamera = !!navigator.mediaDevices?.getUserMedia;
  wrap.append(h("div", { class: "panel panel-pad" },
    hasCamera ? [cam, start, h("div", { class: "or" }, "or")] : null,
    h("div", { class: "field" }, h("span", { "aria-hidden": "true" }, "Invite link"), paste), err));
  return wrap;
}

function previewCard(ctx, accept, inv, url, k) {
  const f = accept.fields || {};
  const viewOptions = f.view?.options || [];
  state.acceptView = viewOptions.some((o) => o.value === state.acceptView) ? state.acceptView : viewOptions[0]?.value;
  const theirName = values(inv.card, "name")[0]?.text || inv.name || "";
  const name = h("input", { type: "text", name: "name", value: ctx.owner?.name || "", maxlength: f.name?.max });
  const note = h("input", { type: "text", name: "note", maxlength: f.note?.max });
  const ok = h("button", { type: "submit", class: "btn primary big block" }, icon("check"), `Connect with ${inv.name || theirName}`);
  const cancel = h("button", { type: "button", class: "btn quiet block" }, "Cancel");
  cancel.addEventListener("click", () => { state.preview = null; state.previewUrl = ""; ctx.go("#/connect/scan"); });
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const form = h("form", null,
    h("div", { class: "panel" },
      h("div", { class: "preview-head" }, avatar(theirName, photoUrl(inv.card), "lg"),
        h("div", { class: "text" }, h("div", { class: "name" }, inv.name || theirName),
          theirName && theirName !== inv.name ? h("div", { class: "sub" }, theirName) : null,
          inv.expires ? h("div", { class: "sub" }, timeEl(inv.expires, "Expires")) : null,
          k ? h("div", { class: "sub mono", "data-k": k }, icon("key"), " ", k.slice(7, 19)) : null)),
      inv.note ? h("p", { class: "note-quote", style: { margin: "0 18px 16px" } }, inv.note) : null,
      cardLines(inv.card)),
    h("section", { class: "section" },
      h("div", { class: "section-head" }, h("h3", null, "They see")),
      h("div", { class: "panel panel-pad" },
        viewPicker(viewOptions, state.acceptView, (v) => { state.acceptView = v; }, "View for them"),
        h("details", { class: "more", style: { marginTop: "14px" } }, h("summary", null, "Options"),
          h("div", { style: { marginTop: "10px" } }, "name" in f ? field("My name", name) : null, "note" in f ? field("Note", note) : null)))),
    h("div", { style: { marginTop: "20px", display: "grid", gap: "8px" } }, ok, cancel), err);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(ok, async () => {
      err.hidden = true;
      try {
        const r = await ctx.host.act(accept, { invite: url, view: state.acceptView, name: name.value.trim() || undefined, note: note.value.trim() || undefined });
        state.preview = null;
        state.previewUrl = "";
        const id = r.data?.id || (r.location || "").split("/").pop();
        if (id && k) keepInPerson(ctx, id, k);
        ctx.go(id ? `#/c/${encodeURIComponent(id)}` : "#/");
      } catch (x) {
        const fe = x instanceof HostError ? x.fieldErrors() : {};
        err.textContent = Object.values(fe)[0] || (x.problem?.["peer-status"] === 410 ? "This invite is used up or expired." : x.message);
        err.hidden = false;
      }
    })();
  });
  return form;
}
