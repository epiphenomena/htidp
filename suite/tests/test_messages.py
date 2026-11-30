"""30 and 12 §12: the inbox, policy, the conversation, plain and sealed messages, files, retract,
delivery status, paging. Each test skips on a host without level 3 (no messages or inbox link)."""

from __future__ import annotations

import json
import time

import pytest

from harness import flows, keyed
from harness import keys as K
from harness import messages as M
from harness.client import JSON


@pytest.fixture
def hop(people):
    """A peer host's requests: JSON in both runs."""
    return people.visitor("json")


def _fields(outcome) -> list:
    return [e.get("field") for e in (outcome.problem.get("errors") or [])]


def _both(p: flows.Pair):
    a = M.conversation(p.alice, p.a)
    b = M.conversation(p.bob, p.b)
    return a, b


# -- between two real hosts -----------------------------------------------------------------------

def test_conversation_both_ways(pair):
    """12 §12 and 30 §8: a plain text each way, its delivery, and the send retry rules."""
    p = pair
    _both(p)
    a_page = M.wait_send(p.alice, p.a, what="Alice's send, once her host holds Bob's inbox")
    fields = a_page.action("send").fields
    assert "text" in fields and "sealed" not in fields, "an unkeyed connection takes plain messages (30 §3)"
    assert {o["value"] for o in fields["urgency"]["options"]} == {"digest", "hold"}, \
        "a new view's policy allows digest and below (30 §2.1)"

    post = M.plain("Saw your bike.")
    out = M.send(p.alice, a_page, post)
    mine = M.wait_message(p.alice, p.a, post["id"], lambda m: m.get("delivery") == "delivered",
                          what="Alice's message delivered")
    assert mine["direction"] == "out" and mine["text"] == "Saw your bike." and mine["seq"] >= 1
    theirs = M.wait_message(p.bob, p.b, post["id"], what="Alice's message in Bob's conversation")
    assert theirs["direction"] == "in" and theirs["text"] == post["text"] and "delivery" not in theirs
    assert theirs["urgency"] == "digest" and theirs["kind"] == "text"

    if p.alice.run == "json":
        assert out.status == 201
        assert M.send(p.alice, a_page, post, expect="changed").status == 200, "the same id and body again: 200"
        M.send(p.alice, a_page, dict(post, text="else"), expect=409)

    b_page = M.wait_send(p.bob, p.b, what="Bob's send")
    reply = M.plain("It's mine.", urgency="hold")
    M.send(p.bob, b_page, reply)
    got = M.wait_message(p.alice, p.a, reply["id"], what="Bob's reply in Alice's conversation")
    assert got["direction"] == "in" and got["seq"] > mine["seq"]
    p.alice.get(M.by_id(M.conversation(p.alice, p.a), reply["id"])["links"]["self"]["href"])


def test_summary_last_message(pair):
    """12 §7 (decision 182): a connection summary carries the `messages` link and, once the
    conversation has one, its newest message; the list's ETag follows it."""
    p = pair
    _both(p)

    def summary(c, conn):
        return flows.connections(c).item("connections", id=conn["id"])

    a0 = summary(p.alice, p.a)
    assert a0.link("messages") == p.alice.refetch(p.a).link("messages"), \
        "the summary's messages link is the connection's"
    assert "last-message" not in a0, "no last-message while the conversation is empty"
    before = p.alice.request("GET", flows.connections(p.alice).url, accept=JSON).headers.get("etag")

    page = M.wait_send(p.alice, p.a, what="Alice's send")
    post = M.plain("A list row.")
    M.send(p.alice, page, post)
    mine = M.by_id(M.conversation(p.alice, p.a), post["id"])
    lm = summary(p.alice, p.a)["last-message"]
    assert lm == {"seq": mine["seq"], "at": mine["at"], "direction": "out"}
    after = p.alice.request("GET", flows.connections(p.alice).url, accept=JSON).headers.get("etag")
    assert after != before, "the list's ETag changes with a message sent"

    theirs = M.wait_message(p.bob, p.b, post["id"], what="Alice's message in Bob's conversation")
    lm = summary(p.bob, p.b)["last-message"]
    assert lm == {"seq": theirs["seq"], "at": theirs["at"], "direction": "in"}


def test_policy(pair, visitor):
    """30 §2.1 and §3: may-send false hides the inbox and the peer loses send; urgency narrows."""
    p = pair
    _both(p)
    M.wait_send(p.bob, p.b, what="Bob's send")
    inbox = M.inbox_of(visitor, p.a_side)
    a = p.alice.refetch(p.a)
    assert a["policy"] == "view" and a["may-send"] is True and a["kinds"] == ["text"] and a["urgency"] == "digest"

    p.alice.act(a, "policy", {"may-send": False})
    a = p.alice.refetch(p.a)
    assert a["policy"] == "own" and a["may-send"] is False
    assert visitor.request("GET", p.a_side, accept=JSON).json()["links"].get("inbox") is None
    assert visitor.request("GET", inbox, accept=JSON).status_code == 404, "a hidden inbox answers 404 (30 §3)"
    flows.poll(lambda: not M.conversation(p.bob, p.b).has("send"), 15,
               what="Bob's send going once Alice's host posts changed")

    p.alice.act(a, "policy", {"may-send": True, "urgency": "hold"})
    page = flows.poll(lambda: (lambda c: c if c.has("send") else None)(M.conversation(p.bob, p.b)), 15,
                      what="Bob's send coming back")
    assert [o["value"] for o in page.action("send").fields["urgency"]["options"]] == ["hold"]
    M.send(p.bob, page, M.plain("too loud", urgency="digest"), expect=422)

    p.alice.act(p.alice.refetch(p.a), "policy", {"use-view": True})
    assert p.alice.refetch(p.a)["policy"] == "view"
    view = p.alice.get(p.view.self_url)
    assert view["may-send"] is True and view["urgency"] == "digest"
    p.alice.act(view, "policy", {"urgency": "interrupt", "kinds": ["text", "file"]})
    view = p.alice.refetch(view)
    assert view["urgency"] == "interrupt" and set(view["kinds"]) == {"text", "file"}
    a = p.alice.refetch(p.a)
    assert a["urgency"] == "interrupt", "a connection on the view's policy follows the view"


def test_keyed_turns_sealed(pair):
    """30 §3 (decision 224): a host that comes to hold its peer's key set posts `changed`, so the
    peer sees the sealed send within seconds, with no refresh by either owner."""
    p = pair
    _both(p)
    for c, conn, who in ((p.alice, p.a, "Alice"), (p.bob, p.b, "Bob")):
        fields = M.wait_send(c, conn, what=f"{who}'s plain send").action("send").fields
        assert "sealed" not in fields, "an unkeyed connection takes plain messages (30 §3)"
    a_o, b_o = keyed.keyed(p.alice), keyed.keyed(p.bob)
    keyed.wait_theirs_keys(p.alice, p.a, lambda k: k.get("jws") == b_o.jws, what="Alice's host holding Bob's key set")
    keyed.wait_theirs_keys(p.bob, p.b, lambda k: k.get("jws") == a_o.jws, what="Bob's host holding Alice's key set")

    def sealed(c, conn):
        page = M.conversation(c, conn)
        return page if page.has("send") and "sealed" in page.action("send").fields else None
    flows.poll(lambda: sealed(p.alice, p.a), 10, what="Alice's send turning sealed, unasked")
    flows.poll(lambda: sealed(p.bob, p.b), 10, what="Bob's send turning sealed, unasked")


def test_must_ignore_across_levels(pair, alice, bob, hop):
    """30 §10 and 32 §5: a level 3 host and a level 1 or 2 peer still connect, key and exchange
    cards; the level 3 side's conversation shows no send."""
    p = pair
    a3 = p.alice.refetch(p.a).link("messages") is not None
    b3 = p.bob.refetch(p.b).link("messages") is not None
    if a3 == b3:
        pytest.skip("both hosts are at the same level; this is for a level 3 host with a lower peer")
    keyed.keyed(alice)
    keyed.keyed(bob)
    keyed.wait_theirs_keys(alice, p.a, lambda k: True, what="Alice's host holding Bob's key set")
    keyed.wait_theirs_keys(bob, p.b, lambda k: True, what="Bob's host holding Alice's key set")
    p.fresh()
    assert p.a["state"] == p.b["state"] == "active"
    assert p.a["theirs"]["card"] and p.b["theirs"]["card"]
    c, conn = (alice, p.a) if a3 else (bob, p.b)
    lower = hop.get(p.b_side if a3 else p.a_side)
    assert lower.link("inbox") is None, "the lower peer's side shows no inbox"
    time.sleep(2)
    page = M.conversation(c, conn)
    assert not page.has("send"), "no inbox on the lower peer's side, so no send (30 §10)"


# -- a fake peer posting to Alice's inbox ---------------------------------------------------------

def test_inbox_checks_plain(alice, hop, fake, request):
    """30 §5: the order of the checks, 202, the retry, 409, and 410 once ended."""
    M.level3(alice)
    fc = M.fake_contact(alice, hop, fake, request.node.name)
    inbox = M.inbox_of(hop, fc.a_side)
    box = hop.request("GET", inbox, accept=JSON)
    assert box.status_code == 200 and box.json()["type"] == "inbox"
    fields = box.json()["actions"]["send"]["fields"]
    assert "text" in fields and "sealed" not in fields and "file" not in fields

    def refused(body, field):
        out = M.post_inbox(hop, inbox, body, expect=422)
        assert field in _fields(out), f"{body} should be refused naming {field}, got {_fields(out)}"

    good = M.plain("hi from the fake")
    refused(dict(good, id="short", kind="signal"), "id")
    refused(dict(good, kind="signal", urgency="interrupt"), "kind")
    refused(dict(good, urgency="interrupt"), "urgency")
    refused(dict(good, urgency="loud"), "urgency")
    refused(dict(good, sealed={"type": "sealed"}), "sealed")
    refused({k: v for k, v in good.items() if k != "text"}, "text")
    refused(dict(good, text="x" * 2001), "text")
    refused(M.retract("not an id!"), "retracts")
    refused(dict(good, kind="request", fields=["tel"]), "kind")
    out = hop.post_raw(inbox, json.dumps(good).encode(), "text/plain", expect="any", headers={"Accept": JSON})
    assert out.status == 415, f"a body that is not JSON by its type: {out.status}"
    out = M.post_inbox(hop, inbox, b"{not json", expect="any")
    assert out.status == 400, f"a body that is not JSON: {out.status}"

    assert M.post_inbox(hop, inbox, good).status == 202
    assert M.post_inbox(hop, inbox, good).status == 202, "the same id and body again is a retry"
    M.post_inbox(hop, inbox, dict(good, text="changed"), expect=409)
    m = M.wait_message(alice, fc.conn, good["id"], what="the fake's message")
    assert m["direction"] == "in" and m["text"] == good["text"]
    page = M.conversation(alice, fc.conn)
    assert sum(1 for x in page["messages"] if x["id"] == good["id"]) == 1

    back = M.retract(good["id"])
    assert M.post_inbox(hop, inbox, back).status == 202
    r = M.wait_message(alice, fc.conn, back["id"])
    assert r["kind"] == "retract" and r["retracts"] == good["id"]

    alice.act(alice.refetch(fc.conn), "end")
    assert M.post_inbox(hop, inbox, M.plain("late")).status == 410, "an ended side's inbox answers 410"


def test_inbox_keyed(alice, hop, fake, request):
    """30 §3, §4, §5: a keyed inbox takes only sealed posts signed by the peer's host key; files
    and retract; the file box served as posted."""
    M.level3(alice)
    owner = keyed.keyed(alice)
    fc = M.fake_contact(alice, hop, fake, request.node.name, keyed_=True)
    keyed.wait_theirs_keys(alice, fc.conn, lambda k: True, what="Alice's host holding the fake's key set")
    conn = alice.refetch(fc.conn)
    alice.act(conn, "policy", {"may-send": True, "kinds": ["text", "file"], "urgency": "digest"})
    inbox = M.inbox_of(hop, fc.a_side)
    r = hop.request("GET", inbox, accept=JSON)
    fields = r.json()["actions"]["send"]["fields"]
    assert "sealed" in fields and "file" in fields and "text" not in fields
    assert K.response_verifies(r.headers, 200, r.content, inbox, keyed.host_key(alice)), \
        "the inbox answer is signed as a side is (30 §3)"

    good = M.sealed(fc.person, owner.person)
    out = M.post_inbox(hop, inbox, good, expect="any")
    assert out.status == 401, "an unsigned post to a keyed inbox is 401 (30 §5)"
    assert out.response.headers.get("www-authenticate", "").startswith("Signature")

    def refused(body, field):
        out = M.post_inbox(hop, inbox, body, host=fc.host, expect=422)
        assert field in _fields(out), f"refused naming {field}, got {_fields(out)}"

    refused(M.plain("in clear"), "text")
    refused(dict(good, text="beside"), "text")
    refused(dict(good, sealed=dict(good["sealed"], to=[])), "sealed")
    stranger = K.Person()
    refused(M.sealed(fc.person, stranger), "sealed")
    refused(dict(good, kind="file"), "file")
    f = M.sealed(fc.person, owner.person, "file", data=b"a small file")
    refused(dict(f, file={"iv": "AAAA", "ct": f["file"]["ct"]}), "file")

    assert M.post_inbox(hop, inbox, good, host=fc.host).status == 202
    m = M.wait_message(alice, fc.conn, good["id"], what="the sealed message")
    assert m["sealed"] == good["sealed"], "the host keeps the seal exactly as posted"
    assert "text" not in m
    assert M.open_sealed(m["sealed"], owner.person)["text"] == "sealed hello"

    assert M.post_inbox(hop, inbox, f, host=fc.host).status == 202
    m = M.wait_message(alice, fc.conn, f["id"], what="the file message")
    href = m["links"]["file"]["href"]
    got = alice.request("GET", href, accept=JSON)
    assert got.status_code == 200 and got.headers["content-type"].startswith("application/json")
    assert got.json() == f["file"]
    meta = M.open_sealed(m["sealed"], owner.person)["file"]
    assert M.open_box(got.json(), meta) == b"a small file"
    again = alice.request("GET", href, accept=JSON, headers={"If-None-Match": got.headers["etag"]})
    assert again.status_code == 304

    back = M.sealed(fc.person, owner.person, "retract", urgency="hold", retracts=good["id"])
    assert M.post_inbox(hop, inbox, back, host=fc.host).status == 202
    assert M.wait_message(alice, fc.conn, back["id"])["kind"] == "retract"


def test_paging_and_etag(alice, hop, fake, request):
    """12 §12: pages of 50, earlier and later, and 304 until something changes."""
    M.level3(alice)
    fc = M.fake_contact(alice, hop, fake, request.node.name)
    inbox = M.inbox_of(hop, fc.a_side)
    sent = []
    for i in range(55):
        body = M.plain(f"number {i}", urgency="hold")
        assert M.post_inbox(hop, inbox, body).status == 202
        sent.append(body["id"])
    page = M.conversation(alice, fc.conn)
    assert [m["id"] for m in page["messages"]] == sent[5:], "the newest 50, oldest first"
    seqs = [m["seq"] for m in page["messages"]]
    assert seqs == sorted(seqs) and len(set(seqs)) == 50
    assert page.link("later") is None and page.link("earlier")
    older = alice.get(page.link("earlier"))
    assert [m["id"] for m in older["messages"]] == sent[:5]
    assert older.link("earlier") is None and older.link("later")
    assert not older.has("send"), "send is shown on the newest page only"

    url = page.self_url
    tag = alice.request("GET", url, accept=JSON).headers["etag"]
    assert alice.request("GET", url, accept=JSON, headers={"If-None-Match": tag}).status_code == 304
    assert M.post_inbox(hop, inbox, M.plain("one more", urgency="hold")).status == 202
    r = alice.request("GET", url, accept=JSON, headers={"If-None-Match": tag})
    assert r.status_code == 200 and r.headers["etag"] != tag


# -- Alice sending to the fake --------------------------------------------------------------------

def test_delivery_retry_and_failure(alice, hop, fake, request):
    """30 §8: a 5xx is tried again; a 422 is failed with reason 422."""
    M.level3(alice)
    fc = M.fake_contact(alice, hop, fake, request.node.name)
    page = M.wait_send(alice, fc.conn, what="Alice's send once her host holds the fake's inbox")
    fc.side.inbox_answers[:] = [503]
    post = M.plain("first try fails")
    M.send(alice, page, post)
    m = M.wait_message(alice, fc.conn, post["id"], lambda m: m.get("delivery") == "delivered", timeout=30,
                       what="delivery after the peer came back")
    posts = fake.requests_to(fc.side, "POST", "/inbox")
    assert len(posts) >= 2, "a 503 is tried again (30 §8)"
    assert json.loads(posts[-1].body) == post, "the peer's inbox gets the body the owner sent"

    fc.side.inbox_answers[:] = [422]
    bad = M.plain("refused by the peer")
    M.send(alice, M.conversation(alice, fc.conn), bad)
    m = M.wait_message(alice, fc.conn, bad["id"], lambda m: m.get("delivery") == "failed",
                       what="failed after the peer's 422")
    assert m["reason"] == "422"
