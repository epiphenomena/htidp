"""A stand-in peer: a small HTTP server on loopback whose sides the tests control.

It lets the suite play Bob's host against Alice's real one: post `connect` naming a side it
serves, see when Alice's host comes to check it, and serve whatever `peer` the test wants.
"""

from __future__ import annotations

import json
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .hosts import free_port


@dataclass
class Seen:
    method: str
    path: str
    headers: dict
    body: bytes
    at: float


@dataclass
class FakeSide:
    url: str
    name: str = "Fake Peer"
    state: str = "active"
    card: dict | None = None
    peer: str | None = None  # the digest to show; None: no peer yet
    extra: dict = field(default_factory=dict)  # more members, to test must-ignore
    extra_actions: dict = field(default_factory=dict)
    status: int = 200  # 410 once ended
    keys: str | None = None  # level 2: the key set its keys link serves
    host: object | None = None  # level 2: a harness.keys.Key that signs its 200 answers
    sign: bool = True  # sign side and keys answers when `host` is set
    inbox: dict | None = None  # level 3: the fields of its inbox's send; None: no inbox link
    inbox_answers: list = field(default_factory=list)  # statuses for the next inbox posts, then 202

    def inbox_body(self) -> dict:
        href = self.url + "/inbox"
        return {"type": "inbox", "links": {"self": {"href": href}, "connection": {"href": self.url}},
                "actions": {"send": {"href": href, "fields": self.inbox}}}

    def body(self) -> dict:
        doc = {"type": "connection", "state": self.state, "name": self.name,
               "links": {"self": {"href": self.url}, "https://suite.example/link": {"href": self.url + "/x"}},
               "actions": {"changed": {"href": self.url + "/changed", "fields": {}},
                           "moved": {"href": self.url + "/moved", "fields": {"side": {"type": "url", "required": True}}},
                           "end": {"href": self.url + "/end", "fields": {}},
                           **self.extra_actions}}
        if self.state == "active":
            doc["card"] = self.card or {"type": ["h-card"], "properties": {"name": [self.name]}}
        if self.peer:
            doc["peer"] = self.peer
        if self.keys:
            doc["links"]["keys"] = {"href": self.url + "/keys"}
        if self.inbox is not None and self.state == "active":
            doc["links"]["inbox"] = {"href": self.url + "/inbox"}
        doc.update(self.extra)
        return doc

    def signed(self, status: int, content: bytes, uri: str) -> dict:
        if self.host is None or not self.sign:
            return {}
        from .keys import sign_response

        return sign_response(self.host, status, content, uri)


class FakePeer:
    def __init__(self):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.sides: dict[str, FakeSide] = {}
        self.push_status = 201  # what its push endpoints answer (RFC 8030 section 5)
        self.seen: list[Seen] = []
        self.lock = threading.Lock()
        peer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def answer(self):
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                path = urlsplit(self.path).path
                with peer.lock:
                    peer.seen.append(Seen(self.command, path, dict(self.headers), body, time.monotonic()))
                status, headers, content = peer.respond(self.command, path)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(content)

            do_GET = do_POST = do_HEAD = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def side(self, **kw) -> FakeSide:
        url = f"{self.base}/c/{secrets.token_urlsafe(16)}"
        s = FakeSide(url=url, **kw)
        self.sides[urlsplit(url).path] = s
        return s

    def respond(self, method: str, path: str) -> tuple[int, dict, bytes]:
        side = self.sides.get(path)
        plain = {"Content-Type": "application/json", "Cache-Control": "private, max-age=3600",
                 "ETag": f'"{secrets.token_hex(4)}"', "Vary": "Accept"}
        if side is not None and method in ("GET", "HEAD"):
            if side.status != 200:
                return side.status, {"Content-Type": "application/problem+json"}, \
                    json.dumps({"title": "Gone", "status": side.status}).encode()
            content = json.dumps(side.body()).encode()
            return 200, {**plain, **side.signed(200, content, self.base + path)}, content
        keyed = self.sides.get(path.removesuffix("/keys")) if path.endswith("/keys") else None
        if keyed is not None and keyed.keys and keyed.status == 200 and method in ("GET", "HEAD"):
            content = json.dumps({"type": "keys", "jws": keyed.keys,
                                  "links": {"self": {"href": keyed.url + "/keys"}}}).encode()
            return 200, {**plain, **keyed.signed(200, content, self.base + path)}, content
        boxed = self.sides.get(path.removesuffix("/inbox")) if path.endswith("/inbox") else None
        if boxed is not None and boxed.inbox is not None and boxed.status == 200:
            if method in ("GET", "HEAD"):
                content = json.dumps(boxed.inbox_body()).encode()
                return 200, {**plain, **boxed.signed(200, content, self.base + path)}, content
            if method == "POST":
                status = boxed.inbox_answers.pop(0) if boxed.inbox_answers else 202
                if status >= 400:
                    return status, {"Content-Type": "application/problem+json"}, \
                        json.dumps({"title": "Refused", "status": status}).encode()
                return status, {}, b""
        if path.startswith("/push/") and method == "POST":
            return self.push_status, {"Location": path + "/m/" + secrets.token_hex(4)}, b""
        for spath, s in self.sides.items():
            if path.startswith(spath + "/") and method == "POST":
                if s.status != 200:
                    return s.status, {}, b""
                if path.endswith("/end"):
                    s.status = 410
                return 204, {}, b""
        return 404, {"Content-Type": "application/problem+json"}, b'{"title": "Not Found", "status": 404}'

    def requests_to(self, side: FakeSide, method: str | None = None, suffix: str = "") -> list[Seen]:
        path = urlsplit(side.url).path + suffix
        with self.lock:
            return [s for s in self.seen if s.path == path and (method is None or s.method == method)]

    def push_endpoint(self) -> str:
        """A stand-in for a browser's push service endpoint (RFC 8030): it takes any POST."""
        return f"{self.base}/push/{secrets.token_urlsafe(12)}"

    def pushes_to(self, endpoint: str) -> list[Seen]:
        path = urlsplit(endpoint).path
        with self.lock:
            return [s for s in self.seen if s.path == path and s.method == "POST"]


class Tripwire:
    """A TCP listener that only counts the connections made to it."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.count = 0
        self._stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        self.sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            self.count += 1
            conn.close()

    def close(self):
        self._stop = True
        self.thread.join(timeout=2)
        self.sock.close()
