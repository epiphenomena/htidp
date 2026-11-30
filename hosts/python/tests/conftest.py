"""Two hosts in one process, wired to each other through one httpx transport.

Alice's host answers as http://127.0.0.1:8101 and Bob's as http://127.0.0.1:8102, the same
addresses the demo uses, in development mode so loopback may be fetched. Time is a number the
tests move by hand; nothing runs in the background, and net.tick() does the work that is due.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from htidp_host.app import create_app
from htidp_host.config import Config

SPEC = Path(__file__).resolve().parents[3] / "spec"
ALICE = "http://127.0.0.1:8101"
BOB = "http://127.0.0.1:8102"
START = 1_800_000_000.0  # 2027-01-15T08:00:00Z


def load_check():
    spec = importlib.util.spec_from_file_location("spec_check", SPEC / "check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load_check()
SCHEMAS, REGISTRY = check.load_schemas()


class Router(httpx.AsyncBaseTransport):
    """Send each request to the app that owns its host and port; refuse every other address."""

    def __init__(self, net: "Net"):
        self.net = net

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        key = f"{request.url.host}:{request.url.port}"
        app = self.net.apps.get(key)
        if app is None or key in self.net.down:
            raise httpx.ConnectError(f"no host at {key}", request=request)
        self.net.seen.append((request.method, str(request.url)))
        return await httpx.ASGITransport(app=app).handle_async_request(request)


class Net:
    def __init__(self):
        self.now = START
        self.apps: dict[str, object] = {}
        self.down: set[str] = set()
        self.seen: list[tuple[str, str]] = []
        self.transport = Router(self)
        self.http = httpx.AsyncClient(transport=self.transport, follow_redirects=False)

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    def add(self, base: str, accounts: dict[str, str], **config) -> object:
        cfg = Config(base_url=base, dev=True, accounts=accounts, port=urlsplit(base).port, **config)
        app = create_app(cfg, http_client=self.http, clock=self.clock, sleep=self.sleep, run_worker=False)
        self.apps[f"{urlsplit(base).hostname}:{urlsplit(base).port}"] = app
        return app

    def host(self, base: str):
        return self.apps[f"{urlsplit(base).hostname}:{urlsplit(base).port}"].state.host

    async def tick(self, seconds: float = 0) -> None:
        """Move the clock, then do all the work that falls due, on every host, until none is left."""
        self.now += seconds
        for _ in range(20):
            done = 0
            for app in list(self.apps.values()):
                if hasattr(app, "state"):
                    done += await app.state.host.run_due()
            if not done:
                return
        raise AssertionError("work keeps falling due")

    async def settle(self, seconds: int = 5) -> None:
        """Let a few seconds pass one at a time: long enough for a `changed` post and the fetch
        it sets off one second later."""
        for _ in range(seconds):
            await self.tick(1)

    def client(self, base: str, token: str | None = None, accept: str = "application/json") -> httpx.AsyncClient:
        headers = {"Accept": accept}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return httpx.AsyncClient(transport=self.transport, base_url=base, headers=headers, follow_redirects=False)


class FakePeer:
    """A stand-in for another host: answers each path with whatever the test sets."""

    def __init__(self):
        self.answers: dict[str, tuple[int, dict, bytes]] = {}
        self.posts: list[tuple[str, bytes]] = []
        self.headers: list[dict] = []  # of each post, in step with posts

    def set(self, path: str, status: int = 200, body=b"", headers: dict | None = None) -> None:
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers = {"content-type": "application/json", **(headers or {})}
        self.answers[path] = (status, headers or {}, body)

    async def __call__(self, scope, receive, send):
        assert scope["type"] == "http"
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        if scope["method"] == "POST":
            self.posts.append((scope["path"], body))
            self.headers.append({k.decode().lower(): v.decode() for k, v in scope["headers"]})
        status, headers, content = self.answers.get(scope["path"], (404, {}, b""))
        await send({"type": "http.response.start", "status": status,
                    "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})
        await send({"type": "http.response.body", "body": content})


FAKE = "http://127.0.0.1:8109"


@pytest.fixture
def fake(net):
    peer = FakePeer()
    net.apps["127.0.0.1:8109"] = peer
    return peer


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def net():
    n = Net()
    n.add(ALICE, {"alice": "a"})
    n.add(BOB, {"bob": "b"})
    yield n
    await n.http.aclose()


@pytest.fixture
def alice(net):
    return net.client(ALICE, "a")


@pytest.fixture
def bob(net):
    return net.client(BOB, "b")


# ---------------------------------------------------------------------------------------------
# Conformance: every resource is read in both forms and held to the spec's own reader.


def schema_ok(where: str, data) -> None:
    name = data.get("type") if isinstance(data, dict) else None
    if name == "about:blank" or (isinstance(data, dict) and "status" in data and "title" in data):
        name = "problem"
    check.failures.clear()
    check.validate(where, data, SCHEMAS[name], REGISTRY)
    assert not check.failures, check.failures


async def conform(client: httpx.AsyncClient, url: str, status: int = 200) -> dict:
    """GET url as JSON and as HTML; both must pass the schema and say the same thing."""
    j = await client.get(url, headers={"Accept": "application/json"})
    assert j.status_code == status, (url, j.status_code, j.text[:500])
    data = j.json()
    h = await client.get(url, headers={"Accept": "text/html"})
    assert h.status_code == status, (url, h.status_code)
    assert h.headers["content-type"].startswith("text/html")
    assert "<script" not in h.text.lower()
    assert "Accept" in h.headers.get("vary", "") and "Accept" in j.headers.get("vary", "")
    page = check.read_html(h.text)
    check.failures.clear()
    if data.get("type") == "about:blank":
        page.pop("type", None)
        data_cmp = {k: v for k, v in data.items() if k != "type"}
    else:
        data_cmp = data
    check.compare(url, page, data_cmp)
    assert not check.failures, check.failures
    schema_ok(url, data)
    stripped = check.without_current(page)
    if stripped.get("type") in (None, "problem"):
        stripped = {k: v for k, v in stripped.items() if k not in ("links", "actions", "type")}
    schema_ok(url + " (HTML)", stripped)
    if status < 300:
        assert j.headers["etag"] != h.headers["etag"]
    return data


def vcf_ok(where: str, raw: bytes, data: dict) -> None:
    check.failures.clear()
    check.check_vcf(where, raw, data)
    assert not check.failures, check.failures


def dump(data) -> str:
    return json.dumps(data, indent=1)
