"""00, section 9: what a host does not know, it ignores. Nothing breaks."""

import pytest

from conftest import ALICE, BOB, FAKE
from htidp_host.cards import digest
from helpers import connect, invite, setup_alice, setup_bob

pytestmark = pytest.mark.anyio


async def test_unknown_fields_in_bodies(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    r = await alice.post("/u/alice/card/add-entry",
                         json={"property": "url", "value": "https://alice.example/", "colour": "blue", "x": {"y": 1}})
    assert r.status_code == 201 and "colour" not in r.json()
    r = await alice.post("/u/alice/views/v2/update", data={"entries": "e1", "_lists": "entries", "level-9": "yes"})
    assert r.status_code == 200
    inv = await invite(alice, sparkle=True)
    r = await net.client(ALICE).post(inv["url"] + "/connect",
                                     json={"side": BOB + "/c/aaaaaaaaaaaaaaaaaaaaaa", "name": "B", "keys": {"k": "v"},
                                           "future": [1, 2]})
    assert r.status_code == 201
    r = await net.client(ALICE).post(r.headers["location"] + "/changed", json={"why": "because"})
    assert r.status_code == 204


async def test_unknown_members_actions_and_properties_from_a_peer(net, alice, fake):
    await setup_alice(alice)
    inv = await invite(alice)
    side = FAKE + "/c/futurefuturefuturefut1"
    r = await net.client(BOB).post(inv["url"] + "/connect", json={"side": side, "name": "Future"})
    mine = r.headers["location"]
    fake.set("/c/futurefuturefuturefut1", 200, {
        "type": "connection", "state": "active", "name": "Future", "peer": digest(mine),
        "level": 4, "keys": {"sign": "abc"}, "inbox": {"href": FAKE + "/inbox"},
        "card": {"type": ["h-card"], "properties": {
            "name": ["Future Person"], "x-pronouns": ["they"],
            "tel": [{"type": ["h-x-labeled", "h-x-future"], "properties": {"label": ["cell"], "value": ["+15555550111"],
                                                                         "x-hours": ["9-5"]}, "value": "+15555550111"}],
            "note": [{"type": ["h-x-labeled"], "properties": {"label": ["fun"], "value": ["Hello"]}, "value": "Hello"}]}},
        "links": {"self": {"href": side}, "inbox": {"href": FAKE + "/inbox"}},
        "actions": {"call": {"href": FAKE + "/call", "fields": {"sdp": {"type": "text"}}},
                    "end": {"href": side + "/end", "fields": {"reason": {"type": "text"}}}}},
        headers={"Cache-Control": "private, max-age=600, stale-while-revalidate=5"})
    await net.tick(1)
    conn = (await alice.get("/u/alice/connections")).json()["connections"][0]
    assert conn["state"] == "active"
    props = conn["theirs"]["card"]["properties"]
    assert props["name"] == ["Future Person"]
    assert props["x-pronouns"] == ["they"]  # kept, though this host does not know it
    assert props["tel"][0]["value"] == "+15555550111"
    r = await alice.get(conn["links"]["self"]["href"], headers={"Accept": "text/html"})
    assert r.status_code == 200
    r = await alice.get(conn["links"]["self"]["href"] + "/", headers={"Accept": "text/html"})
    assert r.status_code in (200, 404)
    # The end it posts still goes to the peer's own end action.
    await alice.post(conn["actions"]["end"]["href"])
    await net.tick(0)
    assert fake.posts and fake.posts[-1][0] == "/c/futurefuturefuturefut1/end"


async def test_bad_card_and_unknown_state_from_a_peer(net, alice, fake):
    """Decision 35: the card is not stored, the rest of the side is, and nothing ends."""
    await setup_alice(alice)
    inv = await invite(alice)
    side = FAKE + "/c/badcardbadcardbadcar1"
    r = await net.client(BOB).post(inv["url"] + "/connect", json={"side": side, "name": "Odd"})
    mine = r.headers["location"]
    fake.set("/c/badcardbadcardbadcar1", 200, {
        "type": "connection", "state": "dormant", "name": "Odd Person", "peer": digest(mine),
        "card": {"type": ["h-card"], "properties": {"name": [{"weird": True}]}},
        "links": {"self": {"href": side}}, "actions": {"end": {"href": side + "/end"}}})
    await net.tick(1)
    conn = (await alice.get("/u/alice/connections")).json()["connections"][0]
    assert conn["state"] == "active"
    assert conn["theirs"]["state"] == "pending" and conn["theirs"]["name"] == "Odd Person"
    assert "card" not in conn["theirs"]


async def test_unknown_accept_types_get_html(net, alice):
    r = await alice.get("/u/alice", headers={"Accept": "application/x-future"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    r = await alice.get("/u/alice", headers={"Accept": "application/x-future, application/json;q=0.5"})
    assert r.headers["content-type"] == "application/json"


async def test_unknown_paths_are_404(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    a, _ = await connect(net, alice, bob)
    assert (await net.client(ALICE).post(a["links"]["side"]["href"] + "/call")).status_code == 404
    assert (await alice.post("/u/alice/teleport")).status_code == 404
