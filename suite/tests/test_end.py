"""10 §6 and 12 §7 `end` and `remove`: either side ends it, and every URL of the side is 410."""

from __future__ import annotations

import pytest

from harness import flows

TELL = 15  # the end is posted to the peer at once; allow for the host's worker


def _ended_everywhere(visitor, side_res, owner_conn):
    visitor.get(side_res.url, expect=410)
    for name, action in side_res["actions"].items():
        r = visitor.request("POST", action["href"], content=b"", headers={"Content-Type": "application/json"})
        assert r.status_code == 410, f"POST {name} on an ended side answered {r.status_code} (10 §4.3)"
    if "vcard" in side_res["links"]:
        r = visitor.request("GET", side_res["links"]["vcard"]["href"])
        assert r.status_code == 410, f"the vcard URL of an ended side answered {r.status_code} (11 §7)"
    r = visitor.request("HEAD", side_res.url)
    assert r.status_code == 410


@pytest.mark.parametrize("who", ["alice", "bob"])
def test_end(alice, bob, visitor, who, request):
    p = flows.connect_pair(alice, bob, request.node.name)
    flows.wait_checked(alice, p.a)
    p.fresh()
    a_side, b_side = visitor.get(p.a_side), visitor.get(p.b_side)
    ender, ender_conn, other, other_conn = (alice, p.a, bob, p.b) if who == "alice" else (bob, p.b, alice, p.a)
    out = ender.act(ender_conn, "end")
    mine = ender.refetch(ender_conn)
    assert mine["state"] == "ended"
    if ender.run == "json":
        assert out.res["state"] == "ended"
    assert mine.link("side") is None and mine.link("peer") is None
    assert sorted(mine["actions"]) == ["add-note", "remove", "rename"], sorted(mine["actions"])
    _ended_everywhere(visitor, a_side if who == "alice" else b_side, mine)

    theirs = flows.poll(lambda: (lambda c: c if c["state"] == "ended" else None)(other.refetch(other_conn)),
                        TELL, what="the other host ending its side after end")
    assert theirs["theirs"].get("state") in (None, "ended")
    _ended_everywhere(visitor, b_side if who == "alice" else a_side, theirs)

    # Actions no longer shown get 409.
    for name in ("share", "approve", "refresh", "end"):
        href = ender_conn["actions"].get(name, {}).get("href")
        if href:
            r = ender.request("POST", href, content=b"{}", headers={"Content-Type": "application/json"},
                              accept="application/json")
            assert r.status_code == 409, f"{name} on an ended connection answered {r.status_code}"

    ender.act(mine, "remove", expect="none" if ender.run == "json" else "changed")
    ender.get(mine.url, expect=404)
    assert ender_conn["id"] not in [c["id"] for c in flows.connections(ender).items("connections")]


def test_remove_only_when_ended(pair, alice):
    a = pair.fresh().a
    assert not a.has("remove")
    href = None
    ended = alice.act(a, "end")
    href = alice.refetch(a).action("remove").href
    assert href


def test_ended_listed_until_removed(pair, alice):
    a = pair.fresh().a
    alice.act(a, "end")
    listed = [c for c in flows.connections(alice).items("connections") if c["id"] == a["id"]]
    assert listed and listed[0]["state"] == "ended"
    assert listed[0]["theirs"]["name"] == a["theirs"]["name"], "ended keeps what it last held of theirs"
