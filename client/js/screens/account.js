// Account: my name, export, import, the host, and the accounts kept on this device.
import { h, icon, avatar, toast, sheet, confirmSheet, field, busy } from "../ui.js";
import { accounts, useAccount, forgetAccount } from "../api.js";
import { top } from "../parts.js";
import { notifications } from "../push.js";

export default async function account(ctx) {
  const owner = await ctx.get(ctx.host.ownerUrl);
  const acts = owner.actions || {};
  const me = ctx.host.acct;

  const rename = acts.update ? h("button", { type: "button", class: "btn quiet" }, "Rename") : null;
  rename?.addEventListener("click", async () => {
    const v = await sheet("Name", (form, close) => {
      const input = h("input", { type: "text", name: "name", value: owner.name || "", maxlength: acts.update.fields?.name?.max || 80, required: true });
      const save = h("button", { type: "submit", class: "btn primary" }, "Save");
      save.addEventListener("click", (e) => { e.preventDefault(); if (input.value.trim()) close(input.value.trim()); });
      form.append(field("Name", input), h("div", { class: "sheet-foot" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), save));
    });
    if (!v) return;
    try { await ctx.host.act(acts.update, { name: v }); ctx.host.rename(v); } catch (e) { toast(e.message, "error"); }
    ctx.redraw();
  });

  const exp = acts.export ? h("button", { type: "button", class: "btn" }, icon("download"), "Export") : null;
  exp?.addEventListener("click", busy(exp, async () => {
    try {
      const blob = await ctx.host.download(acts.export);
      const a = h("a", { href: URL.createObjectURL(blob), download: `htidp-${(owner.name || "export").replace(/[^\p{L}\p{N}_-]+/gu, "-")}.json` });
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (e) { toast(e.message, "error"); }
  }));

  let imp = null;
  if (acts.import) {
    const file = h("input", { type: "file", accept: "application/json,.json", class: "visually-hidden", tabindex: "-1" });
    imp = h("button", { type: "button", class: "btn" }, icon("upload"), "Import");
    imp.addEventListener("click", () => file.click());
    file.addEventListener("change", async () => {
      const f = file.files?.[0];
      if (!f) return;
      let data;
      try { data = JSON.parse(await f.text()); } catch { toast("Not JSON", "error"); return; }
      if (!(await confirmSheet(`Import ${f.name}?`, "Import", false))) return;
      try { await ctx.host.act(acts.import, { data }); toast("Imported"); } catch (e) { toast(e.message, "error"); }
      ctx.redraw();
    });
    imp = [imp, file];
  }

  const kept = accounts();
  const rows = kept.map((a) => h("button", { type: "button", class: "acct-row", "aria-current": a.id === me.id ? "true" : null,
    onclick: () => { if (a.id !== me.id) { useAccount(a.id); ctx.switchTo(a); } } },
  avatar(a.name, null, "sm"),
  h("span", { class: "text" }, h("span", null, a.name || a.owner), h("span", { class: "host" }, a.base)),
  a.id === me.id ? icon("check", "tick") : icon("chevron", "tick")));

  const signOut = h("button", { type: "button", class: "btn danger" }, "Sign out");
  signOut.addEventListener("click", async () => {
    if (!(await confirmSheet(`Sign out of ${owner.name || me.base}?`, "Sign out"))) return;
    forgetAccount(me.id);
    ctx.signOut();
  });

  const after = async (p, done) => {
    try { await p; if (done) toast(done); } catch (e) { toast(e.message, "error"); }
    ctx.redraw();
  };
  const notes = await notifications(ctx, owner, after).catch((e) => h("p", { class: "meta-plain" }, e.message));

  const page = h("div", null, top("Account"),
    h("div", { class: "panel" },
      h("div", { class: "kv" }, h("span", { class: "k" }, "Name"), h("span", { class: "v" }, owner.name || "", " ", rename)),
      h("div", { class: "kv" }, h("span", { class: "k" }, "Host"), h("span", { class: "v mono" }, me.base))),
    owner.links?.keys ? h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Keys")),
      h("div", { class: "panel" },
        navRow("#/keys", "key", "Keys"),
        navRow("#/sign", "sign", "Sign"),
        owner.links?.vouches ? navRow("#/vouches", "shield", "Vouches") : null,
        navRow("#/org", "org", "Organisation"))) : null,
    notes,
    exp || imp ? h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Data")),
      h("div", { class: "row-actions" }, exp, imp)) : null,
    h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Accounts"),
      h("a", { class: "btn quiet", href: "#/signin" }, icon("plus"), "Add")),
    h("div", { class: "panel" }, rows)),
    h("section", { class: "section" }, signOut));
  page.dataset.title = "Account";
  return page;
}

function navRow(href, ico, label) {
  return h("a", { class: "acct-row", href }, icon(ico, "lead"), h("span", { class: "text" }, h("span", null, label)), icon("chevron", "tick"));
}
