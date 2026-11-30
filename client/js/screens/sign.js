// Sign a file and download the bundle (22 section 7.1); check a bundle and its document against
// the key set held for the contact whose root it names (22 section 7.2).
import { h, icon, toast, field, busy, timeEl } from "../ui.js";
import { top, displayName } from "../parts.js";
import { signDocument, makeBundle, verifyBundle, safetyNumber, readKeySet, fetchOrgFile } from "../keys.js";
import { Refused, parseStrict, unb64u, kidOf } from "../jose.js";
import { myKeys, shortKid } from "../mykeys.js";
import { vouchBadges } from "../contactkeys.js";

const REASON = {
  form: "Not a bundle",
  "too-long": "Too long",
  header: "Bad header",
  payload: "Bad payload",
  kid: "Key set not signed by its root",
  signature: "Bad signature",
  keys: "Bad key set",
  root: "Another root than the contact's",
  device: "Not signed by a device of the key set",
  document: "Not this document",
};

let result = null;  // the last check, kept across redraws of this screen

export default async function sign(ctx) {
  const k = await myKeys(ctx);
  const page = h("div", null, top("Sign", { back: "#/account" }));
  page.dataset.title = "Sign";
  page.append(signPanel(ctx, k), await checkPanel(ctx));
  return page;
}

function filePick(name, accept) {
  const input = h("input", { type: "file", name, accept, class: "file-input" });
  return input;
}

function signPanel(ctx, k) {
  const ready = k?.set && k.inSet;
  const sec = h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Sign a file")));
  if (!ready) {
    sec.append(h("div", { class: "panel panel-pad row-between" }, h("span", null, k?.set ? "This device: not in the key set" : "No keys"),
      h("a", { class: "btn", href: "#/keys" }, "Keys")));
    return sec;
  }
  const file = filePick("file");
  const statement = h("textarea", { name: "statement", rows: 2, maxlength: 1000 });
  const go = h("button", { type: "submit", class: "btn primary" }, icon("sign"), "Sign and download");
  const form = h("form", { class: "panel panel-pad" }, field("File", file), field("Statement", statement),
    h("div", { style: { marginTop: "16px" } }, go));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      const f = file.files?.[0];
      if (!f) { toast("No file", "error"); return; }
      try {
        const bytes = new Uint8Array(await f.arrayBuffer());
        const jws = await signDocument(k.rec.device, k.res["root-kid"], bytes,
          { name: f.name.slice(0, 255), mediaType: f.type || "application/octet-stream", statement: statement.value.trim() || undefined });
        const bundle = makeBundle(jws, k.res.jws, await myVouches(ctx));
        const blob = new Blob([JSON.stringify(bundle, null, 1)], { type: "application/json" });
        const a = h("a", { href: URL.createObjectURL(blob), download: `${f.name}.htidp.json` });
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        toast("Signed");
      } catch (x) { toast(x.message, "error"); }
    })();
  });
  sec.append(form);
  return sec;
}

// The owner's vouch chains, flat, for the bundle.
async function myVouches(ctx) {
  try {
    const list = await ctx.list("vouches");
    const out = [];
    for (const s of list.vouches || []) out.push(...((await ctx.host.get(s.links.self.href)).chain || []));
    return out.slice(0, 24);
  } catch { return []; }
}

async function checkPanel(ctx) {
  const bundleIn = filePick("bundle", ".json,application/json");
  const docIn = filePick("document");
  const go = h("button", { type: "submit", class: "btn primary" }, icon("check"), "Check");
  const out = h("div", { class: "sign-result", "aria-live": "polite" });
  const form = h("form", { class: "panel panel-pad" }, field("Bundle", bundleIn), field("Document", docIn),
    h("div", { style: { marginTop: "16px" } }, go));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(go, async () => {
      const b = bundleIn.files?.[0], d = docIn.files?.[0];
      if (!b || !d) { toast("Pick both files", "error"); return; }
      result = await check(ctx, await b.text(), new Uint8Array(await d.arrayBuffer()), d.name);
      out.replaceChildren(resultView(result));
    })();
  });
  if (result) out.append(resultView(result));
  return h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Check a bundle")), form, out);
}

async function check(ctx, text, doc, docName) {
  let b;
  try { b = parseStrict(text); } catch { return { ok: false, why: REASON.form, docName }; }
  // The contact whose held key set has the bundle's root.
  let rootKid = null;
  try { rootKid = await kidOf(unb64u((await readKeySet(b.keys)).root)); } catch { /* verifyBundle says why */ }
  let contact = null;
  if (rootKid) {
    const list = await ctx.list("connections");
    for (const s of list.connections || []) {
      const c = await ctx.host.get(s.links.self.href);
      if (c.theirs?.keys?.["root-kid"] === rootKid) { contact = c; break; }
    }
  }
  try {
    const r = await verifyBundle(b, doc, contact?.theirs.keys.jws ?? null, fetchOrgFile);
    const mine = await myKeys(ctx).catch(() => null);
    const sn = r.result === "root-only" && mine?.set ? (await safetyNumber(unb64u(mine.set.root), r.root)).shown : null;
    return { ok: true, r, who: contact ? displayName(contact) : null, sn, docName };
  } catch (x) {
    const reason = x instanceof Refused ? x.reason : "form";
    return { ok: false, why: REASON[reason] || reason, reason, docName };
  }
}

function resultView(res) {
  if (!res.ok) {
    return h("div", { class: "panel panel-pad result bad", "data-result": "refused", "data-reason": res.reason || "form" },
      h("div", { class: "result-head" }, icon("close"), h("b", null, "Refused")), h("p", null, res.why));
  }
  const { r } = res;
  const p = r.payload;
  const head = r.result === "verified"
    ? [icon("check"), h("b", null, `Signed by ${res.who}`), h("span", { class: "lab" }, ` · ${r.device}`)]
    : [icon("key"), h("b", null, "This root only")];
  return h("div", { class: `panel panel-pad result ${r.result === "verified" ? "good" : "plain"}`, "data-result": r.result },
    h("div", { class: "result-head" }, head),
    h("div", { class: "kv flat" }, h("span", { class: "k" }, "File"), h("span", { class: "v" }, p.name, ` · ${p.size.toLocaleString()} bytes`)),
    h("div", { class: "kv flat" }, h("span", { class: "k" }, "Signed"), h("span", { class: "v" }, timeEl(p.signed))),
    p.statement ? h("p", { class: "note-quote" }, p.statement) : null,
    r.result === "root-only" ? h("div", { class: "kv flat" }, h("span", { class: "k" }, "Root"), h("span", { class: "v mono", title: r.signer }, shortKid(r.signer))) : null,
    res.sn ? h("div", { class: "kv flat" }, h("span", { class: "k" }, "Safety number"), h("span", { class: "v sn mono" }, res.sn.split(" ").map((g) => h("span", null, g)))) : null,
    r.vouches.length ? h("div", { class: "badges" }, vouchBadges({ shown: r.vouches.map((s) => ({ shown: s, org: s.split(" ")[0] })) })) : null);
}
