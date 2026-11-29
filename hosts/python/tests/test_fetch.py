"""00, section 11: the rules for every request one host makes to another."""

import ipaddress

import httpx
import pytest

from htidp_host.app import create_app
from htidp_host.config import Config
from htidp_host.fetch import Fetcher, FetchFailed, address_allowed, url_allowed

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("url", [
    "http://example.com/c/x",            # http only in development, and only to loopback
    "https://127.0.0.1/c/x",
    "https://10.1.2.3/c/x",
    "https://192.168.0.9/c/x",
    "https://172.16.0.1/c/x",
    "https://169.254.169.254/latest",    # cloud metadata
    "https://100.64.0.1/c/x",
    "https://[::1]/c/x",
    "https://[fe80::1]/c/x",
    "https://[fd00::1]/c/x",
    "https://[::ffff:10.0.0.1]/c/x",
    "https://0.0.0.0/c/x",
    "https://user@example.com/c/x",
    "https://example.com/c/x#frag",
    "ftp://example.com/c/x",
])
def test_refused_without_dev(url):
    assert not url_allowed(url, dev=False)


def test_allowed():
    assert url_allowed("https://example.com/c/x", dev=False)
    assert url_allowed("https://93.184.215.14/c/x", dev=False)
    assert url_allowed("http://127.0.0.1:8102/c/x", dev=True)
    assert url_allowed("http://localhost:8102/c/x", dev=True)
    assert not url_allowed("http://10.0.0.1/c/x", dev=True)  # development opens loopback only
    assert not address_allowed(ipaddress.ip_address("127.0.0.1"), dev=False)


async def test_name_that_resolves_to_loopback_is_refused():
    """Rule 2 is checked on the address connected to, so a public-looking name does not help."""
    fetcher = Fetcher(dev=False)
    with pytest.raises(FetchFailed) as exc:
        await fetcher.get("https://localhost:8101/c/x")
    assert exc.value.status is None
    await fetcher.close()


def mock(handler) -> Fetcher:
    """A Fetcher whose network is `handler`. The answers are streamed, as from a real socket."""

    def streamed(request):
        r = handler(request)
        return httpx.Response(r.status_code, headers=r.headers, stream=httpx.ByteStream(r.content))

    return Fetcher(dev=False, client=httpx.AsyncClient(transport=httpx.MockTransport(streamed)))


async def test_size_cap():
    big = mock(lambda request: httpx.Response(200, content=b"x" * 65537))
    with pytest.raises(FetchFailed, match="64 KiB"):
        await big.get("https://example.com/c/x")
    fits = mock(lambda request: httpx.Response(200, content=b"x" * 65536))
    assert len((await fits.get("https://example.com/c/x")).body) == 65536


async def test_redirect_cap():
    def chain(request):
        n = int(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(308, headers={"Location": f"/hop/{n + 1}"})

    with pytest.raises(FetchFailed, match="redirects"):
        await mock(chain).get("https://example.com/hop/0")

    def three(request):
        n = int(request.url.path.rsplit("/", 1)[1])
        if n < 3:
            return httpx.Response(301, headers={"Location": f"/hop/{n + 1}"})
        return httpx.Response(200, json={"ok": True})

    answer = await mock(three).get("https://example.com/hop/0")
    assert answer.status == 200 and answer.url == "https://example.com/hop/3" and answer.permanent


async def test_redirect_to_private_address_is_refused():
    f = mock(lambda request: httpx.Response(302, headers={"Location": "https://10.0.0.5/c/x"}))
    with pytest.raises(FetchFailed, match="fetch rules"):
        await f.get("https://example.com/c/x")


async def test_post_does_not_follow_303():
    f = mock(lambda request: httpx.Response(303, headers={"Location": "https://example.com/elsewhere"}))
    answer = await f.post("https://example.com/c/x/changed")
    assert answer.status == 303


async def test_requests_carry_no_credentials_and_ask_for_json():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    await mock(handler).get("https://example.com/c/x")
    h = seen[0].headers
    assert h["accept"] == "application/json" and "cookie" not in h and "authorization" not in h
    assert h["user-agent"].startswith("htidp-host-python/")


async def test_host_without_dev_refuses_loopback_invite(net):
    cfg = Config(base_url="https://erin.example:8443", dev=False, accounts={"erin": "e"}, port=8104)
    net.apps["erin.example:8443"] = create_app(cfg, http_client=net.http, clock=net.clock, sleep=net.sleep,
                                               run_worker=False)
    erin = httpx.AsyncClient(transport=net.transport, base_url="https://erin.example:8443",
                             headers={"Authorization": "Bearer e", "Accept": "application/json"})
    r = await erin.post("/u/erin/connections/accept", json={"invite": "http://127.0.0.1:8101/i/abc", "view": "v1"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "invite"
    r = await erin.post("/u/erin/connections/accept", json={"invite": "https://10.0.0.2/i/abc", "view": "v1"})
    assert r.status_code == 422
