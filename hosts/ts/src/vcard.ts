// 11, section 7: a card as vCard 4 (RFC 6350). Lines end in CRLF and fold at 75 bytes.

import type { Card, Json } from "./card.ts";
import { ADR_PARTS, plainValue } from "./card.ts";

const MAP: Record<string, string> = {
  nickname: "NICKNAME",
  photo: "PHOTO",
  tel: "TEL",
  email: "EMAIL",
  url: "URL",
  adr: "ADR",
  org: "ORG",
  "job-title": "TITLE",
  bday: "BDAY",
  note: "NOTE",
  impp: "IMPP",
};

export function escapeText(s: string): string {
  return s.replace(/\\/g, "\\\\").replace(/,/g, "\\,").replace(/;/g, "\\;").replace(/\r\n|\r|\n/g, "\\n");
}

/** Fold one content line at 75 bytes, never inside a UTF-8 character. */
export function fold(line: string): string {
  const enc = new TextEncoder();
  const out: string[] = [];
  let cur = "";
  let curBytes = 0;
  let limit = 75;
  for (const ch of line) {
    const n = enc.encode(ch).length;
    if (curBytes + n > limit) {
      out.push(cur);
      cur = "";
      curBytes = 0;
      limit = 74; // the leading space of a continuation counts
    }
    cur += ch;
    curBytes += n;
  }
  out.push(cur);
  return out.join("\r\n ");
}

function itemParts(v: Json): { label: string | null; inner: Json } {
  if (v && typeof v === "object" && !Array.isArray(v) && Array.isArray(v.type) && v.type.includes("h-x-labeled")) {
    const props = (v.properties ?? {}) as Record<string, Json>;
    const label = Array.isArray(props.label) && typeof props.label[0] === "string" ? props.label[0] : null;
    const inner = Array.isArray(props.value) && props.value.length ? props.value[0] : (v.value ?? "");
    return { label, inner };
  }
  return { label: null, inner: v };
}

function adrValue(inner: Json): string {
  if (inner && typeof inner === "object" && !Array.isArray(inner) && inner.properties && typeof inner.properties === "object") {
    const props = inner.properties as Record<string, Json>;
    const parts = ADR_PARTS.map((p) => (Array.isArray(props[p]) && typeof props[p][0] === "string" ? (props[p][0] as string) : ""));
    return ";;" + parts.map(escapeText).join(";");
  }
  return ";;" + escapeText(plainValue(inner)) + ";;;;";
}

function bdayValue(s: string): string {
  // --04-12 gives --0412; 1990-04-12 gives 19900412.
  if (s.startsWith("--")) return escapeText("--" + s.slice(2).replace(/-/g, ""));
  return escapeText(s.replace(/-/g, ""));
}

export function toVcard(card: Card | null, fallbackName: string): string {
  const lines = ["BEGIN:VCARD", "VERSION:4.0"];
  const names = card?.properties.name ?? [];
  const fn = names.length ? plainValue(names[0]) : "";
  lines.push("FN:" + escapeText(fn || fallbackName));
  for (const [prop, values] of Object.entries(card?.properties ?? {})) {
    const key = MAP[prop];
    if (!key) continue;
    for (const v of values) {
      const { label, inner } = itemParts(v);
      let type: string | null = null;
      if (label === "home" || label === "work") type = label;
      else if (label === "mobile" && key === "TEL") type = "cell";
      const params: string[] = [];
      let value: string;
      if (key === "ADR") {
        value = adrValue(inner);
      } else if (key === "TEL") {
        const t = plainValue(inner);
        if (/^\+[1-9]\d{1,14}$/.test(t)) {
          params.push("VALUE=uri");
          value = "tel:" + t;
        } else {
          value = escapeText(t);
        }
      } else if (key === "BDAY") {
        value = bdayValue(plainValue(inner));
      } else {
        value = escapeText(plainValue(inner));
      }
      if (type) params.push("TYPE=" + type);
      lines.push(key + params.map((p) => ";" + p).join("") + ":" + value);
    }
  }
  lines.push("END:VCARD");
  return lines.map(fold).join("\r\n") + "\r\n";
}
