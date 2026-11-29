"""12, section 2: the connections and views lists hold summaries, without actions."""

from __future__ import annotations

import pytest

from conftest import ALICE, conform
from helpers import add, connect, invite, refetch, setup_alice, setup_bob
from htidp_host import cards

pytestmark = pytest.mark.anyio


async def test_list_items_carry_no_actions(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    a, _ = await connect(net, alice, bob)
    await net.client(ALICE).post((await invite(alice))["url"] + "/leave-card",
                                 json={"name": "Carol", "tel": "+1 (555) 555-0199", "email": "c@c.example"})
    conns = (await conform(alice, "/u/alice/connections"))["connections"]
    assert [c["type"] for c in conns] == ["owner-connection-summary"] * 2
    assert all(c["actions"] == {} for c in conns)
    carol, bob_c = conns
    assert carol["theirs"]["summary"] == "+1 555-555-0199 · c@c.example"
    assert bob_c["theirs"]["summary"] == "+1 555-555-0142"
    for key in ("name", "view", "also", "except", "created"):
        assert key not in bob_c
    assert "card" not in bob_c["theirs"] and "note" not in bob_c["theirs"]
    assert bob_c["links"]["side"] == a["links"]["side"] and bob_c["links"]["peer"] == a["links"]["peer"]
    whole = await refetch(alice, bob_c)
    assert whole["type"] == "owner-connection" and "share" in whole["actions"]

    views = (await conform(alice, "/u/alice/views"))["views"]
    assert all(v["type"] == "owner-view-summary" and v["actions"] == {} for v in views)
    assert "update" in (await refetch(alice, views[0]))["actions"]


async def test_list_etag_follows_the_summaries(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    await connect(net, alice, bob)
    first = await alice.get("/u/alice/connections")
    again = await alice.get("/u/alice/connections")
    assert first.headers["etag"] == again.headers["etag"]
    org = await add(bob, "bob", "org", "Bob's Bikes")
    r = await bob.post("/u/bob/views/v1/update", json={"entries": ["e1", "e2", org["id"]]})
    assert r.status_code == 200, r.text
    await net.settle()  # Bob's host posts changed; Alice's fetches
    later = await alice.get("/u/alice/connections")
    assert later.json()["connections"][0]["theirs"]["summary"] == "Bob's Bikes · +1 555-555-0142"
    assert later.headers["etag"] != first.headers["etag"]


def test_summary_line():
    def card(**props):
        return {"type": ["h-card"], "properties": props}

    assert cards.summary_line(card(name=["X"])) == ""
    assert cards.summary_line(card(name=["X"]), "met at the fair") == "met at the fair"
    assert cards.summary_line(card(url=["https://x.example/"], email=["x@x.example"])) == "x@x.example · x.example"
    labeled = {"type": ["h-x-labeled"], "properties": {"label": ["cell"], "value": ["+44 20 7946 0000"]}}
    assert cards.summary_line(card(tel=[labeled])) == "+44 20 7946 0000"
    adr = {"type": ["h-adr"], "properties": {"street-address": ["1 Main St"], "locality": ["Copán"]}}
    assert cards.summary_line(card(adr=[adr])) == "Copán"
    long = cards.summary_line(card(org=["é" * 200]))
    assert len(long) == 120 and long.endswith("…")
    assert cards.photo_of(card(photo=[{"value": "https://p.example/a.jpg", "alt": "me"}])) == "https://p.example/a.jpg"
    assert cards.photo_of(card(photo=["http://p.example/a.jpg"])) is None
