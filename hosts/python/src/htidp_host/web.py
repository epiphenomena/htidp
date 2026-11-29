"""HTTP plumbing shared by every resource: choosing the form, reading bodies, errors.

00-principles.md sections 2, 5, 6, 7 and 12.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from starlette.requests import Request

BODY_LIMIT = 65536  # 00 section 5, rule 10

STATUS_TITLES = {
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
    502: "Bad Gateway",
}


class Problem(Exception):
    """An error answer (00 section 7). Raised anywhere; rendered in the request's form."""

    def __init__(self, status: int, detail: str = "", *, errors: list[dict] | None = None,
                 peer_status: int | None = None, headers: dict | None = None):
        super().__init__(f"{status} {detail}")
        self.status = status
        self.detail = detail
        self.errors = errors
        self.peer_status = peer_status
        self.headers = headers or {}

    def body(self) -> dict:
        out: dict = {"type": "about:blank", "title": STATUS_TITLES.get(self.status, "Error"),
                     "status": self.status}
        if self.detail:
            out["detail"] = self.detail
        if self.errors:
            out["errors"] = self.errors
        if self.peer_status is not None:
            out["peer-status"] = self.peer_status
        return out


def field_error(name: str, detail: str) -> Problem:
    return Problem(422, f"The field {name} was rejected.", errors=[{"field": name, "detail": detail}])


# ---------------------------------------------------------------------------------------------
# Choosing the form (00 section 2)

FORMS = {"application/json": "json", "text/vcard": "vcard", "text/html": "html"}
TIE_ORDER = {"json": 0, "vcard": 1, "html": 2}


def negotiate(accept: str | None, has_vcard: bool = False) -> str:
    best: tuple[float, int] | None = None
    chosen = "html"
    for part in (accept or "").split(","):
        bits = [b.strip() for b in part.split(";")]
        media = bits[0].lower()
        if media not in FORMS:
            continue
        form = FORMS[media]
        if form == "vcard" and not has_vcard:
            continue
        q = 1.0
        for b in bits[1:]:
            if b.lower().startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 1.0
                if math.isnan(q):
                    q = 0.0
        if q <= 0:
            continue
        key = (q, -TIE_ORDER[form])
        if best is None or key > best:
            best, chosen = key, form
    return chosen


def etag_of(form: str, body: bytes) -> str:
    return f'"{form[0]}-{hashlib.sha256(body).hexdigest()[:20]}"'


def etag_matches(request: Request, tag: str) -> bool:
    header = request.headers.get("if-none-match")
    if not header:
        return False
    if header.strip() == "*":
        return True
    tags = [t.strip() for t in header.split(",")]
    return tag in tags or f"W/{tag}" in tags


# ---------------------------------------------------------------------------------------------
# Request bodies (00 section 5)


async def read_body(request: Request, limit: int = BODY_LIMIT) -> bytes:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        raise Problem(413, f"The body is larger than {limit} bytes.")
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise Problem(413, f"The body is larger than {limit} bytes.")
        chunks.append(chunk)
    return b"".join(chunks)


def _no_constants(name: str):
    raise ValueError(f"{name} is not JSON")


@dataclass
class Body:
    """What a request body said: form values as lists of strings, or one JSON object."""

    kind: str  # "form", "json" or "empty"
    form: dict[str, list[str]] = field(default_factory=dict)
    lists: set[str] = field(default_factory=set)
    data: dict = field(default_factory=dict)


def parse_body(request: Request, raw: bytes) -> Body:
    """413 is checked by read_body; this gives 415 and 400."""
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if not raw:
        return Body("empty")
    if ctype == "application/x-www-form-urlencoded":
        try:
            text = raw.decode("utf-8")
            pairs = parse_qsl(text, keep_blank_values=True, errors="strict")
        except (UnicodeDecodeError, ValueError):
            raise Problem(400, "The form body is not valid UTF-8 form encoding.")
        body = Body("form")
        for k, v in pairs:
            if k == "_lists":
                body.lists.add(v)
            else:
                body.form.setdefault(k, []).append(v)
        return body
    if ctype == "application/json" or (ctype.startswith("application/") and ctype.endswith("+json")):
        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=_no_constants)
        except (UnicodeDecodeError, ValueError):
            raise Problem(400, "The body is not valid JSON.")
        if not isinstance(data, dict):
            raise Problem(400, "The JSON body is not an object.")
        return Body("json", data=data)
    raise Problem(415, "Send the body as application/x-www-form-urlencoded or application/json.")


def url_ok(value: str) -> bool:
    """An absolute http(s) URL of at most 2048 characters, no fragment, no user info (00 10.7)."""
    if len(value) > 2048 or any(c.isspace() for c in value):
        return False
    try:
        parts = urlsplit(value)
        parts.port  # raises on a bad port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if "#" in value or "@" in parts.netloc:
        return False
    return True


INTEGER = re.compile(r"-?[0-9]+")


def read_fields(fields: dict, body: Body) -> dict:
    """Check a body against an action's field declarations (the same dicts the JSON form shows).

    Returns the fields that were sent: "" for an empty value, a list for a list field. A field
    left out is not in the result. A boolean left out of a form is False. Raises 422.
    """
    errors: list[dict] = []
    out: dict = {}

    def bad(name: str, detail: str) -> None:
        errors.append({"field": name, "detail": detail})

    for name, decl in fields.items():
        ftype = decl["type"]
        if body.kind == "form" or body.kind == "empty":
            values = body.form.get(name)
            if ftype == "list":
                if values is None:
                    if name in body.lists:
                        out[name] = []
                    continue
                value = values
            elif ftype == "boolean":
                if values is None:
                    out[name] = False
                    continue
                if len(values) > 1:
                    bad(name, "sent more than once")
                    continue
                if values[0].strip() not in ("true", "false"):
                    bad(name, "must be true or false")
                    continue
                out[name] = values[0].strip() == "true"
                continue
            else:
                if values is None:
                    continue
                if len(values) > 1:
                    bad(name, "sent more than once")
                    continue
                value = values[0]
                if ftype == "integer":
                    value = value.strip()
                    if value == "":
                        out[name] = ""
                        continue
                    if not INTEGER.fullmatch(value):
                        bad(name, "must be a whole number")
                        continue
                    value = int(value)
                elif ftype == "json":
                    if value.strip() == "":
                        out[name] = ""
                        continue
                    if len(value.encode("utf-8")) > decl.get("max", 10**9):
                        bad(name, f"longer than {decl['max']} bytes")
                        continue
                    try:
                        value = json.loads(value, parse_constant=_no_constants)
                    except ValueError:
                        bad(name, "is not JSON")
                        continue
        else:
            value = body.data.get(name)
            if value is None:  # left out; JSON null is taken as left out too
                continue
            if ftype in ("text", "url"):
                if not isinstance(value, str):
                    bad(name, "must be a string")
                    continue
            elif ftype == "integer":
                if type(value) is not int:
                    bad(name, "must be a whole number")
                    continue
            elif ftype == "boolean":
                if type(value) is not bool:
                    bad(name, "must be true or false")
                    continue
                out[name] = value
                continue
            elif ftype == "list":
                if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                    bad(name, "must be a list of strings")
                    continue
            elif ftype == "json":
                if "max" in decl and len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > decl["max"]:
                    bad(name, f"longer than {decl['max']} bytes")
                    continue

        # Checks that hold for both bodies.
        if ftype == "list":
            seen: list[str] = []
            for item in value:
                item = item.strip()
                if item and item not in seen:
                    seen.append(item)
            options = {o["value"] for o in decl.get("options", [])}
            if "options" in decl:
                wrong = [v for v in seen if v not in options]
                if wrong:
                    bad(name, f"unknown value {wrong[0]}")
                    continue
            out[name] = seen
        elif ftype in ("text", "url"):
            value = value.strip()
            if value == "":
                if decl.get("required"):
                    bad(name, "required")
                    continue
                out[name] = ""
                continue
            if "max" in decl and len(value) > decl["max"]:
                bad(name, f"longer than {decl['max']} characters")
                continue
            if "options" in decl and value not in {o["value"] for o in decl["options"]}:
                bad(name, f"unknown value {value}")
                continue
            if ftype == "url" and not url_ok(value):
                bad(name, "must be an absolute http or https URL")
                continue
            out[name] = value
        elif ftype == "integer":
            if "max" in decl and value > decl["max"]:
                bad(name, f"larger than {decl['max']}")
                continue
            out[name] = value
        elif ftype == "json":
            out[name] = value

    for name, decl in fields.items():
        if decl.get("required") and out.get(name, "") == "" and not any(e["field"] == name for e in errors):
            out.pop(name, None)
            bad(name, "required")
    if errors:
        raise Problem(422, "Some fields were rejected." if len(errors) > 1 else f"The field {errors[0]['field']} was rejected.",
                      errors=errors)
    return out
