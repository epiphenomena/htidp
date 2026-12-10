"""10-connect sections 5 to 8, and 11-card: reading the card, changed, end, moved, leave-card."""

import pytest

from conftest import ALICE, BOB, FAKE, conform, vcf_ok
from htidp_host.cards import digest
from helpers import add, connect, invite, newest, refetch, setup_alice, setup_bob

pytestmark = pytest.mark.anyio


async def pair(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    return await connect(net, alice, bob)


async def test_card_through_view_also_except(net, alice, bob):
    entries = await setup_alice(alice)
    await setup_bob(bob)
    a, b = await connect(net, alice, bob)
    props = b["theirs"]["card"]["properties"]
    assert props["name"] == ["Alice Example"]
    assert props["email"] == ["alice@a.example"]
    assert len(props["tel"]) == 1

    r = await alice.post(a["actions"]["share"]["href"],
                         json={"also": [entries["e4"]["id"]], "except": [entries["e2"]["id"]]})
    assert r.status_code == 200, r.text
    await net.settle()
    props = (await refetch(bob, b))["theirs"]["card"]["properties"]
    assert "tel" not in props
    assert len(props["email"]) == 2

    side = await conform(net.client(ALICE), a["links"]["side"]["href"])
    assert side["card"]["properties"] == props
    vcf = await net.client(ALICE).get(side["links"]["vcard"]["href"])
    vcf_ok("side", vcf.content, side)


async def test_added_entry_reaches_peer_after_changed(net, alice, bob):
    a, b = await pair(net, alice, bob)
    e = await add(alice, "alice", "url", "https://alice.example/")
    r = await alice.post("/u/alice/views/v2/update", json={"entries": ["e1", "e2", "e3", e["id"]]})
    assert r.status_code == 200
    await net.tick(0)  # the `changed` post
    posts = [u for m, u in net.seen if m == "POST" and u.endswith("/changed")]
    assert posts and posts[-1].startswith(BOB)
    await net.tick(1)  # Bob's fetch, within 60 seconds of the notice
    props = (await refetch(bob, b))["theirs"]["card"]["properties"]
    assert props["url"] == ["https://alice.example/"]


async def test_etag_and_304(net, alice, bob):
    a, b = await pair(net, alice, bob)
    visitor = net.client(ALICE)
    side = a["links"]["side"]["href"]
    r = await visitor.get(side)
    assert r.headers["cache-control"] == "private, max-age=3600"
    tag = r.headers["etag"]
    again = await visitor.get(side, headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.content == b""
    html = await visitor.get(side, headers={"Accept": "text/html", "If-None-Match": tag})
    assert html.status_code == 200  # each form has its own tag

    # Bob's own refetch sends the tag he holds and gets 304.
    before = len(net.seen)
    r = await bob.post(b["actions"]["refresh"]["href"])
    assert r.status_code in (200, 303)
    # The inbox is fetched again even on a 304: its fields follow keys the side does not show.
    gets = [s for s in net.seen[before:] if s[0] == "GET"]
    assert gets == [("GET", side), ("GET", side + "/inbox")]
    b2 = await refetch(bob, b)
    assert b2["theirs"]["card"] == b["theirs"]["card"]
    row = net.host(BOB).connection("bob", b["id"])
    assert row["peer_etag"] == tag  # Bob held the tag and sent it; a 304 kept it

    # The 201 that answers connect carries the side's own headers.
    await setup_alice_extra(net, alice)


async def setup_alice_extra(net, alice):
    inv = await invite(alice)
    r = await net.client(BOB).post(inv["url"] + "/connect", json={"side": BOB + "/c/zzzzzzzzzzzzzzzzzzzzzz", "name": "Z"})
    assert r.status_code == 201
    assert r.headers["cache-control"] == "private, max-age=3600"
    got = await net.client(ALICE).get(r.headers["location"])
    assert got.headers["etag"] == r.headers["etag"]


@pytest.mark.parametrize("who", ["alice", "bob"])
async def test_end_from_each_side(net, alice, bob, who):
    a, b = await pair(net, alice, bob)
    ender, other = (alice, bob) if who == "alice" else (bob, alice)
    mine, theirs = (a, b) if who == "alice" else (b, a)
    r = await ender.post(mine["actions"]["end"]["href"])
    assert r.status_code == 200 and r.json()["state"] == "ended"
    await net.tick(0)
    t = await refetch(other, theirs)
    assert t["state"] == "ended" and t["theirs"]["state"] == "ended"
    assert set(t["actions"]) == {"rename", "add-note", "remove"}
    base = ALICE if who == "alice" else BOB
    assert (await net.client(base).get(mine["links"]["side"]["href"])).status_code == 410
    assert (await net.client(base).get(mine["links"]["side"]["href"] + "/card.vcf")).status_code == 410


async def test_peer_never_told_finds_410(net, alice, bob):
    a, b = await pair(net, alice, bob)
    net.down.add("127.0.0.1:8102")  # Bob's host is away
    await alice.post(a["actions"]["end"]["href"])
    await net.tick(0)
    await net.tick(600)  # the end post fails twice
    net.down.clear()
    assert (await refetch(bob, b))["state"] == "active"  # Bob has not heard
    net.down.add("127.0.0.1:8102")
    await net.tick(3000)  # the third try fails too; Bob's own fetch at max-age finds 410
    net.down.clear()
    assert not [u for m, u in net.seen if m == "POST" and u.startswith(BOB + "/c/")]
    t = await refetch(bob, b)
    assert t["state"] == "ended" and t["theirs"]["state"] == "ended"


async def test_moved_accepted_when_new_side_links_back(net, alice, bob, fake):
    a, b = await pair(net, alice, bob)
    new_side = FAKE + "/c/alicenewsidealicenew1"
    fake.set("/c/alicenewsidealicenew1", 200, {
        "type": "connection", "state": "active", "name": "Alice",
        "peer": digest(b["links"]["side"]["href"]),
        "card": {"type": ["h-card"], "properties": {"name": ["Alice Moved"]}},
        "links": {"self": {"href": new_side}}, "actions": {}})
    moved = b["links"]["side"]["href"] + "/moved"
    r = await net.client(ALICE).post(moved, json={"side": new_side})
    assert r.status_code == 204, r.text
    t = await refetch(bob, b)
    assert t["links"]["peer"]["href"] == new_side
    assert t["theirs"]["card"]["properties"]["name"] == ["Alice Moved"]
    r = await net.client(ALICE).post(moved, data={"side": new_side})
    assert r.status_code == 204  # the same move again, as a form, is a no-op
    r = await net.client(ALICE, accept="text/html").post(moved, data={"side": new_side})
    assert r.status_code == 303


async def test_moved_refused_when_new_side_does_not_link_back(net, alice, bob, fake):
    a, b = await pair(net, alice, bob)
    fake.set("/c/strangersidestranger1", 200, {
        "type": "connection", "state": "active", "name": "Mallory", "peer": digest(BOB + "/c/other"),
        "links": {"self": {"href": FAKE + "/c/strangersidestranger1"}}, "actions": {}})
    r = await net.client(ALICE).post(b["links"]["side"]["href"] + "/moved",
                                     json={"side": FAKE + "/c/strangersidestranger1"})
    assert r.status_code == 409
    r = await net.client(ALICE).post(b["links"]["side"]["href"] + "/moved",
                                     json={"side": FAKE + "/c/nothingherenothing1"})
    assert r.status_code == 409
    assert (await refetch(bob, b))["links"]["peer"]["href"] == a["links"]["side"]["href"]


async def test_leave_card_is_one_sided(net, alice):
    await setup_alice(alice)
    inv = await invite(alice)
    visitor = net.client(ALICE)
    r = await visitor.post(inv["url"] + "/leave-card",
                           json={"name": "Carol", "tel": "+15555550199", "note": "From the swap"})
    assert r.status_code == 201, r.text
    side = r.headers["location"]
    data = r.json()
    assert data["type"] == "connection" and "peer" not in data
    assert data["card"]["properties"]["name"] == ["Alice Example"]
    c = await newest(alice, "alice")
    assert c["one-sided"] is True and "peer" not in c["links"]
    assert c["theirs"]["card"]["properties"] == {"name": ["Carol"], "tel": ["+15555550199"]}
    assert "refresh" not in c["actions"]
    await conform(alice, c["links"]["self"]["href"])
    await conform(visitor, side)
    r = await alice.post(c["actions"]["end"]["href"])
    assert r.status_code == 200
    await net.tick(0)
    assert (await visitor.get(side)).status_code == 410
    assert [m for m, u in net.seen if m == "POST" and "/end" in u and u != c["actions"]["end"]["href"]] == []


async def test_leave_card_with_review_is_pending(net, alice):
    await setup_alice(alice)
    inv = await invite(alice, review=True)
    r = await net.client(ALICE).post(inv["url"] + "/leave-card", data={"name": "Dan"})
    assert r.status_code == 201
    c = await newest(alice, "alice")
    assert c["state"] == "pending" and "approve" in c["actions"]
