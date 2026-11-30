// 00 section 2: the form of a response, from the Accept header alone.

export type Form = "json" | "vcard" | "html";

const TYPES: Record<string, Form> = {
  "application/json": "json",
  "text/vcard": "vcard",
  "text/html": "html",
};

const TIE: Form[] = ["json", "vcard", "html"];

export function negotiate(accept: string | null, hasVcard: boolean): Form {
  if (!accept) return "html";
  const best = new Map<Form, number>();
  for (const part of accept.split(",")) {
    const [rawType, ...params] = part.split(";");
    const form = TYPES[rawType.trim().toLowerCase()];
    if (!form || (form === "vcard" && !hasVcard)) continue;
    let q = 1;
    for (const p of params) {
      const [k, v] = p.split("=");
      if (k.trim().toLowerCase() === "q" && v !== undefined) {
        const n = Number(v.trim());
        q = Number.isFinite(n) ? n : 1;
      }
    }
    if (q <= 0) continue;
    best.set(form, Math.max(best.get(form) ?? 0, q));
  }
  if (best.size === 0) return "html";
  let pick: Form = "html";
  let top = -1;
  for (const form of TIE) {
    const q = best.get(form);
    if (q !== undefined && q > top) {
      pick = form;
      top = q;
    }
  }
  return pick;
}
