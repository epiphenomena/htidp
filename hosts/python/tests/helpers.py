"""Steps many tests share: give Alice a card, make an invite, connect Bob to it."""

from __future__ import annotations

from conftest import ALICE, BOB


async def add(client, account: str, prop: str, value: str = "", label: str | None = None, **parts) -> dict:
    body = {"property": prop, **parts}
    if value:
        body["value"] = value
    if label:
        body["label"] = label
    r = await client.post(f"/u/{account}/card/add-entry", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def setup_alice(alice) -> dict:
    """Alice's card from spec/examples, and a view Friends (v2) with three of its entries."""
    e1 = await add(alice, "alice", "name", "Alice Example")
    e2 = await add(alice, "alice", "tel", "+15555550100", "mobile")
    e3 = await add(alice, "alice", "email", "alice@a.example")
    e4 = await add(alice, "alice", "email", "alice@work.example", "work")
    r = await alice.post("/u/alice/views/v2/update", json={"entries": [e1["id"], e2["id"], e3["id"]]})
    assert r.status_code == 200, r.text
    return {"e1": e1, "e2": e2, "e3": e3, "e4": e4}


async def setup_bob(bob) -> None:
    await add(bob, "bob", "name", "Bob Sample")
    await add(bob, "bob", "tel", "+15555550142")
    r = await bob.post("/u/bob/views/v1/update", json={"entries": ["e1", "e2"]})
    assert r.status_code == 200, r.text


async def invite(alice, view: str = "v2", **extra) -> dict:
    r = await alice.post("/u/alice/invites/create", json={"view": view, **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def connect(net, alice, bob, *, review: bool = False, tick: bool = True) -> tuple[dict, dict]:
    """Alice invites, Bob accepts. Returns (Alice's connection, Bob's connection) as owner JSON."""
    inv = await invite(alice, review=review) if review else await invite(alice)
    r = await bob.post("/u/bob/connections/accept", json={"invite": inv["url"], "view": "v1", "name": "Bob"})
    assert r.status_code == 201, r.text
    theirs = r.json()
    if tick:
        await net.tick(1)
    mine = await newest(alice, "alice")
    theirs = (await bob.get(theirs["links"]["self"]["href"])).json()
    return mine, theirs


async def refetch(client, conn: dict) -> dict:
    """The whole resource at `self`: a list holds summaries, without actions (12, section 2)."""
    r = await client.get(conn["links"]["self"]["href"])
    assert r.status_code == 200, r.text
    return r.json()


async def newest(client, account: str) -> dict:
    """The newest connection, whole: the list's first summary, then its `self`."""
    item = (await client.get(f"/u/{account}/connections")).json()["connections"][0]
    return await refetch(client, item)


__all__ = ["ALICE", "BOB", "add", "setup_alice", "setup_bob", "invite", "connect", "refetch", "newest"]
