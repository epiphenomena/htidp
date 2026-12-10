// Calls (40) and the data channel (41). One call at a time on this device, drawn over whatever
// screen is open, so a redraw of the screen below never touches it. Signals come and go through
// the inbox like any message; this module reads them as they arrive, rings, and runs the browser's
// RTCPeerConnection. Nothing said on the channel is kept once the call ends (41 section 6).
import { h, icon, avatar, toast, sheet, busy } from "./ui.js";
import { HostError } from "./api.js";
import { PROP_LABEL, ADR_PARTS, ADR_LABEL, entryText, readValue, photoUrl } from "./card.js";
import { displayName } from "./parts.js";
import { stamp, b64u, sha256, unb64u } from "./jose.js";
import { signMessage, MAX_CHANNEL_FILE } from "./keys.js";
import { newId } from "./seal.js";
import { keyring, openOne, buildBody, retractUrgency, kindsOf } from "./messages.js";
import { decide, glareWinner, lostTo, notTaken, sdpProblem, sdpMedia, FrameReader, chunks, readReply, FRESH, RING_FOR, GATHER_FOR, LABEL, MOST_VALUES } from "./signal.js";

const RECENT = 120e3;       // on opening, connections with a message this recent are read for calls
const WATCH_MS = 3000;      // while ringing or waiting, the call's conversation is read this often
const SHOW_ENDED = 2500;    // how long "Declined", "Busy" and the like stay up
const HIGH_WATER = 1 << 20; // the channel's buffer, before a file waits for it to drain

let ctx = null;
let call = null;            // the call on this device, or null
const done = new Set();     // `${acct} ${conn} ${seq}`: signals already acted on
const queue = new Map();    // connection id -> the scan in hand, so scans of one run in order

// -- what a call is called

export const mediaFor = (kind) => (kind === "video" ? ["audio", "video", "data"] : kind === "audio" ? ["audio", "data"] : ["data"]);
export const callLabel = (media) => (media?.includes("video") ? "Video call" : media?.includes("audio") ? "Call" : "Share");
export function clock(s) {
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return hh ? `${hh}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}` : `${mm}:${String(ss).padStart(2, "0")}`;
}

// The urgency an offer goes at: interrupt when offered, else the highest offered (40 section 6).
function offerUrgency(send) {
  const opts = (send.fields?.urgency?.options || []).map((o) => o.value);
  for (const u of ["interrupt", "digest", "hold"]) if (opts.includes(u)) return u;
  return "interrupt";
}

// May this device call on this connection? The send action of its newest page says.
// A call needs both leaves: their inbox takes my signals, and my policy for them takes theirs,
// or their answer is refused at my host (40 section 5; decision 234).
export function canCall(send, ring, conn) {
  return !!send?.fields?.sealed && kindsOf(send).includes("signal") && !!ring?.canSeal
    && Array.isArray(conn?.kinds) && conn.kinds.includes("signal") && conn["may-send"] !== false;
}

// -- start

export function initCalls(c) {
  ctx = c;
  window.addEventListener("htidp:notice", (e) => {
    const n = e.detail;
    if (n?.connection && (!n.kind || n.kind === "signal")) scan(n.connection);
  });
  window.addEventListener("htidp:open", () => scanRecent());
  setInterval(() => {
    if (call && ["ringing", "outgoing", "connecting"].includes(call.state)) scan(call.connId);
  }, WATCH_MS);
}

// A push was tapped: read that conversation now.
export function scanCall(connId) { return scan(connId); }

async function scanRecent() {
  const host = ctx?.host;
  if (!host) return;
  try {
    const owner = await host.get(host.ownerUrl);
    if (!owner?.links?.connections) return;
    const list = await host.get(owner.links.connections.href);
    for (const c of list.connections || []) {
      const lm = c["last-message"];
      if (lm && Date.now() - Date.parse(lm.at) < RECENT) scan(c.id);
    }
  } catch { /* the next notice tries again */ }
}

function scan(connId) {
  const before = queue.get(connId) || Promise.resolve();
  const next = before.then(() => scanOne(connId)).catch(() => { /* offline: the next notice tries again */ });
  queue.set(connId, next);
  return next;
}

async function connFor(host, connId) {
  const owner = host.cached(host.ownerUrl) || await host.get(host.ownerUrl);
  const list = await host.get(owner.links.connections.href);
  const item = (list.connections || []).find((c) => c.id === connId);
  if (!item?.links?.messages) return null;
  return host.get(item.links.self.href);
}

async function scanOne(connId) {
  const host = ctx.host;
  if (!host) return;
  const conn = await connFor(host, connId);
  if (!conn?.links?.messages) return;
  const page = await host.get(conn.links.messages.href, { cache: false });
  const signals = (page.messages || []).filter((m) => m.kind === "signal").sort((a, b) => a.seq - b.seq);
  if (!signals.length) return;
  const ring = await keyring(ctx, conn);
  if (!ring.rec) return;
  const opened = [];
  for (const m of signals) {
    const s = await openOne(ctx, conn, ring, m);
    if (!s.refused && s.kind === "signal") opened.push({ m, s });
  }
  // My offer that their host would not take: the call ends here, with the reason (decision 235).
  if (call?.role === "caller" && call.connId === conn.id && call.state === "outgoing") {
    const c = call;
    const mine = opened.find((o) => o.s.call === c.id && o.s.step === "offer" && o.m.delivery === "failed");
    if (mine) {
      c.reason = mine.m.reason;
      finish(c, "not-opened");
    }
  }
  for (const o of opened) {
    const key = `${host.acct.id} ${conn.id} ${o.m.seq}`;
    if (done.has(key)) continue;
    done.add(key);
    try {
      await act(host, conn, ring, page.actions?.send || null, o, opened);
    } catch (e) {
      toast(e.message, "error");
    }
  }
}

const inCall = () => !!call && ["outgoing", "connecting", "connected"].includes(call.state);

// 40 sections 7, 8 and 10: one signal that opened.
async function act(host, conn, ring, send, { m, s }, opened) {
  const myKid = ring.rec.device.kid;
  if (s.kid === myKid) return; // my own, back from the host
  const signerIsOwner = s.signer === ring.myRoot;
  const offer = opened.find((o) => o.s.call === s.call && o.s.step === "offer");
  const madeOffer = !!offer && offer.s.kid === myKid;
  const fresh = Math.abs(Date.now() / 1000 - Date.parse(s.signed) / 1000) <= FRESH;

  if (s.step === "offer") {
    if (opened.some((o) => o.s.call === s.call && o.m.seq > m.seq)) return; // answered, declined or over
    // Glare: both called. The lower call id goes on; the other is hung up and the winner answered.
    // Any urgency: the person here already asked for this call, so it need not ring (decision 236).
    if (!signerIsOwner && call?.role === "caller" && call.connId === conn.id && call.state === "outgoing" && fresh) {
      if (glareWinner(call.id, s.call) !== s.call) return;
      const mine = call;
      // An offer not yet sent is hung up by startCall once it is (decision 236).
      if (mine.offered) await sendSignal(mine, { step: "hangup", seconds: 0 }).catch(() => null);
      teardown(mine);
      call = null;
      const c = newCall({ host, conn, ring, send, role: "callee", id: s.call, media: s.media, offerSdp: s.sdp });
      await answer(c);
      return;
    }
    // Another of my devices called them back at once and won: this offer is about to be hung up.
    if (!signerIsOwner && lostTo(s.call, opened.map((o) => o.s))) return;
    const d = decide({ step: "offer", signerIsOwner, madeOffer, urgency: m.urgency, signed: s.signed, now: stamp(), busy: inCall() });
    if (d === "busy") {
      // Busy only for an offer that would have rung: a stale one is a missed call, not a refusal.
      if (fresh && m.urgency === "interrupt" && send) {
        const body = await buildBody(send, ring, { kind: "signal", call: s.call, step: "busy" }, retractUrgency(send));
        await host.act(send, body);
      }
      return;
    }
    if (d !== "ring" || (call && call.state !== "ended")) return; // missed, or ringing for another: the log shows it
    if (!kindsOf(send).includes("signal")) return; // I could not answer: their host would refuse it
    const c = newCall({ host, conn, ring, send, role: "callee", id: s.call, media: s.media, offerSdp: s.sdp });
    c.state = "ringing";
    c.timers.push(setTimeout(() => { if (call === c && c.state === "ringing") finish(c, "missed"); }, RING_FOR * 1000));
    paint();
    return;
  }

  if (!call || call.state === "ended" || call.id !== s.call || call.connId !== conn.id) return; // not a call on here now
  const d = decide({ step: s.step, signerIsOwner, madeOffer, urgency: m.urgency, signed: s.signed, now: stamp(), busy: inCall() });
  if (d === "connect" && call.role === "caller" && call.state === "outgoing") {
    call.state = "connecting";
    paint();
    try {
      await call.pc.setRemoteDescription({ type: "answer", sdp: s.sdp });
    } catch {
      await hangUp(call, "failed");
    }
  } else if (d === "ended") {
    const why = s.step === "decline" ? "declined" : s.step === "busy" ? "busy" : call.state === "ringing" ? "missed" : "ended";
    finish(call, why);
  } else if (d === "stop-ringing" && call.state === "ringing") {
    finish(call, "elsewhere");
  }
}

// -- one call

function newCall({ host, conn, ring, send, role, id, media, offerSdp = null }) {
  const c = {
    host, conn, ring, send, role, id, media, offerSdp,
    connId: conn.id, name: displayName(conn), photo: photoUrl(conn.theirs?.card),
    state: "new", pc: null, dc: null, local: null, remote: null, startedAt: 0,
    timers: [], muted: false, cameraOff: false, chat: !media.includes("audio"),
    requests: {}, reader: null, items: [], incoming: Promise.resolve(), el: null,
  };
  call = c;
  return c;
}

// Call from the contact screen. kind: "video", "audio" or "data".
export async function startCall(c0, conn, kind) {
  ctx = ctx || c0;
  if (call && call.state !== "ended") { toast("Already in a call", "error"); return; }
  const host = ctx.host;
  // Fresh, not the screen's copy: the offer is sealed to their devices as their key set is now.
  if (conn.links?.self) conn = await host.get(conn.links.self.href, { cache: false });
  const ring = await keyring(ctx, conn);
  const page = await host.get(conn.links.messages.href, { cache: false });
  const send = page.actions?.send || null;
  if (!canCall(send, ring, conn)) { toast("Calls are off", "error"); return; }
  const c = newCall({ host, conn, ring, send, role: "caller", id: newId(), media: mediaFor(kind) });
  c.state = "outgoing";
  paint();
  try {
    await peer(c);
    const dc = c.pc.createDataChannel(LABEL, { ordered: true });
    channel(c, dc);
    if (c.media.includes("audio")) {
      c.local = await navigator.mediaDevices.getUserMedia({ audio: true, video: c.media.includes("video") });
      for (const t of c.local.getTracks()) c.pc.addTrack(t, c.local);
      paint();
    }
    await c.pc.setLocalDescription(await c.pc.createOffer());
    await gathered(c.pc);
    const sdp = c.pc.localDescription.sdp;
    checkSdp(sdp, c.media);
    if (call !== c) return;
    await sendSignal(c, { step: "offer", sdp, media: c.media }, offerUrgency(c.send));
    c.offered = true;
    if (call !== c) { // lost to glare while the offer was on its way
      await sendSignal(c, { step: "hangup", seconds: 0 }).catch(() => null);
      return;
    }
    c.timers.push(setTimeout(() => { if (call === c && c.state === "outgoing") hangUp(c, "no-answer"); }, RING_FOR * 1000));
    scan(c.connId); // marks the offer as seen
  } catch (e) {
    if (call === c) {
      toast(e instanceof HostError ? e.message : e.name === "NotAllowedError" ? "No camera or microphone" : e.message, "error");
      teardown(c);
      call = null;
      paint();
    }
  }
}

async function answer(c) {
  clearTimers(c);
  c.state = "connecting";
  paint();
  try {
    await peer(c);
    await c.pc.setRemoteDescription({ type: "offer", sdp: c.offerSdp });
    if (c.media.includes("audio")) {
      c.local = await navigator.mediaDevices.getUserMedia({ audio: true, video: c.media.includes("video") });
      for (const t of c.local.getTracks()) c.pc.addTrack(t, c.local);
      paint();
    }
    await c.pc.setLocalDescription(await c.pc.createAnswer());
    await gathered(c.pc);
    const sdp = c.pc.localDescription.sdp;
    checkSdp(sdp, null);
    await sendSignal(c, { step: "answer", sdp });
  } catch (e) {
    toast(e instanceof HostError ? e.message : e.name === "NotAllowedError" ? "No camera or microphone" : e.message, "error");
    if (call === c) await hangUp(c, "failed");
  }
}

async function decline(c) {
  clearTimers(c);
  c.state = "ended";
  c.outcome = "declined";
  paint();
  try { await sendSignal(c, { step: "decline" }); } catch (e) { toast(e.message, "error"); }
  finish(c, "declined");
}

async function hangUp(c, why = "ended") {
  if (c.state === "ended") return;
  const seconds = c.startedAt ? Math.round((Date.now() - c.startedAt) / 1000) : 0;
  teardown(c);
  c.state = "ended";
  c.outcome = why;
  paint();
  try { await sendSignal(c, { step: "hangup", seconds }); } catch { /* the log shows the call unended */ }
  finish(c, why);
}

// The call is over on this device: show why for a moment, then take the screen away.
function finish(c, why) {
  teardown(c);
  c.state = "ended";
  c.outcome = why;
  if (call !== c) return;
  paint();
  const quiet = why === "elsewhere";
  setTimeout(() => {
    if (call === c) {
      call = null;
      paint();
      ctx?.redraw?.();
    }
  }, quiet ? 0 : SHOW_ENDED);
}

function clearTimers(c) {
  for (const t of c.timers) { clearTimeout(t); clearInterval(t); }
  c.timers = [];
}

function teardown(c) {
  clearTimers(c);
  for (const t of c.local?.getTracks() || []) t.stop();
  try { c.dc?.close(); } catch { /* closed */ }
  try { c.pc?.close(); } catch { /* closed */ }
  for (const it of c.items) if (it.url) URL.revokeObjectURL(it.url);
}

async function sendSignal(c, what, urgency) {
  // The send action is read again: the policy may have changed since the call began.
  const page = await c.host.get(c.conn.links.messages.href, { cache: false });
  const send = page.actions?.send || c.send;
  if (!send) throw new Error("Calls are off");
  c.send = send;
  const body = await buildBody(send, c.ring, { kind: "signal", call: c.id, ...what }, urgency || retractUrgency(send));
  await c.host.act(send, body);
}

function checkSdp(sdp, media) {
  const why = sdpProblem(sdp);
  if (why) throw new Error(`The call setup is not sendable (${why})`);
  if (media) {
    const got = sdpMedia(sdp);
    if (got.size !== media.length || !media.every((x) => got.has(x))) throw new Error("The call setup does not match its media");
  }
}

// -- the browser's half

async function peer(c) {
  let iceServers = [];
  try {
    const owner = c.host.cached(c.host.ownerUrl) || await c.host.get(c.host.ownerUrl);
    const href = owner?.links?.["ice-servers"]?.href;
    if (href) iceServers = (await c.host.get(href, { cache: false }))?.["ice-servers"] || [];
  } catch { iceServers = []; }
  const pc = new RTCPeerConnection({ iceServers, bundlePolicy: "max-bundle" });
  c.pc = pc;
  pc.addEventListener("datachannel", (e) => { if (e.channel.label === LABEL) channel(c, e.channel); });
  pc.addEventListener("track", (e) => {
    c.remote = e.streams[0] || c.remote || new MediaStream();
    if (!e.streams[0]) c.remote.addTrack(e.track);
    paint();
  });
  pc.addEventListener("connectionstatechange", () => {
    if (call !== c) return;
    if (pc.connectionState === "connected" && c.state !== "connected") {
      c.state = "connected";
      c.startedAt = Date.now();
      c.timers.push(setInterval(() => tick(c), 1000));
      paint();
    } else if (pc.connectionState === "failed" && c.state !== "ended") {
      hangUp(c, "failed");
    }
  });
}

function gathered(pc) {
  return new Promise((resolve) => {
    if (pc.iceGatheringState === "complete") { resolve(); return; }
    const t = setTimeout(resolve, GATHER_FOR * 1000);
    pc.addEventListener("icegatheringstatechange", () => {
      if (pc.iceGatheringState === "complete") { clearTimeout(t); resolve(); }
    });
  });
}

// -- the data channel (41)

function channel(c, dc) {
  c.dc = dc;
  dc.binaryType = "arraybuffer";
  dc.bufferedAmountLowThreshold = HIGH_WATER / 4;
  c.reader = new FrameReader(c.ring.peer, c.ring.myRoot, c.requests);
  inboxRequests(c);
  dc.addEventListener("open", () => paint());
  dc.addEventListener("message", (e) => {
    // Frames are read in the order they came: a file's chunks follow its header.
    c.incoming = c.incoming.then(() => frame(c, e.data)).catch(() => null);
  });
}

// The requests this owner sent in the inbox on this connection, so a reply on the channel to one
// of them reads (41 section 5). Only the newest page is read.
async function inboxRequests(c) {
  try {
    const page = await c.host.get(c.conn.links.messages.href, { cache: false });
    for (const m of page.messages || []) {
      if (m.direction !== "out" || m.kind !== "request") continue;
      const s = await openOne(ctx, c.conn, c.ring, m);
      if (!s.refused && s.fields) c.requests[m.id] = s.fields;
    }
  } catch { /* only the call's own requests then */ }
}

async function frame(c, data) {
  if (call !== c) return;
  const got = await c.reader.read(typeof data === "string" ? data : new Uint8Array(data));
  if (!got || got.ignore) return;
  if (got.refuse) {
    add(c, { dir: "in", kind: "refused", reason: got.refuse });
    return;
  }
  const s = got.show;
  if (s.kind === "file") {
    const blob = new Blob([got.bytes], { type: "application/octet-stream" });
    add(c, { dir: "in", kind: "file", name: s.file.name, size: s.file.size, url: URL.createObjectURL(blob) });
  } else {
    add(c, { dir: "in", kind: s.kind, id: s.id, text: s.text, fields: s.fields, replies: s.replies, properties: s.properties });
  }
}

async function sendFrame(c, body) {
  if (c.dc?.readyState !== "open") throw new Error("Not connected");
  const d = c.ring.rec.device;
  const token = await signMessage(d, c.ring.myRoot, [c.ring.peerRoot], { id: newId(), ...body }, true);
  c.dc.send(token);
  return token;
}

async function sendText(c, text) {
  await sendFrame(c, { kind: "text", text });
  add(c, { dir: "out", kind: "text", text });
}

async function sendFile(c, file) {
  if (file.size > MAX_CHANNEL_FILE) { toast("64 MB at most", "error"); return; }
  const bytes = new Uint8Array(await file.arrayBuffer());
  const item = add(c, { dir: "out", kind: "file", name: file.name || "file", size: bytes.length, sent: 0 });
  await sendFrame(c, { kind: "file", file: { name: file.name || "file", "media-type": file.type || "application/octet-stream", size: bytes.length, sha256: b64u(await sha256(bytes)) } });
  for (const chunk of chunks(bytes)) {
    if (c.dc.bufferedAmount > HIGH_WATER) {
      await new Promise((resolve) => c.dc.addEventListener("bufferedamountlow", resolve, { once: true }));
    }
    if (call !== c || c.dc.readyState !== "open") return;
    c.dc.send(chunk);
    item.sent += chunk.length;
    progress(item);
  }
  item.sent = bytes.length;
  progress(item);
}

async function askAddress(c) {
  const id = newId();
  c.requests[id] = ["adr"];
  await sendFrame(c, { id, kind: "request", fields: ["adr"] });
  add(c, { dir: "out", kind: "request", fields: ["adr"] });
}

// A card request answered on the channel, or through the inbox when there is no call.
async function sendDetails(c, it) {
  const props = await replySheet(ctx, it.fields, c.name);
  if (!props || call !== c) return;
  await sendFrame(c, { kind: "reply", replies: it.id, properties: props });
  it.answered = true;
  add(c, { dir: "out", kind: "reply", properties: props });
}

// The channel of the call with this connection, when one is up: for a request from the inbox
// answered during the call.
export function channelFor(connId) {
  const c = call;
  if (!c || c.connId !== connId || c.dc?.readyState !== "open") return null;
  return async (replies, properties) => {
    await sendFrame(c, { kind: "reply", replies, properties });
    add(c, { dir: "out", kind: "reply", properties });
  };
}

// -- the card reply form (41 section 5), filled from my card; shared with the conversation

export async function myEntries(c0) {
  const host = c0.host;
  const owner = host.cached(host.ownerUrl) || await host.get(host.ownerUrl);
  const card = owner?.links?.card ? await host.get(owner.links.card.href) : null;
  return card?.entries || [];
}

// Answers { property: [values] } or null. urgencies: when given, a picker for the inbox.
export async function replySheet(c0, fields, name, urgencies = null) {
  const entries = await myEntries(c0).catch(() => []);
  return sheet(`Send to ${name}`, (form, close) => {
    const groups = fields.map((p) => {
      const mine = entries.filter((e) => e.property === p).slice(0, MOST_VALUES);
      const rows = (mine.length ? mine : [null]).map((e, i) => {
        if (p === "adr") {
          const parts = Object.fromEntries(ADR_PARTS.map((k) => [k, h("input", {
            type: "text", name: `adr-${i}-${k}`, maxlength: 1024, value: e && typeof e.value === "object" ? e.value[k] || "" : "", "aria-label": ADR_LABEL[k],
          })]));
          return { e, parts, el: h("div", { class: "adr-fields" }, ADR_PARTS.map((k) => h("label", { class: "field" }, h("span", null, ADR_LABEL[k]), parts[k]))) };
        }
        const input = h("input", { type: "text", name: `${p}-${i}`, maxlength: 1024, value: e ? entryText(e) : "", "aria-label": PROP_LABEL[p] || p });
        return { e, input, el: e?.label ? h("label", { class: "field" }, h("span", null, e.label), input) : input };
      });
      const box = h("input", { type: "checkbox", name: `send-${p}`, checked: !!mine.length });
      const group = h("fieldset", { class: "reply-prop", "data-property": p },
        h("label", { class: "check-row" }, box, h("b", null, PROP_LABEL[p] || p)),
        h("div", { class: "reply-values" }, rows.map((r) => r.el)));
      const sync = () => group.classList.toggle("off", !box.checked);
      box.addEventListener("change", sync);
      sync();
      return { p, box, rows };
    });
    const urgency = urgencies && urgencies.length > 1 ? h("select", { name: "urgency", "aria-label": "Urgency" },
      urgencies.map((o) => h("option", { value: o.value, selected: o.value === "digest" }, o.label))) : null;
    const ok = h("button", { type: "submit", class: "btn primary", "data-send-reply": "" }, icon("send"), "Send");
    ok.addEventListener("click", (ev) => {
      ev.preventDefault();
      const props = {};
      for (const g of groups) {
        if (!g.box.checked) continue;
        const vals = [];
        for (const r of g.rows) {
          let v;
          if (r.parts) {
            const got = {};
            for (const k of ADR_PARTS) { const x = r.parts[k].value.trim(); if (x) got[k] = [x]; }
            if (!Object.keys(got).length) continue;
            v = { type: ["h-adr"], properties: got, value: ADR_PARTS.filter((k) => got[k]).map((k) => got[k][0]).join(", ").slice(0, 1024) };
          } else {
            v = r.input.value.trim();
            if (!v) continue;
          }
          const label = r.e?.label ? [...r.e.label].slice(0, 40).join("") : "";
          vals.push(label ? { type: ["h-x-labeled"], properties: { label: [label], value: [v] } } : v);
        }
        if (vals.length) props[g.p] = vals;
      }
      if (!Object.keys(props).length) { toast("Nothing to send", "error"); return; }
      close(urgencies ? { properties: props, urgency: urgency?.value || urgencies[0]?.value } : props);
    });
    form.classList.add("reply-form");
    form.append(...groups.map((g) => g.box.closest("fieldset")),
      h("div", { class: "sheet-foot" }, urgency, h("button", { type: "button", class: "btn", onclick: () => close(null) }, "Cancel"), ok));
  });
}

// What a reply holds, as lines of label and text.
export function replyLines(properties) {
  const out = [];
  for (const [p, vs] of Object.entries(properties || {})) {
    for (const v of vs) {
      const r = readValue(p, v);
      out.push(h("li", { "data-property": p }, h("span", { class: "lab" }, [r.label, PROP_LABEL[p] || p].filter(Boolean).join(" · ")), h("span", { class: "val" }, r.text)));
    }
  }
  return h("ul", { class: "reply-lines" }, out);
}

// -- notes from replies, kept with the contact at the owner's host (41 section 5, 12 section 7)

const MESSAGE_ID = /^[A-Za-z0-9_-]{22,64}$/;
const sameNote = (n, p, text) => n.property === p && entryText(n) === text;

// The add-note body for one value of a reply.
export function noteBody(p, r, from) {
  const body = { property: p };
  if (p === "adr" && r.adr && Object.keys(r.adr).length) Object.assign(body, r.adr);
  else body.value = r.text;
  if (r.label) body.label = r.label.slice(0, 40);
  if (typeof from === "string" && MESSAGE_ID.test(from)) body.from = from;
  return body;
}

// Post each value not already a note. Answers how many were added.
export async function addNotes(host, connUrl, properties, from) {
  const conn = await host.get(connUrl);
  const add = conn.actions?.["add-note"];
  if (!add) throw new HostError(409, { detail: "Notes cannot be added to this contact." });
  const have = conn.notes || [];
  let added = 0;
  for (const [p, vs] of Object.entries(properties || {})) {
    for (const v of vs) {
      const r = readValue(p, v);
      if (!r.text || have.some((n) => sameNote(n, p, r.text))) continue;
      await host.act(add, noteBody(p, r, from));
      have.push({ property: p, value: r.adr && p === "adr" ? r.adr : r.text });
      added++;
    }
  }
  await host.get(connUrl);
  return added;
}

// Decision 246: notes an older version kept in this browser go to the host once, then the key goes.
const OLD_NOTES = (acct) => `htidp.notes.${acct}.`;

export async function moveOldNotes(host) {
  const prefix = OLD_NOTES(host.acct.id);
  const keys = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith(prefix)) keys.push(k);
    }
  } catch { return 0; }
  if (!keys.length) return 0;
  const owner = await host.get(host.ownerUrl);
  const list = await host.get(owner.links.connections.href);
  let moved = 0;
  for (const key of keys) {
    const item = (list.connections || []).find((c) => c.id === key.slice(prefix.length));
    if (!item) { localStorage.removeItem(key); continue; }
    let left;
    try { left = JSON.parse(localStorage.getItem(key) || "[]"); } catch { left = []; }
    if (!Array.isArray(left)) left = [];
    let conn;
    try { conn = await host.get(item.links.self.href); } catch (e) {
      if (e.status === 404) localStorage.removeItem(key);
      continue;
    }
    const add = conn.actions?.["add-note"];
    if (!add) continue; // forwarded: the notes wait here rather than be lost
    const have = conn.notes || [];
    while (left.length) {
      const n = left[0] || {};
      const text = String(n.text ?? "");
      if (text && typeof n.property === "string" && !have.some((x) => sameNote(x, n.property, text))) {
        const body = n.property === "adr" ? { property: "adr", "street-address": text } : { property: n.property, value: text };
        if (n.label) body.label = String(n.label).slice(0, 40);
        try {
          await host.act(add, body);
          moved++;
        } catch (e) {
          if (e.status === 0 || e.status >= 500 || e.status === 401) break; // try again next start
          // any other refusal (a value the host will not take, or the limit) drops that note
        }
      }
      left.shift();
      if (left.length) localStorage.setItem(key, JSON.stringify(left));
    }
    if (!left.length) localStorage.removeItem(key);
    if (moved) await host.get(item.links.self.href).catch(() => null);
  }
  return moved;
}

// -- the screen

let root = null;

function paint() {
  const c = call;
  if (!c) {
    root?.remove();
    root = null;
    document.documentElement.classList.remove("in-call");
    return;
  }
  if (!c.el) build(c);
  if (root !== c.el) {
    root?.remove();
    root = c.el;
    document.body.appendChild(root);
  }
  document.documentElement.classList.add("in-call");
  const video = c.media.includes("video");
  const live = ["connecting", "connected"].includes(c.state);
  c.el.dataset.callState = c.state;
  c.el.dataset.callMedia = c.media.join(" ");
  c.el.dataset.callRole = c.role;
  if (c.outcome) c.el.dataset.outcome = c.outcome;
  c.el.classList.toggle("video", video && live);
  c.el.classList.toggle("chat-open", live && c.chat);
  c.el.classList.toggle("companion", !c.media.includes("audio"));
  c.sub.textContent = subText(c);
  // One element plays the peer: the video for a video call, else the audio.
  const player = video ? c.remoteVideo : c.remoteAudio;
  if (c.remote && player.srcObject !== c.remote) {
    player.srcObject = c.remote;
    player.play().catch(() => null);
  }
  if (c.local && c.localVideo.srcObject !== c.local) {
    c.localVideo.srcObject = c.local;
    c.localVideo.play().catch(() => null);
  }
  c.localVideo.hidden = !(video && c.local);
  c.strip.hidden = !(live && c.chat);
  const canSend = c.dc?.readyState === "open";
  for (const el of c.strip.querySelectorAll("input, button")) el.disabled = !canSend;
  c.controls.replaceChildren(...controls(c));
}

function subText(c) {
  if (c.state === "ended") {
    if (c.outcome === "not-opened") return `Not opened · ${notTaken(c.reason)}`;
    return { declined: "Declined", busy: "Busy", "no-answer": "No answer", missed: "Missed", failed: "Could not connect", elsewhere: "Answered on another device" }[c.outcome] || "Call ended";
  }
  if (c.state === "ringing") return callLabel(c.media);
  if (c.state === "outgoing") return "Calling";
  if (c.state === "connecting") return "Connecting";
  if (c.state === "connected") return `${callLabel(c.media)} · ${clock(Math.round((Date.now() - c.startedAt) / 1000))}`;
  return "";
}

function tick(c) {
  if (call === c && c.state === "connected") c.sub.textContent = subText(c);
}

function build(c) {
  c.remoteVideo = h("video", { class: "remote", autoplay: true, playsinline: true, "data-remote": "" });
  c.remoteAudio = h("audio", { autoplay: true, hidden: true });
  c.localVideo = h("video", { class: "self", autoplay: true, playsinline: true, muted: true, "data-local": "" });
  c.localVideo.muted = true;
  c.sub = h("p", { class: "call-sub", "aria-live": "polite" });
  c.list = h("ol", { class: "strip-list", "aria-label": "Shared in this call" });
  c.stripText = h("input", { type: "text", name: "strip-text", maxlength: 2000, placeholder: "Message", "aria-label": "Message", autocomplete: "off" });
  const picker = h("input", { type: "file", name: "strip-file", class: "visually-hidden", tabindex: "-1" });
  picker.addEventListener("change", () => {
    const f = picker.files?.[0];
    picker.value = "";
    if (f) sendFile(c, f).catch((e) => toast(e.message, "error"));
  });
  const form = h("form", { class: "strip-form" },
    h("button", { type: "button", class: "btn icon", "aria-label": "Attach file", onclick: () => picker.click() }, icon("plus")),
    picker, c.stripText,
    h("button", { type: "submit", class: "btn primary icon", "aria-label": "Send" }, icon("upload")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const t = c.stripText.value.trim();
    if (!t) return;
    c.stripText.value = "";
    try { await sendText(c, t); } catch (err) { toast(err.message, "error"); }
  });
  const ask = h("button", { type: "button", class: "chip-btn", "data-ask-address": "" }, icon("adr"), "Ask for address");
  ask.addEventListener("click", busy(ask, () => askAddress(c).catch((e) => toast(e.message, "error"))));
  c.strip = h("section", { class: "strip", "aria-label": "Shared in this call" },
    c.list, h("div", { class: "strip-tools" }, ask), form);
  c.controls = h("div", { class: "call-controls" });
  const who = h("div", { class: "call-who" }, avatar(c.name, c.photo, "xl"), h("div", null, h("h2", null, c.name), c.sub));
  c.el = h("div", { class: "call-screen", role: "dialog", "aria-modal": "true", "aria-label": `${callLabel(c.media)} with ${c.name}`, "data-call": c.id },
    h("div", { class: "call-stage" }, c.remoteVideo, c.remoteAudio, c.localVideo),
    who, c.strip, c.controls);
}

function roundBtn(label, iconName, cls, onclick, attrs = {}) {
  const b = h("button", { type: "button", class: `round ${cls || ""}`, "aria-label": label, ...attrs }, h("span", { class: "disc" }, icon(iconName)), h("span", { class: "cap" }, label));
  b.addEventListener("click", busy(b, onclick));
  return b;
}

function controls(c) {
  if (c.state === "ringing") {
    return [
      roundBtn("Decline", "hangup", "danger", () => decline(c)),
      roundBtn("Answer", c.media.includes("video") ? "video" : c.media.includes("audio") ? "tel" : "share", "go", () => answer(c)),
    ];
  }
  if (c.state === "ended") return [];
  const out = [];
  if (["connecting", "connected"].includes(c.state)) {
    if (c.media.includes("audio")) {
      out.push(roundBtn(c.muted ? "Unmute" : "Mute", c.muted ? "mic-off" : "mic", c.muted ? "on" : "", () => {
        c.muted = !c.muted;
        for (const t of c.local?.getAudioTracks() || []) t.enabled = !c.muted;
        paint();
      }, { "aria-pressed": String(c.muted) }));
    }
    if (c.media.includes("video")) {
      out.push(roundBtn(c.cameraOff ? "Camera on" : "Camera off", c.cameraOff ? "video-off" : "video", c.cameraOff ? "on" : "", () => {
        c.cameraOff = !c.cameraOff;
        for (const t of c.local?.getVideoTracks() || []) t.enabled = !c.cameraOff;
        paint();
      }, { "aria-pressed": String(c.cameraOff) }));
    }
    if (c.media.includes("audio")) {
      out.push(roundBtn("Chat", "messages", c.chat ? "on" : "", () => { c.chat = !c.chat; paint(); }, { "aria-pressed": String(c.chat) }));
    }
  }
  out.push(roundBtn("Hang up", "hangup", "danger", () => hangUp(c)));
  return out;
}

// -- the strip

function add(c, it) {
  c.items.push(it);
  it.el = stripItem(c, it);
  c.list.append(it.el);
  c.list.scrollTop = c.list.scrollHeight;
  if (it.dir === "in" && !c.chat && it.kind !== "refused") {
    c.chat = true;
    paint();
  }
  return it;
}

function size(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

function progress(it) {
  const bar = it.el?.querySelector("progress");
  if (bar) bar.value = it.sent;
  if (bar && it.sent >= it.size) bar.replaceWith(h("span", { class: "fsize" }, `${size(it.size)} · Sent`));
}

function stripItem(c, it) {
  const li = h("li", { class: `strip-item ${it.dir}`, "data-strip-kind": it.kind });
  if (it.kind === "text") {
    li.append(h("p", { class: "text" }, it.text));
  } else if (it.kind === "file") {
    if (it.dir === "in") {
      li.append(h("a", { class: "file-card", href: it.url, download: saveName(it.name), "data-strip-file": it.name },
        icon("download"), h("span", { class: "text" }, h("span", { class: "fname" }, it.name), h("span", { class: "fsize" }, size(it.size)))));
    } else {
      li.append(h("div", { class: "file-card" }, icon("upload"),
        h("span", { class: "text" }, h("span", { class: "fname" }, it.name),
          it.size ? h("progress", { max: it.size, value: it.sent || 0 }) : h("span", { class: "fsize" }, "0 B · Sent"))));
    }
  } else if (it.kind === "request") {
    const what = it.fields.map((f) => PROP_LABEL[f] || f).join(", ");
    li.append(h("p", { class: "asks" }, icon("card"), it.dir === "in" ? `${c.name} asks for ${what}` : `Asked for ${what}`));
    if (it.dir === "in") {
      const b = h("button", { type: "button", class: "btn primary", "data-send-details": "" }, icon("send"), "Send my details");
      b.addEventListener("click", busy(b, () => sendDetails(c, it).catch((e) => toast(e.message, "error"))));
      li.append(b);
    }
  } else if (it.kind === "reply") {
    li.append(h("p", { class: "asks" }, icon("card"), it.dir === "in" ? `From ${c.name}` : "Sent"), replyLines(it.properties));
    if (it.dir === "in") li.append(keepButton(c.host, c.conn.links.self.href, it.properties, it.id));
  } else if (it.kind === "refused") {
    li.append(h("p", { class: "gone" }, icon("warn"), "Could not read what came"));
  }
  return li;
}

export function keepButton(host, connUrl, properties, from) {
  const b = h("button", { type: "button", class: "btn", "data-add-to-contact": "" }, icon("plus"), "Add to contact");
  b.addEventListener("click", busy(b, async () => {
    try {
      await addNotes(host, connUrl, properties, from);
      b.replaceWith(h("span", { class: "kept" }, icon("check"), "Added"));
    } catch (e) {
      toast(e.message, "error");
    }
  }));
  return b;
}

function saveName(n) {
  const clean = [...n].filter((ch) => ch.codePointAt(0) >= 0x20 && !"\\/:*?\"<>|".includes(ch)).join("").replace(/^[.\s]+|[.\s]+$/g, "").slice(0, 120);
  return clean || "file";
}

// For tests and the call log: what this device is doing now.
export const current = () => (call ? { id: call.id, conn: call.connId, state: call.state } : null);
