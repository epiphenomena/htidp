"""12-owner section 8 and 10-connect section 7: export, import, moved and forward."""

import json

import pytest

from conftest import ALICE, BOB, conform, schema_ok
from htidp_host.cards import digest
from helpers import connect, refetch, setup_alice, setup_bob

pytestmark = pytest.mark.anyio

NEW = "http://127.0.0.1:8103"


async def test_export_import_moved_forward(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    a, b = await connect(net, alice, bob)
    old_side = a["links"]["side"]["href"]

    r = await alice.post("/u/alice/export")
    assert r.status_code == 200
    data = r.json()
    schema_ok("export", data)
    assert data["connections"][0]["side"] == old_side
    assert data["connections"][0]["peer"] == b["links"]["side"]["href"]

    net.add(NEW, {"alice": "a3"})
    alice3 = net.client(NEW, "a3")
    r = await alice3.post("/u/alice/import", json={"data": data})
    assert r.status_code == 200, r.text
    imported = (await alice3.get("/u/alice/connections")).json()["connections"][0]
    new_side = imported["links"]["side"]["href"]
    assert new_side.startswith(NEW + "/c/") and imported["was"] == [old_side]
    assert imported["id"] == a["id"]
    def plain(entries):
        return [(e["id"], e["property"], e["value"], e.get("label")) for e in entries]

    assert plain((await alice3.get("/u/alice/card")).json()["entries"]) == \
        plain((await alice.get("/u/alice/card")).json()["entries"])

    # The new host tells Bob. Bob's side still names the old URL; the new host accepts that,
    # because it is one of its earlier URLs.
    await net.settle()
    b2 = await refetch(bob, b)
    assert b2["links"]["peer"]["href"] == new_side
    assert b2["theirs"]["card"]["properties"]["name"] == ["Alice Example"]
    bob_side = (await net.client(BOB).get(b["links"]["side"]["href"])).json()
    assert bob_side["peer"] == digest(new_side)
    imp = (await alice3.get(imported["links"]["self"]["href"])).json()
    assert imp["theirs"]["card"]["properties"]["name"] == ["Bob Sample"]
    assert imp["theirs"]["state"] == "active"

    # The old host forwards; the old side URL answers 308, and its actions 404.
    r = await alice.post(a["actions"]["forward"]["href"], json={"side": new_side})
    assert r.status_code == 200, r.text
    fwd = r.json()
    assert set(fwd["actions"]) == {"rename", "remove"}
    await conform(alice, fwd["links"]["self"]["href"])
    old = await net.client(ALICE).get(old_side)
    assert old.status_code == 308 and old.headers["location"] == new_side
    assert (await net.client(ALICE).post(old_side + "/end")).status_code == 404
    assert (await net.client(ALICE).get(old_side + "/card.vcf")).status_code == 404
    assert (await alice.post(a["actions"]["end"]["href"])).status_code == 409  # not shown now
    assert (await alice.post("/u/alice/export")).json()["connections"] == []

    # A change on the new host reaches Bob.
    r = await alice3.post("/u/alice/update", json={"name": "Alice Moved"})
    await alice3.post("/u/alice/card/e1/update", json={"value": "Alice M. Example"})
    await net.settle()
    assert (await refetch(bob, b))["theirs"]["card"]["properties"]["name"] == ["Alice M. Example"]

    # Removing the forwarded connection stops the 308; the old URL is unknown, not ended.
    assert (await alice.post(fwd["actions"]["remove"]["href"])).status_code == 204
    assert (await net.client(ALICE).get(old_side)).status_code == 404

    # Import into an owner who is not empty: 409.
    r = await alice3.post("/u/alice/import", json={"data": data})
    assert r.status_code == 409


async def test_old_action_url_404_follows_the_308(net, alice, bob):
    """Bob has not heard of the move yet; his end goes to the old action URL, gets 404, and he
    fetches the old side, is sent on by the 308, and posts to the new side's end."""
    await setup_alice(alice)
    await setup_bob(bob)
    a, b = await connect(net, alice, bob)
    data = (await alice.post("/u/alice/export")).json()
    net.add(NEW, {"alice": "a3"})
    alice3 = net.client(NEW, "a3")
    net.down.add("127.0.0.1:8102")
    assert (await alice3.post("/u/alice/import", json={"data": data})).status_code == 200
    await net.tick(0)  # the moved post finds Bob away
    net.down.clear()
    new = (await alice3.get("/u/alice/connections")).json()["connections"][0]
    await alice.post(a["actions"]["forward"]["href"], json={"side": new["links"]["side"]["href"]})
    assert (await bob.post(b["actions"]["end"]["href"])).status_code == 200
    await net.tick(0)
    ends = [u for m, u in net.seen if m == "POST" and u.endswith("/end")]
    assert ends[-2:] == [a["links"]["side"]["href"] + "/end", new["links"]["side"]["href"] + "/end"]
    assert (await alice3.get(new["links"]["self"]["href"])).json()["state"] == "ended"


async def test_import_from_a_form_and_bad_dumps(net, alice):
    await setup_alice(alice)
    data = (await alice.post("/u/alice/export")).json()
    net.add(NEW, {"alice": "a3"})
    alice3 = net.client(NEW, "a3")
    r = await alice3.post("/u/alice/import", json={"data": {"type": "export"}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "data"
    r = await alice3.post("/u/alice/import", data={"data": "not json"})
    assert r.status_code == 422
    r = await alice3.post("/u/alice/import", data={"data": json.dumps(data)}, headers={"Accept": "text/html"})
    assert r.status_code == 303
    views = (await alice3.get("/u/alice/views")).json()["views"]
    assert [v["name"] for v in views] == [v["name"] for v in data["views"]]


async def test_import_revokes_invites(net, alice):
    await setup_alice(alice)
    data = (await alice.post("/u/alice/export")).json()
    net.add(NEW, {"alice": "a3"})
    alice3 = net.client(NEW, "a3")
    inv = (await alice3.post("/u/alice/invites/create", json={"view": "v1"})).json()
    r = await alice3.post("/u/alice/import", json={"data": data})
    assert r.status_code == 200
    assert (await net.client(NEW).get(inv["url"])).status_code == 410
