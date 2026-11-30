"""The suite's own keys (20, 21): a root from a phrase's entropy, device keys, key sets, vouches,
and RFC 9421 signatures as a host makes them.

This is the suite playing a person's client and a peer host. It shares no code with any host.
Reading and checking what a host serves is done with spec/check.py (harness.spec.check), which
is the spec's own reader; only the making of things is here. tests/test_key_library.py holds
this file to the vectors in spec/vectors/ without starting a host.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field

from nacl.signing import SigningKey

from .spec import check

YEAR = 366 * 86400


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64u(text: str) -> bytes:
    return check.b64u_decode(text)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def kid_of(public: bytes) -> str:
    return "sha256:" + b64u(hashlib.sha256(public).digest())


def compact(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def stamp(t: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if t is None else t))


class Key:
    """An Ed25519 key from its 32-byte seed."""

    def __init__(self, seed: bytes):
        self.seed = seed
        self._sk = SigningKey(seed)
        self.public = bytes(self._sk.verify_key)
        self.kid = kid_of(self.public)
        self.b64u = b64u(self.public)

    def sign(self, message: bytes) -> bytes:
        return self._sk.sign(message).signature


def jws(signer: Key, payload: dict | bytes, header: dict | None = None) -> str:
    """A compact JWS (20 section 5): header {"alg":"EdDSA","kid"}, signed by `signer`."""
    hb = compact(header if header is not None else {"alg": "EdDSA", "kid": signer.kid})
    pb = payload if isinstance(payload, bytes) else compact(payload)
    signing_input = b64u(hb) + "." + b64u(pb)
    return signing_input + "." + b64u(signer.sign(signing_input.encode("ascii")))


def payload_of(token: str) -> dict:
    return json.loads(unb64u(token.split(".")[1]))


@dataclass
class Device:
    name: str
    sign: Key
    seal_private: bytes
    added: str

    def entry(self) -> dict:
        from nacl.public import PrivateKey

        seal = bytes(PrivateKey(self.seal_private).public_key)
        return {"kid": self.sign.kid, "name": self.name, "sign": self.sign.b64u, "seal": b64u(seal),
                "added": self.added}


def device(name: str, seed: bytes | None = None, seal: bytes | None = None, added: str | None = None) -> Device:
    return Device(name, Key(seed or secrets.token_bytes(32)), seal or secrets.token_bytes(32), added or stamp())


@dataclass
class Person:
    """A root key (20 section 4): the phrase's 32 bytes of entropy, through HKDF."""

    entropy: bytes = field(default_factory=lambda: secrets.token_bytes(32))

    def __post_init__(self):
        self.root = Key(check.root_seed_of(self.entropy))
        self.kid = self.root.kid
        self.devices = [device("Suite phone")]

    @property
    def phrase(self) -> str:
        return check.phrase_of(self.entropy, check.wordlist())

    def key_set(self, seq: int, hosts: list[dict], *, devices: list[Device] | None = None,
                revoked: list[str] = (), issued: str | None = None, extra: dict | None = None) -> str:
        payload = {"type": "key-set", "root": self.root.b64u, "seq": seq, "issued": issued or stamp(),
                   "devices": [d.entry() for d in (self.devices if devices is None else devices)],
                   "hosts": hosts, "revoked": list(revoked)}
        payload.update(extra or {})
        return jws(self.root, payload)

    def vouch(self, subject_key: bytes, *, org: str, role: str, may_vouch: bool = False,
              until: str | None = None, issued: str | None = None, vid: str | None = None,
              signer: Key | None = None, **extra) -> str:
        """A vouch signed by this person's root for the root key `subject_key` (21 section 3)."""
        now = time.time()
        payload = {"type": "vouch", "id": vid or b64u(secrets.token_bytes(16)), "org": org, "issuer": self.kid,
                   "subject": kid_of(subject_key), "subject-key": b64u(subject_key), "role": role,
                   "may-vouch": may_vouch, "issued": issued or stamp(now),
                   "until": until or stamp(now + 90 * 86400)}
        payload.update(extra)
        return jws(signer or self.root, payload, {"alg": "EdDSA", "kid": self.kid})


def host_entry(key: str, may=("peer-requests", "card"), until: str | None = None) -> dict:
    """A hosts entry for a host key given as base64url (as owner-keys shows it)."""
    k = unb64u(key)
    return {"kid": kid_of(k), "key": key, "may": list(may), "until": until or stamp(time.time() + 300 * 86400)}


# --- RFC 9421 as 20 section 9 profiles it --------------------------------------------------------


def content_digest(body: bytes) -> str:
    return "sha-256=:" + b64(hashlib.sha256(body).digest()) + ":"


def sign_request(key: Key, method: str, uri: str, body: bytes = b"", created: int | None = None) -> dict:
    """The headers of a signed request (20 section 9.2)."""
    created = int(time.time()) if created is None else created
    components = ['"@method"', '"@target-uri"']
    lines = [f'"@method": {method}', f'"@target-uri": {uri}']
    headers = {}
    if body:
        digest = content_digest(body)
        headers["Content-Digest"] = digest
        components.append('"content-digest"')
        lines.append(f'"content-digest": {digest}')
    params = "(" + " ".join(components) + f');created={created};keyid="{key.kid}"'
    lines.append(f'"@signature-params": {params}')
    sig = key.sign("\n".join(lines).encode("ascii"))
    headers["Signature-Input"] = "htidp=" + params
    headers["Signature"] = "htidp=:" + b64(sig) + ":"
    return headers


def sign_response(key: Key, status: int, body: bytes, request_uri: str, created: int | None = None) -> dict:
    """The headers of a signed response (20 section 9.3)."""
    created = int(time.time()) if created is None else created
    digest = content_digest(body)
    params = f'("@status" "content-digest" "@target-uri";req);created={created};keyid="{key.kid}"'
    base = "\n".join([f'"@status": {status}', f'"content-digest": {digest}', f'"@target-uri";req: {request_uri}',
                      f'"@signature-params": {params}'])
    return {"Content-Digest": digest, "Signature-Input": "htidp=" + params,
            "Signature": "htidp=:" + b64(key.sign(base.encode("ascii"))) + ":"}


def request_verifies(headers, method: str, uri: str, body: bytes, key: bytes) -> bool:
    """Whether a request a host sent is signed as 20 section 9.2 says, by `key`, for `uri`."""
    h = {k.lower(): v for k, v in headers.items()}
    si, sig = h.get("signature-input", ""), h.get("signature", "")
    m = SIG_INPUT.match(si)
    want = '"@method" "@target-uri"' + (' "content-digest"' if body else "")
    if not m or m.group(1) != want or m.group(3) != kid_of(key):
        return False
    lines = [f'"@method": {method}', f'"@target-uri": {uri}']
    if body:
        if h.get("content-digest") != content_digest(body):
            return False
        lines.append(f'"content-digest": {content_digest(body)}')
    lines.append(f'"@signature-params": {si[len("htidp="):]}')
    if not (sig.startswith("htidp=:") and sig.endswith(":")):
        return False
    try:
        raw = base64.b64decode(sig[len("htidp=:"):-1], validate=True)
    except ValueError:
        return False
    return check.ed25519_verifies(key, "\n".join(lines).encode("ascii"), raw)


SIG_INPUT = re.compile(r'^htidp=\(("[^"]+"(?:;req)?(?: "[^"]+"(?:;req)?)*)\);created=(\d+);keyid="([^"]+)"$')


def response_kid(headers) -> str | None:
    m = SIG_INPUT.match(headers.get("signature-input") or "")
    return m.group(3) if m else None


def response_verifies(headers, status: int, body: bytes, request_uri: str, key: bytes) -> bool:
    si, sig = headers.get("signature-input"), headers.get("signature")
    if not si or not sig or headers.get("content-digest") != content_digest(body):
        return False
    m = SIG_INPUT.match(si)
    if not m or m.group(1) != '"@status" "content-digest" "@target-uri";req' or m.group(3) != kid_of(key):
        return False
    params = si[len("htidp="):]
    base = "\n".join([f'"@status": {status}', f'"content-digest": {content_digest(body)}',
                      f'"@target-uri";req: {request_uri}', f'"@signature-params": {params}'])
    if not (sig.startswith("htidp=:") and sig.endswith(":")):
        return False
    try:
        raw = base64.b64decode(sig[len("htidp=:"):-1], validate=True)
    except ValueError:
        return False
    return check.ed25519_verifies(key, base.encode("ascii"), raw)


def safety_number(a: bytes, b: bytes) -> str:
    """As shown (20 section 10.2): twelve groups of five digits."""
    return check.safety_number(a, b)[2]
