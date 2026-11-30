// Responses: forms by Accept (00, section 2), ETags and 304 (00, section 12), the headers of
// secret and owner URLs (00, section 10; 12, section 1), and problems (00, section 7).

import type { Ctx } from "./html.ts";
import { Res, h, page, raw, toJson } from "./html.ts";
import type { Safe } from "./html.ts";
import type { Form } from "./negotiate.ts";
import { negotiate } from "./negotiate.ts";
import { b64url, sha256 } from "./util.ts";

export type Kind = "secret" | "owner" | "public";

export const TITLES: Record<number, string> = {
  400: "Bad Request",
  401: "Unauthorized",
  404: "Not Found",
  405: "Method Not Allowed",
  409: "Conflict",
  410: "Gone",
  413: "Content Too Large",
  415: "Unsupported Media Type",
  422: "Unprocessable Content",
  429: "Too Many Requests",
  500: "Internal Server Error",
  502: "Bad Gateway",
};

export function kindHeaders(headers: Headers, kind: Kind, maxAge?: number): void {
  if (kind === "secret") {
    headers.set("Cache-Control", maxAge !== undefined ? `private, max-age=${maxAge}` : "private, no-cache");
    headers.set("Referrer-Policy", "no-referrer");
    headers.set("X-Robots-Tag", "noindex");
  } else if (kind === "owner") {
    headers.set("Cache-Control", "private, no-cache");
    headers.set("Referrer-Policy", "no-referrer");
  } else {
    headers.set("Cache-Control", "no-cache");
  }
}

async function etagOf(form: Form, body: string): Promise<string> {
  const d = b64url(await sha256(body)).slice(0, 22);
  return `"${form[0]}-${d}"`;
}

function etagMatches(req: Request, tag: string): boolean {
  const inm = req.headers.get("if-none-match");
  if (!inm) return false;
  if (inm.trim() === "*") return true;
  return inm.split(",").some((t) => t.trim().replace(/^W\//, "") === tag);
}

export interface RepOpts {
  kind: Kind;
  status?: number;
  location?: string;
  maxAge?: number;
  ctx?: Ctx;
  vcard?: () => { text: string; filename: string };
  extraHtml?: Safe;
  headers?: Record<string, string>;
  /** Folded into the ETag: what the body does not show but a change of must still show (20 §8.1). */
  salt?: string;
  /** Signs a 200 JSON body (20 §9.4). */
  sign?: (body: Uint8Array) => Promise<Record<string, string>>;
}

export function formOf(req: Request, hasVcard: boolean): Form {
  return negotiate(req.headers.get("accept"), hasVcard);
}

/** One resource in the form the request asks for. */
export async function represent(req: Request, r: Res, o: RepOpts): Promise<Response> {
  const form = formOf(req, !!o.vcard);
  let body: string;
  let ctype: string;
  const headers = new Headers();
  if (form === "vcard" && o.vcard) {
    const v = o.vcard();
    body = v.text;
    ctype = "text/vcard; charset=utf-8";
    headers.set("Content-Disposition", `attachment; filename="${v.filename}"`);
  } else if (form === "json") {
    body = JSON.stringify(toJson(r));
    ctype = "application/json";
  } else {
    body = page(r, o.ctx, o.extraHtml);
    ctype = "text/html; charset=utf-8";
  }
  headers.set("Content-Type", ctype);
  headers.set("Vary", "Accept");
  kindHeaders(headers, o.kind, o.maxAge);
  for (const [k, v] of Object.entries(o.headers ?? {})) headers.set(k, v);
  const status = o.status ?? 200;
  if (o.location) headers.set("Location", o.location);
  const tag = await etagOf(form, body + (o.salt ?? ""));
  headers.set("ETag", tag);
  if (status === 200 && (req.method === "GET" || req.method === "HEAD") && etagMatches(req, tag)) {
    headers.delete("Content-Type");
    return new Response(null, { status: 304, headers });
  }
  if (o.sign && form === "json" && status === 200) {
    const bytes = new TextEncoder().encode(body);
    for (const [k, v] of Object.entries(await o.sign(bytes))) headers.set(k, v);
    return new Response(req.method === "HEAD" ? null : bytes, { status, headers });
  }
  return new Response(req.method === "HEAD" ? null : body, { status, headers });
}

/** A vCard at a URL that always answers vCard (11, section 7). */
export async function vcardResponse(req: Request, text: string, filename: string): Promise<Response> {
  const headers = new Headers({ "Content-Type": "text/vcard; charset=utf-8", "Content-Disposition": `attachment; filename="${filename}"` });
  kindHeaders(headers, "secret");
  const tag = await etagOf("vcard", text);
  headers.set("ETag", tag);
  if (etagMatches(req, tag)) {
    headers.delete("Content-Type");
    return new Response(null, { status: 304, headers });
  }
  return new Response(req.method === "HEAD" ? null : text, { status: 200, headers });
}

export interface ProblemOpts {
  kind: Kind;
  extra?: Record<string, unknown>;
  headers?: Record<string, string>;
  /** Extra markup in the page, such as the sign-in form. */
  extraHtml?: Safe;
}

export function problem(req: Request, status: number, detail: string, o: ProblemOpts): Response {
  const form = formOf(req, false);
  const title = TITLES[status] ?? "Error";
  const obj: Record<string, unknown> = { type: "about:blank", title, status, detail, ...(o.extra ?? {}) };
  const headers = new Headers();
  kindHeaders(headers, o.kind);
  headers.set("Vary", "Accept");
  for (const [k, v] of Object.entries(o.headers ?? {})) headers.set(k, v);
  let body: string;
  if (form === "json") {
    body = JSON.stringify(obj);
    headers.set("Content-Type", "application/problem+json");
  } else {
    const members: Record<string, unknown> = { status, title, detail };
    if (o.extra) Object.assign(members, o.extra);
    const r = new Res("problem", members, {}, {}, `${status} ${title}`);
    body = page(r, {}, o.extraHtml);
    headers.set("Content-Type", "text/html; charset=utf-8");
  }
  return new Response(req.method === "HEAD" ? null : body, { status, headers });
}

export function seeOther(location: string, kind: Kind, extra: Record<string, string> = {}): Response {
  const headers = new Headers({ Location: location, Vary: "Accept", ...extra });
  kindHeaders(headers, kind);
  return new Response(null, { status: 303, headers });
}

export function noContent(kind: Kind): Response {
  const headers = new Headers({ Vary: "Accept" });
  kindHeaders(headers, kind);
  return new Response(null, { status: 204, headers });
}

/** 204 to JSON, 303 to `where` for HTML (00, section 6). */
export function doneOr303(req: Request, where: string, kind: Kind): Response {
  return formOf(req, false) === "html" ? seeOther(where, kind) : noContent(kind);
}

export function signinForm(action: string): Safe {
  return h`<form method="post" action="${action}">
<p><label>Token <input name="token" type="password" required autocomplete="current-password"></label></p>
<p><button>Sign in</button></p>
</form>`;
}

export { raw };
