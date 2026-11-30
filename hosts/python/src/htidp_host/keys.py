"""Level 2 keys: key sets, signed requests and responses, safety numbers, vouch shapes.

Everything here is pure: bytes and strings in, bytes and strings out, no store and no clock of
its own. Ed25519 and SHA-256 come from `cryptography`; the RFC 9421 signature base is written
by hand, since only the few components of 20, section 9 are ever used.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

MAX_JWS = 16382  # 20 section 7.4
MAX_SEQ = 2**53 - 1
MAX_VOUCH = 2048  # 21 section 4.2
MOST_LINKS = 3
YEAR = 366 * 86400
SKEW = 300  # 20 section 9.2, rule 3
LABEL = "htidp"

B64U_RE = re.compile(r"^[A-Za-z0-9_-]*$")
TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DNS = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DOMAIN_RE = re.compile(rf"^(?=.{{1,253}}$){_DNS}(?:\.{_DNS})+$")

PEER_REQUESTS = "peer-requests"
CARD = "card"


class Refused(Exception):
    """A key set or vouch refused, with the reason name of 20 section 7.3 or 21 section 4.3."""

    def __init__(self, reason: str, why: str = ""):
        super().__init__(f"{reason}: {why}" if why else reason)
        self.reason = reason


# --- encodings (20 section 3) ---------------------------------------------------------------


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64u(text) -> bytes:
    """Strict base64url: no padding, and it must encode back to the same text."""
    if not isinstance(text, str) or not B64U_RE.match(text) or len(text) % 4 == 1:
        raise ValueError("not base64url")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if b64u(raw) != text:
        raise ValueError("not strict base64url")
    return raw


def kid_of(key: bytes) -> str:
    return "sha256:" + b64u(hashlib.sha256(key).digest())


def is_key(v) -> bool:
    try:
        return isinstance(v, str) and len(unb64u(v)) == 32
    except ValueError:
        return False


def is_kid(v) -> bool:
    return isinstance(v, str) and len(v) == 50 and v.startswith("sha256:") and is_key(v[7:])


def is_time(v) -> bool:
    return isinstance(v, str) and bool(TIME_RE.match(v))


def seconds(t: str) -> int:
    import calendar

    return calendar.timegm(time.strptime(t, "%Y-%m-%dT%H:%M:%SZ"))


# --- Ed25519 --------------------------------------------------------------------------------


def new_seed() -> bytes:
    key = Ed25519PrivateKey.generate()
    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())


def public_of(seed: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def sign(seed: bytes, message: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(seed).sign(message)


def verifies(key: bytes, message: bytes, signature: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, message)
        return True
    except (InvalidSignature, ValueError):
        return False


# --- compact JWS (20 sections 7.2 and 7.3, steps 1 to 3) -------------------------------------


def _strict_object(raw: bytes, part: str) -> dict:
    def no_twice(pairs):
        seen = {}
        for k, v in pairs:
            if k in seen:
                raise Refused("form", f"{part} names {k} twice")
            seen[k] = v
        return seen

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=no_twice)
    except Refused:
        raise
    except (UnicodeDecodeError, ValueError):
        raise Refused("form", f"{part} is not JSON in UTF-8")
    if not isinstance(value, dict):
        raise Refused("form", f"{part} is not an object")
    return value


def read_compact(token, most: int):
    """too-long, form, header. Returns (signing input, signature, header, payload)."""
    if not isinstance(token, str):
        raise Refused("form", "not a string")
    if len(token.encode("utf-8")) > most:
        raise Refused("too-long", f"{len(token.encode('utf-8'))} bytes, more than {most}")
    parts = token.split(".")
    if len(parts) != 3:
        raise Refused("form", "not three parts")
    try:
        raw = [unb64u(p) for p in parts]
    except ValueError as exc:
        raise Refused("form", str(exc))
    header = _strict_object(raw[0], "header")
    payload = _strict_object(raw[1], "payload")
    return (parts[0] + "." + parts[1]).encode("ascii"), raw[2], header, payload


# --- key sets (20 section 7) ----------------------------------------------------------------


@dataclass
class KeySet:
    jws: str
    payload: dict

    @property
    def root(self) -> bytes:
        return unb64u(self.payload["root"])

    @property
    def root_kid(self) -> str:
        return kid_of(self.root)

    @property
    def seq(self) -> int:
        return self.payload["seq"]

    def host_key(self, kid: str, may: str, now: float) -> bytes | None:
        """The host key with this kid, if it may do `may` and its `until` is still to come."""
        for h in self.payload["hosts"]:
            if h["kid"] == kid and may in h["may"] and seconds(h["until"]) > now:
                return unb64u(h["key"])
        return None

    def lists(self, may: str, now: float) -> bool:
        return any(may in h["may"] and seconds(h["until"]) > now for h in self.payload["hosts"])


def read_key_set(jws) -> KeySet:
    """20 section 7.3, in its order. Raises Refused with the reason name."""
    signing_input, signature, header, payload = read_compact(jws, MAX_JWS)
    if header.get("alg") != "EdDSA" or "kid" not in header or "crit" in header:
        raise Refused("header")

    def bad(why: str):
        raise Refused("payload", why)

    def key(v, what):
        if not is_key(v):
            bad(f"{what} is not a key")

    def kid(v, what):
        if not is_kid(v):
            bad(f"{what} is not a kid")

    def when(v, what):
        if not is_time(v):
            bad(f"{what} is not a time")

    def items(name, most):
        v = payload.get(name)
        if not isinstance(v, list):
            bad(f"{name} is not a list")
        if len(v) > most:
            bad(f"{name} holds {len(v)}, at most {most}")
        return v

    for m in ("type", "root", "seq", "issued", "devices", "hosts", "revoked"):
        if m not in payload:
            bad(f"{m} missing")
    if payload["type"] != "key-set":
        bad("type")
    key(payload["root"], "root")
    seq = payload["seq"]
    if not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= MAX_SEQ:
        bad("seq out of range")
    when(payload["issued"], "issued")
    for d in items("devices", 16):
        if not isinstance(d, dict):
            bad("a device is not an object")
        for m in ("kid", "name", "sign", "seal", "added"):
            if m not in d:
                bad(f"device {m} missing")
        kid(d["kid"], "device kid")
        if not isinstance(d["name"], str) or not 1 <= len(d["name"]) <= 40:
            bad("device name")
        key(d["sign"], "sign")
        key(d["seal"], "seal")
        when(d["added"], "added")
    for h in items("hosts", 4):
        if not isinstance(h, dict):
            bad("a host key is not an object")
        for m in ("kid", "key", "may", "until"):
            if m not in h:
                bad(f"host {m} missing")
        kid(h["kid"], "host kid")
        key(h["key"], "host key")
        may = h["may"]
        if not isinstance(may, list) or not 1 <= len(may) <= 8 or not all(isinstance(x, str) for x in may):
            bad("may")
        when(h["until"], "until")
    for r in items("revoked", 32):
        kid(r, "revoked kid")

    root = unb64u(payload["root"])
    if header["kid"] != kid_of(root):
        raise Refused("kid")
    if not verifies(root, signing_input, signature):
        raise Refused("signature")

    listed = [(d["kid"], d["sign"]) for d in payload["devices"]] + [(h["kid"], h["key"]) for h in payload["hosts"]]
    for k, v in listed:
        if k != kid_of(unb64u(v)):
            raise Refused("keys", f"{k} is not the kid of its key")
    kids = [k for k, _ in listed]
    if len(set(kids)) != len(kids):
        raise Refused("keys", "a kid twice")
    if set(payload["revoked"]) & set(kids):
        raise Refused("keys", "a revoked kid is listed")
    return KeySet(jws, payload)


def seq_outcome(held: KeySet | None, new: KeySet) -> str:
    """20 section 8.3: accept, same, conflict, lower or new-root."""
    if held is None:
        return "accept"
    if held.jws == new.jws:
        return "same"
    if held.payload["root"] != new.payload["root"]:
        return "new-root"
    if new.seq > held.seq:
        return "accept"
    if new.seq == held.seq:
        return "conflict"
    return "lower"


def safety_number(a: bytes, b: bytes) -> str:
    """20 section 10.2."""
    n = int.from_bytes(hashlib.sha256(b"".join(sorted([a, b]))).digest(), "big") % 10**60
    digits = f"{n:060d}"
    return " ".join(digits[i:i + 5] for i in range(0, 60, 5))


# --- signed requests and responses (20 section 9) ----------------------------------------------


def content_digest(body: bytes) -> str:
    return "sha-256=:" + base64.b64encode(hashlib.sha256(body).digest()).decode("ascii") + ":"


def _params(components: list[str], created: int, keyid: str) -> str:
    return "(" + " ".join(components) + f');created={created};keyid="{keyid}"'


def _base(lines: list[tuple[str, str]], params: str) -> bytes:
    return "\n".join(f"{n}: {v}" for n, v in lines + [('"@signature-params"', params)]).encode("utf-8")


def request_base(method: str, uri: str, body: bytes | None, created: int, keyid: str) -> tuple[bytes, str]:
    lines = [('"@method"', method.upper()), ('"@target-uri"', uri)]
    if body:
        lines.append(('"content-digest"', content_digest(body)))
    params = _params([n for n, _ in lines], created, keyid)
    return _base(lines, params), params


def sign_request(seed: bytes, keyid: str, method: str, uri: str, body: bytes | None, created: int) -> dict:
    """The headers that sign one request (20 section 9.1)."""
    base, params = request_base(method, uri, body, created, keyid)
    headers = {"Signature-Input": f"{LABEL}={params}",
               "Signature": f"{LABEL}=:" + base64.b64encode(sign(seed, base)).decode("ascii") + ":"}
    if body:
        headers["Content-Digest"] = content_digest(body)
    return headers


def response_base(status: int, body: bytes, request_uri: str, created: int, keyid: str) -> tuple[bytes, str]:
    lines = [('"@status"', str(status)), ('"content-digest"', content_digest(body)),
             ('"@target-uri";req', request_uri)]
    params = _params([n for n, _ in lines], created, keyid)
    return _base(lines, params), params


def sign_response(seed: bytes, keyid: str, status: int, body: bytes, request_uri: str, created: int) -> dict:
    base, params = response_base(status, body, request_uri, created, keyid)
    return {"Content-Digest": content_digest(body), "Signature-Input": f"{LABEL}={params}",
            "Signature": f"{LABEL}=:" + base64.b64encode(sign(seed, base)).decode("ascii") + ":"}


def _member(header: str | None, label: str) -> str | None:
    """The value of one dictionary member of a structured field, split on top-level commas."""
    if not header:
        return None
    depth, quoted, start, out = 0, False, 0, []
    for i, ch in enumerate(header):
        if ch == '"' and (i == 0 or header[i - 1] != "\\"):
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        elif not quoted and depth == 0 and ch == ",":
            out.append(header[start:i])
            start = i + 1
    out.append(header[start:])
    for part in out:
        name, eq, value = part.strip().partition("=")
        if eq and name.strip() == label:
            return value.strip()
    return None


_INPUT_RE = re.compile(r'^\(((?:"[^"]*"(?:;req)?\s*)*)\)((?:;[a-z0-9_.*-]+(?:=(?:"[^"]*"|[^;]*))?)*)$')


@dataclass
class Signature:
    components: list[str]
    params: str  # the inner list and its parameters, exactly as received
    created: int
    keyid: str
    signature: bytes


def read_signature(headers) -> Signature | None:
    """Rules 1 and 2 of 20 section 9.2, the form only: the `htidp` member of each header."""
    si = _member(headers.get("signature-input"), LABEL)
    sv = _member(headers.get("signature"), LABEL)
    if si is None or sv is None:
        return None
    m = _INPUT_RE.match(si)
    if not m or not (sv.startswith(":") and sv.endswith(":") and len(sv) > 2):
        return None
    components = re.findall(r'"[^"]*"(?:;req)?', m.group(1))
    params = {}
    for p in m.group(2).split(";")[1:]:
        k, _, v = p.partition("=")
        params[k] = v
    try:
        created = int(params["created"])
        keyid = params["keyid"]
        if not (keyid.startswith('"') and keyid.endswith('"')):
            return None
        sig = base64.b64decode(sv[1:-1], validate=True)
    except (KeyError, ValueError):
        return None
    return Signature(components, si, created, keyid[1:-1], sig)


def check_request(headers, method: str, uri: str, body: bytes, now: float, keys: KeySet) -> str | None:
    """20 section 9.2. Returns None when signed, or why not. "keyid" means the key was not found
    (the caller may fetch the peer's keys again and try once more)."""
    sig = read_signature(headers)
    if sig is None:
        return "no signature"
    want = ['"@method"', '"@target-uri"'] + (['"content-digest"'] if body else [])
    if sig.components != want:
        return "components"
    if abs(now - sig.created) > SKEW:
        return "created"
    if body:
        got = _member(headers.get("content-digest"), "sha-256")
        if got is None or "sha-256=" + got != content_digest(body):
            return "digest"
    key = keys.host_key(sig.keyid, PEER_REQUESTS, now)
    if key is None:
        return "keyid"
    lines = [('"@method"', method.upper()), ('"@target-uri"', uri)]
    if body:
        lines.append(('"content-digest"', content_digest(body)))
    if not verifies(key, _base(lines, sig.params), sig.signature):
        return "signature"
    return None


def check_response(headers, status: int, body: bytes, request_uri: str, keys: KeySet, now: float) -> bool:
    """20 section 9.4: signed by a host key of `keys` with `card`. The clock is not checked
    against `created`, but a host key's `until` still counts."""
    sig = read_signature(headers)
    if sig is None or sig.components != ['"@status"', '"content-digest"', '"@target-uri";req']:
        return False
    got = _member(headers.get("content-digest"), "sha-256")
    if got is None or "sha-256=" + got != content_digest(body):
        return False
    key = keys.host_key(sig.keyid, CARD, now)
    if key is None:
        return False
    lines = [('"@status"', str(status)), ('"content-digest"', content_digest(body)),
             ('"@target-uri";req', request_uri)]
    return verifies(key, _base(lines, sig.params), sig.signature)


# --- vouches: the shape a host checks (21 section 5.2) -----------------------------------------


def read_vouch(token) -> dict:
    """21 section 4.3, steps 2 to 6, for one link."""
    _, _, header, p = read_compact(token, MAX_VOUCH)
    if header.get("alg") != "EdDSA" or not is_kid(header.get("kid")) or "crit" in header:
        raise Refused("header")
    for m in ("type", "id", "org", "issuer", "subject", "subject-key", "role", "may-vouch", "issued", "until"):
        if m not in p:
            raise Refused("payload", f"{m} missing")
    role = p["role"]
    if not (p["type"] == "vouch" and isinstance(p["id"], str) and ID_RE.match(p["id"])
            and isinstance(p["org"], str) and DOMAIN_RE.match(p["org"]) and is_kid(p["issuer"])
            and is_kid(p["subject"]) and is_key(p["subject-key"])
            and isinstance(role, str) and 1 <= len(role) <= 80
            and isinstance(p["may-vouch"], bool) and is_time(p["issued"]) and is_time(p["until"])):
        raise Refused("payload", "a member has the wrong form")
    span = seconds(p["until"]) - seconds(p["issued"])
    if not 0 < span <= YEAR:
        raise Refused("payload", f"until is {span} s after issued")
    if header["kid"] != p["issuer"] or kid_of(unb64u(p["subject-key"])) != p["subject"]:
        raise Refused("kid")
    return p


def vouch_shape(chain, root_kid: str) -> dict:
    """Steps 1 to 7 of 21 section 4.3, and that the last subject is the owner's root kid.
    Returns {org, role, until} as the owner's lists show them."""
    if not isinstance(chain, list) or not 1 <= len(chain) <= MOST_LINKS:
        raise Refused("chain", "count")
    ps = [read_vouch(t) for t in chain]
    if len({p["org"] for p in ps}) != 1:
        raise Refused("chain", "the links name more than one org")
    for a, b in zip(ps, ps[1:]):
        if b["issuer"] != a["subject"]:
            raise Refused("chain", "a link's issuer is not the subject of the link before")
    kids = [ps[0]["issuer"]] + [p["subject"] for p in ps]
    if len(set(kids)) != len(kids):
        raise Refused("chain", "a kid twice")
    if ps[-1]["subject"] != root_kid:
        raise Refused("subject", "the last subject is not the owner's root")
    until = min((p["until"] for p in ps), key=seconds)
    return {"org": ps[0]["org"], "role": ps[-1]["role"], "until": until}
