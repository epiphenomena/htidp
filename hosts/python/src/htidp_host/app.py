"""The web side: one dispatcher for every URL, in the check order of 00, section 7.

URL layout (this host's own; the spec fixes none):
  /i/<secret>[/connect|/leave-card|/card.vcf]          an invite
  /c/<secret>[/changed|/moved|/end|/card.vcf|/inbox]   a side
  /f/<secret>[/send|/sent]                             the contact form
  /u/<account>/...                                     the owner interface
  /  /signin  /signout  /healthz  /static/style.css
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from . import cards
from .config import Config
from .fetch import Fetcher
from .host import F_IMPORT, Host, entry_fields, iso
from .inbox import INBOX_CAP
from .messaging import F_DIGEST, F_FORM_SEND, F_FORM_UPDATE, F_PUSH_ADD, POST_MEMBERS
from .render import Pages
from .web import BODY_LIMIT, Body, Problem, etag_matches, field_error, etag_of, negotiate, parse_body, read_body, read_fields

log = logging.getLogger("htidp")
STATIC = Path(__file__).parent / "static"
SESSION_COOKIE = "htidp_session"
GET = ("GET", "HEAD")
IMPORT_LIMIT = 4 * 1024 * 1024 + BODY_LIMIT  # 12, import


def short(path: str) -> str:
    """A path fit for a log: at most the first 6 characters of a secret (00, section 10)."""
    parts = path.split("/")
    if len(parts) > 2 and parts[1] in ("i", "c", "f"):
        parts[2] = parts[2][:6] + "..."
    return "/".join(parts)


class Reader:
    """The request body, read once and only when the check order reaches it."""

    def __init__(self, request: Request, limit: int = BODY_LIMIT):
        self.request = request
        self.limit = limit
        self._body: Body | None = None
        self._raw: bytes | None = None

    async def raw(self) -> bytes:
        """The bytes as sent, for a signature's content digest (20, section 9). Only 413 here."""
        if self._raw is None:
            self._raw = await read_body(self.request, self.limit)
        return self._raw

    async def body(self) -> Body:
        if self._body is None:
            self._body = parse_body(self.request, await self.raw())
        return self._body

    async def __call__(self, fields: dict | None):
        body = await self.body()
        return body if fields is None else read_fields(fields, body)

    async def drain(self) -> None:
        """An action with no fields takes any body of any type (00, section 5)."""
        if self._body is None:
            await self.raw()
            self._body = Body("empty")


class App:
    def __init__(self, config: Config, host: Host):
        self.config = config
        self.host = host
        self.store = host.store
        self.pages = Pages()
        self.base_origin = "{0.scheme}://{0.netloc}".format(urlsplit(config.base_url))

    # ------------------------------------------------------------------------------------------
    # Answers

    def area_headers(self, request: Request) -> dict:
        path = request.url.path
        if path.startswith(("/i/", "/c/", "/f/")):
            return {"Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer",
                    "X-Robots-Tag": "noindex"}
        if path.startswith("/u/") or path in ("/", "/signin", "/signout"):
            headers = {"Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer"}
            headers.update(self.cors(request))
            return headers
        return {}

    def cors(self, request: Request) -> dict:
        origin = request.headers.get("origin")
        if not origin or origin not in self.config.client_origins:
            return {}
        return {"Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Headers": "Authorization, Content-Type, If-None-Match",
                "Access-Control-Allow-Methods": "GET, HEAD, POST",
                "Access-Control-Expose-Headers": "ETag, Location"}

    def vary(self, request: Request, headers: dict) -> None:
        vary = ["Accept"]
        if request.url.path.startswith("/u/") or request.url.path == "/":
            vary.append("Origin")
        headers["Vary"] = ", ".join(vary)

    def send(self, request: Request, status: int, body: bytes, ctype: str | None, headers: dict) -> Response:
        if request.method == "HEAD":
            headers = {**headers, "Content-Length": str(len(body))}
            body = b""
        return Response(body, status_code=status, headers=headers, media_type=ctype)

    def resource(self, request: Request, data: dict, template: str, *, title: str, vcard: bytes | None = None,
                 vcard_name: str = "", cache: str | None = None, extra: dict | None = None,
                 context: dict | None = None, salt: str = "", sign=None) -> Response:
        """A resource in the form the request asks for, with an ETag per form (00, section 12).
        `salt` goes into the ETag for what the body does not show; sign(body) gives the headers
        that sign a JSON 200 (20, section 9.4)."""
        form = negotiate(request.headers.get("accept"), has_vcard=vcard is not None)
        if form == "json":
            body, ctype = json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json"
        elif form == "vcard":
            body, ctype = vcard, "text/vcard; charset=utf-8"
        else:
            body = self.html(template, data, title, context).encode("utf-8")
            ctype = "text/html; charset=utf-8"
        headers = self.area_headers(request)
        if cache:
            headers["Cache-Control"] = cache
        headers.update(extra or {})
        if form == "vcard":
            headers["Content-Disposition"] = f'attachment; filename="{cards.vcard_filename(vcard_name)}"'
        self.vary(request, headers)
        tag = etag_of(form, body + salt.encode())
        headers["ETag"] = tag
        if etag_matches(request, tag):
            return Response(status_code=304, headers=headers)
        if sign is not None and form == "json":
            headers.update(sign(body))
        return self.send(request, 200, body, ctype, headers)

    def html(self, template: str, data: dict, title: str, context: dict | None = None) -> str:
        self_url = (data.get("links") or {}).get("self", {}).get("href")
        return self.pages.page(template, r=data, title=title, self_url=self_url, base=self.config.base_url,
                               **(context or {}))

    def vcard_file(self, request: Request, card: dict, name: str, cache: str) -> Response:
        body = cards.vcard(card, name)
        headers = self.area_headers(request)
        headers.update({"Cache-Control": cache,
                        "Content-Disposition": f'attachment; filename="{cards.vcard_filename(name)}"'})
        self.vary(request, headers)
        tag = etag_of("vcard", body)
        headers["ETag"] = tag
        if etag_matches(request, tag):
            return Response(status_code=304, headers=headers)
        return self.send(request, 200, body, "text/vcard; charset=utf-8", headers)

    def done(self, request: Request, status: int, data: dict | None = None, *, location: str | None = None,
             html_to: str | None = None, cache: str | None = None) -> Response:
        """An action's answer (00, section 6): JSON 201, 200 or 204; HTML always 303. With `cache`,
        the body is a resource in full and carries its Cache-Control and ETag, as a GET would."""
        headers = self.area_headers(request)
        self.vary(request, headers)
        if negotiate(request.headers.get("accept")) == "html":
            headers["Location"] = html_to or location or self.config.base_url + "/"
            return Response(status_code=303, headers=headers)
        if location:
            headers["Location"] = location
        if status == 204 or data is None:
            return Response(status_code=204, headers=headers)
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if cache:
            headers["Cache-Control"] = cache
            headers["ETag"] = etag_of("json", body)
        return Response(body, status_code=status, headers=headers, media_type="application/json")

    def problem(self, request: Request, exc: Problem, signin: bool = False) -> Response:
        headers = self.area_headers(request)
        headers.update(exc.headers)
        self.vary(request, headers)
        body = exc.body()
        if negotiate(request.headers.get("accept")) == "json":
            if exc.status == 401 and "WWW-Authenticate" not in exc.headers:
                headers["WWW-Authenticate"] = 'Bearer realm="htidp"'
            return self.send(request, exc.status, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                             "application/problem+json", headers)
        page = self.pages.page("problem.html", r=body, title=body["title"], self_url=None,
                               base=self.config.base_url, signin=request.url.path if signin else None)
        return self.send(request, exc.status, page.encode("utf-8"), "text/html; charset=utf-8", headers)

    # ------------------------------------------------------------------------------------------
    # Dispatch

    async def __call__(self, request: Request) -> Response:
        try:
            return await self.dispatch(request)
        except Problem as exc:
            return self.problem(request, exc, signin=exc.status == 401)
        except Exception:
            log.exception("error on %s %s", request.method, short(request.url.path))
            return self.problem(request, Problem(500, "Something broke on this host."))

    async def dev_clock(self, request: Request) -> Response:
        """The host profile's dev clock (hosts/README.md; decision 220): moves this host's time
        forward, so that a test of a 60-second rule need not wait 60 seconds."""
        self.method(request, ("POST",))
        try:
            got = json.loads(await request.body() or b"{}")
        except ValueError:
            raise Problem(400, "The body is not JSON.")
        advance = got.get("advance") if isinstance(got, dict) else None
        if isinstance(advance, bool) or not isinstance(advance, (int, float)) or not 0 <= advance <= 7 * 86400:
            raise field_error("advance", "0 to 604800 seconds.")
        self.host.clock_offset += float(advance)
        body = json.dumps({"now": iso(self.host.now())}).encode()
        return self.send(request, 200, body, "application/json", {"Cache-Control": "no-store"})

    async def dispatch(self, request: Request) -> Response:
        path = request.url.path
        parts = [p for p in path.split("/") if p]
        if path == "/healthz":
            return Response("ok\n", media_type="text/plain")
        if path == "/static/style.css":
            body = (STATIC / "style.css").read_bytes()
            return self.send(request, 200, body, "text/css", {"Cache-Control": "public, max-age=3600"})
        if path == "/dev/clock" and self.config.dev:
            return await self.dev_clock(request)
        if path == "/signin":
            return await self.signin(request)
        if path == "/signout":
            return await self.signout(request)
        if request.method == "OPTIONS" and (path == "/" or parts[:1] == ["u"]):
            headers = self.area_headers(request)
            self.vary(request, headers)
            return Response(status_code=204, headers=headers)
        if path == "/":
            return await self.root(request)
        if len(parts) >= 2 and parts[0] == "i":
            return await self.invite_area(request, parts[1], parts[2:])
        if len(parts) >= 2 and parts[0] == "c":
            return await self.side_area(request, parts[1], parts[2:])
        if len(parts) >= 2 and parts[0] == "f":
            return await self.form_area(request, parts[1], parts[2:])
        if len(parts) >= 2 and parts[0] == "u":
            account = self.signed_in(request)
            if account is None:
                raise Problem(401, "Sign in to see this.")
            if parts[1] != account:
                raise Problem(404, "Nothing here.")
            return await self.owner_area(request, account, parts[2:])
        raise Problem(404, "Nothing here.")

    @staticmethod
    def method(request: Request, allowed: tuple[str, ...]) -> None:
        if request.method not in allowed:
            raise Problem(405, "That method is not used here.", headers={"Allow": ", ".join(allowed)})

    # ------------------------------------------------------------------------------------------
    # The peer surface (10)

    async def invite_area(self, request: Request, secret: str, rest: list[str]) -> Response:
        host = self.host
        inv = self.store.invite_by_secret(secret)
        if rest == []:
            if inv is None:
                raise Problem(404, "No such invite.")
            if not host.invite_live(inv):
                raise Problem(410, "This invite has been used up, has expired or was revoked.")
            self.method(request, GET)
            data = host.invite_json(inv)
            return self.resource(request, data, "invite.html", title=inv["name"],
                                 vcard=cards.vcard(data["card"], inv["name"]), vcard_name=inv["name"],
                                 extra={"Access-Control-Allow-Origin": "*"})
        if rest == ["card.vcf"]:
            if inv is None:
                raise Problem(404, "No such invite.")
            if not host.invite_live(inv):
                raise Problem(410, "This invite has been used up, has expired or was revoked.")
            self.method(request, GET)
            return self.vcard_file(request, host.invite_card(inv), inv["name"], "private, no-cache")
        if rest in (["connect"], ["leave-card"]):
            if inv is None:
                raise Problem(404, "No such invite.")
            self.method(request, ("POST",))
            read = Reader(request)
            if rest == ["connect"]:
                conn, _new = await host.connect(secret, read)
            else:
                conn = await host.leave_card(secret, read)
            url = host.side_url(conn["secret"])
            return self.done(request, 201, host.side_json(conn), location=url,
                             cache=f"private, max-age={self.config.side_max_age}")
        raise Problem(404, "Nothing here.")

    @staticmethod
    async def moved_side_hint(request: Request, raw: bytes) -> str | None:
        """The `side` of a moved body, read early and quietly: 415 and 400 come after 401."""
        try:
            body = parse_body(request, raw)
        except Problem:
            return None
        side = (body.form.get("side") or [None])[0] if body.kind == "form" else (body.data or {}).get("side")
        return side if isinstance(side, str) else None

    def side_or_fail(self, secret: str, rest: list[str]) -> dict:
        conn = self.store.connection_by_secret(secret)
        if conn is None:
            if self.store.is_dead(secret):
                raise Problem(410, "This connection has ended.")
            raise Problem(404, "No such connection.")
        if conn["forwarded_to"] and rest:
            raise Problem(404, "This side has moved; its actions are at its new URL.")
        if conn["state"] == "ended":
            raise Problem(410, "This connection has ended.")
        return conn

    async def side_area(self, request: Request, secret: str, rest: list[str]) -> Response:
        host = self.host
        if rest not in ([], ["card.vcf"], ["changed"], ["moved"], ["end"], ["keys"], ["vouches"], ["inbox"]):
            raise Problem(404, "Nothing here.")
        level2 = rest in (["keys"], ["vouches"])
        conn = self.side_or_fail(secret, [] if level2 else rest)
        cache = f"private, max-age={self.config.side_max_age}"
        if rest == ["inbox"]:
            return await self.inbox(request, conn)
        if rest == [] or (level2 and conn["forwarded_to"]):
            if conn["forwarded_to"]:
                # 20, section 8.1: keys and vouches answer as the side does; the new side is the
                # only URL known, and its links lead on (decision 122).
                self.method(request, GET)
                headers = self.area_headers(request)
                headers["Location"] = conn["forwarded_to"]
                return Response(status_code=308, headers=headers)
            self.method(request, GET)
            data = host.side_json(conn)
            active = conn["state"] == "active"
            url = host.side_url(conn["secret"])
            return self.resource(request, data, "connection.html", title=conn["name"], cache=cache,
                                 vcard=cards.vcard(data["card"], conn["name"]) if active else None,
                                 vcard_name=conn["name"],
                                 salt=host.side_level2_marker(conn) + host.side_level3_marker(conn),
                                 sign=lambda body: host.response_signature(conn["account"], 200, body, url))
        if level2:
            links = host.side_json(conn)["links"]
            if rest[0] not in links:
                raise Problem(404, "Nothing here.")
            self.method(request, GET)
            url = links[rest[0]]["href"]
            if rest == ["keys"]:
                data, template, title = host.side_keys_json(conn), "keys.html", "Key set"
            else:
                data, template, title = host.side_vouches_json(conn), "vouches.html", "Vouches"
            return self.resource(request, data, template, title=title, cache=cache,
                                 salt=host.side_level2_marker(conn),
                                 sign=lambda body: host.response_signature(conn["account"], 200, body, url))
        if rest == ["card.vcf"]:
            if conn["state"] != "active":
                raise Problem(404, "A pending connection has no card yet.")
            self.method(request, GET)
            return self.vcard_file(request, host.side_card(conn), conn["name"], cache)
        name = rest[0]
        if name not in host.side_actions_shown(conn):
            raise Problem(404, "Nothing here.")
        self.method(request, ("POST",))
        read = Reader(request)
        side = host.side_url(conn["secret"])
        raw = await read.raw()  # 413 before 401: the digest needs the body (20, section 9.3)
        moved_to = None
        if name == "moved":
            moved_to = await self.moved_side_hint(request, raw)
        await host.check_signed(conn, "POST", f"{side}/{name}", request.headers, raw, moved_to)
        if name == "changed":
            await read.drain()
            host.side_changed(conn)
        elif name == "end":
            await read.drain()
            host.side_ended_by_peer(conn)
        else:
            from .host import F_SIDE
            fields = await read(F_SIDE)
            await host.side_moved(conn, fields)
        return self.done(request, 204, location=None, html_to=side)

    async def form_area(self, request: Request, secret: str, rest: list[str]) -> Response:
        """31, sections 3 and 4: the contact form, for people with no host."""
        host = self.host
        if rest not in ([], ["send"], ["sent"]):
            raise Problem(404, "Nothing here.")
        row = host.form_by_secret(secret)
        if rest == []:
            self.method(request, GET)
            return self.resource(request, host.form_json(row), "contact-form.html", title=host.owner_name(row["account"]))
        if rest == ["sent"]:
            self.method(request, GET)
            return self.resource(request, host.form_sent_json(row), "contact-sent.html", title="Sent")
        self.method(request, ("POST",))
        client = request.client.host if request.client else ""
        host.form_limit(row, client)
        got = await Reader(request)(F_FORM_SEND)
        host.take_note(row, client, got)
        return self.done(request, 204, html_to=host.form_url(row["secret"]) + "/sent")

    async def inbox(self, request: Request, conn: dict) -> Response:
        """30, sections 3 and 5, in the order of 20, section 9.3. 404 and 410 came before."""
        host = self.host
        if not host.inbox_shown(conn):
            raise Problem(404, "Nothing here.")
        url = host.inbox_url(conn)
        if request.method in GET:
            data = host.inbox_json(conn)
            return self.resource(request, data, "inbox.html", title="Send a message",
                                 cache=f"private, max-age={self.config.side_max_age}",
                                 salt=host.side_level2_marker(conn),
                                 sign=lambda body: host.response_signature(conn["account"], 200, body, url))
        self.method(request, GET + ("POST",))
        read = Reader(request, INBOX_CAP)
        raw = await read.raw()
        if host.keyed(conn):
            await host.check_signed(conn, "POST", url, request.headers, raw)
        body = await read.body()
        if body.kind == "json" and not isinstance(body.data, dict):
            raise Problem(400, "The body must be a JSON object.")
        host.take_message(conn, host.inbox_post_body(conn, body))
        side = host.side_url(conn["secret"])
        if negotiate(request.headers.get("accept")) == "html":
            headers = self.area_headers(request)
            headers["Location"] = side
            return Response(status_code=303, headers=headers)
        headers = self.area_headers(request)
        self.vary(request, headers)
        return Response(status_code=202, headers=headers)

    # ------------------------------------------------------------------------------------------
    # Signing in (12, section 1)

    def signed_in(self, request: Request) -> str | None:
        auth = request.headers.get("authorization") or ""
        if auth[:7].lower() == "bearer ":
            return self.store.account_by_token(auth[7:].strip())
        sid = request.cookies.get(SESSION_COOKIE)
        if not sid:
            return None
        if request.method not in GET:
            origin = request.headers.get("origin")
            if origin and origin != self.base_origin:
                return None  # a cookie is not enough for a post from another site
        row = self.store.one("SELECT account FROM sessions WHERE sid = ?", sid)
        return row["account"] if row else None

    async def root(self, request: Request) -> Response:
        account = self.signed_in(request)
        if account is None:
            raise Problem(401, "Sign in to see this.")
        if request.headers.get("authorization"):
            return await self.owner_area(request, account, [])
        headers = self.area_headers(request)
        headers["Location"] = self.host.owner_url(account)
        return Response(status_code=303, headers=headers)

    async def signin(self, request: Request) -> Response:
        self.method(request, ("POST",))
        body = await Reader(request).body()
        token = (body.form.get("token") or [""])[0] if body.kind == "form" else str(body.data.get("token", ""))
        nxt = (body.form.get("next") or [""])[0] if body.kind == "form" else str(body.data.get("next", ""))
        account = self.store.account_by_token(token.strip()) if token.strip() else None
        if account is None:
            raise Problem(401, "That token is not right.")
        sid = secrets.token_urlsafe(24)
        self.store.insert("sessions", {"sid": sid, "account": account})
        mine = f"/u/{account}"
        target = nxt if nxt == mine or nxt.startswith(mine + "/") else mine
        headers = self.area_headers(request)
        headers["Location"] = self.config.base_url + target
        response = Response(status_code=303, headers=headers)
        response.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", secure=self.config.secure,
                            path="/")
        return response

    async def signout(self, request: Request) -> Response:
        self.method(request, ("POST",))
        await read_body(request)
        sid = request.cookies.get(SESSION_COOKIE)
        if sid:
            self.store.run("DELETE FROM sessions WHERE sid = ?", sid)
        headers = self.area_headers(request)
        headers["Location"] = self.config.base_url + "/"
        response = Response(status_code=303, headers=headers)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    # ------------------------------------------------------------------------------------------
    # The owner interface (12)

    def owner_context(self, account: str) -> dict:
        host = self.host
        return {"labels": {o["value"]: o["label"] for o in host.entry_options(account)},
                "views": {o["value"]: o["label"] for o in host.view_options(account)},
                "card_url": host.u(account, "card"), "views_url": host.u(account, "views"),
                "invites_url": host.u(account, "invites"), "connections_url": host.u(account, "connections"),
                "pushes_url": host.u(account, "pushes")}

    def owner_page(self, request: Request, account: str, data: dict, template: str, title: str) -> Response:
        return self.resource(request, data, template, title=title, context=self.owner_context(account))

    async def owner_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        head = rest[0] if rest else ""
        if head == "":
            self.method(request, GET)
            return self.owner_page(request, account, host.owner_json(account), "owner.html", host.owner_name(account))
        if head in ("update", "export", "import") and len(rest) == 1:
            return await self.owner_action(request, account, head)
        if head == "card":
            return await self.card_area(request, account, rest[1:])
        if head == "views":
            return await self.views_area(request, account, rest[1:])
        if head == "invites":
            return await self.invites_area(request, account, rest[1:])
        if head == "connections":
            return await self.connections_area(request, account, rest[1:])
        if head == "keys":
            return await self.keys_area(request, account, rest[1:])
        if head == "vouches":
            return await self.vouches_area(request, account, rest[1:])
        if head == "digest" and len(rest) == 1:
            self.method(request, ("POST",))
            host.set_digest(account, await Reader(request)(F_DIGEST))
            return self.done(request, 200, host.owner_json(account), html_to=host.u(account))
        if head == "contact-form":
            return await self.contact_form_area(request, account, rest[1:])
        if head == "requests":
            return await self.requests_area(request, account, rest[1:])
        if head == "pushes":
            return await self.pushes_area(request, account, rest[1:])
        if head == "events" and len(rest) == 1:
            self.method(request, GET)
            return await self.events(request, account)
        if head == "ice-servers" and len(rest) == 1:
            self.method(request, GET)
            return self.resource(request, await host.ice_servers_json(account), "owner-ice-servers.html",
                                 title="Relay servers", context=self.owner_context(account), cache="no-store")
        raise Problem(404, "Nothing here.")

    # -- level 3 (31 and 32)

    async def contact_form_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.owner_form_json(account), "owner-contact-form.html",
                                   "Contact form")
        if rest != ["update"]:
            raise Problem(404, "Nothing here.")
        self.method(request, ("POST",))
        host.update_form(account, await Reader(request)(F_FORM_UPDATE))
        return self.done(request, 200, host.owner_form_json(account), html_to=host.u(account, "contact-form"))

    async def requests_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        list_url = host.u(account, "requests")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.requests_json(account), "owner-requests.html", "Requests")
        r = host.request_row(account, rest[0])
        if r is None or len(rest) > 2 or (len(rest) == 2 and rest[1] not in ("invite", "delete")):
            raise Problem(404, "No such request.")
        if len(rest) == 1:
            self.method(request, GET)
            return self.owner_page(request, account, host.request_json(r), "owner-request.html", r["name"])
        self.method(request, ("POST",))
        read = Reader(request)
        if rest[1] == "invite":
            got = await read(host.request_json(r)["actions"]["invite"]["fields"])
            data = host.owner_invite_json(host.invite_from_request(r, got))
            url = data["links"]["self"]["href"]
            return self.done(request, 201, data, location=url, html_to=url)
        await read.drain()
        host.delete_request(r)
        return self.done(request, 204, html_to=list_url)

    async def pushes_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        list_url = host.u(account, "pushes")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.pushes_json(account), "owner-pushes.html",
                                   "Devices for notifications")
        if rest == ["add"]:
            self.method(request, ("POST",))
            data = host.push_json(host.add_push(account, await Reader(request)(F_PUSH_ADD)))
            return self.done(request, 201, data, location=data["links"]["self"]["href"], html_to=list_url)
        p = host.push(account, rest[0])
        if p is None or len(rest) > 2 or (len(rest) == 2 and rest[1] != "remove"):
            raise Problem(404, "No such subscription.")
        if len(rest) == 1:
            self.method(request, GET)
            return self.owner_page(request, account, host.push_json(p), "owner-push.html", p["name"] or p["id"])
        self.method(request, ("POST",))
        await Reader(request).drain()
        host.remove_push(p)
        return self.done(request, 204, html_to=list_url)

    async def events(self, request: Request, account: str) -> Response:
        """32, section 4: a stream of notices, held open up to events_wait seconds (a long poll)."""
        host = self.host
        headers = self.area_headers(request)
        self.vary(request, headers)
        if "text/event-stream" not in (request.headers.get("accept") or ""):
            body = b"This URL is the event stream of your notices. Ask for text/event-stream.\n"
            return self.send(request, 200, body, "text/plain; charset=utf-8", headers)
        queue = host.open_stream(account)
        wait = self.config.events_wait

        async def stream():
            loop = asyncio.get_running_loop()
            end = loop.time() + wait
            try:
                yield b"retry: 1000\n: open\n\n"
                while True:
                    left = end - loop.time()
                    if left <= 0:
                        return
                    try:
                        notice = await asyncio.wait_for(queue.get(), timeout=min(left, 15))
                    except TimeoutError:
                        yield b": still here\n\n"
                        continue
                    line = json.dumps(notice, ensure_ascii=False, separators=(",", ":"))
                    yield f"event: notice\ndata: {line}\n\n".encode("utf-8")
            finally:
                host.close_stream(account, queue)

        headers["Cache-Control"] = "no-store"
        headers["X-Accel-Buffering"] = "no"
        if request.method == "HEAD":
            host.close_stream(account, queue)
            return Response(status_code=200, headers=headers, media_type="text/event-stream")
        return StreamingResponse(stream(), status_code=200, headers=headers, media_type="text/event-stream")

    async def messages_area(self, request: Request, conn: dict, rest: list[str]) -> Response:
        """12, section 12."""
        host = self.host
        account = conn["account"]
        url = host.messages_url(conn)
        if conn["one_sided"]:
            raise Problem(404, "A one-sided connection has no conversation.")
        if rest == []:
            self.method(request, GET)
            q = request.query_params
            try:
                before = int(q["before"]) if "before" in q else None
                after = int(q["after"]) if "after" in q else None
            except ValueError:
                raise Problem(404, "No such page.")
            data = host.messages_json(conn, before, after)
            return self.owner_page(request, account, data, "owner-messages.html", "Messages")
        if rest == ["send"]:
            self.method(request, ("POST",))
            read = Reader(request, INBOX_CAP)
            body = await read.body()
            fields = host.send_fields(conn)
            if fields is None:
                raise Problem(409, "Their host takes no messages from you now.")
            if body.kind == "json":
                if not isinstance(body.data, dict):
                    raise Problem(400, "The body must be a JSON object.")
                post = {k: body.data[k] for k in POST_MEMBERS if k in body.data}
            else:
                got = read_fields(fields, body)
                post = {k: v for k, v in got.items() if v not in ("", [], None)}
            status, m = host.owner_send(conn, post)
            data = host.message_json(conn, m)
            return self.done(request, status, data, location=data["links"]["self"]["href"] if status == 201 else None,
                             html_to=url)
        m = host.message(conn, rest[0])
        if m is None or len(rest) > 2 or (len(rest) == 2 and (rest[1] != "file" or m["file"] is None)):
            raise Problem(404, "No such message.")
        self.method(request, GET)
        if len(rest) == 1:
            return self.owner_page(request, account, host.message_json(conn, m), "owner-message.html",
                                   f"Message {m['seq']}")
        body = json.dumps(m["file"], separators=(",", ":")).encode("utf-8")
        headers = self.area_headers(request)
        self.vary(request, headers)
        headers["ETag"] = etag_of("file", body)
        if etag_matches(request, headers["ETag"]):
            return Response(status_code=304, headers=headers)
        return self.send(request, 200, body, "application/json", headers)

    async def keys_area(self, request: Request, account: str, rest: list[str]) -> Response:
        """12, section 9."""
        host = self.host
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.owner_keys_json(account), "owner-keys.html", "Keys")
        if rest != ["publish"]:
            raise Problem(404, "Nothing here.")
        self.method(request, ("POST",))
        fields = await Reader(request)(host.owner_keys_json(account)["actions"]["publish"]["fields"])
        host.publish(account, fields)
        return self.done(request, 200, host.owner_keys_json(account), html_to=host.u(account, "keys"))

    async def vouches_area(self, request: Request, account: str, rest: list[str]) -> Response:
        """12, section 10."""
        host = self.host
        list_url = host.u(account, "vouches")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.vouches_json(account), "owner-vouches.html", "Vouches")
        if rest == ["add"]:
            self.method(request, ("POST",))
            read = Reader(request)
            fields = await read(host.vouch_add_fields(account))
            data = host.vouch_json(host.add_vouch(account, fields))
            return self.done(request, 201, data, location=data["links"]["self"]["href"], html_to=list_url)
        v = host.vouch(account, rest[0])
        if v is None or len(rest) > 2 or (len(rest) == 2 and rest[1] not in ("update", "remove")):
            raise Problem(404, "No such vouch.")
        if len(rest) == 1:
            self.method(request, GET)
            data = host.vouch_json(v)
            return self.owner_page(request, account, data, "owner-vouch.html", f"{data['org']}: {data['role']}")
        self.method(request, ("POST",))
        read = Reader(request)
        if rest[1] == "update":
            fields = await read(host.vouch_json(v)["actions"]["update"]["fields"])
            return self.done(request, 200, host.vouch_json(host.update_vouch(v, fields)), html_to=list_url)
        await read.drain()
        host.remove_vouch(v)
        return self.done(request, 204, html_to=list_url)

    async def owner_action(self, request: Request, account: str, name: str) -> Response:
        host = self.host
        self.method(request, ("POST",))
        if name == "export":
            await Reader(request).drain()
            body = json.dumps(host.export(account), ensure_ascii=False, indent=1).encode("utf-8")
            headers = self.area_headers(request)
            headers["Content-Disposition"] = 'attachment; filename="htidp-export.json"'
            return Response(body, status_code=200, headers=headers, media_type="application/json")
        if name == "update":
            fields = await Reader(request)(host.owner_json(account)["actions"]["update"]["fields"])
            host.update_owner(account, fields)
        else:
            fields = await Reader(request, IMPORT_LIMIT)(F_IMPORT)
            host.import_dump(account, fields["data"])
        return self.done(request, 200, host.owner_json(account), html_to=host.u(account))

    async def card_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        card_url = host.u(account, "card")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.owner_card_json(account), "owner-card.html", "Your card")
        if rest == ["add-entry"]:
            self.method(request, ("POST",))
            fields = await Reader(request)(host.owner_card_json(account)["actions"]["add-entry"]["fields"])
            entry = host.entry_json(host.add_entry(account, fields))
            return self.done(request, 201, entry, location=entry["links"]["self"]["href"], html_to=card_url)
        entry = host.entry(account, rest[0])
        if entry is None or len(rest) > 2 or (len(rest) == 2 and rest[1] not in ("update", "remove")):
            raise Problem(404, "No such entry.")
        if len(rest) == 1:
            self.method(request, GET)
            data = host.entry_json(entry)
            return self.owner_page(request, account, data, "owner-entry.html", f"Entry {entry['id']}")
        self.method(request, ("POST",))
        read = Reader(request)
        if rest[1] == "update":
            fields = await read(host.entry_json(entry)["actions"]["update"]["fields"])
            data = host.entry_json(host.update_entry(entry, fields))
            return self.done(request, 200, data, html_to=card_url)
        await read.drain()
        host.remove_entry(entry)
        return self.done(request, 204, html_to=card_url)

    async def views_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        views_url = host.u(account, "views")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.views_json(account), "owner-views.html", "Views")
        if rest == ["create"]:
            self.method(request, ("POST",))
            fields = await Reader(request)(host.views_json(account)["actions"]["create"]["fields"])
            data = host.view_json(host.create_view(account, fields))
            return self.done(request, 201, data, location=data["links"]["self"]["href"], html_to=views_url)
        view = host.view(account, rest[0])
        if view is None or len(rest) > 2 or (len(rest) == 2 and rest[1] not in ("update", "remove", "policy")):
            raise Problem(404, "No such view.")
        if len(rest) == 1:
            self.method(request, GET)
            return self.owner_page(request, account, host.view_json(view), "owner-view.html", view["name"])
        self.method(request, ("POST",))
        read = Reader(request)
        if rest[1] == "policy":
            fields = await read(host.view_json(view)["actions"]["policy"]["fields"])
            return self.done(request, 200, host.view_json(host.set_view_policy(view, fields)), html_to=views_url)
        if rest[1] == "update":
            fields = await read(host.view_json(view)["actions"]["update"]["fields"])
            return self.done(request, 200, host.view_json(host.update_view(view, fields)), html_to=views_url)
        await read.drain()
        host.remove_view(view)
        return self.done(request, 204, html_to=views_url)

    async def invites_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        invites_url = host.u(account, "invites")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.invites_json(account), "owner-invites.html", "Invites")
        if rest == ["create"]:
            self.method(request, ("POST",))
            fields = await Reader(request)(host.invite_fields(account))
            data = host.owner_invite_json(host.create_invite(account, fields))
            url = data["links"]["self"]["href"]
            return self.done(request, 201, data, location=url, html_to=url)
        inv = host.invite(account, rest[0])
        if inv is None or len(rest) > 2 or (len(rest) == 2 and rest[1] != "revoke"):
            raise Problem(404, "No such invite.")
        if len(rest) == 1:
            self.method(request, GET)
            return self.owner_page(request, account, host.owner_invite_json(inv), "owner-invite.html", inv["name"])
        self.method(request, ("POST",))
        await Reader(request).drain()
        host.revoke_invite(inv)
        return self.done(request, 204, html_to=invites_url)

    CONNECTION_ACTIONS = ("approve", "share", "policy", "rename", "add-note", "refresh", "verify", "end", "remove",
                          "forward")

    async def notes_area(self, request: Request, conn: dict, rest: list[str]) -> Response:
        """12, section 7: /connections/{id}/notes/{note} and its update and remove."""
        host = self.host
        conn_url = host.u(conn["account"], "connections", conn["id"])
        note = host.note(conn, rest[0])
        if note is None or len(rest) > 2 or (len(rest) == 2 and rest[1] not in ("update", "remove")):
            raise Problem(404, "No such note.")
        if len(rest) == 1:
            self.method(request, GET)
            return self.owner_page(request, conn["account"], host.note_json(conn, note), "owner-note.html",
                                   f"Note {note['id']}")
        self.method(request, ("POST",))
        read = Reader(request)
        shown = host.note_json(conn, note)["actions"]
        # 00 §7: a bad field is 422 before the 409 of an action not shown (decision 247).
        if rest[1] == "update":
            change = host.note_change(note, await read(entry_fields(note["property"])))
        else:
            await read.drain()
        if rest[1] not in shown:
            raise Problem(409, f"The action {rest[1]} is not open on this note now.")
        if rest[1] == "update":
            data = host.note_json(conn, host.update_note(conn, note, change))
            return self.done(request, 200, data, html_to=conn_url)
        host.remove_note(conn, note)
        return self.done(request, 204, html_to=conn_url)

    async def connections_area(self, request: Request, account: str, rest: list[str]) -> Response:
        host = self.host
        list_url = host.u(account, "connections")
        if rest == []:
            self.method(request, GET)
            return self.owner_page(request, account, host.connections_json(account), "owner-connections.html",
                                   "Connections")
        if rest == ["accept"]:
            self.method(request, ("POST",))
            read = Reader(request)
            body = await read.body()
            # 20, section 10.1: a level 2 host strips the #k= of an in-person code before the check.
            if body.kind == "form" and body.form.get("invite"):
                body.form["invite"] = [v.split("#", 1)[0] for v in body.form["invite"]]
            elif isinstance(body.data.get("invite"), str):
                body.data["invite"] = body.data["invite"].split("#", 1)[0]
            fields = await read(host.accept_fields(account))
            data = host.owner_connection_json(await host.accept(account, fields))
            url = data["links"]["self"]["href"]
            return self.done(request, 201, data, location=url, html_to=url)
        conn = host.connection(account, rest[0])
        if conn is not None and len(rest) >= 2 and rest[1] == "messages":
            return await self.messages_area(request, conn, rest[2:])
        if conn is not None and len(rest) >= 3 and rest[1] == "notes":
            return await self.notes_area(request, conn, rest[2:])
        if conn is None or len(rest) > 2 or (len(rest) == 2 and rest[1] not in self.CONNECTION_ACTIONS):
            raise Problem(404, "No such connection.")
        title = conn["petname"] or (conn["theirs"] or {}).get("name") or conn["id"]
        if len(rest) == 1:
            self.method(request, GET)
            return self.owner_page(request, account, host.owner_connection_json(conn), "owner-connection.html",
                                   title)
        name = rest[1]
        self.method(request, ("POST",))
        read = Reader(request)
        shown = host.owner_connection_json(conn)["actions"]
        # 00 §7: the fields first, then the 409 of an action not shown (decision 247).
        fields = host.connection_action_fields(conn, name)
        if fields:
            got = await read(fields)
        else:
            await read.drain()
            got = {}
        if name == "add-note":
            new_note = host.new_note(got)
        elif name == "policy":
            new_policy = host.connection_policy_from(conn, got)
        if name not in shown:
            raise Problem(409, f"The action {name} is not open on this connection now.")
        url = host.u(account, "connections", conn["id"])
        if name == "remove":
            host.remove(conn)
            return self.done(request, 204, html_to=list_url)
        if name == "add-note":
            data = host.note_json(conn, host.add_note(conn, new_note))
            return self.done(request, 201, data, location=data["links"]["self"]["href"], html_to=url)
        if name == "approve":
            host.approve(conn)
        elif name == "share":
            host.share(conn, got)
        elif name == "policy":
            host.set_connection_policy(conn, new_policy)
        elif name == "rename":
            host.rename(conn, got)
        elif name == "refresh":
            await host.refresh(conn)
        elif name == "verify":
            host.verify(conn, got)
        elif name == "end":
            host.end(conn)
        elif name == "forward":
            host.forward(conn, got)
        conn = host.connection(account, conn["id"])
        return self.done(request, 200, host.owner_connection_json(conn), html_to=url)


async def worker(host: Host, every: float = 1.0) -> None:
    """Background jobs: posts to peers and the periodic reading of each peer's side."""
    while True:
        try:
            await host.run_due()
        except Exception:
            log.exception("background work failed")
        await asyncio.sleep(every)


def create_app(config: Config, http_client: httpx.AsyncClient | None = None, clock=None, sleep=None,
               run_worker: bool = True) -> Starlette:
    host = Host(config, Fetcher(config.dev, http_client), clock=clock, sleep=sleep)
    app_ = App(config, host)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(worker(host)) if run_worker else None
        try:
            yield
        finally:
            if task:
                task.cancel()
            if http_client is None:
                await host.fetcher.close()

    methods = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    # A bound method, so Starlette passes a Request rather than treating it as an ASGI app.
    starlette = Starlette(routes=[Route("/{path:path}", app_.__call__, methods=methods)], lifespan=lifespan)
    starlette.state.host = host
    starlette.state.app = app_
    return starlette
