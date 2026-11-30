"""Web Push for notices (32 section 2.1): RFC 8291 message encryption and the RFC 8292 VAPID header.

Written with `cryptography` alone, so that every step can be checked against the spec's vectors.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .keys import b64u, unb64u

RECORD_SIZE = 4096
TTL = 86400
SIGNAL_TTL = 60  # 32, section 2.1: a call is over before a day is


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def private_key(raw: bytes) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())


def public_bytes(key: ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey) -> bytes:
    if isinstance(key, ec.EllipticCurvePrivateKey):
        key = key.public_key()
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def private_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_numbers().private_value.to_bytes(32, "big")


def new_private() -> bytes:
    return private_bytes(ec.generate_private_key(ec.SECP256R1()))


def point_ok(raw: bytes) -> bool:
    """A 65-byte uncompressed P-256 point that lies on the curve."""
    if len(raw) != 65 or raw[0] != 4:
        return False
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        return True
    except ValueError:
        return False


def keys(ecdh: bytes, auth: bytes, ua_public: bytes, as_public: bytes, salt: bytes) -> dict:
    """RFC 8291 section 3.4: the content key and nonce, with the steps between."""
    prk_key = _hmac(auth, ecdh)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    return {"PRK_key": prk_key, "IKM": ikm, "PRK": prk,
            "CEK": _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16],
            "NONCE": _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]}


def encrypt(plaintext: bytes, ua_public: bytes, auth: bytes, as_private: bytes | None = None,
            salt: bytes | None = None) -> bytes:
    """One aes128gcm record (RFC 8188) for one subscription. `as_private` and `salt` are fresh for
    each push; the tests pass them in to meet the vectors."""
    as_key = private_key(as_private) if as_private is not None else ec.generate_private_key(ec.SECP256R1())
    salt = salt if salt is not None else os.urandom(16)
    as_public = public_bytes(as_key)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh = as_key.exchange(ec.ECDH(), ua_key)
    k = keys(ecdh, auth, ua_public, as_public, salt)
    ct = AESGCM(k["CEK"]).encrypt(k["NONCE"], plaintext + b"\x02", None)
    header = salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + ct


def decrypt(body: bytes, ua_private: bytes, auth: bytes) -> bytes:
    """What the browser does with one push; the tests use it."""
    salt, idlen = body[:16], body[20]
    as_public, ct = body[21:21 + idlen], body[21 + idlen:]
    ua_key = private_key(ua_private)
    ecdh = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    k = keys(ecdh, auth, public_bytes(ua_key), as_public, salt)
    padded = AESGCM(k["CEK"]).decrypt(k["NONCE"], ct, None).rstrip(b"\x00")
    if not padded.endswith(b"\x02"):
        raise ValueError("no last-record delimiter")
    return padded[:-1]


def vapid_jwt(vapid_private: bytes, endpoint: str, sub: str, now: float | None = None) -> str:
    """RFC 8292 section 2: an ES256 JWT for the endpoint's origin, good for twelve hours."""
    parts = urlsplit(endpoint)
    aud = f"{parts.scheme}://{parts.netloc}"
    now = time.time() if now is None else now
    header = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64u(json.dumps({"aud": aud, "exp": int(now) + 12 * 3600, "sub": sub},
                             separators=(",", ":")).encode())
    signing = f"{header}.{claims}".encode("ascii")
    der = private_key(vapid_private).sign(signing, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f"{header}.{claims}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def vapid_verifies(public: bytes, token: str) -> dict | None:
    """The check a push service makes; the tests use it. The claims, or None."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    try:
        header, claims, sig = token.split(".")
        raw = unb64u(sig)
        if len(raw) != 64:
            return None
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
        key.verify(der, f"{header}.{claims}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
        if json.loads(unb64u(header)) != {"typ": "JWT", "alg": "ES256"}:
            return None
        return json.loads(unb64u(claims))
    except (InvalidSignature, ValueError, TypeError):
        return None


def headers(vapid_private: bytes, endpoint: str, urgency: str, sub: str, now: float | None = None,
            ttl: int = TTL) -> dict:
    """32 section 2.1, step 2."""
    token = vapid_jwt(vapid_private, endpoint, sub, now)
    return {"Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
            "TTL": str(ttl), "Urgency": "high" if urgency == "interrupt" else "normal",
            "Authorization": f"vapid t={token}, k={b64u(public_bytes(private_key(vapid_private)))}"}
