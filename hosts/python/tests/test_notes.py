"""12-owner section 7: notes on a connection, the owner's alone; section 8: export and import."""

import pytest

from conftest import ALICE, BOB, conform, schema_ok
from helpers import connect, refetch, setup_alice, setup_bob

pytestmark = pytest.mark.anyio

NEW = "http://127.0.0.1:8104"
REPLY = "Rk3vT9qLm2Wx8Zc4Np6Hd1"


async def pair(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    return await connect(net, alice, bob)


async def test_add_update_remove(net, alice, bob):
    a, b = await pair(net, alice, bob)
    assert "notes" not in a and "add-note" in a["actions"]
    side = a["links"]["side"]["href"]
    peer = net.client(BOB)
    before = await peer.get(side)
    posts = len(net.seen)

    r = await alice.post(a["actions"]["add-note"]["href"],
                         json={"property": "email", "value": "bob@home.example", "from": REPLY})
    assert r.status_code == 201, r.text
    n1 = r.json()
    schema_ok("owner-note", n1)
    assert r.headers["location"] == n1["links"]["self"]["href"]
    assert n1["from"] == REPLY and n1["id"].startswith("n")
    r = await alice.post(a["actions"]["add-note"]["href"],
                         json={"property": "adr", "street-address": "4 Elm Street", "label": "flat"})
    assert r.status_code == 201, r.text
    n2 = r.json()
    assert n2["value"] == {"street-address": "4 Elm Street"} and "from" not in n2

    c = await conform(alice, a["links"]["self"]["href"])
    assert [n["id"] for n in c["notes"]] == [n1["id"], n2["id"]]
    await conform(alice, n1["links"]["self"]["href"])

    # Nothing the peer reads changed, and nothing was posted to Bob's host.
    after = await peer.get(side)
    assert after.headers["etag"] == before.headers["etag"] and after.text == before.text
    assert not [u for m, u in net.seen[posts:] if m == "POST" and u.startswith(BOB)]
    assert "bob@home.example" not in after.text and "Elm" not in after.text
    vcf = await peer.get(after.json()["links"]["vcard"]["href"])
    assert b"home.example" not in vcf.content
    summary = (await alice.get("/u/alice/connections")).json()["connections"][0]
    assert "notes" not in summary

    r = await alice.post(n1["actions"]["update"]["href"], json={"label": "home"})
    assert r.status_code == 200 and r.json()["label"] == "home" and r.json()["value"] == "bob@home.example"
    r = await alice.post(n1["actions"]["update"]["href"], json={"value": ""})
    assert r.status_code == 422
    r = await alice.post(n2["actions"]["update"]["href"], json={"street-address": "", "locality": "Springfield"})
    assert r.status_code == 200 and r.json()["value"] == {"locality": "Springfield"}

    r = await alice.post(n1["actions"]["remove"]["href"])
    assert r.status_code == 204
    c = await refetch(alice, a)
    assert [n["id"] for n in c["notes"]] == [n2["id"]]
    assert (await alice.get(n1["links"]["self"]["href"])).status_code == 404
    r = await alice.post(a["actions"]["add-note"]["href"], json={"property": "note", "value": "x"})
    assert r.json()["id"] not in (n1["id"], n2["id"])  # ids are never reused


async def test_html_forms(net, alice, bob):
    a, b = await pair(net, alice, bob)
    url = a["links"]["self"]["href"]
    r = await alice.post(a["actions"]["add-note"]["href"], data={"property": "tel", "value": "+15555550199"},
                         headers={"Accept": "text/html"})
    assert r.status_code == 303 and r.headers["location"] == url
    note = (await refetch(alice, a))["notes"][0]
    r = await alice.post(note["actions"]["remove"]["href"], headers={"Accept": "text/html"})
    assert r.status_code == 303 and r.headers["location"] == url


async def test_checks_and_limit(net, alice, bob):
    a, b = await pair(net, alice, bob)
    add = a["actions"]["add-note"]["href"]
    assert (await alice.post(add, json={"property": "email", "value": "nope"})).status_code == 422
    assert (await alice.post(add, json={"property": "Bad", "value": "x"})).status_code == 422
    assert (await alice.post(add, json={"property": "adr"})).status_code == 422
    assert (await alice.post(add, json={"property": "note", "value": "x", "from": "short"})).status_code == 422
    assert (await alice.post(add, json={"property": "note", "value": "x" * 1025})).status_code == 422
    for i in range(100):
        r = await alice.post(add, json={"property": "note", "value": f"n{i}"})
        assert r.status_code == 201, r.text
    r = await alice.post(add, json={"property": "note", "value": "one too many"})
    assert r.status_code == 409
    c = await refetch(alice, a)
    assert len(c["notes"]) == 100
    schema_ok("owner-connection", c)


async def test_ended_and_forwarded(net, alice, bob):
    a, b = await pair(net, alice, bob)
    await alice.post(a["actions"]["add-note"]["href"], json={"property": "note", "value": "keep"})
    r = await alice.post(a["actions"]["end"]["href"])
    ended = r.json()
    assert "add-note" in ended["actions"] and ended["notes"][0]["actions"]
    r = await alice.post(ended["actions"]["add-note"]["href"], json={"property": "note", "value": "after"})
    assert r.status_code == 201

    a2, b2 = await connect(net, alice, bob)
    await alice.post(a2["actions"]["add-note"]["href"], json={"property": "note", "value": "kept"})
    r = await alice.post(a2["actions"]["forward"]["href"], json={"side": "https://elsewhere.example/c/x"})
    fwd = r.json()
    assert "add-note" not in fwd["actions"] and fwd["notes"][0]["actions"] == {}
    assert (await alice.post(a2["actions"]["add-note"]["href"],
                             json={"property": "note", "value": "no"})).status_code == 409
    note = (await refetch(alice, a2))["notes"][0]
    assert (await alice.post(note["links"]["self"]["href"] + "/remove")).status_code == 409
    await conform(alice, fwd["links"]["self"]["href"])


async def test_export_import(net, alice, bob):
    a, b = await pair(net, alice, bob)
    await alice.post(a["actions"]["add-note"]["href"],
                     json={"property": "email", "value": "bob@home.example", "from": REPLY})
    await alice.post(a["actions"]["add-note"]["href"],
                     json={"property": "adr", "street-address": "4 Elm Street", "label": "flat"})
    data = (await alice.post("/u/alice/export")).json()
    schema_ok("export", data)
    notes = data["connections"][0]["notes"]
    assert [n["property"] for n in notes] == ["email", "adr"] and notes[0]["from"] == REPLY

    net.add(NEW, {"alice": "a4"})
    alice4 = net.client(NEW, "a4")
    r = await alice4.post("/u/alice/import", json={"data": data})
    assert r.status_code == 200, r.text
    moved = await refetch(alice4, (await alice4.get("/u/alice/connections")).json()["connections"][0])
    assert [{k: v for k, v in n.items() if k not in ("type", "links", "actions")} for n in moved["notes"]] == notes

    bad = dict(data)
    bad["connections"] = [dict(data["connections"][0], notes=[dict(notes[0], value="no at sign")])]
    net.add("http://127.0.0.1:8105", {"alice": "a5"})
    r = await net.client("http://127.0.0.1:8105", "a5").post("/u/alice/import", json={"data": bad})
    assert r.status_code == 422
    many = dict(data)
    many["connections"] = [dict(data["connections"][0],
                                notes=[dict(notes[0], id=f"x{i}") for i in range(101)])]
    r = await net.client("http://127.0.0.1:8105", "a5").post("/u/alice/import", json={"data": many})
    assert r.status_code == 422
