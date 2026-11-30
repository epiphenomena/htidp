"""The two clients every test runs through, and the general rules checked on every response.

The JSON run sends `Accept: application/json` and JSON bodies. The HTML run behaves as a browser:
it asks for pages, finds each action as a `<form data-action>` in the page it holds, fills the
fields by name, posts form-encoded, and follows the `303`. Neither builds a URL: they start from
a host's base URL (for signing in) or a URL a test was given (an invite), and go on by links and
actions.

On top of what a test asks, every response is held to the rules of 00 and 12 section 1: the
schema of the body, the two forms agreeing, `Vary: Accept`, `ETag`, the headers of secret and
owner URLs, problem bodies on errors, and `303` for an HTML action.
"""

from __future__ import annotations

import json
import warnings
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx
import pytest
from bs4 import BeautifulSoup

from . import spec

JSON = "application/json"
HTML = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"  # what a browser sends
FORM = "application/x-www-form-urlencoded"
RUNS = ("json", "html")


class ShouldWarning(UserWarning):
    """A SHOULD of the spec that the host does not do. Reported, not failed."""


def should(ok: bool, message: str) -> None:
    if not ok:
        warnings.warn(message, ShouldWarning, stacklevel=2)


def origin_of(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def is_absolute(url: str | None) -> bool:
    if not url:
        return False
    p = urlsplit(url)
    return p.scheme in ("http", "https") and bool(p.netloc)


def negotiate(accept: str | None, vcard: bool) -> str:
    """00 §2: the form a host must choose for this Accept header: json, vcard or html."""
    exact = {"application/json": "json", "text/vcard": "vcard", "text/html": "html"}
    best: dict[str, float] = {}
    for part in (accept or "").split(","):
        bits = [b.strip() for b in part.split(";")]
        media = bits[0].lower()
        if media not in exact or (media == "text/vcard" and not vcard):
            continue
        q = 1.0
        for b in bits[1:]:
            if b.lower().startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 1.0
        if q <= 0:
            continue
        form = exact[media]
        best[form] = max(best.get(form, 0), q)
    if not best:
        return "html"
    order = ["json", "vcard", "html"]
    return max(best, key=lambda f: (best[f], -order.index(f)))


class Registry:
    """What the suite has learned about URLs: which are secret (00 §10), which are the owner's."""

    def __init__(self):
        self.secret: set[str] = set()
        self.owner: set[str] = set()
        self.vcard: set[str] = set()  # vcard link URLs answer the vCard whatever Accept says

    def learn(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        rtype = data.get("type")
        links = data.get("links") or {}
        actions = data.get("actions") or {}
        hrefs = [l.get("href") for l in links.values() if isinstance(l, dict)]
        hrefs += [a.get("href") for a in actions.values() if isinstance(a, dict)]
        hrefs = [h for h in hrefs if isinstance(h, str)]
        if rtype in ("invite", "connection", "keys", "vouches"):
            self.secret.update(hrefs)
            if isinstance(links.get("vcard"), dict):
                self.vcard.add(links["vcard"]["href"])
        elif isinstance(rtype, str) and rtype.startswith("owner"):
            for name, link in links.items():
                if name in ("side", "peer"):
                    self.secret.add(link["href"])
                else:
                    self.owner.add(link["href"])
            self.owner.update(a["href"] for a in actions.values() if isinstance(a, dict) and "href" in a)
            if rtype == "owner-invite" and isinstance(data.get("url"), str):
                self.secret.add(data["url"])
        for value in data.values():
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict) and "type" in item and "links" in item:
                        self.learn(item)


# ---------------------------------------------------------------------------------------------
# Resources as read, from either form.


@dataclass
class ActionRef:
    """An action as found in a resource: its href and fields, and in the HTML run the form."""

    name: str
    href: str
    fields: dict
    form: "FormSnapshot | None" = None


@dataclass
class FormSnapshot:
    """What a browser would send for a form as the page drew it, before anyone types."""

    pairs: list[tuple[str, str]]
    origin: str  # the origin of the page the form is on: a browser's Origin header
    hidden: list[tuple[str, str]]


class Res:
    """A resource as one run read it: the JSON body, or what the reader makes of the page."""

    def __init__(self, data: dict, url: str, run: str, page: "Page | None" = None,
                 response: httpx.Response | None = None):
        self.data = data
        self.url = url
        self.run = run
        self.page = page
        self.response = response

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    def __contains__(self, key) -> bool:
        return key in self.data

    @property
    def type(self) -> str | None:
        return self.data.get("type")

    @property
    def self_url(self) -> str:
        return self.data["links"]["self"]["href"]

    def link(self, name: str) -> str | None:
        link = (self.data.get("links") or {}).get(name)
        return link.get("href") if isinstance(link, dict) else None

    def has(self, action: str) -> bool:
        return action in (self.data.get("actions") or {})

    def action(self, name: str) -> ActionRef:
        actions = self.data.get("actions") or {}
        if name not in actions:
            raise AssertionError(f"{self.type} at {self.url} does not show the action {name!r}; "
                                 f"it shows {sorted(actions)}")
        a = actions[name]
        form = self.page.form(name, a["href"]) if self.page is not None else None
        return ActionRef(name, a["href"], a.get("fields") or {}, form)

    def items(self, member: str) -> list["Res"]:
        out = []
        for item in self.data.get(member) or []:
            url = ((item.get("links") or {}).get("self") or {}).get("href", self.url)
            out.append(Res(item, url, self.run, self.page))
        return out

    def item(self, member: str, **match) -> "Res":
        for it in self.items(member):
            if all(it.get(k) == v for k, v in match.items()):
                return it
        raise AssertionError(f"no item of {member} with {match} in {self.type}: "
                             f"{[i.get('id') for i in self.items(member)]}")

    def __repr__(self) -> str:
        return f"<Res {self.type} {self.run} {self.url}>"


class Page:
    """A page the HTML run holds: the soup, for finding a form when it is time to submit it."""

    def __init__(self, text: str, url: str):
        self.text = text
        self.url = url
        self.soup = BeautifulSoup(text, "html.parser")

    def form(self, name: str, href: str) -> FormSnapshot | None:
        for f in self.soup.find_all("form", attrs={"data-action": name}):
            if urljoin(self.url, f.get("action", "")) == href:
                return snapshot(f, self.url)
        return None


def snapshot(form, page_url: str) -> FormSnapshot:
    """The name=value pairs a browser sends for a form nobody has touched."""
    pairs: list[tuple[str, str]] = []
    hidden: list[tuple[str, str]] = []
    for c in form.find_all(["input", "textarea", "select"]):
        name = c.get("name")
        if not name or c.has_attr("disabled"):
            continue
        if c.name == "input":
            kind = (c.get("type") or "text").lower()
            if kind in ("submit", "button", "reset", "image", "file"):
                continue
            if kind in ("checkbox", "radio"):
                if c.has_attr("checked"):
                    pairs.append((name, c.get("value", "on")))
                continue
            pairs.append((name, c.get("value", "")))
            if kind == "hidden":
                hidden.append((name, c.get("value", "")))
        elif c.name == "textarea":
            text = c.get_text()
            pairs.append((name, text[1:] if text.startswith("\n") else text))
        else:  # select
            options = c.find_all("option")
            chosen = [o for o in options if o.has_attr("selected")] or options[:1]
            for o in chosen:
                pairs.append((name, o["value"] if o.has_attr("value") else " ".join(o.get_text().split())))
    return FormSnapshot(pairs, origin_of(page_url), hidden)


@dataclass
class Outcome:
    """The answer to an action. `res` is the result: the JSON body, or the page the 303 led to."""

    status: int
    response: httpx.Response
    location: str | None = None
    res: Res | None = None
    problem: Res | None = None


# ---------------------------------------------------------------------------------------------
# The general rules.


def problem_errors(r: httpx.Response, run: str) -> list[str]:
    """00 §7: the error body in the form asked for, with the same status."""
    errs = []
    ctype = r.headers.get("content-type", "")
    if run == "json":
        if not ctype.startswith("application/problem+json"):
            return [f"{r.status_code} has Content-Type {ctype!r}, not application/problem+json"]
        try:
            body = r.json()
        except ValueError:
            return [f"{r.status_code}: the problem body is not JSON"]
        errs += spec.schema_errors(f"problem {r.status_code}", body, "problem")
        if isinstance(body, dict):
            if body.get("status") != r.status_code:
                errs.append(f"problem status {body.get('status')} on a {r.status_code}")
            if body.get("type", "about:blank") != "about:blank":
                errs.append(f"problem type {body.get('type')!r} is not about:blank")
    else:
        if not ctype.startswith("text/html"):
            return [f"{r.status_code} has Content-Type {ctype!r}, not text/html"]
        try:
            page = spec.read_html(r.text)
        except ValueError as exc:
            return [f"{r.status_code}: the problem page cannot be read: {exc}"]
        if page.get("type") != "problem":
            errs.append(f"{r.status_code}: the page's root is {page.get('type')!r}, not problem")
        if page.get("status") != r.status_code:
            errs.append(f"problem page status {page.get('status')!r} on a {r.status_code}")
        data = {k: v for k, v in spec.without_current(page).items() if k not in ("type", "links", "actions")}
        errs += spec.schema_errors(f"problem page {r.status_code}", data, "problem")
    return errs


def problem_res(r: httpx.Response, run: str) -> Res:
    if run == "json":
        try:
            data = r.json()
        except ValueError:
            data = {}
    else:
        try:
            data = spec.read_html(r.text)
        except ValueError:
            data = {}
    return Res(data, str(r.request.url), run)


def page_errors(text: str, url: str) -> list[str]:
    """00 §4 rule 11: nothing loaded from a third party (a card's photo aside)."""
    soup = BeautifulSoup(text, "html.parser")
    here = origin_of(url)
    errs = []
    for el in soup.find_all(["script", "img", "iframe", "video", "audio", "source", "link"]):
        if el.name == "link":
            rel = [x.lower() for x in el.get("rel") or []]
            if not set(rel) & {"stylesheet", "icon", "preload", "modulepreload", "manifest"}:
                continue
            src = el.get("href")
        else:
            src = el.get("src")
        if not src:
            continue
        if el.name == "img" and el.find_parent(class_="h-card") is not None:
            continue
        target = urljoin(url, src)
        if origin_of(target) != here:
            errs.append(f"the page loads {el.name} from {target}")
    return errs


def _actions_in(data):
    """Every action declared anywhere in a read resource, nested items included."""
    if isinstance(data, dict):
        for a in (data.get("actions") or {}).values():
            if isinstance(a, dict) and "href" in a:
                yield a
        for v in data.values():
            if isinstance(v, (list, dict)) and v is not data.get("actions"):
                yield from _actions_in(v)
    elif isinstance(data, list):
        for v in data:
            yield from _actions_in(v)


def lists_errors(text: str, url: str, data: dict) -> list[str]:
    """00 §4 rule 10: a form holding a list field holds a hidden `_lists` naming it."""
    soup = BeautifulSoup(text, "html.parser")
    forms = {urljoin(url, f.get("action", "")): f for f in soup.find_all("form", attrs={"data-action": True})}
    errs = []
    for a in _actions_in(data):
        form = forms.get(a["href"])
        if form is None:
            continue
        named = {i.get("value") for i in form.find_all("input", attrs={"name": "_lists"})
                 if (i.get("type") or "").lower() == "hidden"}
        for fname, decl in (a.get("fields") or {}).items():
            if isinstance(decl, dict) and decl.get("type") == "list" and fname not in named:
                errs.append(f"{url}: the form for {a['href']} has the list field {fname!r} "
                            f"but no hidden _lists={fname} (00 §4 rule 10)")
    return errs


class Checker:
    """The rules every response is held to. A finding fails the test, with the URL."""

    def __init__(self, registry: Registry):
        self.registry = registry

    def headers(self, r: httpx.Response, *, negotiated: bool = True) -> list[str]:
        errs = []
        url = str(r.request.url)
        status = r.status_code
        # The old side's 308 after `forward` (12 §8) is the same whatever the Accept header says,
        # so its form was not chosen and it needs no Vary. An action's 303 was chosen (JSON gets
        # 201, 200 or 204), so it does.
        if negotiated and status != 308 and "accept" not in [v.strip().lower() for v in r.headers.get("vary", "").split(",")]:
            errs.append(f"{r.request.method} {url} -> {status}: no Vary: Accept (00 §2)")
        if status != 404 and url in self.registry.secret:
            cc = r.headers.get("cache-control", "").lower()
            if "private" not in cc:
                errs.append(f"{url} -> {status}: secret URL without Cache-Control private (00 §10.3); has {cc!r}")
            if r.headers.get("referrer-policy", "").lower() != "no-referrer":
                errs.append(f"{url} -> {status}: secret URL without Referrer-Policy: no-referrer (00 §10.3)")
            should("noindex" in r.headers.get("x-robots-tag", "").lower(),
                   f"{url}: secret URL without X-Robots-Tag: noindex (00 §10.3, SHOULD)")
        if status != 404 and url in self.registry.owner:
            errs += self.owner_headers(r)
        if status >= 400:
            if r.request.method != "HEAD":  # a HEAD answer has no body to check
                errs += problem_errors(r, "json" if self.wants_json(r) else "html")
            if status == 405 and "allow" not in r.headers:
                errs.append(f"{url} -> 405 without Allow (00 §2)")
            if status == 429 and "retry-after" not in r.headers:
                errs.append(f"{url} -> 429 without Retry-After (00 §7)")
            if status == 401 and self.wants_json(r) and "www-authenticate" not in r.headers:
                errs.append(f"{url} -> 401 without WWW-Authenticate (12 §1)")
        if status in (201, 303, 308) and not is_absolute(r.headers.get("location")):
            errs.append(f"{url} -> {status}: Location {r.headers.get('location')!r} is not an absolute URL (00 §6)")
        return errs

    @staticmethod
    def owner_headers(r: httpx.Response) -> list[str]:
        errs = []
        url = str(r.request.url)
        cc = r.headers.get("cache-control", "").lower()
        # ice-servers alone carries no-store instead (12 §1, 40 §9; decision 223).
        ice = url.rstrip("/").endswith("/ice-servers") and cc == "no-store"
        if ("private" not in cc or "no-cache" not in cc) and not ice:
            errs.append(f"{url} -> {r.status_code}: owner response without Cache-Control: private, no-cache "
                        f"(12 §1); has {cc!r}")
        if r.headers.get("referrer-policy", "").lower() != "no-referrer":
            errs.append(f"{url} -> {r.status_code}: owner response without Referrer-Policy: no-referrer (12 §1)")
        return errs

    @staticmethod
    def wants_json(r: httpx.Response) -> bool:
        return negotiate(r.request.headers.get("accept"), vcard=False) == "json"

    def resource(self, r: httpx.Response, run: str) -> tuple[dict, list[str]]:
        """Read a 200 or 201 body in the run's form; check its schema and Content-Type."""
        errs = []
        url = str(r.request.url)
        ctype = r.headers.get("content-type", "")
        if run == "json":
            if not ctype.startswith("application/json"):
                return {}, [f"{url}: Content-Type {ctype!r}, not application/json"]
            try:
                data = r.json()
            except ValueError:
                return {}, [f"{url}: body is not JSON"]
            if not isinstance(data, dict):
                return {}, [f"{url}: body is not a JSON object"]
            errs += spec.schema_errors(url, data)
        else:
            if not ctype.startswith("text/html"):
                return {}, [f"{url}: Content-Type {ctype!r}, not text/html"]
            if "charset=utf-8" not in ctype.lower().replace(" ", ""):
                errs.append(f"{url}: Content-Type {ctype!r} has no charset=utf-8 (00 §1)")
            try:
                data = spec.read_html(r.text)
            except ValueError as exc:
                return {}, [f"{url}: the page cannot be read by 00 §4: {exc}"]
            errs += spec.schema_errors(url + " (page)", spec.without_current(data))
            errs += page_errors(r.text, url)
            errs += lists_errors(r.text, url, data)
        self.registry.learn(data)
        return data, errs


def fail_if(errs: list[str], context: str = "") -> None:
    if errs:
        raise AssertionError((context + "\n" if context else "") + "\n".join(errs))


# ---------------------------------------------------------------------------------------------
# The clients.


class Client:
    """One person in one run: an owner on a host (signed in), or a visitor with no host."""

    def __init__(self, run: str, checker: Checker, *, base: str | None = None, account: str | None = None,
                 token: str | None = None):
        assert run in RUNS
        self.run = run
        self.checker = checker
        self.base = base
        self.account = account
        self.token = token
        self.http = httpx.Client(follow_redirects=False, timeout=30)
        self.anon = httpx.Client(follow_redirects=False, timeout=30)  # for URLs on other hosts
        self.signed_in = False

    def close(self) -> None:
        self.http.close()
        self.anon.close()

    @property
    def accept(self) -> str:
        return JSON if self.run == "json" else HTML

    def _own(self, url: str) -> bool:
        return self.base is not None and (url == self.base or url.startswith(self.base + "/"))

    def _send(self, method: str, url: str, *, accept: str | None = None, headers: dict | None = None,
              content: bytes | None = None, auth: bool = True) -> httpx.Response:
        h = {"Accept": accept or self.accept}
        own = self._own(url)
        if own and auth and self.run == "json" and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        h.update(headers or {})
        client = self.http if own and auth else self.anon
        return client.request(method, url, headers=h, content=content)

    def request(self, method: str, url: str, *, accept: str | None = None, headers: dict | None = None,
                content: bytes | None = None, auth: bool = True, check: bool = True) -> httpx.Response:
        """A request as the test words it, with the general rules checked on the answer."""
        r = self._send(method, url, accept=accept, headers=headers, content=content, auth=auth)
        if check:
            fail_if(self.checker.headers(r, negotiated=url not in self.checker.registry.vcard))
        return r

    # -- signing in --------------------------------------------------------------------------

    def sign_in(self) -> None:
        """JSON: the bearer token. HTML: the sign-in form on the 401 page, which takes the token."""
        if self.run == "json" or self.signed_in:
            self.signed_in = True
            return
        r = self._send("GET", self.base + "/", auth=True)
        hops = 0
        while r.status_code in (301, 302, 303, 307, 308) and hops < 5:
            r = self._send("GET", urljoin(str(r.request.url), r.headers["location"]))
            hops += 1
        soup = BeautifulSoup(r.text, "html.parser")
        form = next((f for f in soup.find_all("form") if f.find(attrs={"name": "token"})), None)
        assert form is not None, (f"{self.base}/ without a session answers {r.status_code} with no form "
                                  f"holding a field named token (12 §1)")
        snap = snapshot(form, str(r.request.url))
        pairs = [(k, v) for k, v in snap.pairs if k != "token"] + [("token", self.token)]
        target = urljoin(str(r.request.url), form.get("action", ""))
        r = self._send("POST", target, content=httpx.QueryParams(pairs).__str__().encode(),
                       headers={"Content-Type": FORM, "Origin": snap.origin})
        assert r.status_code == 303, f"sign-in answered {r.status_code}, not 303:\n{r.text[:500]}"
        self.signed_in = True

    def owner(self) -> Res:
        """The owner resource, from the base URL (host profile, "Owner")."""
        self.sign_in()
        return self.get(self.base + "/", follow=True)

    # -- reading -----------------------------------------------------------------------------

    def get(self, url: str, expect: int = 200, *, follow: bool = False, headers: dict | None = None,
            agree: bool = True) -> Res:
        """GET in the run's form. Every rule is checked; with `agree`, the other form is fetched too
        and the two must say the same thing (00 §4)."""
        r = self._send("GET", url, headers=headers)
        hops = 0
        while follow and r.status_code in (301, 302, 303, 307, 308) and hops < 5:
            url = urljoin(url, r.headers["location"])
            r = self._send("GET", url, headers=headers)
            hops += 1
        return self.read(r, expect, agree=agree)

    def read(self, r: httpx.Response, expect: int = 200, *, agree: bool = True) -> Res:
        url = str(r.request.url)
        if r.status_code != expect:
            raise AssertionError(f"GET {url} ({self.run}) answered {r.status_code}, expected {expect}:\n"
                                 f"{r.text[:800]}")
        errs = self.checker.headers(r)
        if r.status_code == 304:
            fail_if(errs)
            if r.content:
                raise AssertionError(f"{url}: 304 with a body")
            return Res({}, url, self.run, response=r)
        if r.status_code >= 300:
            fail_if(errs)
            return problem_res(r, self.run) if r.status_code >= 400 else Res({}, url, self.run, response=r)
        if "etag" not in r.headers:
            errs.append(f"GET {url} -> 200 without ETag (00 §12)")
        data, more = self.checker.resource(r, self.run)
        errs += more
        if isinstance(data.get("type"), str) and data["type"].startswith("owner"):
            errs += Checker.owner_headers(r)
        if data.get("type") in ("invite", "connection", "keys", "vouches"):
            errs += self.checker.headers(r)  # now that the URL is known to be secret
        fail_if(errs)
        if agree:
            self.agree(url, r, data)
        page = Page(r.text, url) if self.run == "html" else None
        return Res(data, url, self.run, page, r)

    def agree(self, url: str, first: httpx.Response, data: dict) -> None:
        """Fetch the other form and compare (00 §4). A background change between the two GETs is
        allowed for once: on a difference, both are fetched again."""
        for attempt in range(2):
            other_run = "html" if self.run == "json" else "json"
            o = self._send("GET", url, accept=JSON if other_run == "json" else HTML)
            if o.status_code != 200:
                raise AssertionError(f"GET {url} answered 200 as {self.run} and {o.status_code} as {other_run}")
            fail_if(self.checker.headers(o))
            other, errs = self.checker.resource(o, other_run)
            fail_if(errs)
            j, h = (data, other) if self.run == "json" else (other, data)
            diffs = spec.compare_errors(url, h, j)
            same_tag = first.headers.get("etag") == o.headers.get("etag")
            if not diffs and not same_tag:
                return
            if attempt == 0:
                first = self._send("GET", url)
                if first.status_code != 200:
                    raise AssertionError(f"GET {url} stopped answering 200: {first.status_code}")
                data, errs = self.checker.resource(first, self.run)
                fail_if(errs)
                continue
            if same_tag:
                raise AssertionError(f"{url}: the JSON and HTML forms have the same ETag (00 §12.1)")
            raise AssertionError("the HTML and JSON forms differ (00 §4):\n" + "\n".join(diffs))

    def follow(self, res: Res, link: str, expect: int = 200) -> Res:
        href = res.link(link)
        if href is None:
            raise AssertionError(f"{res.type} at {res.url} has no link {link!r}")
        return self.get(href, expect)

    def refetch(self, res: Res, expect: int = 200) -> Res:
        return self.get(res.self_url, expect)

    # -- acting ------------------------------------------------------------------------------

    def act(self, res: Res, name: str, fields: dict | None = None, *, expect="changed", then: int = 200,
            extra: list[tuple[str, str]] | dict | None = None) -> Outcome:
        return self.post(res.action(name), fields, expect=expect, then=then, extra=extra)

    def body_for(self, action: ActionRef, fields: dict | None, extra) -> tuple[bytes, dict]:
        fields = dict(fields or {})
        extra_pairs = list(extra.items()) if isinstance(extra, dict) else list(extra or [])
        if self.run == "json":
            body = dict(fields)
            for k, v in extra_pairs:
                body[k] = v
            return json.dumps(body).encode("utf-8"), {"Content-Type": JSON}
        if action.form is None:
            raise AssertionError(f"the HTML run has no form for the action {action.name} at {action.href}")
        pairs = list(action.form.pairs)
        declared = action.fields
        for name, value in fields.items():
            if name not in declared:
                pytest.skip(f"the page's {action.name} form leaves out the optional field {name!r}, "
                            f"so the HTML run cannot send it")
            pairs = [(k, v) for k, v in pairs if k != name]
            kind = declared[name].get("type")
            if value is None:
                continue
            if kind == "json" and not isinstance(value, str):
                pairs.append((name, json.dumps(value)))
            elif isinstance(value, bool):
                if value:
                    pairs.append((name, "true"))
            elif isinstance(value, (list, tuple)):
                pairs += [(name, str(v)) for v in value]
            else:
                pairs.append((name, str(value)))
        pairs += [(k, str(v)) for k, v in extra_pairs]
        return str(httpx.QueryParams(pairs)).encode("utf-8"), {"Content-Type": FORM, "Origin": action.form.origin}

    def post(self, action: ActionRef, fields: dict | None = None, *, expect="changed", then: int = 200,
             extra=None) -> Outcome:
        """POST an action. `expect` is "created", "changed", "none" (00 §6), "file" (export) or an
        error status. The HTML run follows the 303 and reads where it leads (expected: `then`)."""
        content, headers = self.body_for(action, fields, extra)
        r = self._send("POST", action.href, content=content, headers=headers)
        return self.outcome(r, expect, then)

    def post_raw(self, url: str, content: bytes, content_type: str | None, *, expect, then: int = 200,
                 headers: dict | None = None) -> Outcome:
        h = dict(headers or {})
        if content_type:
            h["Content-Type"] = content_type
        if self.run == "html" and "Origin" not in h:
            h["Origin"] = origin_of(url)
        r = self._send("POST", url, content=content, headers=h)
        return self.outcome(r, expect, then)

    def outcome(self, r: httpx.Response, expect, then: int) -> Outcome:
        url = str(r.request.url)
        where = f"POST {url} ({self.run})"
        file = expect == "file"
        errs = self.checker.headers(r, negotiated=not file)
        if expect == "any":  # the test judges the status itself
            fail_if(errs)
            return Outcome(r.status_code, r, r.headers.get("location"),
                           problem=problem_res(r, self.run) if r.status_code >= 400 else None)
        if isinstance(expect, int):
            if r.status_code != expect:
                raise AssertionError(f"{where} answered {r.status_code}, expected {expect}:\n{r.text[:800]}")
            fail_if(errs)
            return Outcome(r.status_code, r, r.headers.get("location"), problem=problem_res(r, self.run))
        if r.status_code >= 400:
            raise AssertionError(f"{where} answered {r.status_code}, expected {expect}:\n{r.text[:800]}")
        if file:
            fail_if(errs)
            if r.status_code != 200:
                raise AssertionError(f"{where} answered {r.status_code}, expected 200 and a file (12 §8)")
            return Outcome(200, r)
        if self.run == "html":
            if r.status_code != 303:
                errs.append(f"{where} answered {r.status_code}; an HTML action answers 303 (00 §6)")
            fail_if(errs)
            loc = urljoin(url, r.headers.get("location", ""))
            page = self.get(loc, then, follow=False)
            return Outcome(303, r, loc, res=page if then == 200 else None, problem=page if then >= 400 else None)
        want = {"created": 201, "changed": 200, "none": 204}[expect]
        if r.status_code != want:
            errs.append(f"{where} answered {r.status_code}, expected {want} (00 §6)")
        fail_if(errs)
        if want == 204:
            if r.content:
                raise AssertionError(f"{where}: 204 with a body")
            return Outcome(204, r)
        data, errs = self.checker.resource(r, "json")
        fail_if(errs)
        res = Res(data, data.get("links", {}).get("self", {}).get("href", url), "json", response=r)
        loc = r.headers.get("location")
        if want == 201 and loc != res.self_url:
            raise AssertionError(f"{where}: Location {loc} is not the new resource's self {res.self_url} (00 §6)")
        return Outcome(want, r, loc, res=res)
