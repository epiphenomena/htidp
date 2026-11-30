"""Level 2 keys: 12 §9 (the owner's keys), 20 §8 to §12 (holding, signing, verifying, moving).

Every test here skips with its reason when a host it needs shows no owner `keys` link, so a
level 1 host passes with these skipped. The fake peer plays a keyed host of the suite's making
when a test needs to serve a key set the real hosts would not.
"""

from __future__ import annotations

import json
import secrets
import time

import pytest

from harness import flows, keyed, spec
from harness import keys as K
from harness.client import JSON


def _fields(outcome) -> list:
    return [e.get("field") for e in (outcome.problem.get("errors") or [])]


def _invite(alice, tag):
    e = flows.add_entry(alice, "email", f"{abs(hash(tag)) % 100000}@a.example")
    view = flows.make_view(alice, tag[:40], [e["id"]])
    return flows.make_invite(alice, view["id"])


# -- 12 §9: the owner's keys --------------------------------------------------------------------

def test_owner_keys_resource(alice):
    ks = keyed.owner_keys(alice)
    assert ks.type == "owner-keys"
    assert ks["host-kid"] == K.kid_of(K.unb64u(ks["host-key"])), "host-kid is the digest of host-key (20 §6)"
    assert ks.link("owner") == alice.owner().self_url
    assert set(ks.action("publish").fields) >= {"jws", "new-root"}


def test_publish(alice):
    o = keyed.keyed(alice)
    ks = keyed.owner_keys(alice)
    assert ks["jws"] == o.jws and ks["seq"] == o.seq and ks["root-kid"] == o.person.kid
    before = o.seq
    o = keyed.republish(alice)
    ks = keyed.owner_keys(alice)
    assert ks["seq"] == before + 1 == o.seq, "a higher seq replaces the set"
    assert ks["root-kid"] == o.person.kid, "the root does not change without new-root"
    assert ks["jws"] == o.jws


def test_publish_refused(alice):
    o = keyed.keyed(alice)
    hk = keyed.owner_keys(alice)["host-key"]
    good = K.host_entry(hk)
    past = K.host_entry(hk, until=K.stamp(time.time() - 3600))
    other = K.Person()
    cases = {
        "not a key set": "not-a-jws",
        "bad signature": K.jws(K.Key(b"\x01" * 32), K.payload_of(o.person.key_set(o.seq + 1, [good])),
                               {"alg": "EdDSA", "kid": o.person.kid}),
        "another root without new-root": other.key_set(1, [good]),
        "seq not higher": o.person.key_set(o.seq, [good]),
        "host key not listed": o.person.key_set(o.seq + 1, []),
        "host key without peer-requests": o.person.key_set(o.seq + 1, [K.host_entry(hk, may=["card"])]),
        "host key past its until": o.person.key_set(o.seq + 1, [past]),
    }
    for why, jws in cases.items():
        out = keyed.publish(alice, jws, expect=422)
        assert "jws" in _fields(out), f"{why}: the 422 names jws (12 §9); errors {out.problem.data}"
    assert keyed.owner_keys(alice)["jws"] == o.jws, "a refused publish changes nothing"


def test_new_root(people, host_a, run):
    carol = people.owner(host_a, "carol", run)
    o = keyed.keyed(carol)
    fresh = K.Person()
    jws = keyed.key_set_for(carol, keyed.Owner(fresh), 1)
    keyed.publish(carol, jws, expect=422)
    keyed.publish(carol, jws, new_root=True)
    ks = keyed.owner_keys(carol)
    assert ks["root-kid"] == fresh.kid != o.person.kid and ks["seq"] == 1
    o.person, o.seq, o.jws = fresh, 1, jws


# -- keyed pairs ---------------------------------------------------------------------------------

def test_theirs_keys_and_safety_number(alice, bob, visitor, request):
    a_o, b_o = keyed.keyed(alice), keyed.keyed(bob)
    p = flows.connect_pair(alice, bob, request.node.name)
    a = keyed.wait_theirs_keys(alice, p.a, lambda k: True, what="Alice's copy of Bob's key set")
    b = keyed.wait_theirs_keys(bob, p.b, lambda k: True, what="Bob's copy of Alice's key set")
    assert a["jws"] == b_o.jws and a["root-kid"] == b_o.person.kid and a["seq"] == b_o.seq
    assert b["jws"] == a_o.jws and b["root-kid"] == a_o.person.kid
    want = K.safety_number(a_o.person.root.public, b_o.person.root.public)
    for c, conn in ((alice, p.a), (bob, p.b)):
        got = c.refetch(conn)
        assert got["verified"] == "no", "verified is no until the owner says otherwise"
        assert got["safety-number"] == want, "both ends show the same safety number (20 §10.2)"
        summary = flows.find_connection(c, side=conn.link("side"))
        assert summary["verified"] == "no"

    # verify with the current root (12 §7)
    a_conn = alice.refetch(p.a)
    out = alice.act(a_conn, "verify", {"verified": "safety-number", "root-kid": "sha256:" + "A" * 43}, expect=422)
    assert "root-kid" in _fields(out)
    alice.act(a_conn, "verify", {"verified": "safety-number", "root-kid": b_o.person.kid})
    assert alice.refetch(p.a)["verified"] == "safety-number"

    # Alice's side: keys link, keys resource, signed answers (20 §9.3)
    hk = keyed.host_key(alice)
    r = keyed.side_get(visitor, p.a_side)
    assert r.status_code == 200
    assert K.response_verifies(r.headers, 200, r.content, p.a_side, hk), \
        "a 200 JSON side is signed with a host key listed with card (20 §9.3)"
    keys_url = r.json()["links"]["keys"]["href"]
    k = visitor.get(keys_url)
    assert k.type == "keys" and k["jws"] == a_o.jws
    r = keyed.side_get(visitor, keys_url)
    assert K.response_verifies(r.headers, 200, r.content, keys_url, hk)

    # a new key set reaches the peer: Alice publishes, Bob's host holds the new one
    etag = keyed.side_get(visitor, p.a_side).headers.get("etag")
    a_o = keyed.republish(alice)
    assert keyed.side_get(visitor, p.a_side).headers.get("etag") != etag, "the side's ETag follows the key set"
    keyed.wait_theirs_keys(bob, p.b, lambda k: k["seq"] == a_o.seq, what="Bob's host taking Alice's new seq")


def test_keyed_with_level1_peer(alice, bob, request):
    """20 §13: a keyed owner and an owner without keys still connect, either way round."""
    published = 0
    for c in (alice, bob):
        if c.owner().link("keys") is not None:
            keyed.keyed(c)
            published += 1
    if not published:
        pytest.skip("neither host shows an owner keys link")
    p = flows.connect_pair(alice, bob, request.node.name)
    flows.wait_checked(alice, p.a)
    p.fresh()
    assert p.a["state"] == p.b["state"] == "active"
    p.bob.act(p.b, "refresh")
    assert p.bob.refetch(p.b)["theirs"]["card"]


# -- a keyed fake peer ---------------------------------------------------------------------------

class Peer:
    """The fake peer as a keyed host: a person, its host key, and a side Alice's host holds."""

    def __init__(self, fake, seq: int = 1, keyed_: bool = True):
        self.person = K.Person()
        self.host = K.Key(secrets.token_bytes(32))
        self.entry = K.host_entry(self.host.b64u)
        self.side = fake.side(name="Keyed Fake", host=self.host if keyed_ else None)
        self.seq = seq
        self.jws = self.person.key_set(seq, [self.entry]) if keyed_ else None
        self.side.keys = self.jws

    def post(self, visitor, href: str, body: bytes = b"{}", sign: bool = True, expect="any"):
        """A host-to-host POST: JSON in both runs, so it goes through a JSON visitor."""
        headers = {"Accept": JSON}
        if sign:
            headers.update(K.sign_request(self.host, "POST", href, body))
        return HOP[0].post_raw(href, body, JSON, expect=expect, headers=headers)


HOP: list = []


@pytest.fixture(autouse=True)
def _hop(people):
    HOP[:] = [people.visitor("json")]


def connect_fake(alice, visitor, fake, tag, *, seq: int = 1, keyed_: bool = True, sign: bool = True):
    """The fake connects to Alice's invite with its key set, signed (20 §8.1)."""
    peer = Peer(fake, seq, keyed_)
    inv = _invite(alice, tag)
    href = visitor.get(inv["url"]).action("connect").href
    body = {"side": peer.side.url, "name": "Keyed Fake"}
    if peer.jws:
        body["keys"] = peer.jws
    out = peer.post(visitor, href, json.dumps(body).encode(), sign=sign and keyed_, expect=201)
    a_side = out.location
    peer.side.peer = spec.digest(a_side)
    conn = flows.poll(lambda: flows.find_connection(alice, side=a_side), 5, what="the connection")
    conn = flows.wait_checked(alice, alice.get(conn.self_url))
    return peer, a_side, conn


def test_connect_keys_checks(alice, visitor, fake, request):
    keyed.keyed(alice)
    peer = Peer(fake)
    href = visitor.get(_invite(alice, request.node.name)["url"]).action("connect").href
    bad = json.dumps({"side": peer.side.url, "name": "F", "keys": "not-a-jws"}).encode()
    out = peer.post(visitor, href, bad, expect=422)
    assert "keys" in _fields(out), "a keys value that fails 20 §7.3 is a 422 naming keys"
    good = json.dumps({"side": peer.side.url, "name": "F", "keys": peer.jws}).encode()
    out = peer.post(visitor, href, good, sign=False, expect=401)
    assert out.response.headers.get("www-authenticate", "").startswith("Signature"), \
        "an unsigned connect with keys is a 401 with WWW-Authenticate: Signature (20 §9.2)"


def test_holding_and_signatures(alice, visitor, fake, request):
    a_o = keyed.keyed(alice)
    hk = keyed.host_key(alice)
    peer, a_side, conn = connect_fake(alice, visitor, fake, request.node.name, seq=2)
    held = keyed.theirs_keys(alice, conn)
    assert held["jws"] == peer.jws and held["seq"] == 2 and held["root-kid"] == peer.person.kid

    # Alice's host signs what it sends (20 §9.2): its GETs of the fake's side.
    gets = fake.requests_to(peer.side, "GET")
    assert gets and K.request_verifies(gets[-1].headers, "GET", peer.side.url, b"", hk), \
        "Alice's host signs its GET of a peer's side"

    side = visitor.get(a_side)
    changed = side.action("changed").href
    r = peer.post(visitor, changed, sign=False, expect=401).response
    assert r.headers.get("www-authenticate", "").startswith("Signature")
    assert "accept-signature" in r.headers
    peer.post(visitor, changed, expect=204)
    assert keyed.side_get(visitor, a_side).status_code == 200, "a GET is never refused for want of a signature"

    def offer(jws, pred, what):
        n = len(fake.requests_to(peer.side, "GET", "/keys"))
        peer.side.keys = jws
        peer.post(visitor, changed, expect=204)
        flows.poll(lambda: len(fake.requests_to(peer.side, "GET", "/keys")) > n, 15, what=f"{what}: a fetch of keys")
        return keyed.wait_theirs_keys(alice, conn, pred, what=what)

    # 20 §8.3: lower changes nothing
    lower = peer.person.key_set(1, [peer.entry])
    time.sleep(0.5)
    k = offer(lower, lambda k: True, "lower")
    time.sleep(0.5)
    k = keyed.theirs_keys(alice, conn)
    assert k["seq"] == 2 and k["jws"] == peer.jws and "conflict" not in k and "offered" not in k
    # conflict: the same seq, other bytes
    other2 = peer.person.key_set(2, [peer.entry], devices=[K.device("Other phone")])
    k = offer(other2, lambda k: k.get("conflict") == other2, "conflict")
    assert k["jws"] == peer.jws
    # accept: a higher seq replaces it and clears the conflict
    three = peer.person.key_set(3, [peer.entry])
    k = offer(three, lambda k: k["seq"] == 3, "accept")
    assert k["jws"] == three and "conflict" not in k
    # new-root: held set stays; the new one is offered
    g = K.Person()
    g1 = g.key_set(1, [peer.entry])
    k = offer(g1, lambda k: k.get("offered") == g1, "new-root")
    assert k["root-kid"] == peer.person.kid
    # verify with the offered root adopts it (12 §7)
    c = alice.refetch(conn)
    alice.act(c, "verify", {"verified": "in-person", "root-kid": g.kid})
    c = alice.refetch(conn)
    k = c["theirs"]["keys"]
    assert k["root-kid"] == g.kid and k["jws"] == g1 and "offered" not in k
    assert c["verified"] == "in-person"
    assert c["safety-number"] == K.safety_number(a_o.person.root.public, g.root.public)

    # Alice publishes: her host posts changed to the peer, signed (20 §9.2)
    n = len(fake.requests_to(peer.side, "POST", "/changed"))
    keyed.republish(alice)
    flows.poll(lambda: len(fake.requests_to(peer.side, "POST", "/changed")) > n, 15,
               what="Alice's host posting changed after publish")
    post = fake.requests_to(peer.side, "POST", "/changed")[-1]
    assert K.request_verifies(post.headers, "POST", peer.side.url + "/changed", post.body, hk)


def test_unsigned_side_answer_is_a_failed_fetch(alice, visitor, fake, request):
    """20 §9.3: once the held set lists a card key, an unsigned 200 is not taken."""
    keyed.keyed(alice)
    peer, a_side, conn = connect_fake(alice, visitor, fake, request.node.name)
    first = alice.refetch(conn)["theirs"]["card"]
    peer.side.sign = False
    peer.side.card = {"type": ["h-card"], "properties": {"name": ["Not signed"]}}
    alice.act(alice.refetch(conn), "refresh", expect=502)  # 12 §7: refresh when the fetch fails
    assert alice.refetch(conn)["theirs"]["card"] == first, "an unsigned card was taken"
    peer.side.sign = True
    alice.act(alice.refetch(conn), "refresh")
    assert alice.refetch(conn)["theirs"]["card"]["properties"]["name"] == ["Not signed"]


def test_level1_peer_takes_unsigned_end(alice, visitor, fake, request):
    """20 §9.2: the 401 needs both ends keyed; a peer without keys ends unsigned."""
    keyed.keyed(alice)
    peer, a_side, conn = connect_fake(alice, visitor, fake, request.node.name, keyed_=False)
    assert "keys" not in alice.refetch(conn)["theirs"]
    end = visitor.get(a_side).action("end").href
    peer.post(visitor, end, sign=False, expect=204)


def test_unkeyed_owner_takes_unsigned(people, host_a, run, visitor, fake, request):
    """The other half: an owner who has published nothing does not ask for signatures."""
    bob_a = people.owner(host_a, "bob", run)  # bob's account on Alice's host; never publishes
    if bob_a.owner().link("keys") is None:
        pytest.skip("the owner resource has no keys link (level 1 host)")
    peer, a_side, conn = connect_fake(bob_a, visitor, fake, request.node.name)
    assert keyed.theirs_keys(bob_a, conn)["jws"] == peer.jws, "the peer's set is held all the same"
    changed = visitor.get(a_side).action("changed").href
    peer.post(visitor, changed, sign=False, expect=204)


# -- 20 §12: moving with keys ----------------------------------------------------------------------

@pytest.fixture
def three(hosts, pair_kinds, request, run):
    third = request.config.getoption("--third") or pair_kinds[0]
    hs = (hosts.start(pair_kinds[0], f"A-kmove-{run}"), hosts.start(pair_kinds[1], f"B-kmove-{run}"),
          hosts.start(third, f"C-kmove-{run}"))
    yield hs
    for h in hs:
        h.stop()


def test_keyed_move(three, people, visitor, run):
    A, B, C = three
    alice, bob, carol = people.owner(A, "alice", run), people.owner(B, "bob", run), people.owner(C, "carol", run)
    for c in (alice, bob, carol):
        keyed.owner_keys(c)  # skips on a level 1 host
    a_o, b_o = keyed.keyed(alice), keyed.keyed(bob)
    p = flows.connect_pair(alice, bob, "kmove")
    # The move below changes the peer Bob's side names; Alice's check must pass first (10 §3 step 5).
    flows.wait_checked(alice, p.a)
    keyed.wait_theirs_keys(alice, p.a, lambda k: True)
    keyed.wait_theirs_keys(bob, p.b, lambda k: True)
    alice.act(alice.refetch(p.a), "verify", {"verified": "safety-number", "root-kid": b_o.person.kid})
    org = K.Person()
    chain = [org.vouch(a_o.person.root.public, org="acme.example", role="Member")]
    alice.act(alice.follow(alice.owner(), "vouches"), "add", {"chain": chain, "views": [p.view["id"]]},
              expect="created")

    dump =alice.act(alice.owner(), "export", expect="file").response.json()
    errs = spec.schema_errors("export", dump, "export")
    assert not errs, "\n".join(errs)
    assert dump["keys"] == a_o.jws
    c0 = dump["connections"][0]
    assert c0["theirs"]["keys"]["jws"] == b_o.jws and c0["verified"] == "safety-number"

    # 20 §12 step 2, before import: Carol's client signs a set listing C's host key.
    c_hk = keyed.owner_keys(carol)["host-key"]
    moved_set = a_o.person.key_set(a_o.seq + 1, [K.host_entry(c_hk)])
    keyed.publish(carol, moved_set, new_root=False)
    carol.act(carol.owner(), "import", {"data": dump})
    assert keyed.owner_keys(carol)["jws"] == moved_set, "import keeps a published set with the same root and a higher seq"
    new = carol.get(flows.connections(carol).items("connections")[0].self_url)
    assert new["theirs"]["keys"]["jws"] == b_o.jws and new["verified"] == "safety-number"
    vs = carol.follow(carol.owner(), "vouches").items("vouches")
    assert len(vs) == 1, "import keeps the vouches (12 §8)"
    v = carol.get(vs[0].self_url)
    assert list(v["chain"]) == chain
    view_name = next(x["name"] for x in flows.views(carol).items("views") if x["id"] in v["views"])
    assert view_name == p.view["name"], "the vouch keeps its view through the import"
    shown = visitor.get(visitor.get(new.link("side")).link("vouches"))
    assert list(shown["vouches"]) == chain

    alice.act(alice.refetch(p.a), "forward", {"side": new.link("side")})
    # C posts moved signed with its own host key; Bob's host reads the new side's keys and takes it.
    # The key set may land a moment after the new peer, from a refresh in the background; wait for
    # both in JSON alone, so that the HTML and JSON reads below do not straddle it.
    def moved():
        x = bob.request("GET", p.b.self_url, accept=JSON).json()
        return (((x.get("links") or {}).get("peer") or {}).get("href") == new.link("side")
                and ((x.get("theirs") or {}).get("keys") or {}).get("jws") == moved_set)
    flows.poll(moved, 30, what="Bob's host taking the new side and its key set after a signed moved")
    b = bob.refetch(p.b)
    assert b.link("peer") == new.link("side")
    assert b["theirs"]["keys"]["jws"] == moved_set
