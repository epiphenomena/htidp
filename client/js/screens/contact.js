// One contact: their card, what I share with them, and what I can do with the connection.
import { h, icon, avatar, toast, sheet, confirmSheet, field, busy, timeEl } from "../ui.js";
import { values, photoUrl, vcard, linkFor, showEntry, entryText, PROP_LABEL } from "../card.js";
import { top, viewPicker, cardLines, badgeFor, displayName, isEnded } from "../parts.js";
import { myKeys } from "../mykeys.js";
import { contactKeys } from "../contactkeys.js";
import { policyPanel } from "../policy.js";
import { keyring } from "../messages.js";
import { canCall, startCall } from "../calls.js";

export default async function contact(ctx, idParam) {
  const id = decodeURIComponent(idParam);
  const list = await ctx.list("connections");
  const item = (list.connections || []).find((c) => c.id === id);
  if (!item) {
    const gone = h("div", null, top("Contact", { back: "#/" }), h("div", { class: "empty" }, icon("contacts"), h("h2", null, "Not found")));
    return gone;
  }
  const conn = await ctx.get(item.links.self.href);
  const [mine, views] = await Promise.all([ctx.list("card"), ctx.list("views")]);
  const name = displayName(conn);
  const card = conn.theirs?.card;
  const acts = conn.actions || {};

  const after = async (p, done) => {
    try {
      await p;
      if (done) toast(done);
    } catch (e) {
      toast(e.message, "error");
    }
    ctx.redraw();
  };

  // -- hero
  const tel = values(card, "tel")[0], email = values(card, "email")[0], url = values(card, "url")[0];
  const messagesLink = conn.links?.messages || item.links?.messages;
  const quick = [
    messagesLink ? h("a", { href: `#/m/${encodeURIComponent(conn.id)}`, "data-message": "" }, icon("messages"), "Message") : null,
    tel && linkFor("tel", tel.text) ? h("a", { href: linkFor("tel", tel.text) }, icon("tel"), "Phone") : null,
    tel && linkFor("tel", tel.text) ? h("a", { href: "sms:" + tel.text.replace(/[\s().-]/g, "") }, icon("impp"), "Text") : null,
    email && linkFor("email", email.text) ? h("a", { href: linkFor("email", email.text) }, icon("email"), "Email") : null,
    url && linkFor("url", url.text) ? h("a", { href: linkFor("url", url.text), target: "_blank", rel: "noopener noreferrer" }, icon("url"), "Website") : null,
  ].filter(Boolean);
  const realName = values(card, "name")[0]?.text || conn.theirs?.name;
  const subs = [conn.petname && realName && realName !== conn.petname ? realName : null,
    [values(card, "job-title")[0]?.text, values(card, "org")[0]?.text].filter(Boolean).join(", ") || null].filter(Boolean);
  const hero = h("div", { class: "hero" },
    avatar(conn.theirs?.name || realName || name, photoUrl(card), "lg"),
    h("h1", null, name),
    subs.length ? h("p", { class: "sub" }, subs.join(" · ")) : null,
    h("div", { class: "badges" }, badgeFor(conn)),
    quick.length && !isEnded(conn) ? h("div", { class: "quick" }, quick) : null);

  // -- keys (level 2)
  const myKeySet = conn.theirs?.keys ? await myKeys(ctx).catch(() => null) : null;
  const keyed = await contactKeys(ctx, conn, myKeySet, after);
  hero.querySelector(".badges").append(...keyed.badges);

  // -- calls (level 4): only when their inbox offers them to this device and my policy lets them answer
  if (messagesLink && conn.theirs?.keys && !isEnded(conn) && conn.kinds?.includes("signal")) {
    const page = await ctx.get(messagesLink.href).catch(() => null);
    const ring = page ? await keyring(ctx, conn).catch(() => null) : null;
    if (canCall(page?.actions?.send, ring, conn)) {
      const callBtn = (kind, label, iconName) => {
        const b = h("button", { type: "button", class: "call-btn", "data-call": kind }, h("span", { class: "disc" }, icon(iconName)), h("span", null, label));
        b.addEventListener("click", busy(b, () => startCall(ctx, conn, kind)));
        return b;
      };
      hero.append(h("div", { class: "call-row" },
        callBtn("audio", "Call", "tel"), callBtn("video", "Video call", "video"), callBtn("data", "Share", "share")));
    }
  }

  // -- what came in replies, kept with the contact at my host (12 section 7)
  const notes = conn.notes || [];
  const noteRemove = (n) => {
    if (!n.actions?.remove) return null;
    const b = h("button", { type: "button", class: "btn icon quiet", "aria-label": "Remove" }, icon("close"));
    b.addEventListener("click", busy(b, () => after(ctx.host.act(n.actions.remove))));
    return b;
  };
  const notesSection = notes.length ? h("section", { class: "section", "data-notes": "" },
    h("div", { class: "section-head" }, h("h3", null, "Notes")),
    h("div", { class: "panel" }, h("ul", { class: "card-lines" }, notes.map((n) =>
      h("li", { "data-property": n.property, "data-note": n.id },
        icon("note", "ico"),
        h("div", { class: "val" }, entryText(n), h("div", { class: "lab" }, [n.label, PROP_LABEL[n.property] || n.property].filter(Boolean).join(" · "))),
        noteRemove(n)))))) : null;

  // -- their card
  const refresh = acts.refresh ? h("button", { type: "button", class: "btn quiet" }, icon("refresh"), "Refresh") : null;
  refresh?.addEventListener("click", busy(refresh, () => after(ctx.host.act(acts.refresh), "Refreshed")));
  const lines = cardLines(card);
  const theirPanel = h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Card")),
    h("div", { class: "panel" },
      conn.theirs?.note ? h("p", { class: "note-quote", style: { margin: "14px 16px 0" } }, conn.theirs.note) : null,
      lines || h("p", { class: "panel-pad", style: { color: "var(--ink-3)" } }, "No card"),
      h("div", { class: "meta" },
        conn.theirs?.fetched ? timeEl(conn.theirs.fetched, "Fetched") : h("span", null, "Not fetched"),
        refresh)));

  // -- what I share
  const sharePanel = acts.share ? shareSection(ctx, conn, mine, views, after) : null;

  // -- messages policy (level 3)
  const policySection = acts.policy ? h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "Messages")),
    h("div", { class: "panel" }, policyPanel(acts.policy, conn, (body) => after(ctx.host.act(acts.policy, body)), { withView: true }))) : null;

  // -- manage
  const manage = [];
  if (acts.approve) {
    const b = h("button", { type: "button", class: "btn primary big" }, icon("check"), "Approve");
    b.addEventListener("click", busy(b, () => after(ctx.host.act(acts.approve), "Approved")));
    hero.append(h("div", { class: "hero-approve" }, b));
  }
  if (acts.rename) {
    const b = h("button", { type: "button", class: "btn" }, icon("edit"), "Rename");
    b.addEventListener("click", async () => {
      const v = await sheet("Rename", (form, close) => {
        const input = h("input", { type: "text", name: "petname", value: conn.petname || "", placeholder: realName || "",
          maxlength: acts.rename.fields?.petname?.max || 80 });
        form.append(field("Name", input), h("div", { class: "sheet-foot" },
          h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"),
          h("button", { type: "submit", class: "btn primary", onclick: (e) => { e.preventDefault(); close({ petname: input.value.trim() }); } }, "Save")));
      });
      if (v) after(ctx.host.act(acts.rename, v));
    });
    manage.push(b);
  }
  if (card && !isEnded(conn)) {
    const b = h("button", { type: "button", class: "btn" }, icon("download"), "vCard");
    b.addEventListener("click", () => {
      const blob = new Blob([vcard(card, conn.theirs?.name)], { type: "text/vcard" });
      const a = h("a", { href: URL.createObjectURL(blob), download: `${(realName || name).replace(/[\\/:*?"<>|]+/g, "").trim() || "contact"}.vcf` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    manage.push(b);
  }
  if (acts.end) {
    const b = h("button", { type: "button", class: "btn danger" }, icon("close"), "End");
    b.addEventListener("click", async () => {
      if (await confirmSheet(`End with ${name}?`, "End")) after(ctx.host.act(acts.end), "Ended");
    });
    manage.push(b);
  }
  if (acts.remove) {
    const b = h("button", { type: "button", class: "btn danger" }, icon("close"), "Remove");
    b.addEventListener("click", async () => {
      if (!(await confirmSheet(`Remove ${name}?`, "Remove"))) return;
      try {
        await ctx.host.act(acts.remove);
        ctx.host.forget(item.links.self.href);
        ctx.go("#/");
      } catch (e) { toast(e.message, "error"); }
    });
    manage.push(b);
  }

  const page = h("div", null,
    top("", { back: "#/" }),
    hero,
    keyed.alarms.length ? h("div", { class: "alarms" }, keyed.alarms) : null,
    h("div", { class: "split-contact" }, theirPanel, sharePanel),
    notesSection,
    keyed.section,
    policySection,
    manage.length ? h("section", { class: "section" }, h("div", { class: "section-head" }, h("h3", null, "Connection")),
      h("div", { class: "row-actions" }, manage),
      h("p", { class: "meta-plain" }, timeEl(conn.created, conn.state === "pending" ? "Asked" : "Connected"))) : null);
  page.dataset.title = name;
  return page;
}

function shareSection(ctx, conn, mine, views, after) {
  const fields = conn.actions.share.fields || {};
  const viewOptions = fields.view?.options || (views.views || []).map((v) => ({ value: v.id, label: v.name }));
  const entryIds = (fields.also?.options || fields.except?.options || []).map((o) => o.value);
  const optionLabel = Object.fromEntries((fields.also?.options || []).map((o) => [o.value, o.label]));
  const entries = new Map((mine.entries || []).map((e) => [e.id, e]));
  const inView = new Set((views.views || []).find((v) => v.id === conn.view)?.entries || []);
  const also = new Set(conn.also || []);
  const except = new Set(conn.except || []);
  const ids = entryIds.length ? entryIds : [...entries.keys()];

  const post = (body) => after(ctx.host.act(conn.actions.share, body));
  const sees = (id) => (inView.has(id) || also.has(id)) && !except.has(id);

  const rows = ids.map((id) => {
    const e = entries.get(id);
    const text = e ? showEntry(e) : optionLabel[id] || id;
    const lab = e ? [e.label, PROP_LABEL[e.property] || e.property].filter(Boolean).join(" · ") : "";
    const tag = also.has(id) && !inView.has(id) ? h("span", { class: "tag" }, "Added")
      : except.has(id) && inView.has(id) ? h("span", { class: "tag off" }, "Hidden") : null;
    const box = h("input", { type: "checkbox", role: "switch", checked: sees(id), "aria-label": `${lab}: ${text}` });
    box.addEventListener("change", () => {
      const a = new Set(also), x = new Set(except);
      if (box.checked) {
        x.delete(id);
        if (!inView.has(id)) a.add(id);
      } else {
        a.delete(id);
        if (inView.has(id)) x.add(id);
      }
      box.disabled = true;
      post({ view: conn.view, also: ids.filter((i) => a.has(i)), except: ids.filter((i) => x.has(i)) });
    });
    return h("li", null, h("div", { class: "text" }, h("div", { class: "val" }, text), h("div", { class: "lab" }, lab, tag ? " · " : "", tag)),
      h("label", { class: "switch" }, box, h("i")));
  });

  const seen = ids.filter(sees).map((id) => {
    const e = entries.get(id);
    return h("span", { class: "chip" }, e ? showEntry(e) : optionLabel[id] || id);
  });

  return h("section", { class: "section" },
    h("div", { class: "section-head" }, h("h3", null, "What I share")),
    h("div", { class: "panel" },
      h("div", { class: "view-pick" }, viewPicker(viewOptions, conn.view, (v) => post({ view: v, also: [...also].filter((i) => ids.includes(i)), except: [...except].filter((i) => ids.includes(i)) }))),
      rows.length ? h("ul", { class: "share-rows" }, rows) : h("p", { class: "panel-pad" }, "No entries"),
      h("div", { class: "they-see" }, h("b", null, "They see: "), seen.length ? h("div", { class: "chips" }, seen) : "nothing")));
}
