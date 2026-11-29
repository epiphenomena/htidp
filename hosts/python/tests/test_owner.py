"""12-owner, and 00 sections 5 and 6: every action through JSON and through a form, and HTML 303s."""

import json
from urllib.parse import urlencode

import pytest

from conftest import ALICE, BOB, FAKE, conform
from helpers import setup_alice, setup_bob

pytestmark = pytest.mark.anyio

MODES = ["json", "form", "html"]


async def send(client, href: str, mode: str, fields: dict | None = None, lists: tuple = ()):
    """POST fields as JSON, or as a form the way a browser sends the host's own page."""
    fields = fields or {}
    if mode == "json":
        return await client.post(href, json=fields, headers={"Accept": "application/json"})
    pairs = [("_lists", name) for name in lists]
    for k, v in fields.items():
        if isinstance(v, list):
            pairs += [(k, item) for item in v]
        elif isinstance(v, bool):
            if v:
                pairs.append((k, "true"))
        elif isinstance(v, (dict, list)):
            pairs.append((k, json.dumps(v)))
        else:
            pairs.append((k, str(v)))
    accept = "text/html" if mode == "html" else "application/json"
    return await client.post(href, content=urlencode(pairs).encode(), headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": accept})


def ok(r, mode: str, status: int, where: str | None = None):
    if mode == "html" and status < 400:
        assert r.status_code == 303, (r.status_code, r.text[:300])
        if where:
            assert r.headers["location"] == where
    else:
        assert r.status_code == status, (r.status_code, r.text[:300])
    return r


async def get(client, url):
    r = await client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.json()


@pytest.mark.parametrize("mode", MODES)
async def test_every_owner_action(net, alice, bob, mode):
    u = "/u/alice"
    owner = await get(alice, u)
    ok(await send(alice, owner["actions"]["update"]["href"], mode, {"name": "Alice E."}), mode, 200, ALICE + u)
    assert (await get(alice, u))["name"] == "Alice E."

    card = await get(alice, u + "/card")
    ok(await send(alice, card["actions"]["add-entry"]["href"], mode,
                  {"property": "name", "value": "Alice Example"}), mode, 201, ALICE + u + "/card")
    ok(await send(alice, card["actions"]["add-entry"]["href"], mode,
                  {"property": "adr", "label": "home", "locality": "Springfield", "country-name": "USA"}), mode, 201)
    ok(await send(alice, card["actions"]["add-entry"]["href"], mode,
                  {"property": "tel", "value": "+15555550100"}), mode, 201)
    entries = (await get(alice, u + "/card"))["entries"]
    assert [e["property"] for e in entries] == ["name", "adr", "tel"]
    assert entries[1]["value"] == {"locality": "Springfield", "country-name": "USA"}
    e1, e2, e3 = (e["id"] for e in entries)

    ok(await send(alice, entries[2]["actions"]["update"]["href"], mode,
                  {"value": "+15555550101", "label": "mobile"}), mode, 200)
    assert (await get(alice, entries[2]["links"]["self"]["href"]))["label"] == "mobile"

    views = await get(alice, u + "/views")
    ok(await send(alice, views["actions"]["create"]["href"], mode, {"name": "Family", "entries": [e1, e3]},
                  lists=("entries",)), mode, 201)
    views = await get(alice, u + "/views")
    fam = [v for v in views["views"] if v["name"] == "Family"][0]
    assert fam["entries"] == [e1, e3] and fam["actions"] == {}
    fam = await get(alice, fam["links"]["self"]["href"])  # the actions are at self (12, section 2)
    ok(await send(alice, fam["actions"]["update"]["href"], mode, {"entries": [e1, e2]}, lists=("entries",)),
       mode, 200)
    assert (await get(alice, fam["links"]["self"]["href"]))["entries"] == [e1, e2]

    invites = await get(alice, u + "/invites")
    ok(await send(alice, invites["actions"]["create"]["href"], mode,
                  {"view": fam["id"], "note": "Hello", "review": True, "uses": 3, "expires": 3600}), mode, 201)
    inv = (await get(alice, u + "/invites"))["invites"][0]
    assert (inv["review"], inv["uses-left"], inv["note"]) == (True, 3, "Hello")

    # The peer actions, through the same body forms.
    visitor = net.client(ALICE)
    ok(await send(visitor, inv["url"] + "/leave-card", mode, {"name": "Carol", "email": "c@c.example"}), mode, 201)
    await setup_bob(bob)
    accept = (await get(bob, "/u/bob/connections"))["actions"]["accept"]["href"]
    ok(await send(bob, accept, mode, {"invite": inv["url"], "view": "v1", "name": "Bob"}), mode, 201)
    await net.tick(1)
    conns = (await get(alice, u + "/connections"))["connections"]
    assert [c["theirs"]["name"] for c in conns] == ["Bob", "Carol"]  # newest first
    assert all(c["actions"] == {} for c in conns)
    bob_c, carol = [await get(alice, c["links"]["self"]["href"]) for c in conns]

    ok(await send(alice, bob_c["actions"]["approve"]["href"], mode), mode, 200, bob_c["links"]["self"]["href"])
    ok(await send(alice, bob_c["actions"]["share"]["href"], mode,
                  {"view": fam["id"], "also": [e3], "except": []}, lists=("also", "except")), mode, 200)
    c = await get(alice, bob_c["links"]["self"]["href"])
    assert (c["state"], c["also"], c["except"]) == ("active", [e3], [])
    ok(await send(alice, c["actions"]["rename"]["href"], mode, {"petname": "Bobby"}), mode, 200)
    ok(await send(alice, c["actions"]["refresh"]["href"], mode), mode, 200)
    assert (await get(alice, c["links"]["self"]["href"]))["petname"] == "Bobby"

    await net.settle()
    b = (await get(bob, "/u/bob/connections"))["connections"][0]
    b = await get(bob, b["links"]["self"]["href"])
    assert b["theirs"]["card"]["properties"]["tel"][0]["value"] == "+15555550101"
    ok(await send(bob, b["actions"]["refresh"]["href"], mode), mode, 200)

    # Alice's host would post changed to Bob's side; a form body works there too.
    ok(await send(net.client(BOB), c["links"]["peer"]["href"] + "/changed", mode), mode, 204)

    ok(await send(alice, carol["actions"]["end"]["href"], mode), mode, 200)
    carol = await get(alice, carol["links"]["self"]["href"])
    ok(await send(alice, carol["actions"]["remove"]["href"], mode), mode, 204, ALICE + u + "/connections")
    ok(await send(alice, fam["actions"]["remove"]["href"], mode), mode, 409)  # still in use by Bob
    ok(await send(alice, inv["actions"]["revoke"]["href"], mode), mode, 204)
    ok(await send(alice, entries[0]["actions"]["remove"]["href"], mode), mode, 204)
    assert [e["id"] for e in (await get(alice, u + "/card"))["entries"]] == [e2, e3]

    r = await send(alice, owner["actions"]["export"]["href"], mode)
    assert r.status_code == 200 and r.json()["type"] == "export"  # always the JSON file
    assert "attachment" in r.headers["content-disposition"]

    ok(await send(alice, c["actions"]["end"]["href"], mode), mode, 200)
    await net.tick(0)
    assert (await get(bob, "/u/bob/connections"))["connections"][0]["state"] == "ended"


async def test_html_409_and_422_are_pages(net, alice):
    await setup_alice(alice)
    r = await alice.post("/u/alice/views/v1/remove", headers={"Accept": "text/html"})
    assert r.status_code in (204, 303, 409)
    r = await alice.post("/u/alice/card/add-entry", data={"property": "tel"}, headers={"Accept": "text/html"})
    assert r.status_code == 422 and r.headers["content-type"].startswith("text/html")
    assert 'data-type="problem"' in r.text or "data-member" in r.text
    r = await alice.post("/u/alice/card/add-entry", data={"property": "tel"})
    assert r.status_code == 422 and r.headers["content-type"] == "application/problem+json"
    assert r.json()["errors"][0]["field"] == "value"


async def test_list_fields_from_forms(net, alice):
    entries = await setup_alice(alice)
    href = "/u/alice/views/v2/update"
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    ids = [entries[k]["id"] for k in ("e1", "e2", "e3")]
    assert (await get(alice, "/u/alice/views/v2"))["entries"] == ids

    # Left off, and no _lists: the list is not changed.
    r = await alice.post(href, content=b"name=Friends", headers=form)
    assert r.status_code == 200
    assert (await get(alice, "/u/alice/views/v2"))["entries"] == ids

    # Two boxes ticked.
    r = await alice.post(href, content=urlencode([("_lists", "entries"), ("entries", ids[0]), ("entries", ids[2])]).encode(),
                         headers=form)
    assert r.status_code == 200
    assert (await get(alice, "/u/alice/views/v2"))["entries"] == [ids[0], ids[2]]

    # None ticked, with _lists: the list is emptied.
    r = await alice.post(href, content=b"_lists=entries&name=Friends", headers=form)
    assert r.status_code == 200
    assert (await get(alice, "/u/alice/views/v2"))["entries"] == []

    # A tick that is not one of the options is a 422 on that field.
    r = await alice.post(href, content=b"_lists=entries&entries=e99", headers=form)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "entries"

    # The page's own form says which boxes are ticked now.
    page = await alice.get("/u/alice/views/v2", headers={"Accept": "text/html"})
    assert 'name="_lists" value="entries"' in page.text
    await conform(alice, "/u/alice/views/v2")


async def test_owner_needs_a_token(net, alice):
    await setup_alice(alice)
    anon = net.client(ALICE)
    for url in ("/u/alice", "/u/alice/card", "/u/alice/connections"):
        r = await anon.get(url)
        assert r.status_code == 401 and "bearer" in r.headers["www-authenticate"].lower()
        assert r.headers["content-type"] == "application/problem+json"
    r = await anon.get("/u/alice", headers={"Accept": "text/html"})
    assert r.status_code == 401 and 'action="' in r.text and "signin" in r.text
    r = await net.client(ALICE, "wrong").get("/u/alice")
    assert r.status_code == 401
    r = await anon.post("/u/alice/card/add-entry", json={"property": "name", "value": "Mallory"})
    assert r.status_code == 401
    assert (await get(alice, "/u/alice/card"))["entries"][0]["value"] == "Alice Example"

    # GET / with a bearer is the owner resource.
    r = await alice.get("/")
    assert r.status_code == 200 and r.json()["type"] == "owner"


async def test_other_accounts_are_404(net):
    net.add("http://127.0.0.1:8103", {"carol": "c", "dave": "d"})
    carol = net.client("http://127.0.0.1:8103", "c")
    r = await carol.post("/u/carol/invites/create", json={"view": "v1"})
    assert r.status_code == 201
    inv = r.json()["links"]["self"]["href"]
    dave = net.client("http://127.0.0.1:8103", "d")
    for url in ("/u/carol", "/u/carol/card", inv, "/u/carol/views/v1"):
        assert (await dave.get(url)).status_code == 404
    assert (await dave.post(inv.replace("http://127.0.0.1:8103", "") + "/revoke")).status_code == 404
    assert (await carol.get(inv)).status_code == 200
    assert (await dave.get("/u/dave/invites/" + inv.rsplit("/", 1)[1])).status_code == 404


async def test_signin_cookie(net, alice):
    anon = net.client(ALICE, accept="text/html")
    r = await anon.post("/signin", data={"token": "a"})
    assert r.status_code == 303
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite" in cookie
    jar = {"Cookie": cookie.split(";")[0]}
    r = await anon.get("/", headers=jar)
    assert r.status_code == 303 and r.headers["location"].endswith("/u/alice")
    r = await anon.get("/u/alice", headers=jar)
    assert r.status_code == 200
    # A cookie post from another origin is not signed in.
    r = await anon.post("/u/alice/update", data={"name": "Mallory"}, headers={**jar, "Origin": "https://evil.example"})
    assert r.status_code == 401
    r = await anon.post("/u/alice/update", data={"name": "Alice Two"}, headers={**jar, "Origin": ALICE})
    assert r.status_code == 303
    assert (await get(alice, "/u/alice"))["name"] == "Alice Two"
