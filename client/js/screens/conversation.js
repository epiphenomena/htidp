// One conversation (12 section 12): oldest at the top, earlier pages on scrolling up, the
// composer at the bottom. Kept up to date in place, by the event stream and a 15 s check, so a
// new message never redraws the page under the reader.
import { h, icon, toast, sheet, busy } from "../ui.js";
import { HostError } from "../api.js";
import { PROP_LABEL } from "../card.js";
import { CARD_PROPS } from "../keys.js";
import { top, displayName, isEnded } from "../parts.js";
import { keyring, openOne, openBox, REFUSED, buildBody, retractUrgency, kindsOf, markRead } from "../messages.js";
import { Refused } from "../jose.js";
import { readReply, lostTo, notTaken } from "../signal.js";
import { replySheet, replyLines, keepButton, channelFor, callLabel, clock } from "../calls.js";

const RUN_GAP = 5 * 60e3; // bubbles closer than this, one way, share one time
const pendingByConn = new Map(); // a message not yet taken, kept across redraws for its retry

export default async function conversation(ctx, idParam) {
  const id = decodeURIComponent(idParam);
  const acctId = ctx.host.acct.id;
  const owner = await ctx.host.get(ctx.host.ownerUrl);
  const list = await ctx.host.get(owner.links.connections.href);
  const item = (list.connections || []).find((c) => c.id === id);
  if (!item || !item.links?.messages) {
    return h("div", null, top("Messages", { back: "#/m" }), h("div", { class: "empty" }, icon("impp"), h("h2", null, "No conversation")));
  }
  const conn = await ctx.host.get(item.links.self.href);
  const name = displayName(conn);
  const newest = item.links.messages.href;
  const first = await ctx.host.get(newest);
  const ring = await keyring(ctx, conn);

  const st = {
    ctx, conn, ring, name, newest,
    msgs: new Map((first.messages || []).map((m) => [m.seq, m])),
    earlier: first.links?.earlier?.href || null,
    send: first.actions?.send || null,
    loading: false,
    open: new Set(),
  };

  const list_ = h("ol", { class: "bubbles", "data-conversation": conn.id });
  const older = h("div", { class: "older" });
  const scroller = h("div", { class: "thread", role: "log", "aria-label": `Messages with ${name}` }, older, list_);
  const composerSlot = h("div", { class: "composer-slot" });
  const page = h("div", { class: "convo" },
    top(name, { back: "#/m", actions: h("a", { class: "btn icon", href: `#/c/${encodeURIComponent(conn.id)}`, "aria-label": "Contact" }, icon("contacts")) }),
    scroller, composerSlot);
  page.dataset.title = name;
  page.dataset.fill = "true";

  const atBottom = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 48;
  st.paint = async ({ anchor = false, bottom = false } = {}) => {
    const stick = bottom || atBottom();
    const oldH = scroller.scrollHeight, oldTop = scroller.scrollTop;
    list_.replaceChildren(...(await bubbles(st)));
    older.replaceChildren(st.earlier ? h("button", { type: "button", class: "btn quiet", onclick: () => loadEarlier() }, "Earlier") : []);
    if (anchor) scroller.scrollTop = oldTop + (scroller.scrollHeight - oldH);
    else if (stick) scroller.scrollTop = scroller.scrollHeight;
    st.markRead();
  };
  // Read means seen: only while this page is on screen.
  st.markRead = () => {
    const ins = [...st.msgs.values()].filter((m) => m.direction === "in").map((m) => m.seq);
    if (ins.length && page.isConnected && document.visibilityState === "visible") markRead(acctId, conn.id, Math.max(...ins));
  };
  st.composer = () => composerSlot.replaceChildren(...composer(st));

  const loadEarlier = async () => {
    if (!st.earlier || st.loading) return;
    st.loading = true;
    try {
      const p = await ctx.host.get(st.earlier, { cache: false });
      for (const m of p.messages || []) if (!st.msgs.has(m.seq)) st.msgs.set(m.seq, m);
      st.earlier = p.links?.earlier?.href || null;
      await st.paint({ anchor: true });
    } catch (e) { toast(e.message, "error"); }
    st.loading = false;
  };

  // Catch up: the newest page by ETag, then earlier pages until the seqs meet (12 section 12).
  st.catchUp = async () => {
    if (gone()) { stop(); return; }
    let r;
    try { r = await ctx.host.fetch(newest); } catch { return; }
    if (!r.changed) return;
    const held = st.msgs.size ? Math.max(...st.msgs.keys()) : 0;
    let page_ = r.data;
    for (const m of page_.messages || []) st.msgs.set(m.seq, m);
    for (let n = 0; n < 10 && page_.links?.earlier && held && Math.min(...(page_.messages || []).map((m) => m.seq)) > held + 1; n++) {
      try { page_ = await ctx.host.get(page_.links.earlier.href, { cache: false }); } catch { break; }
      for (const m of page_.messages || []) st.msgs.set(m.seq, m);
    }
    // The composer is drawn again only when what may be sent changed (a policy, a block).
    const before = JSON.stringify(st.send?.fields || null);
    st.send = r.data.actions?.send || null;
    if (JSON.stringify(st.send?.fields || null) !== before) st.composer();
    await st.paint();
  };

  st.composer();
  await st.paint({ bottom: true });

  // In place: notices for this connection, a check every 15 s, and earlier pages on scrolling up.
  // The page is gone once it has been shown and taken off, or once another account is signed in;
  // a detached page must not fetch with the new account's token or mark its own messages read.
  const host = ctx.host;
  let shown = false;
  const gone = () => ctx.host !== host || (shown && !page.isConnected);
  const onNotice = (e) => { if (e.detail?.connection === conn.id || e.detail?.count) st.catchUp(); };
  const onOpen = () => st.catchUp();
  const stop = () => {
    clearInterval(timer);
    window.removeEventListener("htidp:notice", onNotice);
    window.removeEventListener("htidp:open", onOpen);
  };
  window.addEventListener("htidp:notice", onNotice);
  window.addEventListener("htidp:open", onOpen);
  const timer = setInterval(() => {
    if (gone()) { stop(); return; }
    if (document.visibilityState === "visible") st.catchUp();
  }, 15000);
  scroller.addEventListener("scroll", () => { if (scroller.scrollTop < 120) loadEarlier(); }, { passive: true });
  // Once on screen: start at the newest.
  requestAnimationFrame(function settle() {
    if (ctx.host !== host) return;
    if (!page.isConnected) { requestAnimationFrame(settle); return; }
    shown = true;
    scroller.scrollTop = scroller.scrollHeight;
    st.markRead();
  });
  return page;
}

// -- the bubbles

const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric" });
const timeFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function dayLabel(d) {
  const today = new Date();
  const y = new Date(today);
  y.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  return dayFmt.format(d);
}

function size(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

const FAILED = { 404: "not allowed", 409: "id taken", 410: "connection ended", 413: "too large", 422: "refused", timeout: "no answer in 7 days" };

async function bubbles(st) {
  const { ctx, conn, ring } = st;
  const all = [...st.msgs.values()].sort((a, b) => a.seq - b.seq);
  const shown = new Map();
  for (const m of all) shown.set(m.seq, await openOne(ctx, conn, ring, m));
  // Retracts: a retract hides an earlier message the same side sent that is not itself a retract.
  const retracted = new Set();
  const byId = new Map(all.map((m) => [`${m.direction} ${m.id}`, m]));
  for (const m of all) {
    const s = shown.get(m.seq);
    if (s.refused || s.kind !== "retract" || !s.retracts) continue;
    const target = byId.get(`${m.direction} ${s.retracts}`);
    if (target && target.kind !== "retract") retracted.add(target.seq);
  }

  // A reply reads only against a request this side sent (41 section 5).
  st.requests = {};
  for (const m of all) {
    const s = shown.get(m.seq);
    if (m.direction === "out" && !s.refused && s.kind === "request" && s.fields) st.requests[m.id] = s.fields;
  }
  for (const m of all) {
    const s = shown.get(m.seq);
    if (s.refused || s.kind !== "reply") continue;
    try { readReply(s, st.requests); } catch (e) { shown.set(m.seq, { refused: e instanceof Refused ? e.reason : "form" }); }
  }
  // Calls: every signal of one call makes one entry, where its first signal stands (40 section 11).
  const calls = new Map();
  for (const m of all) {
    const s = shown.get(m.seq);
    if (s.refused || s.kind !== "signal") continue;
    if (!calls.has(s.call)) calls.set(s.call, { first: m.seq, sigs: [] });
    calls.get(s.call).sigs.push({ m, s });
  }
  // A call that lost to glare is not an entry of its own: the call that won is (decision 236).
  const allSigs = [...calls.values()].flatMap((c) => c.sigs.map((x) => x.s));
  const lost = new Set([...calls.keys()].filter((id) => lostTo(id, allSigs)));

  const out = [];
  let lastDay = null;
  const visible = all.filter((m) => {
    const s = shown.get(m.seq);
    if (!s.refused && s.kind === "signal") return calls.get(s.call).first === m.seq && !lost.has(s.call);
    return s.refused || s.kind !== "retract";
  });
  visible.forEach((m, i) => {
    const s = shown.get(m.seq);
    const at = new Date(m.at);
    const day = at.toDateString();
    if (day !== lastDay) {
      out.push(h("li", { class: "day" }, h("span", null, dayLabel(at))));
      lastDay = day;
    }
    const next = visible[i + 1];
    const runEnd = !next || next.direction !== m.direction || Date.parse(next.at) - at > RUN_GAP || new Date(next.at).toDateString() !== day;
    if (!s.refused && s.kind === "signal") out.push(callEntry(st, calls.get(s.call), runEnd));
    else out.push(bubble(st, m, s, retracted.has(m.seq), runEnd));
  });
  const p = pendingByConn.get(`${ctx.host.acct.id} ${conn.id}`);
  if (p) out.push(pendingBubble(st, p));
  return out;
}

function bubble(st, m, s, gone, runEnd) {
  const mine = m.direction === "out";
  let body;
  if (gone) {
    body = h("p", { class: "gone" }, "Retracted");
  } else if (s.refused) {
    body = h("div", { class: "refused" }, icon(m.kind === "signal" ? "tel" : "warn"),
      h("div", null, h("b", null, m.kind === "signal" ? "Call not opened" : "Cannot open"), h("span", null, REFUSED[s.refused] || s.refused)));
  } else if (s.unknown) {
    body = h("p", { class: "gone" }, "A message this app cannot show");
  } else {
    const parts = [];
    if (s.kind === "file" && s.file) parts.push(fileCard(st, m, s));
    if (s.kind === "request" && s.fields) {
      parts.push(h("p", { class: "asks" }, icon("card"), "Asks for ", s.fields.map((f) => PROP_LABEL[f] || f).join(", ")));
      if (!mine && canReply(st)) {
        const b = h("button", { type: "button", class: "btn", "data-reply-to": m.id }, icon("send"), "Reply");
        b.addEventListener("click", busy(b, () => replyTo(st, m, s)));
        parts.push(b);
      }
    }
    if (s.kind === "reply" && s.properties) {
      parts.push(h("p", { class: "asks" }, icon("card"), mine ? "Sent" : `From ${st.name}`), replyLines(s.properties));
      if (!mine && st.conn.actions?.["add-note"]) parts.push(keepButton(st.ctx.host, st.conn.links.self.href, s.properties, m.id));
    }
    if (s.text) parts.push(h("p", { class: "text" }, s.text));
    body = parts;
  }
  const meta = [];
  if (runEnd) meta.push(h("time", { datetime: m.at, title: new Date(m.at).toLocaleString() }, timeFmt.format(new Date(m.at))));
  if (!m.sealed) meta.push(h("span", { class: "plain-mark" }, "Not encrypted"));
  if (mine) {
    const d = m.delivery || "sent";
    meta.push(h("span", { class: `status ${d}`, "data-delivery": d },
      d === "failed" ? `Failed · ${m.reason}${FAILED[m.reason] ? " " + FAILED[m.reason] : ""}` : d === "delivered" ? "Delivered" : "Sent"));
    if (!gone && !s.refused && m.kind !== "retract" && st.send && kindsOf(st.send).includes("retract")) {
      meta.push(h("button", { type: "button", class: "link-btn", onclick: () => retract(st, m) }, "Retract"));
    }
  }
  const cls = ["bubble", mine ? "out" : "in", gone ? "is-gone" : "", s.refused ? "is-refused" : "", runEnd ? "run-end" : ""].filter(Boolean).join(" ");
  const li = h("li", { class: cls, "data-seq": m.seq, "data-id": m.id, "data-kind": m.kind, "data-refused": s.refused || null },
    h("div", { class: "body" }, body), meta.length ? h("div", { class: "meta-line" }, meta) : null);
  // A bubble inside a run shows its time, delivery and Retract when tapped.
  if (st.open.has(m.seq)) li.classList.add("open");
  li.querySelector(".body").addEventListener("click", (e) => {
    if (e.target.closest("button, a")) return;
    if (st.open.has(m.seq)) st.open.delete(m.seq); else st.open.add(m.seq);
    li.classList.toggle("open");
  });
  return li;
}

// -- calls in the log: one entry each, with how it ended

function callOutcome(sigs) {
  const steps = (k) => sigs.filter((x) => x.s.step === k);
  const offer = steps("offer")[0];
  const media = offer?.s.media || ["audio", "data"];
  const dir = offer ? offer.m.direction : sigs[0].m.direction;
  const hang = steps("hangup").map((x) => x.s.seconds || 0);
  // My offer their host would not take: the call was never opened (decision 235).
  if (offer?.m.direction === "out" && offer.m.delivery === "failed") {
    return { media, dir, outcome: "not-opened", text: `Not opened · ${notTaken(offer.m.reason)}`, reason: offer.m.reason };
  }
  if (steps("decline").length) return { media, dir, outcome: "declined", text: "Declined" };
  if (steps("busy").length) return { media, dir, outcome: "busy", text: "Busy" };
  if (steps("answer").length) {
    if (!hang.length) return { media, dir, outcome: "answered", text: "Answered" };
    return { media, dir, outcome: "answered", text: clock(Math.max(...hang)) };
  }
  const old = offer && Date.now() - Date.parse(offer.s.signed) > 1000 * 60;
  if (hang.length || old || !offer) return dir === "in" ? { media, dir, outcome: "missed", text: "Missed" } : { media, dir, outcome: "no-answer", text: "No answer" };
  return { media, dir, outcome: "ringing", text: dir === "in" ? "Ringing" : "Calling" };
}

function callEntry(st, c, runEnd) {
  const { m } = c.sigs[0];
  const o = callOutcome(c.sigs);
  const when = c.sigs.at(-1).m.at;
  const missed = o.dir === "in" && o.outcome === "missed";
  return h("li", { class: `bubble call ${o.dir}${missed ? " is-missed" : ""}${runEnd ? " run-end" : ""}`, "data-seq": m.seq, "data-id": m.id,
    "data-kind": "signal", "data-call": c.sigs[0].s.call, "data-outcome": o.outcome, "data-reason": o.reason || null },
    h("div", { class: "body call-line" },
      h("span", { class: "call-icon" }, icon(o.media.includes("video") ? "video" : o.media.includes("audio") ? "tel" : "share")),
      h("span", { class: "call-text" }, h("b", null, callLabel(o.media)), h("span", null, o.text))),
    runEnd ? h("div", { class: "meta-line" }, h("time", { datetime: when, title: new Date(when).toLocaleString() }, timeFmt.format(new Date(when)))) : null);
}

// -- card requests answered (41 section 5)

const canReply = (st) => !!st.send?.fields?.sealed && kindsOf(st.send).includes("reply") && st.ring.canSeal;

async function replyTo(st, m, s) {
  const live = channelFor(st.conn.id);
  const urgencies = live ? null : st.send.fields?.urgency?.options || [{ value: "digest", label: "Digest" }];
  const got = await replySheet(st.ctx, s.fields, st.name, urgencies);
  if (!got) return;
  try {
    if (live) {
      await live(m.id, got);
      toast("Sent");
      return;
    }
    const body = await buildBody(st.send, st.ring, { kind: "reply", replies: m.id, properties: got.properties }, got.urgency);
    await post(st, { body, what: { text: Object.keys(got.properties).map((p) => PROP_LABEL[p] || p).join(", ") } });
  } catch (e) { toast(e.message, "error"); }
}

function fileCard(st, m, s) {
  const b = h("button", { type: "button", class: "file-card", "data-file": s.file.name },
    icon("download"), h("span", { class: "text" }, h("span", { class: "fname" }, s.file.name), h("span", { class: "fsize" }, size(s.file.size))));
  b.addEventListener("click", busy(b, async () => {
    try {
      const bytes = await openBox(st.ctx, m, s);
      const blob = new Blob([bytes], { type: "application/octet-stream" });
      const a = h("a", { href: URL.createObjectURL(blob), download: saveName(s.file.name) });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch (e) {
      toast(e instanceof HostError ? e.message : `Cannot open: ${REFUSED.file}`, "error");
    }
  }));
  return b;
}

// 30 section 4.3: save under a name of this app's making, not the sender's as given.
function saveName(n) {
  const clean = [...n].filter((ch) => ch.codePointAt(0) >= 0x20 && !"\\/:*?\"<>|".includes(ch)).join("").replace(/^[.\s]+|[.\s]+$/g, "").slice(0, 120);
  return clean || "file";
}

function pendingBubble(st, p) {
  const retry = h("button", { type: "button", class: "link-btn" }, "Retry");
  retry.addEventListener("click", busy(retry, () => post(st, p)));
  return h("li", { class: "bubble out pending run-end", "data-pending": p.body.id },
    h("div", { class: "body" }, p.what.file ? h("p", { class: "text" }, p.what.file.name) : null, p.what.text ? h("p", { class: "text" }, p.what.text) : null),
    h("div", { class: "meta-line" }, p.failed ? [h("span", { class: "status failed" }, "Not sent"), retry] : h("span", { class: "status" }, "Sending")));
}

// -- sending

// Post a body; a network error keeps it, with its id, for Retry (12 section 12: same id, same body).
async function post(st, p) {
  const key = `${st.ctx.host.acct.id} ${st.conn.id}`;
  pendingByConn.set(key, p);
  p.failed = false;
  await st.paint({ bottom: true });
  try {
    await st.ctx.host.act(st.send, p.body);
    pendingByConn.delete(key);
    await st.catchUp();
    await st.paint({ bottom: true });
    return true;
  } catch (e) {
    if (e instanceof HostError && e.status === 0) {
      p.failed = true;
    } else {
      pendingByConn.delete(key);
      toast(e.message, "error");
    }
    await st.paint();
    return false;
  }
}

async function retract(st, m) {
  try {
    const body = await buildBody(st.send, st.ring, { kind: "retract", retracts: m.id }, retractUrgency(st.send));
    await post(st, { body, what: {} });
  } catch (e) { toast(e.message, "error"); }
}

function composer(st) {
  const { send, ring, conn, name } = st;
  if (!send || isEnded(conn)) return [];
  const keyed = !!send.fields?.sealed;
  if (keyed && !ring.canSeal) {
    const why = { "no-keys": "This device has no keys", "not-in-set": "This device is not in your key set", "no-peer": `No key set from ${name}` }[ring.why];
    return [h("div", { class: "composer-note" }, icon("key"), h("span", null, why), ring.why === "no-peer" ? null : h("a", { class: "btn quiet", href: "#/keys" }, "Keys"))];
  }
  const kinds = kindsOf(send);
  const urgencies = send.fields?.urgency?.options || [];
  const text = h("textarea", { name: "text", rows: 1, maxlength: send.fields?.text?.max || 2000, placeholder: "Message", "aria-label": "Message" });
  const grow = () => { text.style.height = "auto"; text.style.height = `${Math.min(text.scrollHeight, 160)}px`; };
  text.addEventListener("input", grow);
  const urgency = h("select", { name: "urgency", "aria-label": "Urgency" },
    urgencies.map((o) => h("option", { value: o.value, selected: o.value === (urgencies.some((x) => x.value === "digest") ? "digest" : urgencies[0]?.value) }, o.label)));
  let file = null;
  const chip = h("div", { class: "attached", hidden: true });
  const showFile = () => {
    chip.hidden = !file;
    chip.replaceChildren(...(file ? [icon("note"), h("span", { class: "fname" }, file.name), h("span", { class: "fsize" }, size(file.size)),
      h("button", { type: "button", class: "btn icon", "aria-label": "Remove file", onclick: () => { file = null; picker.value = ""; showFile(); } }, icon("close"))] : []));
  };
  const picker = h("input", { type: "file", name: "file", class: "visually-hidden", tabindex: "-1" });
  picker.addEventListener("change", () => {
    const f = picker.files?.[0] || null;
    if (f && f.size > 1048576) { toast("1 MB at most", "error"); picker.value = ""; return; }
    file = f;
    showFile();
  });
  const attach = kinds.includes("file") && keyed
    ? h("button", { type: "button", class: "btn icon", "aria-label": "Attach file", onclick: () => picker.click() }, icon("plus")) : null;
  const ask = kinds.includes("request")
    ? h("button", { type: "button", class: "btn icon", "aria-label": "Ask for card details", onclick: () => askSheet(st, send, urgency.value) }, icon("card")) : null;
  const go = h("button", { type: "submit", class: "btn primary icon", "aria-label": "Send" }, icon("upload"));
  const form = h("form", { class: "composer", "data-composer": "" }, chip, attach, ask, picker,
    h("div", { class: "compose-box" }, text), urgencies.length > 1 ? urgency : null, go);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const t = text.value.trim();
    if (!t && !file) return;
    if (go.getAttribute("aria-busy") === "true") return;
    go.setAttribute("aria-busy", "true");
    try {
      const what = file ? { kind: "file", file, text: t } : { kind: "text", text: t };
      const body = await buildBody(send, ring, what, urgency.value || urgencies[0]?.value);
      text.value = "";
      file = null;
      picker.value = "";
      showFile();
      grow();
      await post(st, { body, what });
    } catch (err) {
      toast(err.message, "error");
    } finally {
      go.removeAttribute("aria-busy");
    }
  });
  text.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) { e.preventDefault(); form.requestSubmit(); }
  });
  return [form];
}

async function askSheet(st, send, urgency) {
  const opts = send.fields?.fields?.options?.map((o) => o.value) || CARD_PROPS;
  const v = await sheet("Ask for", (form, close) => {
    const boxes = opts.map((p) => h("input", { type: "checkbox", name: "f", value: p }));
    const ok = h("button", { type: "submit", class: "btn primary" }, "Ask");
    ok.addEventListener("click", (e) => { e.preventDefault(); const f = boxes.filter((b) => b.checked).map((b) => b.value); if (f.length) close(f); });
    form.append(h("div", { class: "check-list" }, opts.map((p, i) => h("label", { class: "check-row" }, boxes[i], PROP_LABEL[p] || p))),
      h("div", { class: "sheet-foot" }, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), ok));
  });
  if (!v) return;
  try {
    const body = await buildBody(send, st.ring, { kind: "request", fields: v }, urgency);
    await post(st, { body, what: { text: `Asks for ${v.map((f) => PROP_LABEL[f] || f).join(", ")}` } });
  } catch (e) { toast(e.message, "error"); }
}
