"""12 §7: notes on a connection, the owner's alone (decisions 239 to 244)."""

from __future__ import annotations

import json

from harness import flows
from harness.client import FORM, JSON

REPLY = "Rk3vT9qLm2Wx8Zc4Np6Hd1"


def _notes(c, conn):
    return c.refetch(conn).items("notes")


def _plain(notes):
    return [(n["property"], n["value"], n.get("label"), n.get("from")) for n in notes]


def test_add_edit_remove(pair, alice, bob, visitor):
    p = pair
    flows.wait_checked(alice, p.a)
    p.fresh()
    a = p.a
    assert "notes" not in a, "a connection with no notes carries no notes member (decision 241)"
    assert a.has("add-note")
    before = visitor.request("GET", p.a_side)

    out = alice.act(a, "add-note", {"property": "email", "value": "bob@home.example", "from": REPLY},
                    expect="created")
    if alice.run == "json":
        assert out.res.type == "owner-note" and out.res["from"] == REPLY and "at" in out.res.data
    else:
        assert out.location == a.self_url, f"add-note led to {out.location}, not the connection"
    alice.act(a, "add-note", {"property": "adr", "street-address": "4 Elm Street", "locality": "Springfield",
                              "label": "flat"}, expect="created")
    notes = _notes(alice, a)
    assert _plain(notes) == [("email", "bob@home.example", None, REPLY),
                             ("adr", {"street-address": "4 Elm Street", "locality": "Springfield"}, "flat", None)]
    assert notes[0]["id"] != notes[1]["id"]
    alice.get(notes[0].self_url)  # its own page, checked against its JSON

    # edit: a field left out stays; an empty address part goes
    alice.act(notes[0], "update", {"label": "home"})
    alice.act(notes[1], "update", {"locality": ""})
    notes = _notes(alice, a)
    assert _plain(notes) == [("email", "bob@home.example", "home", REPLY),
                             ("adr", {"street-address": "4 Elm Street"}, "flat", None)]
    alice.act(notes[0], "update", {"value": ""}, expect=422)

    # remove
    gone = notes[0]
    alice.act(gone, "remove", expect="none" if alice.run == "json" else "changed")
    notes = _notes(alice, a)
    assert [n["id"] for n in notes] == [notes[0]["id"]] and notes[0]["property"] == "adr"
    alice.get(gone.self_url, expect=404)

    # the summary in the list does not carry them
    row = flows.connections(alice).item("connections", id=a["id"])
    assert "notes" not in row

    # nothing the peer reads changed
    after = visitor.request("GET", p.a_side)
    assert after.headers.get("etag") == before.headers.get("etag"), "a note changed the side's ETag (242)"
    assert "Elm" not in after.text and "home.example" not in after.text
    side = visitor.get(p.a_side)
    if side.link("vcard"):
        vcf = visitor.request("GET", side.link("vcard"))
        assert b"Elm" not in vcf.content
    theirs = bob.refetch(p.b)["theirs"]
    assert "Elm" not in json.dumps(theirs)


def test_checks(pair, alice):
    a = pair.fresh().a
    for fields in ({"property": "email", "value": "no at sign"},
                   {"property": "Bad", "value": "x"},
                   {"property": "adr"},
                   {"property": "note", "value": "x", "from": "short"},
                   {"property": "note", "value": "x", "from": "has spaces in it, twenty-two"}):
        alice.act(a, "add-note", fields, expect=422)
    assert "notes" not in alice.refetch(a)


def test_limit(pair, alice):
    a = pair.fresh().a
    href = a.action("add-note").href
    for i in range(100):
        if alice.run == "json":
            body, ctype = json.dumps({"property": "note", "value": f"n{i}"}).encode(), JSON
        else:
            body, ctype = f"property=note&value=n{i}".encode(), FORM
        out = alice.post_raw(href, body, ctype, expect="any")
        assert out.status in (201, 303), f"note {i + 1} answered {out.status}"
    alice.act(a, "add-note", {"property": "note", "value": "one too many"}, expect=409)
    # a bad field is 422 before the limit's 409 (decision 243)
    alice.act(a, "add-note", {"property": "email", "value": "no at sign"}, expect=422)
    alice.act(a, "add-note", {"property": "note", "value": "x", "from": "short"}, expect=422)
    assert len(_notes(alice, a)) == 100
