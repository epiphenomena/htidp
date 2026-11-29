"""10-connect: invites, the handshake, review, and the check of the peer link."""

import pytest

from conftest import ALICE, BOB, FAKE, conform, vcf_ok
from htidp_host.cards import digest
from helpers import connect, invite, newest, refetch, setup_alice, setup_bob

pytestmark = pytest.mark.anyio


async def test_invite_create_and_preview(net, alice):
    await setup_alice(alice)
    inv = await invite(alice, note="Met at the Springfield bike swap.", uses=2)
    assert inv["uses-left"] == 2 and inv["view"] == "v2" and inv["review"] is False
    await conform(alice, inv["links"]["self"]["href"])

    visitor = net.client(ALICE)
    r = await visitor.get(inv["url"])
    assert r.status_code == 200
    assert r.headers["cache-control"] == "private, no-cache"
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "etag" in r.headers
    data = await conform(visitor, inv["url"])
    assert data["note"] == "Met at the Springfield bike swap."
    assert data["card"]["properties"]["name"] == ["Alice Example"]
    assert set(data["actions"]) == {"connect", "leave-card"}

    again = await visitor.get(inv["url"], headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304

    post = await visitor.post(inv["url"] + "/connect", json={})
    assert "access-control-allow-origin" not in post.headers  # GET only

    vcf = await visitor.get(data["links"]["vcard"]["href"])
    assert vcf.status_code == 200 and vcf.headers["content-type"] == "text/vcard; charset=utf-8"
    vcf_ok("invite", vcf.content, data)
    assert inv["url"].encode() not in vcf.content


async def test_dead_invites_answer_410(net, alice, bob):
    await setup_alice(alice)
    visitor = net.client(ALICE)

    assert (await visitor.get(ALICE + "/i/neverexistedneverexisted")).status_code == 404

    spent = await invite(alice)
    r = await bob.post("/u/bob/connections/accept", json={"invite": spent["url"], "view": "v1"})
    assert r.status_code == 201, r.text
    assert (await visitor.get(spent["url"])).status_code == 410
    assert (await alice.get(spent["links"]["self"]["href"])).status_code == 404
    gone = await conform(visitor, spent["url"], status=410)
    assert gone["status"] == 410

    revoked = await invite(alice)
    assert (await alice.post(revoked["actions"]["revoke"]["href"])).status_code == 204
    assert (await visitor.get(revoked["url"])).status_code == 410
    assert (await visitor.post(revoked["url"] + "/connect", json={"side": BOB + "/c/x", "name": "B"})).status_code == 410

    expiring = await invite(alice, expires=60)
    assert (await visitor.get(expiring["url"])).status_code == 200
    net.now += 61
    assert (await visitor.get(expiring["url"])).status_code == 410
    listed = (await alice.get("/u/alice/invites")).json()["invites"]
    assert listed == []

    r = await bob.post("/u/bob/connections/accept", json={"invite": revoked["url"], "view": "v1"})
    assert r.status_code == 502 and r.json()["peer-status"] == 410
    assert len((await bob.get("/u/bob/connections")).json()["connections"]) == 1  # nothing left behind


async def test_handshake_both_ways(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    a1, b1 = await connect(net, alice, bob)
    assert a1["links"]["peer"]["href"] == b1["links"]["side"]["href"]
    assert b1["links"]["peer"]["href"] == a1["links"]["side"]["href"]
    side_a = (await net.client(ALICE).get(a1["links"]["side"]["href"])).json()
    side_b = (await net.client(BOB).get(b1["links"]["side"]["href"])).json()
    assert side_a["peer"] == digest(b1["links"]["side"]["href"])
    assert side_b["peer"] == digest(a1["links"]["side"]["href"])
    assert b1["theirs"]["name"] == "Alice" and a1["theirs"]["name"] == "Bob"

    # Now Bob invites and Alice accepts.
    r = await bob.post("/u/bob/invites/create", json={"view": "v1", "note": "From Bob"})
    inv = r.json()
    r = await alice.post("/u/alice/connections/accept", json={"invite": inv["url"], "view": "v3", "name": "Alice E."})
    assert r.status_code == 201, r.text
    a2 = r.json()
    assert a2["theirs"]["note"] == "From Bob"
    assert a2["theirs"]["card"]["properties"]["name"] == ["Bob Sample"]
    await net.tick(1)
    b2 = await newest(bob, "bob")
    assert b2["theirs"]["name"] == "Alice E." and b2["state"] == "active"
    assert b2["theirs"]["card"]["properties"] == {"name": ["Alice E."]}  # v3 (Work) holds no entries
    await conform(bob, "/u/bob/connections")


async def test_connect_is_idempotent(net, alice, fake):
    await setup_alice(alice)
    inv = await invite(alice, uses=3)
    side = FAKE + "/c/bobsidebobsidebobside1"
    visitor = net.client(BOB)
    first = await visitor.post(inv["url"] + "/connect", json={"side": side, "name": "Bob", "note": "hi"})
    second = await visitor.post(inv["url"] + "/connect", json={"side": side, "name": "Bob"})
    assert first.status_code == second.status_code == 201
    assert first.headers["location"] == second.headers["location"]
    assert first.headers["location"].startswith(ALICE + "/c/")
    assert first.json()["peer"] == digest(side)
    listed = (await alice.get("/u/alice/invites")).json()["invites"]
    assert listed[0]["uses-left"] == 2
    conns = (await alice.get("/u/alice/connections")).json()["connections"]
    assert len(conns) == 1 and conns[0]["theirs"]["summary"] == "hi"  # no card yet: the note
    conn = await refetch(alice, conns[0])
    assert conn["theirs"]["note"] == "hi"

    # A repeat after the connection ended answers 410.
    await alice.post(conn["actions"]["end"]["href"])
    again = await visitor.post(inv["url"] + "/connect", json={"side": side, "name": "Bob"})
    assert again.status_code == 410


async def test_review(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    inv = await invite(alice, review=True)
    preview = (await net.client(ALICE).get(inv["url"])).json()
    assert preview["card"] == {"type": ["h-card"], "properties": {"name": ["Alice"]}}

    a, b = await connect(net, alice, bob, review=True)
    assert a["state"] == "pending" and "approve" in a["actions"]
    assert b["theirs"]["state"] == "pending" and "card" not in b["theirs"]
    side = (await net.client(ALICE).get(a["links"]["side"]["href"])).json()
    assert side["state"] == "pending" and "card" not in side and "vcard" not in side["links"]
    assert (await net.client(ALICE).get(a["links"]["side"]["href"] + "/card.vcf")).status_code == 404
    await conform(alice, a["links"]["self"]["href"])
    assert a["theirs"]["card"]["properties"]["name"] == ["Bob Sample"]  # Alice still sees Bob

    r = await alice.post(a["actions"]["approve"]["href"])
    assert r.status_code == 200 and r.json()["state"] == "active"
    await net.settle()
    b = await refetch(bob, b)
    assert b["theirs"]["state"] == "active"
    assert b["theirs"]["card"]["properties"]["name"] == ["Alice Example"]


def side_body(peer_digest=None, **extra):
    body = {"type": "connection", "state": "active", "name": "Bob",
            "card": {"type": ["h-card"], "properties": {"name": ["Bob Fake"]}},
            "links": {"self": {"href": FAKE + "/c/bobsidebobsidebobside1"}},
            "actions": {"end": {"href": FAKE + "/c/bobsidebobsidebobside1/end", "fields": {}}}}
    if peer_digest:
        body["peer"] = peer_digest
    body.update(extra)
    return body


async def start_check(net, alice, fake):
    await setup_alice(alice)
    inv = await invite(alice)
    r = await net.client(BOB).post(inv["url"] + "/connect",
                                   json={"side": FAKE + "/c/bobsidebobsidebobside1", "name": "Bob"})
    assert r.status_code == 201
    return r.headers["location"]


async def test_peer_link_absent_then_present(net, alice, fake):
    fake.set("/c/bobsidebobsidebobside1", 200, side_body())  # no peer yet
    mine = await start_check(net, alice, fake)
    await net.tick(1)
    conn = await newest(alice, "alice")
    assert conn["state"] == "active" and "card" not in conn["theirs"]
    fake.set("/c/bobsidebobsidebobside1", 200, side_body(digest(mine)))
    await net.tick(5)
    conn = await newest(alice, "alice")
    assert conn["state"] == "active"
    assert conn["theirs"]["card"]["properties"]["name"] == ["Bob Fake"]


async def test_peer_link_wrong_ends_the_connection(net, alice, fake):
    fake.set("/c/bobsidebobsidebobside1", 200, side_body(digest(ALICE + "/c/someoneelse")))
    await start_check(net, alice, fake)
    await net.tick(1)
    conn = (await alice.get("/u/alice/connections")).json()["connections"][0]
    assert conn["state"] == "ended"
    assert fake.posts == []  # nothing is posted to a side that did not name us


async def test_peer_link_never_answers(net, alice, fake):
    mine = await start_check(net, alice, fake)  # the fake answers 404 throughout
    for gap in (1, 5, 30, 120, 600):
        await net.tick(gap)
    tries = [u for m, u in net.seen if m == "GET" and u.startswith(FAKE)]
    assert len(tries) >= 5 and net.now - 1_800_000_000 <= 760  # at least 5 tries in about 10 minutes
    for _ in range(24):
        await net.tick(3600)
    conn = (await alice.get("/u/alice/connections")).json()["connections"][0]
    assert conn["state"] == "ended"
    assert (await net.client(BOB).get(mine)).status_code == 410


async def test_accept_retries_then_gives_up(net, alice, bob, fake):
    await setup_alice(alice)
    fake.set("/i/fakeinvitefakeinvite1", 200, {
        "type": "invite", "name": "Fake", "links": {"self": {"href": FAKE + "/i/fakeinvitefakeinvite1"}},
        "actions": {"connect": {"href": FAKE + "/i/fakeinvitefakeinvite1/connect", "fields": {}}}})
    fake.set("/i/fakeinvitefakeinvite1/connect", 503, b"busy")
    r = await bob.post("/u/bob/connections/accept", json={"invite": FAKE + "/i/fakeinvitefakeinvite1", "view": "v1"})
    assert r.status_code == 502 and r.json()["peer-status"] == 503
    assert len(fake.posts) == 3  # the first try and two retries
    sides = [p for p, _ in fake.posts]
    assert all(s.endswith("/connect") for s in sides)
    import json as _json
    tried = _json.loads(fake.posts[0][1])["side"]
    assert (await net.client(BOB).get(tried)).status_code == 410
    assert (await bob.get("/u/bob/connections")).json()["connections"] == []
