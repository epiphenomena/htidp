"""Level 3 steps the tests share: messages plain and sealed, file boxes, retracts, a fake peer with
an inbox, and a browser's side of Web Push (decrypting a push, checking its VAPID header).

A host without level 3 shows no `messages` link on a connection and no `contact-form`, `pushes`
or `events` link on its owner resource. The helpers here then skip the test with that reason, so
a level 1 or 2 host passes the suite with these tests skipped.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from urllib.parse import urlsplit

import pytest

from . import flows
from . import keys as K
from .client import JSON, Client, Res
from .spec import check

FILE_AAD = b"htidp file"

# The fields of a fake peer's inbox (30 section 3), as the plain example shows them.
PLAIN_INBOX = {
    "id": {"type": "text", "required": True, "max": 64},
    "kind": {"type": "text", "required": True,
             "options": [{"value": "text", "label": "Text"}, {"value": "retract", "label": "Retract"}]},
    "urgency": {"type": "text", "required": True,
                "options": [{"value": "digest", "label": "Digest"}, {"value": "hold", "label": "Hold"}]},
    "text": {"type": "text", "max": 2000},
    "retracts": {"type": "text", "max": 64},
}


def mid() -> str:
    """A message id (30 section 4.1): 16 random bytes, base64url."""
    return K.b64u(secrets.token_bytes(16))


# -- skipping on lower levels ---------------------------------------------------------------------

def owner_link(c: Client, name: str) -> str:
    href = c.owner().link(name)
    if href is None:
        pytest.skip(f"{c.base}: the owner resource has no {name} link (a level 1 or 2 host)")
    return href


def level3(c: Client) -> None:
    """Skip at once on a host whose owner shows no events link, before building anything."""
    owner_link(c, "events")


def conversation(c: Client, conn: Res) -> Res:
    href = c.refetch(conn).link("messages")
    if href is None:
        pytest.skip(f"{c.base}: a connection shows no messages link (a level 1 or 2 host)")
    return c.get(href)


def inbox_of(visitor: Client, side_url: str) -> str:
    """The inbox link of a side, as a peer host reads it; skip when the side shows none."""
    r = visitor.request("GET", side_url, accept=JSON)
    assert r.status_code == 200, f"GET {side_url} answered {r.status_code}"
    href = ((r.json().get("links") or {}).get("inbox") or {}).get("href")
    if href is None:
        pytest.skip(f"{side_url}: the side shows no inbox link (a level 1 or 2 host)")
    return href


# -- what a sender posts --------------------------------------------------------------------------

def plain(text: str = "hello", urgency: str = "digest", **more) -> dict:
    return {"id": mid(), "kind": "text", "urgency": urgency, "text": text, **more}


def retract(of: str, urgency: str = "hold") -> dict:
    return {"id": mid(), "kind": "retract", "urgency": urgency, "retracts": of}


def hpke_seal(pk_r: bytes, plaintext: bytes, info: bytes) -> tuple[bytes, bytes]:
    """RFC 9180 SealBase, single shot: (enc, ct)."""
    sk_e = secrets.token_bytes(32)
    enc = check.x25519_public(sk_e)
    s = check.hpke_schedule(check.x25519(sk_e, pk_r), enc, pk_r, info)
    return enc, check.aes128gcm_seal(s["key"], s["base_nonce"], plaintext, b"")


def seal(token: str, readers: list[tuple[str, bytes]]) -> dict:
    """23 section 5: a compact JWS sealed to each (device kid, X25519 public key)."""
    content_key, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    to = []
    for kid, pk in readers:
        enc, wrapped = hpke_seal(pk, content_key, check.SEAL_INFO)
        to.append({"kid": kid, "enc": K.b64u(enc), "key": K.b64u(wrapped)})
    ct = check.aes128gcm_seal(content_key, iv, token.encode("ascii"), check.HEAD.encode("utf-8"))
    return {"type": "sealed", "head": check.HEAD, "to": to, "iv": K.b64u(iv), "ct": K.b64u(ct)}


def readers_of(*people: K.Person) -> list[tuple[str, bytes]]:
    from nacl.public import PrivateKey

    return [(d.sign.kid, bytes(PrivateKey(d.seal_private).public_key)) for p in people for d in p.devices]


def file_box(data: bytes) -> tuple[dict, dict]:
    """30 section 4.3: (the file member of the signed message, the box)."""
    key, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    box = {"iv": K.b64u(iv), "ct": K.b64u(check.aes128gcm_seal(key, iv, data, FILE_AAD))}
    meta = {"name": "note.txt", "media-type": "text/plain", "size": len(data),
            "sha256": K.b64u(hashlib.sha256(data).digest()), "key": K.b64u(key)}
    return meta, box


def sealed(sender: K.Person, receiver: K.Person, kind: str = "text", urgency: str = "digest", *,
           data: bytes | None = None, **members) -> dict:
    """A sealed inbox post (30 sections 4 and 5) from sender's first device to both people."""
    m = {"id": mid(), "kind": kind}
    payload = {"type": "message", "signer": sender.kid, "signed": K.stamp(), "to": [receiver.kid],
               "id": m["id"], "kind": kind, **members}
    box = None
    if kind == "file":
        payload["file"], box = file_box(data or b"hello")
    elif kind == "text" and "text" not in payload:
        payload["text"] = "sealed hello"
    token = K.jws(sender.devices[0].sign, payload)
    post = {**m, "urgency": urgency, "sealed": seal(token, readers_of(receiver, sender))}
    if box is not None:
        post["file"] = box
    return post


CALL = json.loads((check.VECTORS / "call.json").read_text(encoding="utf-8"))
CALL_REFUSED = json.loads((check.VECTORS / "call-refused.json").read_text(encoding="utf-8"))


def signal(sender: K.Person, receiver: K.Person, step: str = "offer", urgency: str = "interrupt", *,
           call: str | None = None, media: list[str] | None = None) -> dict:
    """A sealed signal (40, section 3), its SDP from the vectors' own: an offer of audio, video and
    data, or an answer, or a hangup."""
    vector = CALL["payloads"]["offer" if step == "offer" else "answer" if step == "answer" else "hangup"]
    members = {"call": call or K.b64u(secrets.token_bytes(16)), "step": step}
    if step == "offer":
        members["media"] = media or vector["media"]
    if "sdp" in vector and step in ("offer", "answer"):
        members["sdp"] = vector["sdp"]
    if step == "hangup":
        members["seconds"] = 0
    return sealed(sender, receiver, "signal", urgency, **members)


def reply(sender: K.Person, receiver: K.Person, replies: str, urgency: str = "digest") -> dict:
    """A sealed reply to a card request (41, section 5)."""
    return sealed(sender, receiver, "reply", urgency, replies=replies,
                  properties={"tel": ["+15555550100"]})


def level4(c: Client) -> str:
    """Skip at once on a host whose owner shows no ice-servers link; else that link."""
    return owner_link(c, "ice-servers")


def advance(c: Client, seconds: float) -> None:
    """The host profile's dev clock (hosts/README.md, decision 220): move the host's time forward."""
    r = c.request("POST", c.base + "/dev/clock", accept=JSON, content=json.dumps({"advance": seconds}).encode(),
                  headers={"Content-Type": JSON}, auth=False, check=False)
    if r.status_code == 404:
        pytest.skip(f"{c.base}: the host has no dev clock (hosts/README.md)")
    assert r.status_code == 200, f"POST /dev/clock answered {r.status_code}: {r.text[:200]}"


def open_sealed(s: dict, person: K.Person) -> dict:
    """What the receiver's client does first: open the seal and read the payload, unchecked."""
    d = person.devices[0]
    mine = next(e for e in s["to"] if e["kid"] == d.sign.kid)
    key = check.hpke_open(d.seal_private, K.unb64u(mine["enc"]), K.unb64u(mine["key"]), check.SEAL_INFO, b"")
    token = check.aes128gcm_open(key, K.unb64u(s["iv"]), K.unb64u(s["ct"]), s["head"].encode("utf-8"))
    return K.payload_of(token.decode("ascii"))


def open_box(box: dict, meta: dict) -> bytes:
    return check.aes128gcm_open(K.unb64u(meta["key"]), K.unb64u(box["iv"]), K.unb64u(box["ct"]), FILE_AAD)


SEALED_INBOX = {k: v for k, v in PLAIN_INBOX.items() if k in ("id", "kind", "urgency")} | {
    "sealed": {"type": "json", "required": True, "max": 65536}}


class FakeContact:
    """The fake peer connected to an owner: its side, the owner's side and connection, and when
    keyed, its person and host key."""

    def __init__(self, side, a_side: str, conn: Res, person: K.Person | None, host: K.Key | None):
        self.side, self.a_side, self.conn, self.person, self.host = side, a_side, conn, person, host


def fake_contact(alice: Client, hop: Client, fake, tag: str, *, keyed_: bool = False,
                 inbox: dict | None = None) -> FakeContact:
    """The fake connects to an invite of Alice's, as a level 3 peer with an inbox (or none when
    `inbox` is {}); keyed, with its own key set and a signed connect (20 section 8.1)."""
    e = flows.add_entry(alice, "email", f"{secrets.token_hex(4)}@a.example")
    view = flows.make_view(alice, tag[:40], [e["id"]])
    inv = flows.make_invite(alice, view["id"])
    if inbox is None:
        inbox = SEALED_INBOX if keyed_ else PLAIN_INBOX
    person = host = None
    if keyed_:
        person, host = K.Person(), K.Key(secrets.token_bytes(32))
    side = fake.side(name="Fake Level 3", host=host, inbox=inbox or None)
    body = {"side": side.url, "name": "Fake Level 3"}
    if keyed_:
        side.keys = body["keys"] = person.key_set(1, [K.host_entry(host.b64u)])
    href = hop.get(inv["url"]).action("connect").href
    content = json.dumps(body).encode()
    headers = {"Accept": JSON}
    if host is not None:
        headers.update(K.sign_request(host, "POST", href, content))
    out = hop.post_raw(href, content, JSON, expect=201, headers=headers)
    a_side = out.location
    from .spec import digest

    side.peer = digest(a_side)
    conn = flows.poll(lambda: flows.find_connection(alice, side=a_side), 5, what="the connection")
    conn = flows.wait_checked(alice, alice.get(conn.self_url))
    return FakeContact(side, a_side, conn, person, host)


def wait_send(c: Client, conn: Res, timeout: float = 15, what: str = "a send action") -> Res:
    """The conversation, once the host holds the peer's inbox and shows send."""
    conversation(c, conn)
    return flows.poll(lambda: (lambda p: p if p.has("send") else None)(conversation(c, conn)), timeout, what=what)


# -- posting to an inbox as a peer host -----------------------------------------------------------

def post_inbox(hop: Client, href: str, body: dict | bytes, *, host: K.Key | None = None, expect="any"):
    """A host-to-host POST to an inbox: JSON, signed by `host` when given."""
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    headers = {"Accept": JSON}
    if host is not None:
        headers.update(K.sign_request(host, "POST", href, content))
    return hop.post_raw(href, content, JSON, expect=expect, headers=headers)


def by_id(page: Res, id_: str) -> dict | None:
    return next((m for m in page["messages"] if m["id"] == id_), None)


def wait_message(c: Client, conn: Res, id_: str, pred=lambda m: True, timeout: float = 15,
                 what: str = "the message") -> dict:
    def got():
        m = by_id(conversation(c, conn), id_)
        return m if m and pred(m) else None
    return flows.poll(got, timeout, what=what)


def send(c: Client, page: Res, post: dict, expect="created"):
    """The owner's send on the conversation, in the run's form."""
    return c.act(page, "send", post, expect=expect)


# -- the browser's side of Web Push ---------------------------------------------------------------

class Device:
    """A browser's push subscription (32 section 1): a P-256 key pair, a 16-byte secret, an endpoint."""

    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        while True:
            self.private = secrets.token_bytes(32)
            if 0 < int.from_bytes(self.private, "big") < check.P256_N:
                break
        self.public = check.p256_public(self.private)
        self.auth = secrets.token_bytes(16)

    def fields(self, name: str) -> dict:
        return {"endpoint": self.endpoint, "p256dh": K.b64u(self.public), "auth": K.b64u(self.auth), "name": name}

    def open(self, body: bytes) -> dict:
        return json.loads(check.webpush_open(body, self.private, self.auth))


def vapid_errors(headers: dict, endpoint: str, vapid: str, ttl: str = "86400") -> list[str]:
    """RFC 8292 and 32 section 2.1: the Authorization header of one push."""
    from Crypto.Hash import SHA256
    from Crypto.PublicKey import ECC
    from Crypto.Signature import DSS

    h = {k.lower(): v for k, v in headers.items()}
    errs = []
    auth = h.get("authorization", "")
    if not auth.startswith("vapid "):
        return [f"Authorization is {auth[:40]!r}, not vapid t=..., k=..."]
    parts = dict(p.strip().split("=", 1) for p in auth[6:].split(",") if "=" in p)
    t, k = parts.get("t", ""), parts.get("k", "")
    if k != vapid:
        errs.append("k is not the host's vapid key as owner-pushes shows it")
    try:
        head_b, body_b, sig_b = t.split(".")
        head = json.loads(K.unb64u(head_b))
        claims = json.loads(K.unb64u(body_b))
        sig = K.unb64u(sig_b)
    except ValueError:
        return errs + ["t is not a compact JWT"]
    if head.get("alg") != "ES256":
        errs.append(f"JWT alg {head.get('alg')!r}, not ES256")
    point = K.unb64u(k)
    try:
        key = ECC.construct(curve="P-256", point_x=int.from_bytes(point[1:33], "big"),
                            point_y=int.from_bytes(point[33:], "big"))
        DSS.new(key, "fips-186-3").verify(SHA256.new(f"{head_b}.{body_b}".encode()), sig)
    except ValueError:
        errs.append("the JWT signature does not verify under k")
    u = urlsplit(endpoint)
    if claims.get("aud") != f"{u.scheme}://{u.netloc}":
        errs.append(f"aud {claims.get('aud')!r} is not the endpoint's origin")
    exp = claims.get("exp")
    if not (isinstance(exp, int) and time.time() < exp <= time.time() + 86400 + 60):
        errs.append(f"exp {exp!r} is not within 24 hours ahead")
    if not (isinstance(claims.get("sub"), str) and claims["sub"].startswith(("mailto:", "https:"))):
        errs.append(f"sub {claims.get('sub')!r} is not a mailto: or https: URL")
    if h.get("content-encoding") != "aes128gcm":
        errs.append(f"Content-Encoding {h.get('content-encoding')!r}, not aes128gcm")
    if h.get("ttl") != ttl:
        errs.append(f"TTL {h.get('ttl')!r}, not {ttl}")
    return errs
