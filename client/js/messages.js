// Messages (30; 12 section 12): what is read, the keys a conversation needs, opening each
// message, and sending. The screens draw from what this hands back.
import { getKeys } from "./keystore.js";
import { readKeySet, MESSAGE_MEMBERS } from "./keys.js";
import { unb64u, Refused } from "./jose.js";
import { newId, sealFile, sealMessage, openMessage, openFile, LATER } from "./seal.js";
import { readSignal } from "./signal.js";
import { HostError } from "./api.js";

const KNOWN = ["text", "file", "request", "retract", "signal", "reply"];

// -- read marks, kept on this device: the highest seq seen, per account and connection

const readKey = (acctId, connId) => `htidp.read.${acctId}.${connId}`;

export function readSeq(acctId, connId) {
  try { return Number(localStorage.getItem(readKey(acctId, connId))) || 0; } catch { return 0; }
}

export function markRead(acctId, connId, seq) {
  if (seq <= readSeq(acctId, connId)) return;
  try { localStorage.setItem(readKey(acctId, connId), String(seq)); } catch { /* full */ }
}

export function isUnread(acctId, summary) {
  const lm = summary?.["last-message"];
  return !!lm && lm.direction === "in" && lm.seq > readSeq(acctId, summary.id);
}

// -- keys for one conversation

// { rec, mine, myRoot, peer, peerRoot, canSeal, why } where mine and peer are key set JWSs.
export async function keyring(ctx, conn) {
  const out = { rec: null, mine: null, myRoot: null, peer: conn.theirs?.keys?.jws || null, peerRoot: conn.theirs?.keys?.["root-kid"] || null, canSeal: false, why: null };
  let res = null;
  try {
    const owner = ctx.host.cached(ctx.host.ownerUrl) || await ctx.host.get(ctx.host.ownerUrl);
    if (owner?.links?.keys) res = await ctx.host.get(owner.links.keys.href);
  } catch (e) {
    if (!(e instanceof HostError)) throw e;
  }
  out.rec = await getKeys(ctx.host.acct.id).catch(() => null);
  out.mine = res?.jws || null;
  out.myRoot = res?.["root-kid"] || null;
  let set = null;
  try { set = out.mine ? await readKeySet(out.mine) : null; } catch { set = null; }
  if (!out.rec || !set) out.why = "no-keys";
  else if (!set.devices.some((d) => d.kid === out.rec.device.kid)) out.why = "not-in-set";
  else if (!out.peer) out.why = "no-peer";
  out.canSeal = !out.why;
  out.sets = async () => [await readKeySet(out.peer), set];
  return out;
}

// -- opening

const opened = new Map(); // `${acct} ${conn} ${id} ${seq}` -> the shown form, so a redraw does not open again

// The shown form of one owner-message: { plain, text, fields, retracts, file, unknown } or
// { refused: reason }. A file comes back as signed; openBox fetches and checks its bytes.
export async function openOne(ctx, conn, ring, m) {
  const key = `${ctx.host.acct.id} ${conn.id} ${m.id} ${m.seq}`;
  if (opened.has(key)) return opened.get(key);
  let shown;
  if (!m.sealed) {
    shown = { plain: true, kind: m.kind };
    for (const k of ["text", "fields", "retracts"]) if (k in m) shown[k] = m[k];
  } else if (!ring.rec) {
    shown = { refused: "no-keys" };
  } else {
    const held = m.direction === "out" ? ring.mine : ring.peer;
    try {
      if (!held) throw new Refused("device");
      const d = ring.rec.device;
      const got = await openMessage(m, d.kid, d.seal, unb64u(d.sealPublic), ring.myRoot, held, LATER);
      if (got.kind === "signal") readSignal(got);
      shown = { kind: got.kind, signed: got.signed, device: got.device, kid: got.kid, signer: got.signer };
      for (const k of MESSAGE_MEMBERS) if (k in got) shown[k] = got[k];
    } catch (e) {
      shown = { refused: e instanceof Refused ? e.reason : "form" };
    }
  }
  if (!shown.refused && !KNOWN.includes(shown.kind)) shown.unknown = true;
  if (!(shown.refused === "no-keys")) opened.set(key, shown);
  return shown;
}

// The bytes of a file message, fetched from its box and checked (30 section 6), or Refused("file").
export async function openBox(ctx, m, shown) {
  const href = m.links?.file?.href;
  if (!href) throw new Refused("file");
  const box = await ctx.host.get(href, { cache: false });
  return openFile(shown.file, box);
}

export const REFUSED = {
  "no-keys": "this device has no keys",
  "not-for-me": "not sealed to this device",
  device: "not signed by this contact",
  signature: "the signature does not match",
  id: "the id inside does not match",
  kind: "the kind inside does not match",
  file: "the file does not match",
  to: "not addressed to me",
  open: "it does not decrypt",
  content: "it does not decrypt",
  head: "an unknown seal",
  payload: "not a message",
  form: "malformed",
  signal: "not a valid call",
  reply: "answers nothing asked",
};

// -- sending

// The body to post for one message. what: { kind, text?, file?: File, fields?, retracts? }.
// Keyed (the send action has `sealed`): signed and sealed to the peer's devices and my own.
export async function buildBody(send, ring, what, urgency) {
  const f = send.fields || {};
  const id = newId();
  if (f.sealed) {
    if (!ring.canSeal) throw new Error("This device cannot seal.");
    const payload = { id, kind: what.kind };
    for (const k of MESSAGE_MEMBERS) if (k !== "file" && what[k] != null && what[k] !== "") payload[k] = what[k];
    let box;
    if (what.file) {
      const bytes = new Uint8Array(await what.file.arrayBuffer());
      const s = await sealFile(bytes, what.file.name || "file", what.file.type || "application/octet-stream");
      payload.file = s.file;
      box = s.box;
    }
    const sealed = await sealMessage(ring.rec.device, ring.myRoot, ring.peerRoot, payload, await ring.sets());
    const body = { id, kind: what.kind, urgency, sealed };
    if (box) body.file = box;
    return body;
  }
  if (what.file) throw new Error("Files are sealed only.");
  const body = { id, kind: what.kind, urgency };
  for (const k of ["text", "fields", "retracts"]) if (what[k] != null && what[k] !== "") body[k] = what[k];
  return body;
}

// The urgency a retract goes at: hold when offered (30 section 4.4), else the lowest offered.
export function retractUrgency(send) {
  const opts = (send.fields?.urgency?.options || []).map((o) => o.value);
  for (const u of ["hold", "digest", "interrupt"]) if (opts.includes(u)) return u;
  return "hold";
}

// The kinds a composer offers: those the send action lists, less retract.
export const kindsOf = (send) => (send?.fields?.kind?.options || []).map((o) => o.value);
