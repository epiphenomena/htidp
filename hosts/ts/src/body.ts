// 00, sections 3 and 5: reading an action's body and checking its fields.

import { cpLen } from "./util.ts";

export type FieldType = "text" | "url" | "json" | "boolean" | "integer" | "list";

export interface Option {
  value: string;
  label: string;
}

export interface Field {
  type: FieldType;
  required?: boolean;
  max?: number;
  options?: Option[];
  /** The current value (00, section 3): ticked or selected in a page. Not in the JSON form. */
  current?: string | string[];
  /** Text a page puts in the control. Not in the JSON form. */
  prefill?: string;
  /** Leave this field out of the page (00, section 4: a json field only a program fills). */
  pageOmit?: boolean;
  /** Words for the page's label. */
  caption?: string;
  /** An HTML input type for a text field (tel, email): still a text field to a reader. */
  inputType?: string;
  textarea?: boolean;
}

export type Fields = Record<string, Field>;

export type Body =
  | { kind: "empty" }
  | { kind: "form"; params: [string, string][] }
  | { kind: "json"; obj: Record<string, unknown> };

export class HttpError extends Error {
  status: number;
  detail: string;
  extra: Record<string, unknown>;
  headers: Record<string, string>;
  constructor(status: number, detail: string, extra: Record<string, unknown> = {}, headers: Record<string, string> = {}) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.extra = extra;
    this.headers = headers;
  }
}

export interface FieldError {
  field: string;
  detail: string;
}

/** Read a request body by its Content-Type. Throws HttpError 413, 415 or 400. */
export async function readBody(req: Request, limit = 65536): Promise<Body> {
  return parseBody(req, await readRaw(req, limit));
}

/** The body's bytes, as a signature covers them (20 §9.1). Throws HttpError 413. */
export async function readRaw(req: Request, limit = 65536): Promise<Uint8Array<ArrayBuffer>> {
  const declared = Number(req.headers.get("content-length") ?? "0");
  if (declared > limit) throw new HttpError(413, `The body is larger than ${limit} bytes.`);
  const bytes = new Uint8Array(await req.arrayBuffer());
  if (bytes.length > limit) throw new HttpError(413, `The body is larger than ${limit} bytes.`);
  return bytes;
}

export async function parseBody(req: Request, bytes: Uint8Array<ArrayBuffer>): Promise<Body> {
  const ctype = (req.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
  // a browser sends an empty body for a form whose only fields are unchecked boxes: they are false
  if (bytes.length === 0) return ctype === "application/x-www-form-urlencoded" ? { kind: "form", params: [] } : { kind: "empty" };
  if (ctype === "application/x-www-form-urlencoded") {
    let text: string;
    try {
      text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false }).decode(bytes);
    } catch {
      throw new HttpError(400, "The form body is not UTF-8.");
    }
    if (/%(?![0-9A-Fa-f]{2})/.test(text)) throw new HttpError(400, "The form body has a bad escape.");
    try {
      // decodeURIComponent throws on escapes that are not UTF-8
      for (const part of text.split("&")) decodeURIComponent(part.replace(/\+/g, " "));
    } catch {
      throw new HttpError(400, "The form body has a bad escape.");
    }
    return { kind: "form", params: [...new URLSearchParams(text)] };
  }
  if (ctype === "application/json") {
    let obj: unknown;
    try {
      obj = JSON.parse(new TextDecoder("utf-8", { fatal: true, ignoreBOM: false }).decode(bytes));
    } catch {
      throw new HttpError(400, "The body is not JSON.");
    }
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) throw new HttpError(400, "The JSON body is not an object.");
    return { kind: "json", obj: obj as Record<string, unknown> };
  }
  if (ctype === "multipart/form-data") {
    let fd: FormData;
    try {
      fd = await new Request("http://x/", { method: "POST", headers: req.headers, body: bytes }).formData();
    } catch {
      throw new HttpError(400, "The multipart body cannot be read.");
    }
    const params: [string, string][] = [];
    fd.forEach((v, k) => {
      if (typeof v === "string") params.push([k, v]);
    });
    return { kind: "form", params };
  }
  throw new HttpError(415, "The body must be form-encoded or JSON.");
}

/**
 * Check a body against an action's fields. Returns the values given, by name; a field left out
 * is absent from the result, and a text field sent empty is "" (00, section 5, rule 8).
 */
export function readFields(body: Body, fields: Fields): { values: Record<string, unknown>; errors: FieldError[] } {
  const values: Record<string, unknown> = {};
  const errors: FieldError[] = [];
  const err = (field: string, detail: string) => errors.push({ field, detail });

  const form = body.kind === "form" ? body.params : null;
  const json = body.kind === "json" ? body.obj : null;
  const lists = new Set(form ? form.filter(([k]) => k === "_lists").map(([, v]) => v) : []);

  for (const [name, f] of Object.entries(fields)) {
    let raw: unknown = undefined;
    let present = false;
    if (form) {
      const got = form.filter(([k]) => k === name).map(([, v]) => v);
      if (f.type === "list") {
        if (got.length || lists.has(name)) {
          raw = got;
          present = true;
        }
      } else if (got.length > 1) {
        err(name, "appears more than once");
        continue;
      } else if (got.length === 1) {
        raw = got[0];
        present = true;
      } else if (f.type === "boolean") {
        raw = "false";
        present = true;
      }
    } else if (json && Object.prototype.hasOwnProperty.call(json, name)) {
      raw = json[name];
      present = true;
    }

    if (!present) {
      if (f.required) err(name, "required");
      continue;
    }

    switch (f.type) {
      case "text":
      case "url": {
        if (typeof raw !== "string") {
          err(name, "must be a string");
          break;
        }
        const s = raw.trim();
        if (s === "") {
          if (f.required) err(name, "required");
          else values[name] = "";
          break;
        }
        if (f.max !== undefined && cpLen(s) > f.max) {
          err(name, `at most ${f.max} characters`);
          break;
        }
        if (f.options && !f.options.some((o) => o.value === s)) {
          err(name, "not one of the options");
          break;
        }
        if (f.type === "url" && !isAbsoluteUrl(s)) {
          err(name, "must be an absolute URL");
          break;
        }
        values[name] = s;
        break;
      }
      case "integer": {
        let n: number;
        if (typeof raw === "number") n = raw;
        else if (typeof raw === "string") {
          const s = raw.trim();
          if (s === "") {
            if (f.required) err(name, "required");
            break;
          }
          if (!/^[+-]?\d+$/.test(s)) {
            err(name, "must be a whole number");
            break;
          }
          n = Number(s);
        } else {
          err(name, "must be a whole number");
          break;
        }
        if (!Number.isInteger(n)) {
          err(name, "must be a whole number");
          break;
        }
        if (f.max !== undefined && n > f.max) {
          err(name, `at most ${f.max}`);
          break;
        }
        values[name] = n;
        break;
      }
      case "boolean": {
        if (typeof raw === "boolean") values[name] = raw;
        else if (raw === "true") values[name] = true;
        else if (raw === "false" || (form && raw === "")) values[name] = false;
        else err(name, "must be true or false");
        break;
      }
      case "list": {
        if (!Array.isArray(raw) || raw.some((x) => typeof x !== "string")) {
          err(name, "must be a list of strings");
          break;
        }
        const seen: string[] = [];
        for (const x of raw as string[]) {
          const s = x.trim();
          if (s && !seen.includes(s)) seen.push(s);
        }
        if (f.options) {
          const bad = seen.filter((s) => !f.options!.some((o) => o.value === s));
          if (bad.length) {
            err(name, `not among the options: ${bad.join(", ")}`);
            break;
          }
        }
        values[name] = seen;
        break;
      }
      case "json": {
        let v: unknown = raw;
        // A blank string is a field left out, in either kind of body (decision 58).
        if (typeof raw === "string" && raw.trim() === "") {
          if (f.required) err(name, "required");
          break;
        }
        if (form) {
          if (typeof raw !== "string") {
            err(name, "must be JSON text");
            break;
          }
          try {
            v = JSON.parse(raw);
          } catch {
            err(name, "is not JSON");
            break;
          }
        }
        if (f.max !== undefined && new TextEncoder().encode(JSON.stringify(v)).length > f.max) {
          err(name, `at most ${f.max} bytes of JSON`);
          break;
        }
        values[name] = v;
        break;
      }
    }
  }
  return { values, errors };
}

export function isAbsoluteUrl(s: string): boolean {
  try {
    const u = new URL(s);
    return !!u.protocol && /^[a-z][a-z0-9+.-]*:$/i.test(u.protocol);
  } catch {
    return false;
  }
}

/** The JSON form of a field declaration: only type, required, max and options. */
export function fieldJson(f: Field): Record<string, unknown> {
  const out: Record<string, unknown> = { type: f.type };
  if (f.required) out.required = true;
  if (f.max !== undefined) out.max = f.max;
  if (f.options) out.options = f.options.map((o) => ({ value: o.value, label: o.label }));
  return out;
}
