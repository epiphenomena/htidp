// A contact's keys on the contact screen (20 sections 8.3, 10 and 11; 21 section 5.2): the
// root, how it was verified, the safety number worked out here, what changed since last seen,
// conflicts and offered roots, the in-person check, and the vouches checked here.
import { h, icon, toast, sheet, busy } from "./ui.js";
import { readKeySet, safetyNumber, keySetChanges, checkVouches } from "./keys.js";
import { unb64u } from "./jose.js";
import { shortKid } from "./mykeys.js";

const VERIFIED = { no: "Not verified", "safety-number": "Safety numbers match", "in-person": "Met in person" };

// -- small stores in localStorage, per account and connection

const keyOf = (kind, ctx, id) => `htidp.${kind}.${ctx.host.acct.id}.${id}`;
const read = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } };
const write = (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, JSON.stringify(v)); } catch { /* full */ } };

// The root kid from an in-person QR code, kept until the contact's key set arrives.
export function keepInPerson(ctx, connId, kid) { write(keyOf("inperson", ctx, connId), { kid }); }

// -- vouches: checked against the domain at most once an hour for the same list

const checked = new Map();
async function vouchesOf(flat, rootKid) {
  if (!flat?.length) return { shown: [], failed: [] };
  const k = rootKid + "\n" + flat.join("\n");
  const hit = checked.get(k);
  if (hit && Date.now() - hit.at < 3600e3) return hit.result;
  const result = await checkVouches(flat, rootKid);
  checked.set(k, { at: Date.now(), result });
  return result;
}

export function vouchBadges(result) {
  return result.shown.map((v) => h("span", { class: "badge vouch", "data-org": v.org }, icon("shield"), v.shown));
}

export function vouchFailures(result) {
  return result.failed.length ? h("p", { class: "meta-plain vouch-failed" }, `Did not check: ${[...new Set(result.failed)].join(", ")}`) : null;
}

// Everything the contact screen shows for keys. mine is myKeys(ctx) or null.
export async function contactKeys(ctx, conn, mine, after) {
  const k = conn.theirs?.keys;
  if (!k) return { section: null, badges: [], alarms: [] };
  const theirs = await readKeySet(k.jws);
  const alarms = [];
  const acts = conn.actions || {};

  // In person: the kid kept from the QR code, checked once the key set is here.
  const ipKey = keyOf("inperson", ctx, conn.id);
  const ip = read(ipKey);
  if (ip?.kid && !ip.mismatch) {
    if (ip.kid === k["root-kid"]) {
      write(ipKey, null);
      if (conn.verified !== "in-person" && acts.verify) {
        try {
          await ctx.host.act(acts.verify, { verified: "in-person", "root-kid": k["root-kid"] });
          toast("Verified in person");
          setTimeout(() => ctx.redraw(), 0);
        } catch (e) { toast(e.message, "error"); }
      }
    } else {
      write(ipKey, { ...ip, mismatch: true });
    }
  }
  const ipNow = read(ipKey);
  if (ipNow?.mismatch) {
    const ok = h("button", { type: "button", class: "btn quiet" }, "Dismiss");
    ok.addEventListener("click", () => { write(ipKey, null); ctx.redraw(); });
    alarms.push(alarm("in-person", "Not the root in the QR code",
      h("span", { class: "mono" }, `QR ${shortKid(ipNow.kid)} · held ${shortKid(k["root-kid"])}`), ok));
  }

  // The safety number, worked out here, and the host's for comparison.
  let sn = null;
  if (mine?.set) {
    sn = await safetyNumber(unb64u(mine.set.root), unb64u(theirs.root));
    if (conn["safety-number"] && conn["safety-number"] !== sn.shown) {
      alarms.push(alarm("safety", "Safety number differs from the host's",
        h("span", { class: "mono" }, `host: ${conn["safety-number"]}`)));
    }
  }

  // What changed since this device last looked.
  const seenKey = keyOf("seen", ctx, conn.id);
  const seen = read(seenKey);
  let changes = null;
  if (!seen) write(seenKey, k.jws);
  else if (seen !== k.jws) {
    let before = null;
    try { before = await readKeySet(seen); } catch { /* an old one we cannot read: start again */ }
    if (before && before.root === theirs.root) {
      const c = keySetChanges(before, theirs);
      const lines = [
        ...c.added.map((n) => h("li", null, h("b", null, "Added "), n)),
        ...c.revoked.map((n) => h("li", null, h("b", null, "Revoked "), n)),
        ...c.dropped.map((n) => h("li", null, h("b", null, "Removed "), n)),
      ];
      if (lines.length) {
        const ok = h("button", { type: "button", class: "btn quiet" }, "Seen");
        ok.addEventListener("click", () => { write(seenKey, k.jws); ctx.redraw(); });
        changes = h("div", { class: "key-changes", "data-changes": "" }, h("div", { class: "key-changes-head" }, h("b", null, `Devices changed · seq ${before.seq} → ${theirs.seq}`), ok), h("ul", null, lines));
      } else write(seenKey, k.jws);
    } else write(seenKey, k.jws);
  }

  if (k.conflict) {
    let other = null;
    try { other = await readKeySet(k.conflict); } catch { /* shown as is */ }
    alarms.push(alarm("conflict", `Two key sets at seq ${k.seq}`,
      other ? h("span", null, `Devices: ${theirs.devices.map((d) => d.name).join(", ")} / ${other.devices.map((d) => d.name).join(", ")}`) : null));
  }

  let offered = null;
  if (k.offered) {
    try {
      const o = await readKeySet(k.offered);
      const kid = (acts.verify?.fields?.["root-kid"]?.options || []).map((x) => x.value).find((v) => v !== k["root-kid"]);
      const osn = mine?.set ? await safetyNumber(unb64u(mine.set.root), unb64u(o.root)) : null;
      const adopt = acts.verify && kid ? h("button", { type: "button", class: "btn" }, "Adopt new root") : null;
      adopt?.addEventListener("click", () => verifySheet(ctx, conn, kid, osn, after));
      offered = { kid, o };
      alarms.push(alarm("new-root", "New root offered",
        h("span", { class: "mono" }, shortKid(kid)), osn ? h("span", { class: "sn-inline mono" }, osn.shown) : null, adopt));
    } catch { /* the host checked it; nothing to show if we cannot read it */ }
  }

  const verify = acts.verify ? h("button", { type: "button", class: "btn" }, icon("check"), "Verify") : null;
  verify?.addEventListener("click", () => verifySheet(ctx, conn, k["root-kid"], sn, after));

  const vs = await vouchesOf(conn.theirs?.vouches, k["root-kid"]).catch(() => ({ shown: [], failed: [] }));
  const section = h("section", { class: "section keys-section" },
    h("div", { class: "section-head" }, h("h3", null, "Keys"), verify),
    h("div", { class: "panel" },
      h("div", { class: "kv" }, h("span", { class: "k" }, "Root"), h("span", { class: "v mono", title: k["root-kid"], "data-root-kid": k["root-kid"] }, shortKid(k["root-kid"]))),
      h("div", { class: "kv" }, h("span", { class: "k" }, "Verified"),
        h("span", { class: "v", "data-verified": conn.verified || "no" }, conn.verified && conn.verified !== "no"
          ? h("span", { class: "badge verified" }, icon("check"), VERIFIED[conn.verified]) : VERIFIED.no)),
      h("div", { class: "kv sn-row" }, h("span", { class: "k" }, "Safety number"),
        sn ? h("span", { class: "v sn mono", "data-safety-number": sn.shown }, sn.shown.split(" ").map((g) => h("span", null, g)))
          : h("a", { class: "v btn quiet", href: "#/keys" }, "Set up keys")),
      h("div", { class: "kv" }, h("span", { class: "k" }, "Devices"),
        h("span", { class: "v" }, theirs.devices.length ? theirs.devices.map((d) => d.name).join(", ") : "None", ` · seq ${theirs.seq}`)),
      changes,
      vouchFailures(vs)));
  return { section, badges: vouchBadges(vs), alarms, theirs, offered };
}

function alarm(kind, title, ...rest) {
  return h("div", { class: "alarm", role: "alert", "data-alarm": kind }, icon("warn"),
    h("div", { class: "text" }, h("b", null, title), ...rest.filter(Boolean).map((r) => h("div", null, r))));
}

function verifySheet(ctx, conn, rootKid, sn, after) {
  const verify = conn.actions.verify;
  const opts = (verify.fields?.verified?.options || []).filter((o) => o.value !== "no");
  sheet(rootKid === conn.theirs.keys["root-kid"] ? "Verify" : "Adopt new root", (form, close) => {
    const pick = (v) => { close(null); after(ctx.host.act(verify, { verified: v, "root-kid": rootKid }), "Verified"); };
    form.append(
      h("p", { class: "mono sheet-kid" }, shortKid(rootKid)),
      sn ? h("p", { class: "sn mono sheet-sn" }, sn.shown.split(" ").map((g) => h("span", null, g))) : null,
      h("div", { class: "sheet-choices" }, opts.map((o) => {
        const b = h("button", { type: "button", class: "btn block", "data-value": o.value }, o.label);
        b.addEventListener("click", busy(b, async () => pick(o.value)));
        return b;
      })),
      h("div", { class: "sheet-foot" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel")));
  });
}
