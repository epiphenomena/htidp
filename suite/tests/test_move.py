"""12 §8 and 10 §7: Alice moves from host A to carol's account on a third host C.

Fresh hosts for this test (A, B and C), so the export holds only what the test made. The third
host's kind is --third, by default the kind of Alice's host.
"""

from __future__ import annotations

import json

import pytest

from harness import flows, spec
from harness.client import FORM, JSON


@pytest.fixture
def three(hosts, pair_kinds, request, run):
    third = request.config.getoption("--third") or pair_kinds[0]
    hs = (hosts.start(pair_kinds[0], f"A-move-{run}"), hosts.start(pair_kinds[1], f"B-move-{run}"),
          hosts.start(third, f"C-move-{run}"))
    yield hs
    for h in hs:
        h.stop()


def test_move(three, people, visitor, run, request):
    A, B, C = three
    alice = people.owner(A, "alice", run)
    bob = people.owner(B, "bob", run)
    carol = people.owner(C, "carol", run)
    o = alice.owner()
    for name in ("export", "import"):
        if not o.has(name):
            pytest.skip(f"the host shows no {name} action: moving is optional (12 §8)")

    p = flows.connect_pair(alice, bob, "move")
    flows.wait_checked(alice, p.a)
    old_side = p.a_side
    # 12 §7, §8: the owner's notes go with the move (decision 245)
    a = alice.refetch(p.a)
    alice.act(a, "add-note", {"property": "email", "value": "bob@home.example",
                              "from": "Rk3vT9qLm2Wx8Zc4Np6Hd1"}, expect="created")
    alice.act(a, "add-note", {"property": "adr", "street-address": "4 Elm Street", "label": "flat"},
              expect="created")
    old_side_res = visitor.get(old_side)

    # 1. export
    out = alice.act(alice.owner(), "export", expect="file")
    r = out.response
    assert r.headers["content-type"].startswith("application/json")
    cd = r.headers.get("content-disposition", "")
    assert cd.startswith("attachment") and "htidp-export.json" in cd, cd
    dump = r.json()
    errs = spec.schema_errors("export", dump, "export")
    assert not errs, "\n".join(errs)
    assert [c["side"] for c in dump["connections"]] == [old_side]
    assert dump["connections"][0]["peer"] == p.b_side
    notes = dump["connections"][0].get("notes", [])
    assert [(n["property"], n["value"], n.get("label"), n.get("from")) for n in notes] == [
        ("email", "bob@home.example", None, "Rk3vT9qLm2Wx8Zc4Np6Hd1"),
        ("adr", {"street-address": "4 Elm Street"}, "flat", None)], notes

    # import is for an empty owner only
    alice.act(alice.owner(), "import", {"data": dump}, expect=409)
    # a blank json field is a field left out, checked before the owner is (decisions 57, 58)
    alice.act(alice.owner(), "import", {"data": ""}, expect=422)
    bob_c = people.owner(C, "bob", run)
    bob_c.act(bob_c.owner(), "import", {"data": {"type": "not-an-export"}}, expect=422)

    # 2. import at C
    carol.act(carol.owner(), "import", {"data": dump})
    assert carol.owner()["name"] == dump["name"]
    conns = flows.connections(carol).items("connections")
    assert len(conns) == 1
    new = carol.get(conns[0].self_url)
    new_side = new.link("side")
    assert new_side and new_side != old_side and old_side in new.get("was", [])
    assert new.link("peer") == p.b_side
    kept = [{k: v for k, v in n.data.items() if k not in ("type", "links", "actions")} for n in new.items("notes")]
    assert kept == notes, (kept, notes)
    assert visitor.get(new_side)["peer"] == spec.digest(p.b_side)
    assert sorted(v["name"] for v in flows.views(carol).items("views")) == sorted(v["name"] for v in dump["views"])

    # 3-4. forward at A
    a = alice.refetch(p.a)
    add_note = a.action("add-note").href
    update_note = a.items("notes")[0].action("update").href
    alice.act(a, "forward", {"side": new_side})
    a = alice.refetch(a)
    assert sorted(a["actions"]) == ["remove", "rename"], f"a forwarded connection shows {sorted(a['actions'])}"
    assert len(a.items("notes")) == 2 and all(not n.get("actions") for n in a.items("notes")), \
        "a forwarded connection's notes show no actions (decision 244)"
    r = visitor.request("GET", old_side)
    assert r.status_code == 308 and r.headers["location"] == new_side
    for name, action in old_side_res["actions"].items():
        r = visitor.request("POST", action["href"], content=b"{}", headers={"Content-Type": JSON})
        assert r.status_code == 404, f"the old {name} URL answered {r.status_code}; 404 after a move (10 §7)"
    r = alice.request("POST", p.a["actions"]["share"]["href"], content=b"{}",
                      headers={"Content-Type": JSON}, accept=JSON)
    assert r.status_code == 409
    # 00 §7: a bad field is 422 before the 409 of an action not shown (decision 247)
    for href, body, want in ((add_note, {"property": "Bad", "value": "x"}, 422),
                             (add_note, {"property": "email", "value": "no at sign"}, 422),
                             (add_note, {"property": "note", "value": "x"}, 409),
                             (update_note, {"value": ""}, 422),
                             (update_note, {"label": "home"}, 409),
                             (p.a["actions"]["share"]["href"], {"view": "no-such-view"}, 422)):
        r = alice.request("POST", href, content=json.dumps(body).encode(), headers={"Content-Type": JSON},
                          accept=JSON)
        assert r.status_code == want, f"{href.rsplit('/', 1)[1]} {body} on a forwarded connection answered " \
                                      f"{r.status_code}, not {want}"
    assert len(alice.refetch(a).items("notes")) == 2

    # 5. C tells Bob's host with moved; Bob's host checks and stores the new peer.
    b = flows.poll(lambda: (lambda x: x if x.link("peer") == new_side else None)(bob.refetch(p.b)), 30,
                   what="Bob's host taking the new side after moved")
    bob.act(b, "refresh")
    assert bob.refetch(b)["theirs"]["card"] == visitor.get(new_side)["card"]

    # Bob's changes now reach C.
    e = flows.add_entry(bob, "nickname", "Bob after move")
    bview = flows.views(bob).items("views")
    bv = [v for v in bview if v["id"] == b["view"]][0]
    bob.act(bob.get(bv.self_url), "update", {"entries": bv["entries"] + [e["id"]]})
    carol.act(carol.refetch(new), "refresh")
    assert carol.refetch(new)["theirs"]["card"]["properties"].get("nickname") == ["Bob after move"]

    # remove at A ends the forwarding: 404, not 410.
    alice.act(a, "remove", expect="none" if run == "json" else "changed")
    assert visitor.request("GET", old_side).status_code == 404


def test_moved_checks(pair, visitor, fake, alice):
    """10 §7: a `moved` naming a side that does not show the right digest gets 409; a bad URL 422;
    the URL already held 204."""
    side = visitor.get(pair.b_side)
    wrong = fake.side(peer=spec.digest("https://elsewhere.example/c/" + "y" * 22))
    visitor.act(side, "moved", {"side": wrong.url}, expect=409)
    visitor.act(side, "moved", {"side": "ftp://x.example/c/abc"}, expect=422)
    visitor.act(side, "moved", {"side": pair.a_side}, expect="none")
    right = fake.side(peer=spec.digest(pair.b_side), name="Alice moved")
    visitor.act(side, "moved", {"side": right.url}, expect="none")
    assert flows.find_connection(pair.bob, side=pair.b_side).link("peer") == right.url
