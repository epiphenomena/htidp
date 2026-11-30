"""Level 4 vectors that need no host: the inbox check of call.json and call-refused.json, the
relay credential of call.json `turn`, and Cloudflare's answer read with port 53 left out."""

from __future__ import annotations

import json

import pytest

from conftest import SPEC, check
from htidp_host import calls, inbox
from htidp_host.keys import read_key_set

VECTORS = SPEC / "vectors"


def load(name: str):
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


CALL = load("call.json")
REFUSED = load("call-refused.json")
DEVICES = {name: {d["kid"] for d in read_key_set(ks).payload["devices"]} for name, ks in CALL["held"].items()}


def answer(policy: dict, body, devices: set) -> int:
    got = inbox.check_inbox(policy, body, devices)
    return 202 if got is None else got[0]


@pytest.mark.parametrize("name", list(CALL["posts"]))
def test_posts_taken(name):
    policy = {"keyed": True, "kinds": ["text", "signal"], "urgency": "interrupt"}
    assert answer(policy, CALL["posts"][name], DEVICES[CALL["posted-to"][name]]) == 202


@pytest.mark.parametrize("case", REFUSED["host"], ids=lambda c: c["name"])
def test_host_cases(case):
    body = case["body"]
    to = next((CALL["posted-to"][n] for n, post in CALL["posts"].items() if post.get("sealed") == body.get("sealed")),
              "alice")
    policy = {k: case[k] for k in ("keyed", "kinds", "urgency")}
    assert answer(policy, body, DEVICES[to]) == case["status"]
    # The spec's own reader says the same.
    assert check.inbox_answer_4(policy, body, case.get("seen", []), DEVICES[to]) == case["status"]


def test_refusal_names_kind():
    body = dict(CALL["posts"]["offer"])
    got = inbox.check_inbox({"keyed": False, "kinds": ["text", "signal"], "urgency": "interrupt"}, body, set())
    assert got[:2] == (422, "kind")
    got = inbox.check_inbox({"keyed": True, "kinds": ["text"], "urgency": "interrupt"}, body, DEVICES["bob"])
    assert got[:2] == (422, "kind")


def test_id_before_kind():
    """Step 1, the id, comes before the changed step 2 (the suite's level 3 inbox test)."""
    body = {"id": "short", "kind": "signal", "urgency": "digest", "text": "x"}
    got = inbox.check_inbox({"keyed": False, "kinds": ["text"], "urgency": "digest"}, body, set())
    assert got[:2] == (422, "id")


def test_send_fields():
    """40 section 5: signal only when listed and keyed; reply on every keyed connection."""
    def kinds(policy, keyed):
        return [o["value"] for o in inbox.send_fields(policy, keyed)["kind"]["options"]]

    listed = {"may-send": True, "kinds": ["text", "signal"], "urgency": "interrupt"}
    assert kinds(listed, True) == ["text", "signal", "reply", "retract"]
    assert kinds(listed, False) == ["text", "retract"]
    assert kinds(inbox.DEFAULT_POLICY, True) == ["text", "reply", "retract"]
    assert "signal" not in inbox.DEFAULT_POLICY["kinds"]
    # The sender reads them back: a reply is offered, so a reply may be sent.
    back = inbox.policy_of_fields(inbox.send_fields(listed, True))
    assert back["kinds"] == ["text", "signal", "reply"] and back["keyed"]


def test_turn_credential():
    t = CALL["turn"]
    username, credential, expires = calls.turn_credential(t["secret"], t["id"], t["now-unix"], t["ttl"])
    assert username == t["username"]
    assert credential == t["credential"]
    assert expires == check.seconds(t["expires"]) == t["now-unix"] + t["ttl"]
    assert calls.TURN_TTL == t["ttl"] == CALL["caps"]["turn-ttl"]


def test_turn_id():
    for _ in range(20):
        ident = calls.new_turn_id()
        assert 1 <= len(ident) <= 64 and all(ch.isalnum() or ch in "-_" for ch in ident)


@pytest.mark.parametrize("url,port", [
    ("stun:stun.cloudflare.com:3478", 3478), ("turn:turn.cloudflare.com:53?transport=udp", 53),
    ("turns:turn.cloudflare.com:443?transport=tcp", 443), ("stun:stun.example", None),
    ("turn:[2001:db8::1]:53?transport=udp", 53), ("turn:[2001:db8::1]?transport=udp", None)])
def test_port_of(url, port):
    assert calls.port_of(url) == port


def test_cloudflare_answer():
    got = calls.from_cloudflare({"iceServers": [
        {"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:53"]},
        {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turn:turn.cloudflare.com:53?transport=udp",
                  "turns:turn.cloudflare.com:443?transport=tcp", "https://example.com/"],
         "username": "u1", "credential": "c1"},
        {"urls": ["turn:turn.cloudflare.com:53?transport=tcp"], "username": "u2", "credential": "c2"}]})
    assert got == [{"urls": ["stun:stun.cloudflare.com:3478"]},
                   {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:443?transport=tcp"],
                    "username": "u1", "credential": "c1"}]
    # The older answer, one object with a string.
    assert calls.from_cloudflare({"iceServers": {"urls": "stun:stun.cloudflare.com:3478"}}) == \
        [{"urls": ["stun:stun.cloudflare.com:3478"]}]
    assert calls.from_cloudflare({"error": "no"}) == []
