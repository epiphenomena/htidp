"""30, 31, 32 on the Python host: the inbox, the conversation, delivery, the contact form, pushes."""

from __future__ import annotations

import asyncio
import base64
import json
import secrets

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from conftest import ALICE, BOB, FAKE, conform
from helpers import connect, setup_alice, setup_bob
from htidp_host import webpush
from test_owner import ok, send

pytestmark = pytest.mark.anyio


def mid() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b"=").decode()


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


async def pair(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    a, b = await connect(net, alice, bob)
    await net.settle()
    a = (await alice.get(a["links"]["self"]["href"])).json()
    b = (await bob.get(b["links"]["self"]["href"])).json()
    return a, b


def text(body: str = "hello", urgency: str = "digest", **extra) -> dict:
    return {"id": mid(), "kind": "text", "urgency": urgency, "text": body, **extra}


async def bob_inbox(net, b) -> str:
    """Bob's side, the one Alice reads, links his inbox."""
    host = net.host(BOB)
    side = host.side_url(host.connection("bob", b["id"])["secret"])
    data = (await net.client(BOB).get(side)).json()
    return data["links"]["inbox"]["href"]


async def test_conversation_both_ways(net, alice, bob):
    a, b = await pair(net, alice, bob)
    assert a["links"]["messages"] and b["links"]["messages"]
    page = await conform(alice, a["links"]["messages"]["href"])
    assert page["messages"] == [] and "send" in page["actions"]
    fields = page["actions"]["send"]["fields"]
    assert "text" in fields and "sealed" not in fields  # no keys on either side

    post = text("Saw your bike.")
    r = await alice.post(page["actions"]["send"]["href"], json=post)
    assert r.status_code == 201, r.text
    assert r.json()["delivery"] == "sent"
    again = await alice.post(page["actions"]["send"]["href"], json=post)
    assert again.status_code == 200
    other = await alice.post(page["actions"]["send"]["href"], json=dict(post, text="else"))
    assert other.status_code == 409

    await net.tick()
    mine = await conform(alice, r.headers["location"])
    assert mine["delivery"] == "delivered" and mine["direction"] == "out"
    theirs = await conform(bob, b["links"]["messages"]["href"])
    assert [m["text"] for m in theirs["messages"]] == ["Saw your bike."]
    assert theirs["messages"][0]["direction"] == "in"
    await conform(bob, theirs["messages"][0]["links"]["self"]["href"])


async def test_inbox_checks(net, alice, bob):
    a, b = await pair(net, alice, bob)
    inbox = await bob_inbox(net, b)
    stranger = net.client(BOB)
    await conform(stranger, inbox)
    # Each 422 in the order of 30, section 5.
    for bad, field in [
        (dict(text(), id="short"), "id"),
        (dict(text(), kind="file"), "kind"),
        (dict(text(), urgency="interrupt"), "urgency"),
        (dict(text(), text="x" * 2001), "text"),
    ]:
        r = await stranger.post(inbox, json=bad)
        assert r.status_code == 422, (bad, r.status_code, r.text)
    r = await stranger.post(inbox, content=b"[1]", headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    r = await stranger.post(inbox, content=b"x", headers={"Content-Type": "text/plain"})
    assert r.status_code == 415
    post = text()
    assert (await stranger.post(inbox, json=post)).status_code == 202
    assert (await stranger.post(inbox, json=post)).status_code == 202
    assert (await stranger.post(inbox, json=dict(post, text="no"))).status_code == 409
    assert (await stranger.put(inbox, json=post)).status_code == 405
    # A form post, as the inbox page sends it.
    r = await send(stranger, inbox, "html", {"id": mid(), "kind": "text", "urgency": "hold", "text": "form"})
    assert r.status_code == 303


async def test_policy_hides_and_ends(net, alice, bob):
    a, b = await pair(net, alice, bob)
    inbox = await bob_inbox(net, b)
    stranger = net.client(BOB)
    # Bob stops Alice from sending: her inbox link goes, the inbox answers 404, and Alice learns of it.
    r = await bob.post(b["actions"]["policy"]["href"], json={"use-view": False, "may-send": False,
                                                             "kinds": ["text"], "urgency": "hold"})
    assert r.status_code == 200, r.text
    assert r.json()["may-send"] is False
    assert (await stranger.get(inbox)).status_code == 404
    await net.settle()
    page = (await alice.get(a["links"]["messages"]["href"])).json()
    assert "send" not in page["actions"]
    assert (await alice.post(a["links"]["messages"]["href"] + "/send", json=text())).status_code == 409
    # Back to the view's policy; the view itself allows files and interrupt.
    view = (await bob.get("/u/bob/views/v1")).json()
    r = await bob.post(view["actions"]["policy"]["href"], json={"may-send": True, "kinds": ["text", "file"],
                                                                "urgency": "interrupt"})
    assert r.status_code == 200, r.text
    await conform(bob, "/u/bob/views/v1")
    r = await bob.post(b["actions"]["policy"]["href"], json={"use-view": True})
    assert r.status_code == 200, r.text
    await net.settle()
    page = (await alice.get(a["links"]["messages"]["href"])).json()
    kinds = [o["value"] for o in page["actions"]["send"]["fields"]["kind"]["options"]]
    assert "file" in kinds
    # The end: 410.
    r = await alice.post(a["actions"]["end"]["href"], json={})
    assert r.status_code in (200, 204), r.text
    await net.settle()
    assert (await stranger.post(inbox, json=text())).status_code in (404, 410)


async def test_paging_and_etag(net, alice, bob):
    a, b = await pair(net, alice, bob)
    inbox = await bob_inbox(net, b)
    stranger = net.client(BOB)
    for i in range(55):
        assert (await stranger.post(inbox, json=text(f"n{i}", "hold"))).status_code == 202
    url = b["links"]["messages"]["href"]
    newest = await conform(bob, url)
    assert len(newest["messages"]) == 50 and newest["messages"][-1]["seq"] == 55
    assert "earlier" in newest["links"] and "later" not in newest["links"]
    earlier = await conform(bob, newest["links"]["earlier"]["href"])
    assert [m["seq"] for m in earlier["messages"]] == [1, 2, 3, 4, 5]
    assert "send" not in earlier["actions"]
    later = (await bob.get(earlier["links"]["later"]["href"])).json()
    assert later["messages"][0]["seq"] == 6
    r = await bob.get(url)
    again = await bob.get(url, headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
    await stranger.post(inbox, json=text("one more", "hold"))
    assert (await bob.get(url, headers={"If-None-Match": r.headers["etag"]})).status_code == 200


async def test_delivery_retries_then_fails(net, alice, bob):
    a, b = await pair(net, alice, bob)
    send_url = a["links"]["messages"]["href"] + "/send"
    net.down.add("127.0.0.1:8102")
    r = await alice.post(send_url, json=text("are you there"))
    assert r.status_code == 201
    await net.tick()
    assert (await alice.get(r.headers["location"])).json()["delivery"] == "sent"
    net.down.clear()
    await net.tick(3600)
    assert (await alice.get(r.headers["location"])).json()["delivery"] == "delivered"

    # A message their inbox refuses fails at once, with the reason.
    row = net.host(ALICE).connection("alice", a["id"])
    held = dict(row["peer_inbox"])
    held["fields"] = dict(held["fields"], urgency={"type": "text", "required": True,
                                                  "options": [{"value": "interrupt", "label": "Interrupt"}]})
    net.host(ALICE).save(row, peer_inbox=held)
    r = await alice.post(send_url, json=text("now", "interrupt"))
    assert r.status_code == 201, r.text
    await net.tick()
    m = (await alice.get(r.headers["location"])).json()
    assert m["delivery"] == "failed" and m["reason"], m

    # Seven days of no answer: failed, timeout.
    net.down.add("127.0.0.1:8102")
    r = await alice.post(send_url, json=text("lost"))
    for _ in range(30):
        await net.tick(6 * 3600)
    m = (await alice.get(r.headers["location"])).json()
    assert m["delivery"] == "failed" and m["reason"] == "timeout", m


async def test_contact_form(net, alice):
    await setup_alice(alice)
    form = await conform(alice, "/u/alice/contact-form")
    assert form["on"] is False and "url" not in form
    r = await alice.post(form["actions"]["update"]["href"], json={"on": True})
    assert r.status_code == 200
    url = r.json()["url"]
    public = net.client(ALICE)
    page = await conform(public, url)
    assert page["type"] == "contact-form"
    note = {"name": "Carol", "email": "carol@c.example", "message": "We met at the swap."}
    assert (await public.post(url + "/send", json={"name": "Carol", "message": "x"})).status_code == 422
    assert (await public.post(url + "/send", json=dict(note, email="nope"))).status_code == 422
    assert (await public.post(url + "/send", json=note)).status_code == 204
    r = await send(public, url + "/send", "html", note)
    assert r.status_code == 303 and r.headers["location"] == url + "/sent"
    await conform(public, url + "/sent")
    await send(public, url + "/send", "json", note)
    r = await public.post(url + "/send", json=note)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0

    reqs = await conform(alice, "/u/alice/requests")
    assert len(reqs["requests"]) == 3
    one = await conform(alice, reqs["requests"][0]["links"]["self"]["href"])
    r = await alice.post(one["actions"]["invite"]["href"], json={"view": "v2"})
    assert r.status_code == 201, r.text
    assert r.json()["uses-left"] == 1 and r.json()["view"] == "v2"
    two = reqs["requests"][1]["links"]["self"]["href"]
    assert (await alice.post(two + "/delete", json={})).status_code == 204
    assert len((await alice.get("/u/alice/requests")).json()["requests"]) == 1

    r = await alice.post(form["actions"]["update"]["href"], json={"renew": True})
    assert r.json()["url"] != url
    assert (await public.get(url)).status_code == 410
    r = await alice.post(form["actions"]["update"]["href"], json={"on": False})
    assert (await public.get(r.json().get("url") or url)).status_code in (404, 410)


async def test_contact_form_cap(net, alice):
    await setup_alice(alice)
    url = (await alice.post("/u/alice/contact-form/update", json={"on": True})).json()["url"]
    host = net.host(ALICE)
    for i in range(500):
        host.store.insert("requests", {"account": "alice", "id": f"x{i}", "name": "n", "tel": "1", "email": None,
                                       "message": "m", "received": net.now})
    r = await net.client(ALICE).post(url + "/send", json={"name": "a", "tel": "1", "message": "m"})
    assert r.status_code == 429


def device(path: str = "/push/1"):
    key = ec.generate_private_key(ec.SECP256R1())
    auth = secrets.token_bytes(16)
    return key, auth, {"endpoint": FAKE + path, "p256dh": b64u(webpush.public_bytes(key)), "auth": b64u(auth),
                       "name": "Laptop"}


async def test_pushes(net, alice, bob, fake):
    a, b = await pair(net, alice, bob)
    key, auth, sub = device()
    r = await alice.post("/u/alice/pushes/add", json=sub)
    assert r.status_code == 201, r.text
    pushes = await conform(alice, "/u/alice/pushes")
    await conform(alice, r.headers["location"])
    vapid = base64.urlsafe_b64decode(pushes["vapid"] + "==")
    assert (await alice.post("/u/alice/pushes/add", json=dict(sub, auth="AAAA"))).status_code == 422
    assert (await alice.post("/u/alice/pushes/add", json=dict(sub, endpoint="ftp://x/y"))).status_code == 422

    fake.set("/push/1", 201)
    # Alice lets Bob interrupt, then Bob sends one at interrupt and one at hold.
    r = await alice.post(a["actions"]["policy"]["href"], json={"use-view": False, "may-send": True,
                                                               "kinds": ["text"], "urgency": "interrupt"})
    assert r.status_code == 200, r.text
    await net.settle()
    send_url = b["links"]["messages"]["href"] + "/send"
    assert (await bob.post(send_url, json=text("now", "interrupt"))).status_code == 201
    assert (await bob.post(send_url, json=text("later", "hold"))).status_code == 201
    await net.tick()
    pushed = [body for path, body in fake.posts if path == "/push/1"]
    assert len(pushed) == 1
    notice = json.loads(webpush.decrypt(pushed[0], webpush.private_bytes(key), auth))
    assert notice["urgency"] == "interrupt" and notice["connection"] == a["id"]

    # A gone endpoint is dropped.
    fake.set("/push/1", 410)
    assert (await bob.post(send_url, json=text("again", "interrupt"))).status_code == 201
    await net.tick()
    assert (await alice.get("/u/alice/pushes")).json()["pushes"] == []
    assert vapid


async def test_twenty_pushes(net, alice):
    for i in range(20):
        _, _, sub = device(f"/push/{i}")
        assert (await alice.post("/u/alice/pushes/add", json=sub)).status_code == 201
    _, _, sub = device("/push/20")
    assert (await alice.post("/u/alice/pushes/add", json=sub)).status_code == 409
    p = (await alice.get("/u/alice/pushes")).json()["pushes"][0]
    assert (await alice.post(p["actions"]["remove"]["href"], json={})).status_code == 204


async def test_digest(net, alice, bob):
    a, b = await pair(net, alice, bob)
    owner = await conform(alice, "/u/alice")
    r = await alice.post(owner["actions"]["digest"]["href"], json={"digest-times": ["09:00"], "zone": "UTC"})
    assert r.status_code == 200, r.text
    assert r.json()["digest-times"] == ["09:00"]
    assert (await alice.post("/u/alice/digest", json={"zone": "Mars/Base"})).status_code == 422
    q = net.host(ALICE).open_stream("alice")
    send_url = b["links"]["messages"]["href"] + "/send"
    assert (await bob.post(send_url, json=text("for the digest"))).status_code == 201
    await net.tick()
    got = q.get_nowait()
    assert got["urgency"] == "digest" and got["connection"] == a["id"]
    await net.tick(86400)
    seen = []
    while not q.empty():
        seen.append(q.get_nowait())
    assert any(n.get("count") == 1 for n in seen), seen


async def test_event_stream(net, alice, bob):
    a, b = await pair(net, alice, bob)
    net.host(ALICE).config.events_wait = 0.5
    r = await alice.get("/u/alice/events")
    assert r.status_code == 200
    # The test transport hands back a body only once the stream closes, so it runs as a task.
    task = asyncio.create_task(alice.get("/u/alice/events", headers={"Accept": "text/event-stream"}))
    await asyncio.sleep(0.1)
    send_url = b["links"]["messages"]["href"] + "/send"
    assert (await bob.post(send_url, json=text("hi"))).status_code == 201
    await net.tick()
    r = await task
    assert r.headers["content-type"].startswith("text/event-stream")
    lines = r.text.splitlines()
    assert lines[0].startswith("retry:") and "event: notice" in lines
    data = [json.loads(x[5:]) for x in lines if x.startswith("data:")]
    assert any(n.get("connection") == a["id"] and n["urgency"] == "digest" for n in data), data
    assert net.host(ALICE).streams["alice"] == set()


async def test_level3_actions_as_forms(net, alice, bob):
    """The pages' own forms: policy, digest, send, contact form, pushes."""
    a, b = await pair(net, alice, bob)
    r = await send(alice, a["actions"]["policy"]["href"], "html",
                   {"may-send": True, "kinds": ["text", "request"], "urgency": "hold"}, lists=("kinds",))
    ok(r, "html", 200, a["links"]["self"]["href"])
    got = (await alice.get(a["links"]["self"]["href"])).json()
    assert got["kinds"] == ["text", "request"] and got["urgency"] == "hold" and got.get("policy") == "own"
    r = await send(alice, "/u/alice/digest", "html", {"digest-times": ["08:00", "18:00"], "zone": "America/Chicago"},
                   lists=("digest-times",))
    ok(r, "html", 200, ALICE + "/u/alice")
    assert (await alice.get("/u/alice")).json()["zone"] == "America/Chicago"
    await net.settle()
    page = (await bob.get(b["links"]["messages"]["href"])).json()
    assert "fields" in page["actions"]["send"]["fields"]
    r = await send(bob, page["actions"]["send"]["href"], "html",
                   {"id": mid(), "kind": "request", "urgency": "hold", "fields": ["tel", "email"]}, lists=("fields",))
    ok(r, "html", 201, page["links"]["self"]["href"])
    await net.tick()
    got = (await alice.get(a["links"]["messages"]["href"])).json()["messages"]
    assert got[-1]["kind"] == "request" and got[-1]["fields"] == ["tel", "email"]
    await conform(alice, a["links"]["messages"]["href"])
    r = await send(alice, "/u/alice/contact-form/update", "html", {"on": True})
    ok(r, "html", 200, ALICE + "/u/alice/contact-form")
    _, _, sub = device()
    r = await send(alice, "/u/alice/pushes/add", "html", sub)
    ok(r, "html", 201, ALICE + "/u/alice/pushes")
