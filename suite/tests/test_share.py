"""12 §5 and §7 `share`, 10 §5: what a peer sees, and how a change reaches it."""

from __future__ import annotations

from harness import flows

PROPAGATE = 65  # 10 §5.1: the receiver SHOULD fetch within 60 s of `changed`


def _their_card(bob, b):
    return bob.refetch(b)["theirs"].get("card") or {"properties": {}}


def test_view_change_reaches_peer(pair, alice, bob, visitor):
    """An entry added to the view shows on Alice's side at once, and in Bob's copy after the
    `changed` Alice's host posts, without Bob asking for a refresh."""
    side_before = visitor.request("GET", pair.a_side, accept="application/json")
    e = flows.add_entry(alice, "url", "https://alice.example/")
    view = alice.get(pair.view.url)
    alice.act(view, "update", {"entries": view["entries"] + [e["id"]]})
    side = visitor.request("GET", pair.a_side, accept="application/json")
    assert side.json()["card"]["properties"]["url"] == ["https://alice.example/"], "the side changes at once"
    assert side.headers["etag"] != side_before.headers["etag"], "the side's ETag changes with its card"
    flows.poll(lambda: _their_card(bob, pair.b)["properties"].get("url") == ["https://alice.example/"],
               PROPAGATE, every=0.5, what="Bob's copy showing the new entry after changed")


def test_entry_update_and_remove_reach_side(pair, alice, visitor):
    tel = pair.entries["tel"]
    alice.act(alice.get(tel.url), "update", {"value": "+15555550999"})
    assert flows.plain(visitor.get(pair.a_side)["card"]["properties"]["tel"]) == ["+15555550999"]
    alice.act(alice.get(tel.url), "remove", expect="none" if alice.run == "json" else "changed")
    assert "tel" not in visitor.get(pair.a_side)["card"]["properties"]


def test_also_and_except(pair, alice, bob, visitor):
    extra = flows.add_entry(alice, "org", "Alice Co")
    tel, note = pair.entries["tel"], pair.entries["note"]
    a = pair.fresh().a
    assert a["also"] == [] and a["except"] == []
    alice.act(a, "share", {"also": [extra["id"]], "except": [tel["id"]]})
    a = alice.refetch(a)
    assert a["also"] == [extra["id"]] and a["except"] == [tel["id"]]
    props = visitor.get(pair.a_side)["card"]["properties"]
    assert props.get("org") == ["Alice Co"] and "tel" not in props and props.get("note")
    bob.act(bob.refetch(pair.b), "refresh")
    assert bob.refetch(pair.b)["theirs"]["card"]["properties"].get("org") == ["Alice Co"]

    # except wins over also
    alice.act(a, "share", {"also": [extra["id"], tel["id"]]})
    a = alice.refetch(a)
    assert a["except"] == [tel["id"]], "a list left out stays as it was"
    assert "tel" not in visitor.get(pair.a_side)["card"]["properties"]

    # Unticking every box (HTML) or sending [] (JSON) empties both lists.
    alice.act(a, "share", {"also": [], "except": []})
    a = alice.refetch(a)
    assert a["also"] == [] and a["except"] == []
    props = visitor.get(pair.a_side)["card"]["properties"]
    assert "org" not in props and props.get("tel")

    alice.act(a, "share", {"also": ["no-such-entry"]}, expect=422)
    alice.act(a, "share", {"view": "no-such-view"}, expect=422)


def test_share_view(pair, alice, visitor):
    other_entry = flows.add_entry(alice, "nickname", "Other view entry")
    other = flows.make_view(alice, "Other view", [other_entry["id"]])
    a = pair.fresh().a
    alice.act(a, "share", {"view": other["id"]})
    a = alice.refetch(a)
    assert a["view"] == other["id"]
    props = visitor.get(pair.a_side)["card"]["properties"]
    assert props.get("nickname") == ["Other view entry"] and "tel" not in props
    alice.act(a, "share", {"view": ""})  # empty is the same as left out
    assert alice.refetch(a)["view"] == other["id"]


def test_card_order_and_name(pair, alice, visitor):
    """11 §6: the card is in the owner's card order, and has the side's name when it has no name."""
    card = visitor.get(pair.a_side)["card"]
    assert card["properties"]["name"] == [visitor.get(pair.a_side)["name"]]
    keys = [k for k in card["properties"] if k != "name"]
    order = [e["property"] for e in flows.card(alice).items("entries")
             if e["id"] in (pair.entries["tel"]["id"], pair.entries["note"]["id"])]
    assert keys == list(dict.fromkeys(order)), f"card order {keys}, owner's order {order}"


def test_petname_stays_private(pair, alice, visitor):
    a = pair.fresh().a
    alice.act(a, "rename", {"petname": "Bobby the Builder"})
    a = alice.refetch(a)
    assert a["petname"] == "Bobby the Builder"
    for accept in ("application/json", "text/html"):
        assert "Bobby the Builder" not in visitor.request("GET", pair.a_side, accept=accept).text
    alice.act(a, "rename", {"petname": ""})
    assert "petname" not in alice.refetch(a).data
    alice.act(alice.refetch(a), "rename", {"petname": "x" * 81}, expect=422)


def test_side_304(pair, visitor):
    for accept in ("application/json", "text/html"):
        r = visitor.request("GET", pair.a_side, accept=accept)
        tag = r.headers["etag"]
        assert "max-age" in r.headers.get("cache-control", ""), "a side SHOULD send max-age (00 §12)"
        r2 = visitor.request("GET", pair.a_side, accept=accept, headers={"If-None-Match": tag})
        assert r2.status_code == 304 and r2.content == b""
    j = visitor.request("GET", pair.a_side, accept="application/json").headers["etag"]
    h = visitor.request("GET", pair.a_side, accept="text/html").headers["etag"]
    assert j != h
    r = visitor.request("GET", pair.a_side, accept="text/html", headers={"If-None-Match": j})
    assert r.status_code == 200, "the JSON form's tag must not match the HTML form"


def test_refresh(pair, bob):
    b = pair.fresh().b
    bob.act(b, "refresh")
    b2 = bob.refetch(b)
    assert b2["theirs"]["fetched"] >= b["theirs"].get("fetched", "")


def test_changed_from_peer(pair, alice, visitor):
    """10 §5.1: `changed` posted to a side answers 204, or 303 to the side in HTML."""
    side = visitor.get(pair.b_side)
    out = visitor.act(side, "changed", expect="none")
    if visitor.run == "html":
        assert out.location == pair.b_side
