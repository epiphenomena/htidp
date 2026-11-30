"""40 and 41 section 5: the policy's `signal`, a sealed call between two hosts, the inbox's refusals,
a reply without a policy entry, the 60-second lane of signals, the relay servers, and a level 4
host beside a level 3 one. Each test skips on a host whose owner shows no ice-servers link.

The order and timeout test moves the host's clock (decision 220), so it runs last in the file: the
hosts sign requests to each other, and a clock moved far would put them out of each other's 300 s."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime

import pytest

from harness import flows, keyed
from harness import keys as K
from harness import messages as M
from harness.client import JSON

TURN = M.CALL["turn"]
STUN_URLS = TURN["ice-servers"][0]["urls"]
TURN_URLS = TURN["ice-servers"][1]["urls"]
SECRET = "htidp suite: turn shared secret"
RELAY = {"HTIDP_STUN_URLS": " ".join(STUN_URLS), "HTIDP_TURN_URLS": " ".join(TURN_URLS),
         "HTIDP_TURN_SECRET": SECRET}

# A level 4 fake peer's inbox: sealed, and every kind and urgency.
CALL_INBOX = M.SEALED_INBOX | {
    "kind": {"type": "text", "required": True,
             "options": [{"value": v, "label": v.title()} for v in ("text", "signal", "reply", "retract")]},
    "urgency": {"type": "text", "required": True,
                "options": [{"value": v, "label": v.title()} for v in ("interrupt", "digest", "hold")]},
}


@pytest.fixture
def hop(people):
    """A peer host's requests: JSON in both runs."""
    return people.visitor("json")


@pytest.fixture(scope="module")
def relay_host(pair_kinds, hosts):
    """A host of Alice's kind with a STUN server and a TURN shared secret set."""
    h = hosts.start(pair_kinds[0], "R", env=RELAY)
    yield h
    h.stop()


def _fields(outcome) -> list:
    return [e.get("field") for e in (outcome.problem.get("errors") or [])]


def _options(fields: dict, name: str) -> list:
    return [o["value"] for o in (fields.get(name) or {}).get("options") or []]


def _both4(p: flows.Pair) -> None:
    M.level4(p.alice)
    M.level4(p.bob)


def _keyed_pair(p: flows.Pair):
    a_o, b_o = keyed.keyed(p.alice), keyed.keyed(p.bob)
    keyed.wait_theirs_keys(p.alice, p.a, lambda k: k.get("jws") == b_o.jws, what="Alice's host holding Bob's key set")
    keyed.wait_theirs_keys(p.bob, p.b, lambda k: k.get("jws") == a_o.jws, what="Bob's host holding Alice's key set")
    # A host that comes to hold the peer's key set changes its inbox to sealed, but its side does
    # not change and the peer is not told; a peer that read the inbox just before holds it plain
    # until its next fetch. `refresh` (12 §7) reads both again, as an owner would.
    p.alice.act(p.alice.refetch(p.a), "refresh")
    p.bob.act(p.bob.refetch(p.b), "refresh")
    return a_o, b_o


def _send_with(c, conn, kind: str, what: str):
    """The conversation, once its send is sealed and offers `kind`."""
    def ready():
        page = M.conversation(c, conn)
        if not page.has("send"):
            return None
        fields = page.action("send").fields
        return page if "sealed" in fields and kind in _options(fields, "kind") else None
    return flows.poll(ready, 20, what=what)


def _delivered(c, conn, id_: str, what: str) -> dict:
    return M.wait_message(c, conn, id_, lambda m: m.get("delivery") == "delivered", timeout=30, what=what)


# -- policy ---------------------------------------------------------------------------------------

def test_policy(pair, hop):
    """40 section 5: `signal` is a kind the policy may list and a new view does not; the inbox
    offers `signal` only when listed on a keyed connection, and `reply` on every keyed one."""
    p = pair
    _both4(p)
    a = p.alice.refetch(p.a)
    assert "signal" not in a["kinds"], "a new view's policy does not list signal"
    assert "signal" in _options(a.action("policy").fields, "kinds"), "signal is a kind the policy may list"
    p.alice.act(a, "policy", {"may-send": True, "kinds": ["text", "signal"], "urgency": "interrupt"})
    assert set(p.alice.refetch(p.a)["kinds"]) == {"text", "signal"}

    inbox = M.inbox_of(hop, p.a_side)

    def kinds() -> list:
        r = hop.request("GET", inbox, accept=JSON)
        assert r.status_code == 200
        return _options(r.json()["actions"]["send"]["fields"], "kind")

    if keyed.theirs_keys(p.alice, p.a) is None:  # the first run of the file: no one keyed yet
        got = kinds()
        assert "signal" not in got and "reply" not in got, f"an unkeyed inbox offers no signal or reply: {got}"
    _keyed_pair(p)
    got = kinds()
    assert "signal" in got and "reply" in got, f"a keyed inbox listing signal: {got}"
    p.alice.act(p.alice.refetch(p.a), "policy", {"kinds": ["text"]})
    got = kinds()
    assert "signal" not in got and "reply" in got, f"keyed, signal not listed: {got}"


# -- between two real hosts -----------------------------------------------------------------------

def test_call_between_hosts(pair, fake):
    """40 sections 3 to 7: an offer, an answer and a hangup, sealed, in order in both conversations;
    the offer's push names its kind and goes with TTL 60; the hangup at hold pushes nothing."""
    p = pair
    _both4(p)
    a_o, b_o = _keyed_pair(p)
    for c, conn in ((p.alice, p.a), (p.bob, p.b)):
        c.act(c.refetch(conn), "policy", {"may-send": True, "kinds": ["text", "signal"], "urgency": "interrupt"})
    pushes = p.bob.get(M.owner_link(p.bob, "pushes"))
    dev = M.Device(fake.push_endpoint())
    p.bob.act(pushes, "add", dev.fields("Suite phone"), expect="created")

    call = M.mid()
    offer = M.signal(a_o.person, b_o.person, "offer", call=call)
    answer = M.signal(b_o.person, a_o.person, "answer", call=call)
    hangup = M.signal(a_o.person, b_o.person, "hangup", "hold", call=call)

    M.send(p.alice, _send_with(p.alice, p.a, "signal", "Alice's send offering signal"), offer)
    _delivered(p.alice, p.a, offer["id"], "the offer delivered")
    flows.poll(lambda: fake.pushes_to(dev.endpoint), 15, what="a push for the offer")
    push = fake.pushes_to(dev.endpoint)[0]
    notice = dev.open(push.body)
    assert notice["type"] == "notice" and notice["kind"] == "signal" and notice["urgency"] == "interrupt"
    errs = M.vapid_errors(push.headers, dev.endpoint, pushes["vapid"], ttl="60")
    assert not errs, "; ".join(errs)

    M.send(p.bob, _send_with(p.bob, p.b, "signal", "Bob's send offering signal"), answer)
    _delivered(p.bob, p.b, answer["id"], "the answer delivered")
    M.send(p.alice, M.conversation(p.alice, p.a), hangup)
    _delivered(p.alice, p.a, hangup["id"], "the hangup delivered")

    ids = [offer["id"], answer["id"], hangup["id"]]
    for c, conn, o in ((p.alice, p.a, a_o), (p.bob, p.b, b_o)):
        for id_ in ids:
            M.wait_message(c, conn, id_, what=f"{id_} in {c.account}'s conversation")
        got = [m for m in M.conversation(c, conn)["messages"] if m["id"] in ids]
        assert [m["id"] for m in got] == ids, "the three in order"
        assert all(m["kind"] == "signal" and "text" not in m for m in got)
        steps = []
        for m in got:
            payload = M.open_sealed(m["sealed"], o.person)
            M.check.read_signal(payload)
            steps.append(payload["step"])
        assert steps == ["offer", "answer", "hangup"]
    time.sleep(2)
    assert len(fake.pushes_to(dev.endpoint)) == 1, "the hangup at hold pushes nothing"
    p.bob.act(p.bob.get(p.bob.refetch(pushes).items("pushes")[0].self_url), "remove", expect="none")


def test_reply_without_policy(pair):
    """41 section 5: a reply goes on a keyed connection whose policy does not name it."""
    p = pair
    _both4(p)
    a_o, b_o = _keyed_pair(p)
    assert "reply" not in p.bob.refetch(p.b)["kinds"]
    r = M.reply(a_o.person, b_o.person, M.mid())
    M.send(p.alice, _send_with(p.alice, p.a, "reply", "Alice's send offering reply"), r)
    _delivered(p.alice, p.a, r["id"], "the reply delivered")
    m = M.wait_message(p.bob, p.b, r["id"], what="the reply in Bob's conversation")
    assert m["kind"] == "reply" and m["direction"] == "in"
    assert M.open_sealed(m["sealed"], b_o.person)["properties"] == {"tel": ["+15555550100"]}


# -- a fake peer posting to Alice's inbox ---------------------------------------------------------

def _case_body(case: dict, sender: K.Person, receiver: K.Person) -> dict:
    """The case's post, made anew for this host's people: sealed when the vector's is."""
    body = case["body"]
    if "sealed" not in body:
        return dict(body, id=M.mid())
    if body["kind"] == "reply":
        return M.reply(sender, receiver, M.mid(), body["urgency"])
    step = "hangup" if case["name"] == "hangup" else "offer"
    return M.signal(sender, receiver, step, body["urgency"])


def test_inbox_cases(alice, hop, fake, request):
    """40 section 5 and call-refused.json: each host case, in its order, taken or refused."""
    M.level4(alice)
    owner = keyed.keyed(alice)
    for case in M.CALL_REFUSED["host"]:
        fc = M.fake_contact(alice, hop, fake, f"{case['name']} {request.node.name}", keyed_=case["keyed"],
                            inbox=CALL_INBOX if case["keyed"] else None)
        if case["keyed"]:
            keyed.wait_theirs_keys(alice, fc.conn, lambda k: True, what="Alice's host holding the fake's key set")
        alice.act(alice.refetch(fc.conn), "policy",
                  {"may-send": True, "kinds": case["kinds"], "urgency": case["urgency"]})
        inbox = M.inbox_of(hop, fc.a_side)
        body = _case_body(case, fc.person or K.Person(), owner.person)
        out = M.post_inbox(hop, inbox, body, host=fc.host, expect="any")
        assert out.status == case["status"], f"{case['name']}: {out.status}, not {case['status']} ({case['note']})"
        if case["status"] == 202:
            m = M.wait_message(alice, fc.conn, body["id"], what=f"{case['name']} in the conversation")
            assert m["kind"] == body["kind"] and m["sealed"] == body["sealed"]
        elif case["name"] != "plain":
            assert "kind" in _fields(out), f"{case['name']}: refused naming {_fields(out)}, not kind"


# -- the relay servers ----------------------------------------------------------------------------

def _epoch(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp())


def test_ice_servers_none(alice):
    """40 section 9: with no relay set, an empty list and no expires, never cached."""
    url = M.level4(alice)
    got = alice.get(url)
    assert got.type == "owner-ice-servers"
    assert got["ice-servers"] == [] and "expires" not in got
    r = alice.request("GET", url, accept=JSON)
    assert r.headers.get("cache-control") == "no-store"


def test_ice_servers_secret(alice, people, run, request):
    """40 section 9: a STUN server, and a TURN credential by the shared secret (draft-uberti):
    username `expiry:id`, credential base64 HMAC-SHA1 of it under the secret, for 86,400 s."""
    M.level4(alice)
    c = people.owner(request.getfixturevalue("relay_host"), "alice", run)
    url = M.level4(c)
    before = time.time()
    got = c.get(url)  # read in both forms; they must agree
    r = c.request("GET", url, accept=JSON)
    assert r.headers.get("cache-control") == "no-store"
    data = r.json()
    assert got["ice-servers"] == data["ice-servers"], "JSON and HTML show the same list"
    servers = data["ice-servers"]
    assert servers[0] == {"urls": STUN_URLS}
    turn = servers[1]
    assert turn["urls"] == TURN_URLS and len(servers) == 2
    expiry, ident = turn["username"].split(":", 1)
    assert re.fullmatch(r"[A-Za-z0-9_-]{6,}", ident) and "alice" not in ident, ident
    assert int(expiry) == _epoch(data["expires"])
    assert before + 86400 - 120 <= int(expiry) <= time.time() + 86400 + 120
    mac = hmac.new(SECRET.encode(), turn["username"].encode(), hashlib.sha1).digest()
    assert turn["credential"] == base64.b64encode(mac).decode()
    assert c.request("GET", url, accept=JSON).json()["ice-servers"][1]["username"].endswith(":" + ident), \
        "the id is kept for the account"


# -- a level 4 host and a level 3 one -------------------------------------------------------------

def test_must_ignore_across_levels(pair, alice, bob):
    """40 section 11: a level 4 host and a level 3 peer, both keyed, still send texts each way;
    the level 4 side offers no signal or reply to a peer whose inbox does not list them."""
    p = pair
    a4 = alice.owner().link("ice-servers") is not None
    b4 = bob.owner().link("ice-servers") is not None
    if a4 == b4:
        pytest.skip("both hosts are at the same level; this is for a level 4 host with a level 3 peer")
    M.level3(alice)
    M.level3(bob)
    _keyed_pair(p)
    four, conn4, three, conn3 = (alice, p.a, bob, p.b) if a4 else (bob, p.b, alice, p.a)
    four.act(four.refetch(conn4), "policy", {"may-send": True, "kinds": ["text", "signal"], "urgency": "interrupt"})
    three.act(three.refetch(conn3), "policy", {"may-send": True, "kinds": ["text"], "urgency": "digest"})

    page3 = _send_with(three, conn3, "text", "the level 3 side's sealed send")
    post = M.sealed(keyed.keyed(three).person, keyed.keyed(four).person)
    M.send(three, page3, post)
    _delivered(three, conn3, post["id"], "the level 3 side's text delivered")

    page4 = _send_with(four, conn4, "text", "the level 4 side's sealed send")
    got = _options(page4.action("send").fields, "kind")
    assert "signal" not in got and "reply" not in got, f"a level 3 peer's inbox lists neither: {got}"
    back = M.sealed(keyed.keyed(four).person, keyed.keyed(three).person)
    M.send(four, page4, back)
    _delivered(four, conn4, back["id"], "the level 4 side's text delivered")


# -- the signal lane, by the dev clock (last: it moves the clock) ---------------------------------

def test_signal_order_and_timeout(alice, hop, fake, request):
    """40 section 6: a connection's signals go one at a time in seq order; one is tried at 0, 5,
    15 and 35 seconds, and at 60 is failed with reason timeout."""
    M.level4(alice)
    owner = keyed.keyed(alice)
    fc = M.fake_contact(alice, hop, fake, request.node.name, keyed_=True, inbox=CALL_INBOX)
    keyed.wait_theirs_keys(alice, fc.conn, lambda k: True, what="Alice's host holding the fake's key set")
    page = _send_with(alice, fc.conn, "signal", "Alice's send offering signal")

    def posts() -> list:
        return [json.loads(s.body)["id"] for s in fake.requests_to(fc.side, "POST", "/inbox")]

    # Order: the first is refused once and tried again after 5 s; the second waits for it.
    fc.side.inbox_answers[:] = [503]
    s1, s2 = M.signal(owner.person, fc.person), M.signal(owner.person, fc.person)
    M.send(alice, page, s1)
    M.send(alice, M.conversation(alice, fc.conn), s2)
    _delivered(alice, fc.conn, s2["id"], "the second signal delivered")
    assert posts() == [s1["id"], s1["id"], s2["id"]]

    # Time: the dev clock stands in for the minute.
    fc.side.inbox_answers[:] = [503] * 10
    s3 = M.signal(owner.person, fc.person)
    M.send(alice, M.conversation(alice, fc.conn), s3)
    flows.poll(lambda: posts().count(s3["id"]) == 1, 10, what="the first try")
    for step, tries in ((5, 2), (10, 3), (20, 4)):
        M.advance(alice, step)
        flows.poll(lambda: posts().count(s3["id"]) == tries, 10, what=f"try {tries}")
    M.advance(alice, 25)
    m = M.wait_message(alice, fc.conn, s3["id"], lambda m: m.get("delivery") == "failed", timeout=10,
                       what="the signal failed at 60 s")
    assert m["reason"] == "timeout"
    time.sleep(2)
    assert posts().count(s3["id"]) == 4, "no try after the timeout"
