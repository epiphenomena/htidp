"""Level 2 vouches: 12 §10 (the owner's vouches) and 21 §5 (a side's `vouches`).

The organisation is the suite's own: a Person whose root signs as `acme.example`. The host does
not fetch the domain (12 §10), so none is served. Skips when the host shows no owner keys link.
"""

from __future__ import annotations

import time

import pytest

from harness import flows, keyed
from harness import keys as K

ORG = "acme.example"


def _fields(outcome) -> list:
    return [e.get("field") for e in (outcome.problem.get("errors") or [])]


def vouches(c):
    owner = c.owner()
    if owner.link("vouches") is None:
        pytest.skip(f"{c.base}: the owner resource has no vouches link (level 1 host)")
    return c.follow(owner, "vouches")


def add(c, chain, views=(), expect="created"):
    return c.act(vouches(c), "add", {"chain": chain, "views": list(views)}, expect=expect)


def held(c) -> list:
    return vouches(c).items("vouches")


def clear(c):
    for s in held(c):
        c.act(c.get(s.self_url), "remove", expect="none")


def chain_of_1(o, role="Member"):
    org = K.Person()
    return org, [org.vouch(o.person.root.public, org=ORG, role=role)]


def chain_of_3(o):
    org, middle, lead = K.Person(), K.Person(), K.Person()
    return [org.vouch(middle.root.public, org=ORG, role="Officer", may_vouch=True),
            middle.vouch(lead.root.public, org=ORG, role="Lead", may_vouch=True),
            lead.vouch(o.person.root.public, org=ORG, role="Volunteer")]


def test_vouch_needs_a_key_set(people, host_a, run):
    bob_a = people.owner(host_a, "bob", run)  # never publishes in this module
    keyed.owner_keys(bob_a)
    if keyed.owner_keys(bob_a).get("jws"):
        pytest.skip("bob on host A has a key set")
    someone = K.Person()
    add(bob_a, [K.Person().vouch(someone.root.public, org=ORG, role="Member")], expect=409)


def test_add_view_update_remove(alice, bob, visitor, request):
    o = keyed.keyed(alice)
    keyed.keyed(bob)
    clear(alice)
    p = flows.connect_pair(alice, bob, request.node.name)
    flows.wait_checked(alice, p.a)
    side = visitor.get(p.a_side)
    assert side.link("vouches") is None, "no vouch is shown, so the side has no vouches link"

    _, one = chain_of_1(o)
    out = add(alice, one)  # in no view: held, shown to nobody
    s = held(alice)
    assert len(s) == 1 and s[0]["org"] == ORG and s[0]["role"] == "Member"
    v = alice.get(s[0].self_url)
    assert v.type == "owner-vouch" and v["chain"] == one and list(v["views"]) == []
    assert visitor.get(p.a_side).link("vouches") is None

    three = chain_of_3(o)
    add(alice, three, views=[p.view["id"]])
    s3 = [x for x in held(alice) if x["role"] == "Volunteer"][0]
    payloads = [K.payload_of(t) for t in three]
    assert s3["until"] == min(pl["until"] for pl in payloads)
    side = visitor.get(p.a_side)
    href = side.link("vouches")
    assert href, "a view that shows a vouch gives its sides a vouches link (21 §5.1)"
    vs = visitor.get(href)
    assert vs.type == "vouches" and list(vs["vouches"]) == three

    # update: show the chain of 1 as well; the flat list holds both chains
    alice.act(v, "update", {"views": [p.view["id"]]})
    assert list(visitor.get(href)["vouches"]) in (one + three, three + one)
    # Bob's host hears of it: the side's ETag changed and changed was posted, so a refresh is
    # not needed for the link to be there when Bob's host next reads.
    alice.act(alice.get(v.self_url), "update", {"views": []})
    assert list(visitor.get(href)["vouches"]) == three

    # remove
    alice.act(alice.get(s3.self_url), "remove", expect="none")
    assert visitor.get(p.a_side).link("vouches") is None, "removed: the link goes at once"
    assert [x["role"] for x in held(alice)] == ["Member"]

    # removing a view takes it out of each vouch's views
    alice.act(alice.get(v.self_url), "update", {"views": [p.view["id"]]})
    extra = flows.make_view(alice, "Vouch view", [])
    alice.act(alice.get(v.self_url), "update", {"views": [p.view["id"], extra["id"]]})
    alice.act(alice.get(extra.self_url), "remove", expect="none")
    assert list(alice.get(v.self_url)["views"]) == [p.view["id"]]
    clear(alice)


def theirs_vouches(c, conn, agree: bool = False):
    """While the peer's change is still arriving, the two forms may be read either side of it;
    poll without `agree`, then read once with it when the list has settled."""
    return c.get(conn.self_url, agree=agree)["theirs"].get("vouches")


def test_theirs_vouches(alice, bob, request):
    """Decision 123 (21 §5.2, 12 §7): Bob's host reads Alice's side's vouches and shows the flat
    list, as served, on Bob's connection as theirs.vouches; it goes when the link goes."""
    o = keyed.keyed(alice)
    keyed.keyed(bob)
    clear(alice)
    p = flows.connect_pair(alice, bob, request.node.name)
    keyed.wait_theirs_keys(bob, p.b, lambda k: k["root-kid"] == o.person.kid, what="Alice's key set at Bob's host")
    assert theirs_vouches(bob, p.b) is None, "no vouches link, no theirs.vouches"

    three = chain_of_3(o)
    add(alice, three, views=[p.view["id"]])
    got = flows.poll(lambda: theirs_vouches(bob, p.b) == three or None, 60,
                     what="theirs.vouches at Bob's host after changed")
    assert theirs_vouches(bob, p.b, agree=True) == three
    _, one = chain_of_1(o, role="Support")
    add(alice, one, views=[p.view["id"]])
    flows.poll(lambda: (lambda v: v is not None and sorted(v) == sorted(one + three) and len(v) == 4 or None)(
        theirs_vouches(bob, p.b)), 60, what="both chains in theirs.vouches")
    assert sorted(theirs_vouches(bob, p.b, agree=True)) == sorted(one + three)

    clear(alice)
    flows.poll(lambda: theirs_vouches(bob, p.b) is None or None, 60,
               what="theirs.vouches gone once Alice's side has no vouches link")
    assert theirs_vouches(bob, p.b, agree=True) is None


def test_refused_chains(alice):
    o = keyed.keyed(alice)
    clear(alice)
    org, middle, other = K.Person(), K.Person(), K.Person()
    good = org.vouch(o.person.root.public, org=ORG, role="Member")
    lnk = lambda by, to, **kw: by.vouch(to.root.public, org=ORG, role="R", may_vouch=True, **kw)  # noqa: E731
    p4 = [K.Person() for _ in range(4)]
    cases = {
        "four links": [lnk(p4[0], p4[1]), lnk(p4[1], p4[2]), lnk(p4[2], p4[3]),
                       p4[3].vouch(o.person.root.public, org=ORG, role="R")],
        "no links": [],
        "broken chain": [lnk(org, middle), other.vouch(o.person.root.public, org=ORG, role="R")],
        "another subject": [org.vouch(other.root.public, org=ORG, role="Member")],
        "header kid not the issuer": [K.jws(org.root, K.payload_of(good), {"alg": "EdDSA", "kid": other.kid})],
        "two orgs": [lnk(org, middle), middle.vouch(o.person.root.public, org="other.example", role="R")],
        "until more than a year on": [org.vouch(o.person.root.public, org=ORG, role="Member",
                                                until=K.stamp(time.time() + 400 * 86400))],
        "not a JWS": ["not-a-jws"],
        "not a list": good,
    }
    for why, chain in cases.items():
        out = add(alice, chain, expect=422)
        assert "chain" in _fields(out), f"{why}: the 422 names chain (12 §10); {out.problem.data}"
    out = add(alice, [good], views=["no-such-view"], expect=422)
    assert held(alice) == [], "a refused add holds nothing"


def test_eight_at_most(alice):
    o = keyed.keyed(alice)
    clear(alice)
    for i in range(8):
        add(alice, chain_of_1(o, role=f"Member {i}")[1])
    add(alice, chain_of_1(o, role="Ninth")[1], expect=409)
    assert len(held(alice)) == 8
    clear(alice)


def test_vouches_export(alice):
    """12 §8: the dump carries vouches and their views."""
    o = keyed.keyed(alice)
    clear(alice)
    view = flows.make_view(alice, "Vouch move", [])
    _, one = chain_of_1(o)
    add(alice, one, views=[view["id"]])
    dump = alice.act(alice.owner(), "export", expect="file").response.json()
    assert [v["chain"] for v in dump["vouches"]] == [one]
    assert dump["vouches"][0]["views"] == [view["id"]]
    clear(alice)
