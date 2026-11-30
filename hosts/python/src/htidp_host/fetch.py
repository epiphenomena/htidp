"""Requests to other hosts, under the fetch rules of 00, section 11.

Every outbound request goes through one Fetcher, which wraps one httpx.AsyncClient. Tests hand
in a client whose transport routes to other app instances in the same process.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import anyio
import httpcore
import httpx

from .web import url_ok

USER_AGENT = "htidp-host-python/0.1"
LIMIT = 65536
MAX_REDIRECTS = 3
LOOPBACK_NAMES = {"localhost", "127.0.0.1"}

logging.getLogger("httpx").setLevel(logging.WARNING)


class FetchFailed(Exception):
    """The fetch broke a rule or got no usable answer. status is set when the host answered."""

    def __init__(self, why: str, status: int | None = None):
        super().__init__(why)
        self.status = status


@dataclass
class Answer:
    status: int
    headers: httpx.Headers
    body: bytes
    url: str  # where the last request went
    permanent: bool  # every redirect on the way was 301 or 308

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None


def url_allowed(url: str, dev: bool) -> bool:
    """Rule 1, and rule 2 where the host is an address literal."""
    if not url_ok(url):
        return False
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme == "http":
        return dev and host in LOOPBACK_NAMES
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return address_allowed(address, dev)


CGNAT = ipaddress.ip_network("100.64.0.0/10")


def address_allowed(address, dev: bool) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_loopback:
        return dev
    if (address.is_private or address.is_link_local or address.is_unspecified or address.is_multicast
            or address.is_reserved or (address.version == 4 and address in CGNAT)):
        return False
    return True


class GuardedBackend(httpcore.AnyIOBackend):
    """Rule 2: the check is on the address the connection is made to."""

    def __init__(self, dev: bool):
        self.dev = dev

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            infos = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpcore.ConnectError(f"cannot resolve: {exc}")
        for _family, _type, _proto, _name, sockaddr in infos:
            address = ipaddress.ip_address(sockaddr[0].split("%")[0])
            if address_allowed(address, self.dev):
                return await super().connect_tcp(str(address), port, timeout, local_address, socket_options)
        raise httpcore.ConnectError("refused: the name resolves only to addresses that are not public")


def guarded_client(dev: bool) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport()
    transport._pool = httpcore.AsyncConnectionPool(network_backend=GuardedBackend(dev))
    return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False)


class Fetcher:
    def __init__(self, dev: bool, client: httpx.AsyncClient | None = None):
        self.dev = dev
        self.client = client or guarded_client(dev)

    async def close(self) -> None:
        await self.client.aclose()

    async def get(self, url: str, etag: str | None = None, signer=None) -> Answer:
        headers = {"If-None-Match": etag} if etag else {}
        return await self.send("GET", url, headers=headers, signer=signer)

    async def post(self, url: str, data: dict | None = None, signer=None) -> Answer:
        return await self.send("POST", url, data=data if data is not None else {}, signer=signer)

    async def send(self, method: str, url: str, *, headers: dict | None = None, data: dict | None = None,
                   signer=None) -> Answer:
        """signer(method, url, body) gives the signature headers for one hop (20, section 9.1):
        each hop is signed again, since the target URI is part of what is signed."""
        try:
            async with asyncio.timeout(10):
                return await self._send(method, url, headers or {}, data, signer)
        except TimeoutError:
            raise FetchFailed("timed out")

    async def post_bytes(self, url: str, content: bytes, headers: dict) -> int:
        """A push (32, section 2.1): bytes as they are, no redirect followed, only the status kept.
        The endpoint was supplied by someone else, so the fetch rules hold."""
        if not url_allowed(url, self.dev):
            raise FetchFailed("the URL breaks the fetch rules")
        request = httpx.Request("POST", url, content=content,
                                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", **headers})
        try:
            async with asyncio.timeout(10):
                response = await self.client.send(request, stream=True)
                await response.aclose()
        except TimeoutError:
            raise FetchFailed("timed out")
        except httpx.HTTPError as exc:
            raise FetchFailed(f"no answer: {type(exc).__name__}")
        return response.status_code

    async def _send(self, method: str, url: str, extra: dict, data: dict | None, signer=None) -> Answer:
        permanent = True
        content = None if data is None else json.dumps(data).encode("utf-8")
        for hop in range(MAX_REDIRECTS + 1):
            if not url_allowed(url, self.dev):
                raise FetchFailed("the URL breaks the fetch rules")
            headers = {"Accept": "application/json", "User-Agent": USER_AGENT, "Accept-Encoding": "identity",
                       **extra}
            if content is not None:
                headers["Content-Type"] = "application/json"
            if signer is not None:
                headers.update(signer(method, url, content))
            request = httpx.Request(method, url, headers=headers, content=content)
            try:
                response = await self.client.send(request, stream=True)
            except httpx.HTTPError as exc:
                raise FetchFailed(f"no answer: {type(exc).__name__}")
            try:
                status = response.status_code
                redirect = status in (301, 302, 303, 307, 308) if method == "GET" else status in (307, 308)
                if redirect and "location" in response.headers:
                    if hop == MAX_REDIRECTS:
                        raise FetchFailed("too many redirects", status)
                    permanent = permanent and status in (301, 308)
                    url = urljoin(url, response.headers["location"])
                    continue
                body = b""
                async for chunk in response.aiter_raw():
                    body += chunk
                    if len(body) > LIMIT:
                        raise FetchFailed("the answer is larger than 64 KiB", status)
                return Answer(status, response.headers, body, url, permanent and hop > 0)
            except httpx.HTTPError as exc:
                raise FetchFailed(f"broken answer: {type(exc).__name__}")
            finally:
                await response.aclose()
        raise FetchFailed("too many redirects")
