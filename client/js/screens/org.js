// An organisation, for the demo (21): make its root from a phrase of its own, write the
// htidp-org file, and issue a vouch for a subject's root.
import { h, icon, toast, field, busy } from "../ui.js";
import { top, displayName } from "../parts.js";
import { phraseOf, rootOf, keySetPayload, signKeySet, issueVouch, DOMAIN_RE } from "../keys.js";
import { randomBytes, b64u, kidOf, unb64u, isKey } from "../jose.js";
import { putOrg, listOrgs } from "../keystore.js";
import { myKeys, shortKid } from "../mykeys.js";

let shown = null;    // { domain, phrase } until "Done"
let issued = null;   // the last vouch issued, to copy

export default async function org(ctx) {
  const page = h("div", null, top("Organisation", { back: "#/account" }));
  page.dataset.title = "Organisation";
  if (shown) {
    const done = h("button", { type: "button", class: "btn primary big block" }, "Done");
    done.addEventListener("click", () => { shown = null; ctx.redraw(); });
    page.append(h("div", { class: "panel panel-pad" }, h("h3", { class: "words-head" }, "Write these words down"),
      h("ol", { class: "words" }, shown.phrase.split(" ").map((w) => h("li", null, h("span", null, w))))),
    h("div", { style: { marginTop: "18px" } }, done));
    return page;
  }
  const orgs = await listOrgs();
  for (const o of orgs) page.append(await orgPanel(ctx, o));
  page.append(makeForm(ctx, orgs.length > 0));
  return page;
}

function makeForm(ctx, more) {
  const domain = h("input", { type: "text", name: "domain", placeholder: "acme.example", autocapitalize: "off", spellcheck: "false", required: true });
  const go = h("button", { type: "submit", class: "btn primary" }, icon("plus"), "Make root");
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const form = h("form", { class: "panel panel-pad" }, field("Domain", domain), err, h("div", { style: { marginTop: "16px" } }, go));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      err.hidden = true;
      const d = domain.value.trim().toLowerCase();
      if (!DOMAIN_RE.test(d)) { err.textContent = "Not a domain"; err.hidden = false; return; }
      const entropy = randomBytes(32);
      const phrase = await phraseOf(entropy);
      const root = await rootOf(entropy);
      entropy.fill(0);
      const keys = await signKeySet(root.privateKey, root.kid,
        keySetPayload({ root: b64u(root.public), seq: 1, devices: [], hosts: [], revoked: [] }));
      await putOrg({ domain: d, root: { privateKey: root.privateKey, publicB64: b64u(root.public), kid: root.kid }, keys, revoked: [] });
      shown = { domain: d, phrase };
      ctx.redraw();
    })();
  });
  return h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, more ? "Another organisation" : "New organisation")), form);
}

async function orgPanel(ctx, o) {
  const file = { type: "org", domain: o.domain, keys: o.keys, revoked: o.revoked };
  const dl = h("button", { type: "button", class: "btn" }, icon("download"), "Download htidp-org");
  dl.addEventListener("click", () => {
    const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(file, null, 1)], { type: "application/json" })), download: "htidp-org" });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });

  // Subjects: me, each contact with a key set, or a key pasted.
  const subjects = [];
  const mine = await myKeys(ctx).catch(() => null);
  if (mine?.set) subjects.push({ label: "Me", key: mine.set.root });
  const list = await ctx.list("connections");
  for (const s of list.connections || []) {
    const c = await ctx.host.get(s.links.self.href);
    const jws = c.theirs?.keys?.jws;
    if (jws) subjects.push({ label: displayName(c), key: JSON.parse(new TextDecoder().decode(unb64u(jws.split(".")[1]))).root });
  }
  const pick = h("select", { name: "subject" }, subjects.map((s, i) => h("option", { value: String(i) }, s.label)), h("option", { value: "paste" }, "Paste a key"));
  const pasted = h("input", { type: "text", name: "subject-key", class: "mono", autocapitalize: "off", spellcheck: "false", hidden: subjects.length > 0 });
  const pastedField = field("Root key", pasted);
  pastedField.hidden = subjects.length > 0;
  pick.addEventListener("change", () => { pastedField.hidden = pick.value !== "paste"; pasted.hidden = pastedField.hidden; });
  const role = h("input", { type: "text", name: "role", maxlength: 80, required: true, value: "Member" });
  const days = h("input", { type: "number", name: "days", min: 1, max: 366, value: 90, inputmode: "numeric" });
  const may = h("input", { type: "checkbox", name: "may-vouch" });
  const go = h("button", { type: "submit", class: "btn primary" }, icon("shield"), "Issue vouch");
  const err = h("p", { class: "error-text", role: "alert", hidden: true });
  const out = h("div");
  const form = h("form", { class: "panel-pad issue" },
    field("Subject", pick), pastedField,
    h("div", { class: "fields-2" }, field("Role", role), field("Days", days)),
    h("label", { class: "check-row" }, h("span", { class: "check" }, may, h("i", null, icon("check"))), "May vouch"),
    err, h("div", { style: { marginTop: "16px" } }, go), out);
  const showIssued = () => {
    if (issued?.domain !== o.domain) return;
    const copy = h("button", { type: "button", class: "btn" }, icon("copy"), "Copy");
    copy.addEventListener("click", async () => { try { await navigator.clipboard.writeText(issued.token); toast("Copied"); } catch { toast("Copy failed", "error"); } });
    out.replaceChildren(h("div", { class: "issued" }, h("p", { class: "link-box", "data-vouch": "" }, issued.token), h("div", { class: "row-actions" }, copy)));
  };
  showIssued();
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      err.hidden = true;
      const key = pick.value === "paste" ? pasted.value.trim() : subjects[Number(pick.value)]?.key;
      if (!isKey(key)) { err.textContent = "Not a key"; err.hidden = false; return; }
      try {
        const token = await issueVouch(o.root.privateKey, o.root.kid, {
          org: o.domain, subject: await kidOf(unb64u(key)), subjectKey: key, role: role.value.trim(),
          mayVouch: may.checked, days: Math.max(1, Math.min(366, Number(days.value) || 90)),
        });
        issued = { domain: o.domain, token };
        showIssued();
      } catch (x) { err.textContent = x.message; err.hidden = false; }
    })();
  });

  return h("section", { class: "section", "data-org": o.domain },
    h("div", { class: "section-head" }, h("h3", null, o.domain), dl),
    h("div", { class: "panel" },
      h("div", { class: "kv" }, h("span", { class: "k" }, "Root"), h("span", { class: "v mono", title: o.root.kid }, shortKid(o.root.kid))),
      h("div", { class: "issue-wrap" }, form)));
}
