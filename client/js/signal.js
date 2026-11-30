// Level 4 readers with no screen (40, 41): a signal's members and SDP, a reply, what a device does
// with a signal that opens, glare, and the frames of the data channel. The vectors and the app
// share them.
import { Refused, isObj, isStr, isInt, isText, utf8, b64u, sha256, seconds, MAX_JWS, MAX_SEQ } from "./jose.js";
import { readSigned, isId } from "./keys.js";
import { openMessage, LATER } from "./seal.js";

export const SDP_CAP = 8192;
export const FRESH = 60;
export const CHUNK = 16384;
export const RING_FOR = 60;
export const GATHER_FOR = 3;
export const LABEL = "htidp";
export const STEPS = { offer: ["sdp", "media"], answer: ["sdp"], hangup: ["seconds"], decline: [], busy: [] };
const M_LINE_KIND = { audio: "audio", video: "video", application: "data" };
export const MOST_PROPERTIES = 12;
export const MOST_VALUES = 10;

// 40 section 4: what is wrong with an SDP, or null.
export function sdpProblem(sdp) {
  if (!isStr(sdp) || sdp.length < 1 || sdp.length > SDP_CAP) return "length";
  for (const ch of sdp) {
    const c = ch.charCodeAt(0);
    if (!((c >= 0x20 && c <= 0x7e) || ch === "\r" || ch === "\n") || ch === '"' || ch === "\\") return "character";
  }
  if (!sdp.startsWith("v=0\r\n") || !sdp.endsWith("\r\n")) return "start or end";
  const lines = sdp.slice(0, -2).split("\r\n");
  if (lines.some((l) => l.includes("\r") || l.includes("\n"))) return "a line not ended by CR LF";
  if (!lines.some((l) => l.startsWith("a=fingerprint:sha-256 "))) return "no fingerprint";
  return null;
}

// The kinds the m= lines name, as members of media.
export function sdpMedia(sdp) {
  return new Set(sdp.split("\r\n").filter((l) => l.startsWith("m=")).map((l) => M_LINE_KIND[l.slice(2).split(" ")[0]] || l));
}

// 40 section 10: refuse a signal `signal`.
export function readSignal(p) {
  const bad = (why) => { throw new Refused("signal", why); };
  const step = p.step;
  if (!Object.hasOwn(STEPS, step)) bad("step");
  if (!isId(p.call)) bad("call");
  if (!(Array.isArray(p.to) && p.to.length === 1)) bad("to");
  for (const m of ["text", "file", "fields", "retracts"]) if (m in p) bad(m);
  for (const m of ["sdp", "media", "seconds"]) if ((m in p) !== STEPS[step].includes(m)) bad(m);
  if ("sdp" in p) {
    const why = sdpProblem(p.sdp);
    if (why) bad(`sdp: ${why}`);
  }
  if ("media" in p) {
    const media = p.media;
    if (!(Array.isArray(media) && media.every((m) => ["audio", "video", "data"].includes(m))
          && new Set(media).size === media.length && media.includes("data"))) bad("media");
    const got = sdpMedia(p.sdp);
    if (got.size !== media.length || !media.every((m) => got.has(m))) bad("media and m= lines differ");
  }
  if ("seconds" in p && !(isInt(p.seconds) && p.seconds >= 0 && p.seconds <= MAX_SEQ)) bad("seconds");
  return p;
}

// 11 sections 1, 3 and 4, as 41 section 5 narrows them.
export function cardValueOk(name, v) {
  if (isStr(v)) return v.length <= 1024;
  if (!(isObj(v) && Array.isArray(v.type) && isObj(v.properties) && (!("value" in v) || isStr(v.value)))) return false;
  const props = v.properties;
  if (v.type.length === 1 && v.type[0] === "h-adr") {
    return name === "adr" && Object.values(props).every((x) => Array.isArray(x) && x.every((s) => isStr(s) && s.length <= 1024));
  }
  if (v.type.length === 1 && v.type[0] === "h-x-labeled") {
    const { label, value } = props;
    return Array.isArray(label) && label.length > 0 && label.every((s) => isText(s, 40))
      && Array.isArray(value) && value.length === 1 && cardValueOk(name, value[0]);
  }
  return false;
}

// 41 section 5. requests: { request id: [the fields it asked for] }, the requests this device's
// owner sent on the connection.
export function readReply(p, requests) {
  const props = p.properties;
  if (!(isId(p.replies) && isObj(props) && Object.keys(props).length >= 1 && Object.keys(props).length <= MOST_PROPERTIES
        && Object.entries(props).every(([n, vs]) => Array.isArray(vs) && vs.length >= 1 && vs.length <= MOST_VALUES
          && vs.every((v) => cardValueOk(n, v))))) throw new Refused("form", "a reply of the wrong shape");
  const asked = requests?.[p.replies];
  if (!asked) throw new Refused("reply", "replies names no request of ours");
  if (!Object.keys(props).every((n) => asked.includes(n))) throw new Refused("reply", "a property not asked for");
  return p;
}

// 30 section 6, then 40 section 10 for a signal and 41 section 5 for a reply.
export async function openLevel4(post, kid, sealPrivate, sealPublic, root, held, requests = {}, box = LATER) {
  const got = await openMessage(post, kid, sealPrivate, sealPublic, root, held, box);
  if (got.kind === "signal") readSignal(got);
  if (got.kind === "reply") readReply(got, requests);
  return got;
}

// 40 sections 7, 8 and 10: what a device does with a signal that opened.
// ring, missed, busy, ignore, connect, ended, stop-ringing.
export function decide({ step, signerIsOwner, madeOffer, urgency, signed, now, busy }) {
  if (step === "offer") {
    if (signerIsOwner) return "ignore";
    if (busy) return "busy";
    if (urgency !== "interrupt" || Math.abs(seconds(now) - seconds(signed)) > FRESH) return "missed";
    return "ring";
  }
  if (step === "hangup") return "ended";
  if (madeOffer) return step === "answer" ? "connect" : "ended";
  return signerIsOwner ? "stop-ringing" : "ignore";
}

// 40 section 7: the call that wins when both called. The strings are compared, not the bytes.
export const glareWinner = (a, b) => (a < b ? a : b);

// 41 sections 3 and 4: the frames of one call, in order. read() answers { show, bytes? },
// { ignore }, { refuse } or null (a header or a chunk with more to come).
export class FrameReader {
  constructor(held, myRoot, requests = {}) {
    this.held = held;
    this.myRoot = myRoot;
    this.requests = requests;
    this.seen = new Set();
    this.pending = null;
  }

  async read(frame) {
    if (typeof frame !== "string") {
      const chunk = frame instanceof Uint8Array ? frame : new Uint8Array(frame);
      if (!this.pending || chunk.length > CHUNK) {
        this.pending = null;
        return { refuse: "file" };
      }
      const pend = this.pending;
      pend.chunks.push(chunk);
      pend.have += chunk.length;
      const f = pend.payload.file;
      if (pend.have < f.size) return null;
      this.pending = null;
      const bytes = new Uint8Array(pend.have);
      let at = 0;
      for (const c of pend.chunks) { bytes.set(c, at); at += c.length; }
      if (pend.have !== f.size || b64u(await sha256(bytes)) !== f.sha256) return { refuse: "file" };
      this.seen.add(pend.payload.id);
      return { show: pend.show, bytes, mediaType: f["media-type"] };
    }
    if (utf8(frame).length > MAX_JWS || frame.split(".").length !== 3) return { refuse: "form" };
    let got;
    try {
      got = await readSigned(frame, "message", this.held, null, this.myRoot, true);
    } catch (e) {
      return { refuse: e instanceof Refused ? e.reason : "form" };
    }
    const p = got.payload;
    if (!["text", "file", "request", "reply"].includes(p.kind)) return { ignore: "kind" };
    if (this.seen.has(p.id)) return { ignore: "seen" };
    const show = { signer: got.signer, device: got.device, id: p.id, kind: p.kind };
    for (const k of ["text", "fields", "replies", "properties"]) if (k in p) show[k] = p[k];
    if (p.kind === "file") {
      const before = this.pending;
      show.file = { name: p.file.name, size: p.file.size, sha256: p.file.sha256 };
      this.pending = { payload: p, show, chunks: [], have: 0 };
      if (p.file.size === 0) {
        this.pending = null;
        this.seen.add(p.id);
        return { show, bytes: new Uint8Array(0), mediaType: p.file["media-type"] };
      }
      return before ? { refuse: "file" } : null;
    }
    if (p.kind === "reply") {
      try {
        readReply(p, this.requests);
      } catch (e) {
        return { refuse: e instanceof Refused ? e.reason : "form" };
      }
    }
    this.seen.add(p.id);
    return { show };
  }
}

// The chunks of a file for the channel: 16,384 bytes each but the last.
export function* chunks(bytes) {
  for (let at = 0; at < bytes.length; at += CHUNK) yield bytes.subarray(at, at + CHUNK);
}
