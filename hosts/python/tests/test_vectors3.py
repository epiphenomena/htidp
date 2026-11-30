"""Level 3 vectors that need no host: the inbox check (message.json, message-refused.json) and
Web Push (push.json)."""

from __future__ import annotations

import json

import pytest

from conftest import SPEC, check
from htidp_host import inbox, webpush
from htidp_host.keys import b64u, read_key_set, unb64u

VECTORS = SPEC / "vectors"


def load(name: str):
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


MESSAGE = load("message.json")
ALICE_DEVICES = {d["kid"] for d in read_key_set(MESSAGE["held"]["alice"]).payload["devices"]}
REFUSED = load("message-refused.json")
PUSH = load("push.json")


def answer(policy: dict, body, seen: list) -> int:
    got = inbox.check(policy, body, ALICE_DEVICES)
    if got is not None:
        return got[0]
    for old in seen:
        if old["id"] == body["id"]:
            return 202 if inbox.same_body(old, body) else 409
    return 202


@pytest.mark.parametrize("name", list(MESSAGE["posts"]))
def test_posts_taken(name):
    policy = {"keyed": True, "kinds": ["text", "file", "request"], "urgency": "interrupt"}
    assert answer(policy, MESSAGE["posts"][name], []) == 202


def test_plain_taken():
    assert answer({"keyed": False, "kinds": ["text", "request"], "urgency": "digest"}, MESSAGE["plain"], []) == 202


@pytest.mark.parametrize("case", REFUSED["host"], ids=lambda c: c["name"])
def test_host_cases(case):
    policy = {k: case[k] for k in ("keyed", "kinds", "urgency")}
    assert answer(policy, case["body"], case.get("seen", [])) == case["status"]


def test_request_fields_twice():
    body = {"id": "yCex7MpQLJO1hlc1FfqEVQ", "kind": "request", "urgency": "hold", "fields": ["tel", "tel"]}
    policy = {"keyed": False, "kinds": ["text", "request"], "urgency": "digest"}
    assert inbox.check(policy, body, set())[:2] == (422, "fields")
    body["fields"] = ["tel", "adr"]
    assert inbox.check(policy, body, set()) is None


def test_rfc8291():
    v = {k: unb64u(x) for k, x in PUSH["rfc8291"].items() if k not in ("source", "record-size")}
    body = webpush.encrypt(v["plaintext"], v["ua_public"], v["auth_secret"], v["as_private"], v["salt"])
    assert body == v["body"]
    ecdh = webpush.private_key(v["as_private"]).exchange(
        webpush.ec.ECDH(), webpush.ec.EllipticCurvePublicKey.from_encoded_point(webpush.ec.SECP256R1(), v["ua_public"]))
    assert ecdh == v["ecdh_secret"]
    k = webpush.keys(ecdh, v["auth_secret"], v["ua_public"], v["as_public"], v["salt"])
    for name in ("PRK_key", "IKM", "PRK", "CEK", "NONCE"):
        assert k[name] == v[name], name


@pytest.mark.parametrize("case", PUSH["cases"], ids=lambda c: c["name"])
def test_push_cases(case):
    body = webpush.encrypt(case["plaintext"].encode(), unb64u(case["ua-public"]), unb64u(case["auth"]),
                           unb64u(case["as-private"]), unb64u(case["salt"]))
    assert b64u(body) == case["body"]
    assert webpush.decrypt(body, unb64u(case["ua-private"]), unb64u(case["auth"])) == case["plaintext"].encode()
    h = webpush.headers(webpush.new_private(), "https://push.example/send/x", "interrupt", "mailto:a@a.example")
    for name, value in case["headers"].items():
        assert h[name] == value


def test_fresh_push_opens():
    ua = webpush.new_private()
    auth = b"0123456789abcdef"
    body = webpush.encrypt(b'{"type":"notice"}', webpush.public_bytes(webpush.private_key(ua)), auth)
    assert webpush.decrypt(body, ua, auth) == b'{"type":"notice"}'


def test_vapid():
    key = webpush.new_private()
    h = webpush.headers(key, "https://push.example:8443/send/x?y=1", "digest", "mailto:a@a.example", now=1000)
    assert h["Urgency"] == "normal"
    t, k = h["Authorization"].removeprefix("vapid ").split(", ")
    public = unb64u(k.removeprefix("k="))
    assert public == webpush.public_bytes(webpush.private_key(key)) and len(public) == 65
    claims = webpush.vapid_verifies(public, t.removeprefix("t="))
    assert claims == {"aud": "https://push.example:8443", "exp": 1000 + 12 * 3600, "sub": "mailto:a@a.example"}
    assert webpush.vapid_verifies(webpush.public_bytes(webpush.private_key(webpush.new_private())),
                                  t.removeprefix("t=")) is None
