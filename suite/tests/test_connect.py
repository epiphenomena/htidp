"""10 §3 to §4 and §8: the handshake across the pair, sides, the first check, visitors."""

from __future__ import annotations

import json
import secrets
import time

import pytest

from harness import flows, spec
from harness.client import JSON

FIRST_CHECK = 10  # 10 §3 step 5: the first try SHOULD come within 10 seconds


def _invite(alice, tag, *, entries=None, **fields):
    if entries is None:
        entries = [flows.add_entry(alice, "email", f"{tag}@a.example")["id"]]
    view = flows.make_view(alice, tag[:40], entries)
    return flows.make_invite(alice, view["id"], **fields), view


def _connect(visitor, invite_url, side_url, name="Fake Bob", expect="created", **more):
    """Post connect as a peer host would, from the invite. Returns (outcome, Alice's side URL)."""
    invite = visitor.get(invite_url)
    out = visitor.act(invite, "connect", {"side": side_url, "name": name, **more}, expect=expect)
    return out, out.location


# -- accept, both cards, the digests ------------------------------------------------------------

def test_accept_and_both_cards(alice, bob, visitor, request):
    p = flows.connect_pair(alice, bob, request.node.name)
    a, b = p.fresh().a, p.b
    assert b["state"] == "active" and a["state"] == "active"
    assert b["one-sided"] is False and a["one-sided"] is False
    assert b.link("peer") == a.link("side") and a.link("peer") == b.link("side")
    assert b["theirs"]["note"] == f"note {request.node.name}", "theirs.note is the invite's note (12 §7)"
    assert b["theirs"]["state"] == "active"
    assert a["theirs"]["note"] == f"Bob says {request.node.name}"
    assert a["theirs"]["name"] == b["name"]
    assert b["theirs"]["name"] == a["name"]

    a_side = visitor.get(a.link("side"))  # Alice's side, as Bob's host sees it
    b_side = visitor.get(b.link("side"))
    assert a_side.type == b_side.type == "connection"
    assert flows.plain(a_side["card"]["properties"]["tel"]) == [p.entries["tel"]["value"]]
    assert a_side["card"]["properties"]["note"] == [p.entries["note"]["value"]]
    assert "email" in b_side["card"]["properties"]
    assert a_side.has("changed") and a_side.has("moved") and a_side.has("end")

    # 10 §4.2: each side shows the digest of its peer's URL, and never the URL.
    assert a_side["peer"] == spec.digest(b.link("side"))
    assert b_side["peer"] == spec.digest(a.link("side"))
    for side, other in ((a_side, b.link("side")), (b_side, a.link("side"))):
        for accept in (JSON, "text/html"):
            r = visitor.request("GET", side.url, accept=accept)
            assert other not in r.text, f"{side.url} shows its peer's URL (10 §4.2)"

    # Bob's copy of Alice's card, and Alice's of Bob's, once each host has fetched.
    flows.poll(lambda: alice.refetch(a)["theirs"].get("card"), 15, what="Alice's copy of Bob's card")
    assert bob.refetch(b)["theirs"]["card"] == a_side["card"]


def test_first_check_within_10s(alice, visitor, fake, request):
    inv, _ = _invite(alice, request.node.name)
    side = fake.side(name="Checked")
    out, a_side = _connect(visitor, inv["url"], side.url)
    t0 = time.monotonic()
    side.peer = spec.digest(a_side)
    flows.poll(lambda: fake.requests_to(side, "GET"), 15, what="Alice's host fetching the new side")
    first = fake.requests_to(side, "GET")[0]
    took = first.at - t0
    assert took <= FIRST_CHECK + 1, f"the first check came after {took:.1f} s (10 §3 step 5, SHOULD within 10 s)"
    assert "application/json" in first.headers.get("Accept", "")
    assert not any(k.lower() in ("cookie", "authorization") for k in first.headers)


def test_connect_answer(alice, visitor, fake, request):
    """10 §3 step 3: 201, Location of Alice's side, the side as body; HTML 303 to the side."""
    inv, _ = _invite(alice, request.node.name)
    side = fake.side()
    out, a_side = _connect(visitor, inv["url"], side.url, note="hello")
    got = visitor.get(a_side)
    assert got.type == "connection" and got["state"] == "active"
    assert got["peer"] == spec.digest(side.url), "the peer member is shown from the first moment"
    assert got["name"] == inv["name"]
    if visitor.run == "json":
        assert out.res.self_url == a_side


def test_must_ignore_from_peer(alice, visitor, fake, request):
    """00 §8: a side with unknown members, links and actions is read all the same; its card is
    untrusted text (11 §8)."""
    inv, _ = _invite(alice, request.node.name)
    nasty = "<script>alert(1)</script> & co"
    side = fake.side(name=nasty, card={"type": ["h-card"], "properties": {"name": [nasty], "x-shoe": ["44"]}},
                     extra={"https://suite.example/member": {"deep": [1, 2]}, "zzz": 3},
                     extra_actions={"https://suite.example/act": {"href": "https://elsewhere.example/a", "fields": {}}})
    out, a_side = _connect(visitor, inv["url"], side.url, name="Odd")
    side.peer = spec.digest(a_side)
    conn = flows.poll(lambda: flows.find_connection(alice, side=a_side), 5, what="the connection")
    conn = flows.poll(lambda: (lambda c: c if c["theirs"].get("card") else None)(alice.get(conn.self_url)),
                      15, what="Alice's host storing the fake card")
    assert conn["state"] == "active"
    assert conn["theirs"]["card"]["properties"]["name"] == [nasty]
    r = alice.request("GET", conn.self_url, accept="text/html")
    assert "<script>alert(1)</script>" not in r.text, "a peer's card must be escaped in a page (11 §8)"


def test_check_finds_other_digest(alice, visitor, fake, request):
    """10 §3 step 5: a different peer digest ends the connection at once."""
    inv, _ = _invite(alice, request.node.name)
    side = fake.side(peer=spec.digest("https://elsewhere.example/c/" + "x" * 22))
    name = f"Fake {secrets.token_hex(4)}"
    out, a_side = _connect(visitor, inv["url"], side.url, name=name)
    flows.poll(lambda: visitor.request("GET", a_side).status_code == 410, 15,
               what="Alice's side ending after a wrong digest")
    # An ended connection has no side link (12 §7), so it is found by the name it came with.
    ended = [c for c in flows.connections(alice).items("connections")
             if c["theirs"].get("name") == name and c["state"] == "ended"]
    assert ended, "the connection is listed as ended"


def test_check_finds_410(alice, visitor, fake, request):
    inv, _ = _invite(alice, request.node.name)
    side = fake.side()
    side.status = 410
    out, a_side = _connect(visitor, inv["url"], side.url)
    flows.poll(lambda: visitor.request("GET", a_side).status_code == 410, 15,
               what="Alice's side ending when Bob's answers 410")


def test_check_without_peer_tries_again(alice, visitor, fake, request):
    inv, _ = _invite(alice, request.node.name)
    side = fake.side()
    out, a_side = _connect(visitor, inv["url"], side.url)
    flows.poll(lambda: fake.requests_to(side, "GET"), 15, what="the first check")
    assert visitor.request("GET", a_side).status_code == 200, "no peer yet is not a failure (10 §3 step 5)"


# -- review --------------------------------------------------------------------------------------

def test_review_pending_then_approve(alice, bob, visitor, request):
    p = flows.connect_pair(alice, bob, request.node.name, review=True)
    a, b = p.fresh().a, p.b
    assert a["state"] == "pending" and a.has("approve")
    pending = visitor.get(a.link("side"))
    assert pending["state"] == "pending" and "card" not in pending.data
    assert "vcard" not in pending["links"], "a pending side has no vcard link (11 §7)"
    r = visitor.request("GET", a.link("side"), accept="text/vcard")
    assert not r.headers.get("content-type", "").startswith("text/vcard"), "a pending side has no vCard form"
    b = flows.poll(lambda: (lambda x: x if x["theirs"].get("state") == "pending" else None)(bob.refetch(b)),
                   15, what="Bob's host seeing pending")
    assert "card" not in b["theirs"]
    assert a["theirs"]["note"].startswith("Bob says"), "Alice sees Bob's note before she decides"

    alice.act(a, "approve")
    a = alice.refetch(a)
    assert a["state"] == "active" and not a.has("approve")
    active = visitor.get(a.link("side"))
    assert active["state"] == "active" and "card" in active.data
    # Alice's host posts changed; Bob's host SHOULD fetch within 60 s.
    flows.poll(lambda: bob.refetch(b)["theirs"].get("state") == "active", 65,
               what="Bob's host seeing the approval")
    assert bob.refetch(b)["theirs"]["card"] == active["card"]


# -- connect: repeats, spent, ended, bad fields ------------------------------------------------

def test_connect_idempotent(alice, visitor, fake, request):
    inv, _ = _invite(alice, request.node.name, uses=3)
    side = fake.side()
    out1, loc1 = _connect(visitor, inv["url"], side.url, name="First")
    out2, loc2 = _connect(visitor, inv["url"], side.url, name="Second name ignored")
    assert loc1 == loc2, "a repeat connect answers the same Location (10 §3 step 6)"
    if visitor.run == "json":
        assert out2.status == 201 and out2.res.data["name"] == out1.res.data["name"]
    item = alice.get(inv.self_url)
    assert item["uses-left"] == 2, f"a repeat must not spend a use; uses-left is {item['uses-left']}"
    conns = [c for c in flows.connections(alice).items("connections") if c.link("side") == loc1]
    assert len(conns) == 1 and conns[0]["theirs"]["name"] == "First"


def test_spent_invite(alice, visitor, fake, request):
    inv, _ = _invite(alice, request.node.name)  # one use
    page = visitor.get(inv["url"])
    s1, s2 = fake.side(), fake.side()
    out, loc = _connect(visitor, inv["url"], s1.url)
    visitor.get(inv["url"], expect=410)
    alice.get(inv.self_url, expect=404)
    visitor.post(page.action("connect"), {"side": s2.url, "name": "Too late"}, expect=410)
    # A repeat still works on a spent invite.
    out2 = visitor.post(page.action("connect"), {"side": s1.url, "name": "Again"},
                        expect="created")
    assert out2.location == loc


def test_repeat_after_end_is_410(alice, visitor, fake, request):
    inv, _ = _invite(alice, request.node.name, uses=2)
    page = visitor.get(inv["url"])
    side = fake.side()
    out, loc = _connect(visitor, inv["url"], side.url)
    side.peer = spec.digest(loc)
    conn = flows.poll(lambda: flows.find_connection(alice, side=loc), 5, what="the connection")
    alice.act(alice.get(conn.self_url), "end")
    visitor.post(page.action("connect"), {"side": side.url, "name": "Back"}, expect=410)


@pytest.mark.parametrize("fields", [
    {"name": "No side"},
    {"side": "not a url", "name": "Bad"},
    {"side": "ftp://127.0.0.1/c/abc", "name": "Bad"},
    {"side": "http://example.com/c/aaaaaaaaaaaaaaaaaaaaaa", "name": "http but not loopback"},
    {"side": "http://10.0.0.1/c/aaaaaaaaaaaaaaaaaaaaaa", "name": "private"},
    {"side": "SIDE", "name": "x" * 81},
    {"side": "SIDE", "name": ""},
    {"side": "SIDE", "name": "ok", "note": "x" * 241},
    {"side": "SIDE#frag", "name": "fragment"},
], ids=["no-side", "not-url", "ftp", "plain-http", "private", "long-name", "empty-name", "long-note", "fragment"])
def test_connect_422(alice, visitor, fake, request, fields):
    inv, _ = _invite(alice, request.node.name)
    page = visitor.get(inv["url"])
    action = page.action("connect")
    if "side" in fields:
        fields = {**fields, "side": fields["side"].replace("SIDE", fake.side().url)}
    if visitor.run == "html" and "side" not in fields:
        # A browser cannot leave a field out of the form it holds; send the body as the test words it.
        visitor.post_raw(action.href, b"name=No+side", "application/x-www-form-urlencoded", expect=422)
    else:
        visitor.post(action, fields, expect=422)
    assert alice.get(inv.self_url)["uses-left"] == 1, "a refused connect must not spend a use"


def test_connect_unreadable_bodies(alice, visitor, request):
    inv, _ = _invite(alice, request.node.name)
    href = visitor.get(inv["url"]).action("connect").href
    visitor.post_raw(href, b"{", JSON, expect=400)
    visitor.post_raw(href, b"x", "text/plain", expect=415)
    visitor.post_raw(href, json.dumps({"side": "x" * 70000}).encode(), JSON, expect=413)


# -- accept failures (12 §7) --------------------------------------------------------------------

def test_accept_failures(alice, bob, visitor, request):
    inv, _ = _invite(alice, request.node.name)
    view = flows.views(bob).items("views")[0]["id"]
    cs = flows.connections(bob)
    before = len(cs.items("connections"))
    bob.act(cs, "accept", {"invite": "ftp://a.example/i/x", "view": view}, expect=422)
    bob.act(cs, "accept", {"invite": "http://10.1.2.3/i/aaaaaaaaaaaaaaaaaaaaaa", "view": view}, expect=422)
    bob.act(cs, "accept", {"invite": inv["url"], "view": "no-such-view"}, expect=422)
    alice.act(alice.get(inv.self_url), "revoke", expect="none" if alice.run == "json" else "changed")
    out = bob.act(flows.connections(bob), "accept", {"invite": inv["url"], "view": view}, expect=502)
    assert out.problem.get("peer-status") == 410, f"a dead invite gives peer-status 410: {out.problem.data}"
    assert len(flows.connections(bob).items("connections")) == before, "a failed accept lists no connection"


def test_accept_twice_makes_two(alice, bob, request):
    inv, _ = _invite(alice, request.node.name, uses=2)
    view = flows.views(bob).items("views")[0]["id"]
    c1 = flows.accept(bob, inv["url"], view)
    c2 = flows.accept(bob, inv["url"], view)
    assert c1["id"] != c2["id"] and c1.link("side") != c2.link("side")
    alice.get(inv.self_url, expect=404)  # spent: it leaves the owner's list (12 §6)


# -- visitors (10 §8) ---------------------------------------------------------------------------

def test_leave_card(alice, visitor, request):
    tel = flows.add_entry(alice, "tel", "+15555550177")
    inv, view = _invite(alice, request.node.name, entries=[tel["id"]], uses=2)
    page = visitor.get(inv["url"])
    out = visitor.act(page, "leave-card", {"name": "Vera Visitor", "tel": "+15555550188",
                                            "email": "vera@v.example", "note": "from the swap"},
                      expect="created")
    side = visitor.get(out.location)
    assert side["state"] == "active" and "peer" not in side.data
    assert sorted(side["actions"]) == ["end"], f"a visitor's side has only end: {sorted(side['actions'])}"
    assert side["card"]["properties"]["tel"] == ["+15555550177"]
    assert alice.get(inv.self_url)["uses-left"] == 1

    conn = flows.poll(lambda: flows.find_connection(alice, side=out.location), 5, what="the one-sided contact")
    conn = alice.get(conn.self_url)
    assert conn["one-sided"] is True and conn["state"] == "active"
    assert not conn.has("refresh") and conn.link("peer") is None
    props = conn["theirs"]["card"]["properties"]
    assert props["name"] == ["Vera Visitor"] and props["tel"] == ["+15555550188"]
    assert props["email"] == ["vera@v.example"]
    assert conn["theirs"]["note"] == "from the swap" and "state" not in conn["theirs"]

    # The visitor's page stays current (10 §8).
    e = flows.add_entry(alice, "email", "later@a.example")
    alice.act(alice.get(view.url), "update", {"entries": [tel["id"], e["id"]]})
    assert visitor.get(out.location)["card"]["properties"]["email"] == ["later@a.example"]

    # Not idempotent: a second one makes a second contact.
    out2 = visitor.act(page, "leave-card", {"name": "Vera Visitor"}, expect="created")
    assert out2.location != out.location


def test_leave_card_with_card(alice, visitor, request):
    inv, _ = _invite(alice, request.node.name)
    page = visitor.get(inv["url"])
    card = {"type": ["h-card"], "properties": {"email": ["w@v.example"], "org": ["Wide Co"]}}
    out = visitor.act(page, "leave-card", {"name": "Wendy", "card": card, "tel": "+15555550199"},
                      expect="created")
    conn = alice.get(flows.poll(lambda: flows.find_connection(alice, side=out.location), 5, what="contact").self_url)
    props = conn["theirs"]["card"]["properties"]
    assert props.get("name") == ["Wendy"], "the host adds name when the card has none (10 §8)"
    assert props.get("org") == ["Wide Co"] and "tel" not in props, "tel is ignored when card is given"


def test_leave_card_review(alice, visitor, request):
    inv, _ = _invite(alice, request.node.name, review=True)
    out = visitor.act(visitor.get(inv["url"]), "leave-card", {"name": "Rex"}, expect="created")
    side = visitor.get(out.location)
    assert side["state"] == "pending" and "card" not in side.data
    conn = alice.get(flows.poll(lambda: flows.find_connection(alice, side=out.location), 5, what="contact").self_url)
    assert conn["state"] == "pending"
    alice.act(conn, "approve")
    side = visitor.get(out.location)
    assert side["state"] == "active" and "card" in side.data


@pytest.mark.parametrize("fields", [{"name": ""}, {"name": "x" * 81}, {"name": "E", "email": "no-at"},
                                    {"name": "T", "tel": "1" * 33}, {"name": "N", "note": "x" * 241}],
                         ids=["no-name", "long-name", "bad-email", "long-tel", "long-note"])
def test_leave_card_422(alice, visitor, request, fields):
    inv, _ = _invite(alice, request.node.name)
    visitor.act(visitor.get(inv["url"]), "leave-card", fields, expect=422)
    assert alice.get(inv.self_url)["uses-left"] == 1
