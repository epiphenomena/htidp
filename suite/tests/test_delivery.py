"""32: push subscriptions, a push to a stand-in push service (decrypted, VAPID checked), urgency,
digest times, the event stream. Skips on a host without level 3 (no pushes or events link)."""

from __future__ import annotations

import json
import threading
import time

import httpx
import pytest

from harness import flows
from harness import messages as M
from harness.client import JSON


@pytest.fixture
def hop(people):
    return people.visitor("json")


def _fields(outcome) -> list:
    return [e.get("field") for e in (outcome.problem.get("errors") or [])]


def _pushes(alice):
    return alice.get(M.owner_link(alice, "pushes"))


def _clear(alice):
    for p in _pushes(alice).items("pushes"):
        alice.act(alice.get(p.self_url), "remove", expect="none")


def test_subscriptions(alice, fake):
    """32 §1: add, the checks, replace by endpoint, remove."""
    _clear(alice)
    pushes = _pushes(alice)
    assert pushes.type == "owner-pushes" and len(M.check.b64u_decode(pushes["vapid"])) == 65
    dev = M.Device(fake.push_endpoint())
    for bad, field in ((dict(dev.fields("x"), endpoint="ftp://push.example/1"), "endpoint"),
                       (dict(dev.fields("x"), p256dh="B" + "A" * 86), "p256dh"),
                       (dict(dev.fields("x"), auth="AAAA"), "auth")):
        out = alice.act(pushes, "add", bad, expect=422)
        assert field in _fields(out), f"{field}: {_fields(out)}"
    alice.act(pushes, "add", dev.fields("Suite phone"), expect="created")
    pushes = alice.refetch(pushes)
    assert [p["name"] for p in pushes["pushes"]] == ["Suite phone"]
    assert "p256dh" not in pushes["pushes"][0] and "auth" not in pushes["pushes"][0], "keys are not shown again"
    alice.act(pushes, "add", dev.fields("Renamed"), expect="created")
    pushes = alice.refetch(pushes)
    assert [p["name"] for p in pushes["pushes"]] == ["Renamed"], "the same endpoint replaces the subscription"
    one = alice.get(pushes.items("pushes")[0].self_url)
    assert one.type == "owner-push" and one["endpoint"] == dev.endpoint
    alice.act(one, "remove", expect="none")
    assert alice.refetch(pushes)["pushes"] == []


def test_twenty_subscriptions(alice, fake):
    """32 §1: at most 20; the 21st is 409."""
    _clear(alice)
    pushes = _pushes(alice)
    for i in range(20):
        alice.act(pushes, "add", M.Device(fake.push_endpoint()).fields(f"Device {i}"), expect="created")
    alice.act(pushes, "add", M.Device(fake.push_endpoint()).fields("One more"), expect=409)
    assert len(alice.refetch(pushes)["pushes"]) == 20
    _clear(alice)


def test_push_by_urgency(alice, hop, fake, request):
    """32 §2: interrupt pushes at once, encrypted to the browser (RFC 8291) and signed with VAPID
    (RFC 8292); hold and digest push nothing at once."""
    _clear(alice)
    pushes = _pushes(alice)
    fc = M.fake_contact(alice, hop, fake, request.node.name)
    inbox = M.inbox_of(hop, fc.a_side)
    alice.act(alice.refetch(fc.conn), "policy", {"may-send": True, "urgency": "interrupt"})
    dev = M.Device(fake.push_endpoint())
    alice.act(pushes, "add", dev.fields("Suite phone"), expect="created")
    conn_id = alice.refetch(fc.conn)["id"]

    loud = M.plain("ring", urgency="interrupt")
    assert M.post_inbox(hop, inbox, loud).status == 202
    flows.poll(lambda: fake.pushes_to(dev.endpoint), 15, what="a push for an interrupt message")
    push = fake.pushes_to(dev.endpoint)[0]
    notice = dev.open(push.body)
    m = M.wait_message(alice, fc.conn, loud["id"])
    assert notice["type"] == "notice" and notice["urgency"] == "interrupt"
    assert notice["connection"] == conn_id and notice["seq"] == m["seq"]
    assert fc.a_side not in json.dumps(notice), "a notice never holds the side's URL (32 §2)"
    errs = M.vapid_errors(push.headers, dev.endpoint, pushes["vapid"])
    assert not errs, "; ".join(errs)
    assert {k.lower(): v for k, v in push.headers.items()}.get("urgency") == "high"

    for urgency in ("hold", "digest"):
        assert M.post_inbox(hop, inbox, M.plain(urgency, urgency=urgency)).status == 202
    time.sleep(3)
    assert len(fake.pushes_to(dev.endpoint)) == 1, "hold and digest messages push nothing at once"
    _clear(alice)


def test_digest_times(alice):
    """32 §3: the owner's digest times and zone, and the 422s."""
    owner = alice.owner()
    if not owner.has("digest"):
        pytest.skip(f"{alice.base}: the owner shows no digest action (a level 1 or 2 host)")
    assert owner["digest-times"] and owner["zone"]
    alice.act(owner, "digest", {"digest-times": ["07:00", "19:00"], "zone": "America/Chicago"})
    owner = alice.owner()
    assert owner["digest-times"] == ["07:00", "19:00"] and owner["zone"] == "America/Chicago"
    out = alice.act(owner, "digest", {"digest-times": ["01:00", "02:00", "03:00", "04:00", "05:00"]}, expect=422)
    assert "digest-times" in _fields(out)
    out = alice.act(owner, "digest", {"zone": "Mars/Olympus_Mons"}, expect=422)
    assert "zone" in _fields(out)


def test_event_stream(alice, hop, fake, request):
    """32 §4: with Accept text/event-stream, a notice comes as an event while the stream is open."""
    events = M.owner_link(alice, "events")
    fc = M.fake_contact(alice, hop, fake, request.node.name)
    inbox = M.inbox_of(hop, fc.a_side)
    conn_id = alice.refetch(fc.conn)["id"]

    headers = {"Accept": "text/event-stream"}
    if alice.run == "json":
        headers["Authorization"] = f"Bearer {alice.token}"
    got: dict = {"lines": []}
    opened = threading.Event()

    def read():
        cookies = alice.http.cookies
        with httpx.Client(timeout=40, cookies=cookies) as h:
            with h.stream("GET", events, headers=headers) as r:
                got["status"], got["type"] = r.status_code, r.headers.get("content-type", "")
                opened.set()
                for line in r.iter_lines():
                    got["lines"].append(line)
                    if line.startswith("data:"):
                        n = json.loads(line[5:])
                        if n.get("connection") == conn_id:
                            got["notice"] = n
                            return

    t = threading.Thread(target=read, daemon=True)
    t.start()
    assert opened.wait(10), "the event stream did not answer"
    assert got["status"] == 200 and got["type"].startswith("text/event-stream")
    time.sleep(0.5)
    body = M.plain("for the stream", urgency="hold")
    assert M.post_inbox(hop, inbox, body).status == 202
    t.join(30)
    assert "notice" in got, f"no notice on the stream; read {got['lines'][:10]}"
    n = got["notice"]
    assert n["type"] == "notice" and n["connection"] == conn_id and n["urgency"] == "hold"
    assert "event: notice" in got["lines"]

    t0 = time.monotonic()
    r = alice.request("GET", events, accept=JSON, check=False)
    assert r.status_code < 500 and time.monotonic() - t0 < 10
