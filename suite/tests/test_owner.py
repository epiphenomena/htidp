"""12: signing in, the card and its entries, views, invites."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest

from harness import flows
from harness.client import FORM, HTML, JSON, Client, problem_errors


def _swap_secret(url: str) -> str:
    """The same URL with its longest path segment (the secret) replaced by another of its length."""
    p = urlsplit(url)
    segs = p.path.split("/")
    i = max(range(len(segs)), key=lambda k: len(segs[k]))
    segs[i] = secrets.token_urlsafe(len(segs[i]))[: len(segs[i])]
    return urlunsplit((p.scheme, p.netloc, "/".join(segs), "", ""))


# -- signing in (12 §1) -------------------------------------------------------------------------

def test_not_signed_in(alice, run):
    alice.sign_in()
    card_url = flows.card(alice).url
    anon = httpx.Client(follow_redirects=False)
    try:
        for url in (alice.base + "/", card_url):
            r = anon.get(url, headers={"Accept": JSON})
            assert r.status_code == 401, f"{url} without a token answered {r.status_code}"
            assert "www-authenticate" in r.headers
            assert not problem_errors(r, "json"), problem_errors(r, "json")
            r = anon.get(url, headers={"Accept": HTML})
            assert r.status_code in (401, 303), f"{url} as HTML without a session answered {r.status_code}"
            if r.status_code == 401:
                assert not problem_errors(r, "html"), problem_errors(r, "html")
            r = anon.get(url, headers={"Accept": JSON, "Authorization": "Bearer wrong-" + secrets.token_hex(8)})
            assert r.status_code == 401
    finally:
        anon.close()


def test_other_account_gets_404(alice, carol_a):
    """An owner URL of another account answers 404 to a signed-in owner, as any unknown item does."""
    e = flows.add_entry(alice, "nickname", "Private to Alice")
    carol_a.sign_in()
    for url in (e.url, flows.card(alice).url):
        r = carol_a.request("GET", url)
        assert r.status_code == 404, f"carol GET {url} of alice's answered {r.status_code}"
    if carol_a.run == "json":
        body, ctype = b'{"value": "Carol was here"}', JSON
    else:
        body, ctype = b"value=Carol+was+here", FORM
    carol_a.post_raw(e.action("update").href, body, ctype, expect=404)
    assert alice.refetch(e)["value"] == "Private to Alice"


def test_cookie_post_from_another_origin(host_a, people, checker, run):
    """12 §1: a cookie-signed POST naming another Origin, without the form's hidden inputs, is 401."""
    c = Client("html", checker, base=host_a.base, account="alice", token=host_a.tokens["alice"])
    try:
        c.sign_in()
        the_card = flows.card(c)
        action = the_card.action("add-entry")
        body = "property=nickname&value=Forged".encode()
        r = c.request("POST", action.href, content=body,
                      headers={"Content-Type": FORM, "Origin": "https://evil.example"})
        assert r.status_code == 401, f"a cross-origin cookie POST answered {r.status_code}"
        assert not any(e["value"] == "Forged" for e in flows.card(c).items("entries"))
        # The control: the same POST as the page makes it, from the page's own origin.
        c.post(action, {"property": "nickname", "value": "Not forged"}, expect="created")
        assert any(e["value"] == "Not forged" for e in flows.card(c).items("entries"))
    finally:
        c.close()


# -- owner (12 §3) ------------------------------------------------------------------------------

def test_owner_resource(alice):
    o = alice.owner()
    assert o.type == "owner"
    for link in ("self", "card", "views", "invites", "connections"):
        assert o.link(link), f"owner has no {link} link"
    for link in ("views", "invites", "connections"):
        lst = alice.follow(o, link)
        assert lst.link("owner") == o.self_url, f"{lst.type} owner link {lst.link('owner')} is not {o.self_url}"


def test_owner_update(alice):
    o = alice.owner()
    old = o["name"]
    alice.act(o, "update", {"name": "Alice Renamed"})
    assert alice.owner()["name"] == "Alice Renamed"
    alice.act(alice.owner(), "update", {"name": ""}, expect=422)
    alice.act(alice.owner(), "update", {"name": "x" * 81}, expect=422)
    alice.act(alice.owner(), "update", {"name": old})


# -- entries (12 §4) ----------------------------------------------------------------------------

def test_entries(alice):
    tel = flows.add_entry(alice, "tel", "+15555550123", label="mobile")
    assert tel.type == "owner-entry" and tel["property"] == "tel" and tel["value"] == "+15555550123"
    adr = flows.add_entry(alice, "adr", street_address="1 Main Street", locality="Springfield",
                          country_name="USA")
    assert adr["value"] == {"street-address": "1 Main Street", "locality": "Springfield", "country-name": "USA"}
    the_card = flows.card(alice)
    ids = [e["id"] for e in the_card.items("entries")]
    assert ids.index(tel["id"]) < ids.index(adr["id"]), "entries are in the order they were added"

    alice.act(adr, "update", {"locality": "", "region": "IL"})
    adr = alice.refetch(adr)
    assert adr["value"] == {"street-address": "1 Main Street", "region": "IL", "country-name": "USA"}

    view = flows.make_view(alice, "Holds tel", [tel["id"]])
    out = alice.act(tel, "remove", expect="none" if alice.run == "json" else "changed")
    assert out.status in (204, 303)
    alice.get(tel.url, expect=404)
    assert tel["id"] not in alice.refetch(view)["entries"], "a removed entry must leave every view"


BAD_ENTRIES = [
    {"property": "Tel", "value": "1"},
    {"property": "9tel", "value": "1"},
    {"property": "note"},
    {"property": "note", "value": ""},
    {"property": "adr"},
    {"property": "photo", "value": "http://a.example/p.jpg"},
    {"property": "url", "value": "ftp://a.example/"},
    {"property": "email", "value": "no-at-sign"},
    {"property": "bday", "value": "12/04/1990"},
    {"property": "impp", "value": "not a uri"},
    {"property": "note", "value": "x" * 1025},
    {"property": "note", "value": "x", "label": "y" * 41},
]


@pytest.mark.parametrize("fields", BAD_ENTRIES, ids=lambda f: "-".join(f"{k}={str(v)[:12]}" for k, v in f.items()))
def test_entry_422(alice, fields):
    alice.act(flows.card(alice), "add-entry", fields, expect=422)


@pytest.mark.parametrize("prop,value", [("bday", "1990-04-12"), ("bday", "--04-12"), ("url", "https://a.example/"),
                                        ("photo", "https://a.example/p.jpg"), ("x-pronouns", "she/her"),
                                        ("impp", "xmpp:alice@a.example")])
def test_entry_ok(alice, prop, value):
    e = flows.add_entry(alice, prop, value)
    assert e["value"] == value


# -- views (12 §5) ------------------------------------------------------------------------------

def test_default_views(host_a, hosts, people, run):
    """A new owner starts with Everyone, Friends and Work, each empty. Checked on carol, untouched."""
    c = people.owner(host_a, "carol", run)
    names = [v["name"] for v in flows.views(c).items("views")]
    for n in ("Everyone", "Friends", "Work"):
        assert n in names, f"a new owner's views are {names}"
    for v in flows.views(c).items("views"):
        if v["name"] in ("Everyone", "Friends", "Work"):
            assert v["entries"] == []


def test_views(alice):
    e = flows.add_entry(alice, "nickname", "In view")
    v = flows.make_view(alice, "A view", [e["id"]])
    assert v.type == "owner-view" and v["entries"] == [e["id"]] and v["name"] == "A view"
    vs = flows.views(alice)
    assert any(x["id"] == v["id"] for x in vs.items("views"))
    alice.act(vs, "create", {"name": "Bad", "entries": ["no-such-entry"]}, expect=422)
    alice.act(vs, "create", {"name": ""}, expect=422)
    alice.act(vs, "create", {"name": "x" * 41}, expect=422)
    alice.act(v, "update", {"name": ""}, expect=422)
    inv = flows.make_invite(alice, v["id"])
    alice.act(alice.refetch(v), "remove", expect=409)
    alice.act(alice.get(inv.self_url), "revoke", expect="none" if alice.run == "json" else "changed")
    alice.act(alice.refetch(v), "remove", expect="none" if alice.run == "json" else "changed")
    alice.get(v.url, expect=404)


def test_view_in_use_by_connection(alice, bob, request):
    p = flows.connect_pair(alice, bob, request.node.name)
    alice.act(alice.get(p.view.url), "remove", expect=409)


# -- invites (12 §6, 10 §2) ---------------------------------------------------------------------

def _time(s: str) -> datetime:
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", s), f"{s!r} is not a time of 00 §13"
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def test_invite_defaults(alice, visitor):
    e = flows.add_entry(alice, "email", "inv@a.example")
    v = flows.make_view(alice, "Invite view", [e["id"]])
    inv = flows.make_invite(alice, v["id"])
    o = alice.owner()
    assert inv["name"] == o["name"] and inv["uses-left"] == 1 and inv["review"] is False
    assert inv["view"] == v["id"]
    span = (_time(inv["expires"]) - _time(inv["created"])).total_seconds()
    assert abs(span - 604800) <= 5, f"default expiry is {span} s, not 7 days"
    lst = flows.invites(alice).items("invites")
    assert lst[0]["id"] == inv["id"], "invites are newest first"

    segs = [s for s in urlsplit(inv["url"]).path.split("/") if s]
    assert any(re.fullmatch(r"[A-Za-z0-9_-]{22,}", s) or re.fullmatch(r"[0-9a-f]{32,}", s) for s in segs), \
        f"no path segment of {inv['url']} holds 128 bits (00 §10 rule 1)"
    assert not urlsplit(inv["url"]).query

    r = visitor.request("GET", inv["url"], accept=JSON)
    assert r.status_code == 200
    assert "no-cache" in r.headers.get("cache-control", "")
    assert r.headers.get("access-control-allow-origin") == "*", "an invite GET sends ACAO * (10 §2.1)"
    got = visitor.get(inv["url"])
    assert got.type == "invite" and got["name"] == inv["name"]
    assert got.has("connect") and got.has("leave-card")
    assert got["card"]["properties"].get("email") == ["inv@a.example"], got["card"]
    r = visitor.request("POST", got.action("leave-card").href, content=b"", accept=JSON,
                        headers={"Content-Type": JSON})
    assert "access-control-allow-origin" not in r.headers, "invite action URLs do not send CORS (10 §2.1)"

    visitor.get(_swap_secret(inv["url"]), expect=404)


def test_invite_review_card_is_name_only(alice, visitor):
    e = flows.add_entry(alice, "email", "hidden@a.example")
    v = flows.make_view(alice, "Review view", [e["id"]])
    inv = flows.make_invite(alice, v["id"], review=True, name="Al")
    got = visitor.get(inv["url"])
    if "card" in got.data:
        assert got["card"]["properties"] == {"name": ["Al"]}, got["card"]


@pytest.mark.parametrize("fields", [{"uses": 0}, {"uses": 1001}, {"expires": 59}, {"expires": 2592001},
                                    {"view": "no-such-view"}, {"name": "x" * 81}, {"note": "x" * 241}],
                         ids=lambda f: "-".join(f"{k}={str(v)[:8]}" for k, v in f.items()))
def test_invite_422(alice, fields):
    v = flows.views(alice).items("views")[0]
    alice.act(flows.invites(alice), "create", {"view": v["id"], **fields}, expect=422)


def test_invite_revoke(alice, visitor):
    v = flows.views(alice).items("views")[0]
    inv = flows.make_invite(alice, v["id"], uses=3, note="soon gone")
    assert inv["note"] == "soon gone" and inv["uses-left"] == 3
    page = visitor.get(inv["url"])
    alice.act(alice.get(inv.self_url), "revoke", expect="none" if alice.run == "json" else "changed")
    visitor.get(inv["url"], expect=410)
    alice.get(inv.self_url, expect=404)
    assert inv["id"] not in [i["id"] for i in flows.invites(alice).items("invites")]
    visitor.post(page.action("leave-card"), {"name": "Late"}, expect=410)


# -- lists of summaries (12 §2) -----------------------------------------------------------------

def test_list_items_carry_no_actions(pair, alice):
    """The connections and views lists hold summaries: no actions; the whole item is at self."""
    for res, member, whole in ((flows.connections(alice), "connections", "owner-connection"),
                               (flows.views(alice), "views", "owner-view")):
        items = res.items(member)
        assert items, f"{member} is empty"
        for it in items:
            assert it.type == whole + "-summary", f"an item of {member} is {it.type}, not {whole}-summary"
            assert it.get("actions") == {}, f"an item of {member} shows {sorted(it.get('actions') or {})}"
        full = alice.get(items[0].self_url)
        assert full.type == whole and full["actions"], f"{items[0].self_url} shows no actions"
    mine = flows.find_connection(alice, side=pair.a_side)
    assert mine is not None, "a summary is found by its side link"
    theirs = mine["theirs"]
    assert theirs["name"] == pair.a["theirs"]["name"]
    assert "card" not in theirs  # the note stays (spec decision 45)
    assert len(theirs.get("summary", "")) <= 120


def test_list_etag_follows_a_summary(pair, alice):
    """12 §2: a list's ETag changes when any summary in it changes."""
    before = flows.connections(alice).response.headers["etag"]
    alice.act(pair.fresh().a, "rename", {"petname": "Renamed " + secrets.token_hex(3)})
    after = flows.connections(alice)
    assert after.response.headers["etag"] != before
    assert after.item("connections", id=pair.a["id"])["petname"].startswith("Renamed ")
