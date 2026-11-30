// The rules of level 3 that need no store: policy, and the check of a post to an inbox (30 section 5).

import { isKid, unb64u } from "./keys.ts";
import { cpLen } from "./util.ts";
import type { Field, Fields } from "./body.ts";

export const URGENCY = ["hold", "digest", "interrupt"]; // lowest first
export const POLICY_KINDS = ["text", "file", "request", "signal"]; // signal: level 4 (40 §5)
export const KEYED_ONLY = ["signal", "reply"];
export interface Policy {
  "may-send": boolean;
  kinds: string[];
  urgency: string;
}
export const DEFAULT_POLICY: Policy = { "may-send": true, kinds: ["text"], urgency: "digest" };
export const MESSAGE_ID_RE = /^[A-Za-z0-9_-]{22,64}$/;
export const CARD_FIELDS = ["name", "nickname", "photo", "tel", "email", "url", "adr", "org", "job-title", "bday", "note", "impp"];
export const MOST_WRAPS = 32;
export const MAX_FILE = 1048576;
export const INBOX_CAP = 1500000;
export const MAX_TEXT = 2000;
export const PAGE = 50;

export const KIND_LABELS: Record<string, string> = { text: "Text", file: "Files", request: "Requests for card details", signal: "Calls" };
export const SEND_KIND_LABELS: Record<string, string> = {
  text: "Text", file: "File", request: "Request", signal: "Call", reply: "Reply", retract: "Retract",
};
export const URGENCY_LABELS: Record<string, string> = { interrupt: "Interrupt", digest: "Digest", hold: "Hold" };

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => v !== null && typeof v === "object" && !Array.isArray(v);
const has = (o: Obj, k: string) => Object.prototype.hasOwnProperty.call(o, k);

/** A policy as stored, with text always among the kinds and the kinds in their usual order. */
export function cleanPolicy(p: Partial<Policy> | null | undefined): Policy {
  const q: Partial<Policy> = p ?? DEFAULT_POLICY;
  const kinds = new Set([...(q.kinds ?? []), "text"]);
  return {
    "may-send": q["may-send"] === undefined ? true : Boolean(q["may-send"]),
    kinds: POLICY_KINDS.filter((k) => kinds.has(k)),
    urgency: q.urgency ?? "digest",
  };
}

/** The fields of a `policy` action (12 sections 5 and 7). */
export function policyFields(useView = false): Fields {
  const f: Fields = {};
  if (useView) f["use-view"] = { type: "boolean" };
  f["may-send"] = { type: "boolean" };
  f.kinds = { type: "list", options: POLICY_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] })) };
  f.urgency = { type: "text", options: ["interrupt", "digest", "hold"].map((u) => ({ value: u, label: URGENCY_LABELS[u] })) };
  return f;
}

/** The policy with the fields given put in, or the name of the field that is wrong. */
export function policyChange(current: Policy, got: Obj): Policy | string {
  const next: Policy = { ...current };
  if (has(got, "may-send") && got["may-send"] !== null && got["may-send"] !== undefined) next["may-send"] = Boolean(got["may-send"]);
  if (has(got, "kinds") && got.kinds !== null && got.kinds !== undefined) {
    const kinds = got.kinds;
    if (!Array.isArray(kinds) || kinds.some((k) => !POLICY_KINDS.includes(k as string))) return "kinds";
    next.kinds = kinds as string[];
  }
  if (got.urgency !== undefined && got.urgency !== null && got.urgency !== "") {
    if (!URGENCY.includes(got.urgency as string)) return "urgency";
    next.urgency = got.urgency as string;
  }
  return cleanPolicy(next);
}

/** The fields of an inbox's `send` (30 section 3). */
export function sendFields(policy: Policy, keyed: boolean): Fields {
  // 40 §5: signal only when the policy lists it and the connection is keyed; reply on every keyed one.
  const kinds = [...policy.kinds.filter((k) => keyed || !KEYED_ONLY.includes(k)), ...(keyed ? ["reply"] : []), "retract"];
  const top = URGENCY.indexOf(policy.urgency);
  const f: Fields = {
    id: { type: "text", required: true, max: 64 },
    kind: { type: "text", required: true, options: kinds.map((k) => ({ value: k, label: SEND_KIND_LABELS[k] })) },
    urgency: {
      type: "text", required: true,
      options: URGENCY.slice(0, top + 1).reverse().map((u) => ({ value: u, label: URGENCY_LABELS[u] })),
    },
  };
  if (keyed) {
    f.sealed = { type: "json", required: true, max: 65536 } as Field;
    if (kinds.includes("file")) f.file = { type: "json", max: 1400000 } as Field;
  } else {
    f.text = { type: "text", max: MAX_TEXT };
    if (kinds.includes("request")) f.fields = { type: "list", options: CARD_FIELDS.map((x) => ({ value: x, label: x })) };
    f.retracts = { type: "text", max: 64 };
  }
  return f;
}

export interface InboxPolicy {
  kinds: string[];
  urgency: string;
  keyed: boolean;
}

/** Read a held inbox's `send` fields back into what `check` needs. */
export function policyOfFields(fields: Obj): InboxPolicy {
  const opts = (name: string): string[] => {
    const f = fields[name];
    const o = isObj(f) && Array.isArray(f.options) ? f.options : [];
    return o.filter(isObj).map((x) => x.value as string);
  };
  const kinds = opts("kind");
  const known = opts("urgency").filter((u) => URGENCY.includes(u));
  const top = known.length ? known.reduce((a, b) => (URGENCY.indexOf(b) > URGENCY.indexOf(a) ? b : a)) : "hold";
  return { kinds: kinds.filter((k) => k !== "retract"), urgency: top, keyed: has(fields, "sealed") };
}

function b64Len(v: unknown): number {
  try {
    return unb64u(v).length;
  } catch {
    return -1;
  }
}

/** 23 section 6, row 1, with at most 32 wraps: what a host can check without a key. */
export function sealedFormOk(s: unknown): boolean {
  if (!(isObj(s) && s.type === "sealed" && typeof s.head === "string" && Array.isArray(s.to)
    && s.to.length >= 1 && s.to.length <= MOST_WRAPS && b64Len(s.iv) === 12 && b64Len(s.ct) >= 16)) return false;
  for (const e of s.to) {
    if (!(isObj(e) && isKid(e.kid) && b64Len(e.enc) === 32 && b64Len(e.key) === 32)) return false;
  }
  return new Set((s.to as Obj[]).map((e) => e.kid)).size === s.to.length;
}

const textOk = (v: unknown) => typeof v === "string" && cpLen(v) >= 1 && cpLen(v) <= MAX_TEXT;

export type Refusal = [number, string, string];

/** 30 section 5: null when the body may be taken, else [status, field, why] in the spec's order.
 *  `devices` are the kids a wrap must reach. */
export function check(policy: InboxPolicy, body: unknown, devices: Set<string>): Refusal | null {
  if (!isObj(body)) return [400, "", "The body is not a JSON object."];
  if (!(typeof body.id === "string" && MESSAGE_ID_RE.test(body.id))) return [422, "id", "Not a message id."];
  const kind = body.kind as string;
  const urgency = body.urgency as string;
  if (typeof kind !== "string" || ![...policy.kinds, "retract"].includes(kind)) return [422, "kind", "Not a kind this contact may send."];
  if (typeof urgency !== "string" || !URGENCY.includes(urgency) || URGENCY.indexOf(urgency) > URGENCY.indexOf(policy.urgency)) {
    return [422, "urgency", "Not an urgency this contact may use."];
  }
  if (policy.keyed) {
    for (const name of ["text", "fields", "retracts"]) if (has(body, name)) return [422, name, "Not taken beside a seal."];
    if (!sealedFormOk(body.sealed)) return [422, "sealed", "Not a sealed payload."];
    const to = (body.sealed as Obj).to as Obj[];
    if (!to.some((e) => devices.has(e.kid as string))) return [422, "sealed", "No wrap is for a current device."];
    if ((kind === "file") !== has(body, "file")) return [422, "file", "A file goes with kind file, and only then."];
    if (kind === "file") {
      const f = body.file;
      if (!(isObj(f) && b64Len(f.iv) === 12 && b64Len(f.ct) >= 16 && b64Len(f.ct) <= MAX_FILE + 16)) return [422, "file", "Not a file box."];
    }
  } else {
    if (has(body, "sealed")) return [422, "sealed", "This connection is not keyed."];
    if (has(body, "file") || kind === "file") return [422, "file", "Files go only on a keyed connection."];
    if ((kind === "text" || has(body, "text")) && !textOk(body.text)) return [422, "text", "1 to 2000 characters."];
    if (kind === "request") {
      const fl = body.fields;
      if (!(Array.isArray(fl) && fl.length >= 1 && fl.length <= CARD_FIELDS.length
        && fl.every((x) => typeof x === "string" && CARD_FIELDS.includes(x)) && new Set(fl).size === fl.length)) {
        return [422, "fields", "1 to 12 card properties, none twice."];
      }
    }
    if (kind === "retract" && !(typeof body.retracts === "string" && MESSAGE_ID_RE.test(body.retracts))) {
      return [422, "retracts", "Not a message id."];
    }
  }
  return null;
}

/** 40 §5: the receiver's check, 30 §5 with step 2 changed. Keyed, a reply is taken without the
 *  policy naming it; unkeyed, neither a signal nor a reply is taken. */
export function checkInbox(policy: InboxPolicy, body: unknown, devices: Set<string>): Refusal | null {
  const kinds = policy.keyed ? [...policy.kinds, "reply"] : policy.kinds.filter((k) => !KEYED_ONLY.includes(k));
  return check({ ...policy, kinds }, body, devices);
}

/** JSON with object keys sorted, at every depth: two bodies are the same when this is. */
export function sortedJson(v: unknown): string {
  if (Array.isArray(v)) return "[" + v.map(sortedJson).join(",") + "]";
  if (isObj(v)) return "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + sortedJson(v[k])).join(",") + "}";
  return JSON.stringify(v);
}

export const sameBody = (a: unknown, b: unknown) => sortedJson(a) === sortedJson(b);
