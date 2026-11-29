// Cards (11-card.md): reading values, labels, safe links, a summary line, and the vCard form.
// A card from someone else is untrusted text; nothing here builds HTML from strings.

export const PROPS = ["name", "nickname", "org", "job-title", "tel", "email", "impp", "url", "adr", "bday", "note", "photo"];

export const PROP_LABEL = {
  name: "Name", nickname: "Nickname", org: "Organisation", "job-title": "Job title", tel: "Phone",
  email: "Email", impp: "Messaging", url: "Website", adr: "Address", bday: "Birthday", note: "Note",
  photo: "Photo",
};

export const ADR_PARTS = ["street-address", "locality", "region", "postal-code", "country-name"];
export const ADR_LABEL = {
  "street-address": "Street", locality: "City", region: "State or region", "postal-code": "Postal code",
  "country-name": "Country",
};

const isItem = (v, t) => v && typeof v === "object" && Array.isArray(v.type) && v.type.includes(t);

// One value of a property, whatever form it came in: { text, label, adr, photo, alt }.
export function readValue(prop, raw) {
  let label = "";
  let v = raw;
  if (isItem(v, "h-x-labeled")) {
    label = String(v.properties?.label?.[0] ?? "");
    v = v.properties?.value?.[0] ?? v.value ?? "";
  }
  if (isItem(v, "h-adr")) {
    const adr = {};
    for (const p of ADR_PARTS) {
      const x = v.properties?.[p]?.[0];
      if (typeof x === "string" && x) adr[p] = x;
    }
    return { text: ADR_PARTS.filter((p) => adr[p]).map((p) => adr[p]).join(", ") || String(v.value ?? ""), label, adr };
  }
  if (v && typeof v === "object") {
    // a photo { value, alt }, or an item we do not know: take its value
    return { text: String(v.value ?? ""), label, alt: typeof v.alt === "string" ? v.alt : "" };
  }
  return { text: v == null ? "" : String(v), label };
}

export function values(card, prop) {
  const list = card?.properties?.[prop];
  if (!Array.isArray(list)) return [];
  return list.map((raw) => readValue(prop, raw)).filter((x) => x.text);
}

export function firstText(card, prop) { return values(card, prop)[0]?.text || ""; }

// The properties a card holds, known ones first in our order, then any others.
export function propsOf(card) {
  const have = Object.keys(card?.properties || {});
  return [...PROPS.filter((p) => have.includes(p)), ...have.filter((p) => !PROPS.includes(p)).sort()];
}

// A link only for a known scheme (11, section 8). Answers null for text.
export function linkFor(prop, text) {
  const t = text.trim();
  if (prop === "tel") return /^[+\d][\d\s().-]*$/.test(t) ? "tel:" + t.replace(/[\s().-]/g, "") : null;
  if (prop === "email") return /^[^\s@:/]+@[^\s@/]+$/.test(t) ? "mailto:" + t : null;
  if (prop === "url") return safeUrl(t, ["http:", "https:"]);
  if (prop === "impp") return safeUrl(t, ["xmpp:", "sip:", "sips:"]);
  return null;
}

export function safeUrl(t, schemes) {
  try {
    const u = new URL(t);
    return schemes.includes(u.protocol) ? u.href : null;
  } catch { return null; }
}

export function photoUrl(card) {
  const p = values(card, "photo")[0];
  return p ? safeUrl(p.text, ["https:"]) : null;
}

export function mapsLink(text) {
  return "https://www.openstreetmap.org/search?query=" + encodeURIComponent(text);
}

// Birthdays: 1990-04-12 shows as 12 April 1990; --04-12 as 12 April.
export function showBday(text) {
  const m = /^(\d{4}|-)-(\d{2})-(\d{2})$/.exec(text);
  if (!m) return text;
  const d = new Date(Date.UTC(m[1] === "-" ? 2000 : +m[1], +m[2] - 1, +m[3]));
  const opts = { day: "numeric", month: "long", timeZone: "UTC" };
  if (m[1] !== "-") opts.year = "numeric";
  return d.toLocaleDateString(undefined, opts);
}

export function showText(prop, v) {
  if (prop === "bday") return showBday(v.text);
  if (prop === "url") return v.text.replace(/^https?:\/\//, "").replace(/\/$/, "");
  if (prop === "tel") return showTel(v.text);
  return v.text;
}

// North American numbers in the usual groups; any other number as written.
export function showTel(t) {
  const m = /^\+1(\d{3})(\d{3})(\d{4})$/.exec(t.replace(/[\s().-]/g, ""));
  return m ? `+1 ${m[1]}-${m[2]}-${m[3]}` : t;
}

// One of my own entries, as shown.
export function showEntry(e) {
  return e.property === "url" ? entryText(e) : showText(e.property, { text: entryText(e) });
}

// One line for a list row: the first phone, email or organisation.
export function summary(card) {
  const bits = [];
  for (const p of ["org", "tel", "email", "url", "adr"]) {
    const v = values(card, p)[0];
    if (v) bits.push(p === "adr" ? (v.adr?.locality || v.text) : showText(p, v));
    if (bits.length === 2) break;
  }
  return bits.join(" · ");
}

// -- vCard 4, as 11 section 7 maps it

function esc(s) {
  return String(s).replace(/\\/g, "\\\\").replace(/\n/g, "\\n").replace(/,/g, "\\,").replace(/;/g, "\\;");
}

function fold(line) {
  const enc = new TextEncoder();
  const out = [];
  let cur = "";
  let bytes = 0;
  let limit = 75;
  for (const ch of line) {
    const n = enc.encode(ch).length;
    if (bytes + n > limit) {
      out.push(cur);
      cur = " ";
      bytes = 1;
      limit = 75;
    }
    cur += ch;
    bytes += n;
  }
  out.push(cur);
  return out.join("\r\n");
}

function typeParam(label, prop) {
  const l = (label || "").toLowerCase();
  if (l === "home" || l === "work") return `;TYPE=${l}`;
  if (l === "mobile" && prop === "tel") return ";TYPE=cell";
  return "";
}

export function vcard(card, fallbackName) {
  const lines = ["BEGIN:VCARD", "VERSION:4.0"];
  lines.push("FN:" + esc(firstText(card, "name") || fallbackName || ""));
  const simple = { nickname: "NICKNAME", email: "EMAIL", url: "URL", org: "ORG", "job-title": "TITLE", note: "NOTE", impp: "IMPP" };
  const order = ["nickname", "photo", "tel", "email", "adr", "url", "org", "job-title", "bday", "note", "impp"];
  for (const p of order) {
    for (const v of values(card, p)) {
      const t = typeParam(v.label, p);
      if (p === "photo") lines.push(`PHOTO${t}:${v.text}`);
      else if (p === "tel") {
        lines.push(/^\+[1-9]\d{1,14}$/.test(v.text) ? `TEL;VALUE=uri${t}:tel:${v.text}` : `TEL${t}:${esc(v.text)}`);
      } else if (p === "adr") {
        const parts = v.adr ? ADR_PARTS.map((k) => esc(v.adr[k] || "")) : [esc(v.text), "", "", "", ""];
        lines.push(`ADR${t}:;;${parts.join(";")}`);
      } else if (p === "bday") {
        const m = /^(\d{4}|-)-(\d{2})-(\d{2})$/.exec(v.text);
        if (m) lines.push(`BDAY${t}:${m[1] === "-" ? "--" : m[1]}${m[2]}${m[3]}`);
      } else lines.push(`${simple[p]}${t}:${esc(v.text)}`);
    }
  }
  lines.push("END:VCARD");
  return lines.map(fold).join("\r\n") + "\r\n";
}

// -- my own entries (owner-entry): their text and label

export function entryText(e) {
  if (e.value && typeof e.value === "object") return ADR_PARTS.filter((p) => e.value[p]).map((p) => e.value[p]).join(", ");
  return e.value == null ? "" : String(e.value);
}
