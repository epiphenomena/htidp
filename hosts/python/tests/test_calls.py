"""40 on the Python host: the 60-second lane of signals, the notice's kind and push TTL, the relay
servers, and the dev clock. Sealed calls between two hosts are the suite's (suite/tests/test_calls.py)."""

from __future__ import annotations

import json

import pytest

from conftest import ALICE, FAKE, conform
from conftest import SPEC
from htidp_host import calls, webpush
from htidp_host.host import iso
from test_messages import device, mid, pair

pytestmark = pytest.mark.anyio

CALL = json.loads((SPEC / "vectors" / "call.json").read_text())


def signal(urgency: str = "hold") -> dict:
    # The host cannot read a seal; the lane is about order and time, so a plain body does here.
    return {"id": mid(), "kind": "signal", "urgency": urgency, "text": "x"}


async def to_fake(net, a) -> dict:
    """Alice's connection, with Bob's inbox pointed at the fake peer."""
    host = net.host(ALICE)
    row = host.connection("alice", a["id"])
    host.save(row, peer_inbox=dict(row["peer_inbox"], href=FAKE + "/inbox"))
    return host.connection("alice", a["id"])


def queue(net, row: dict, post: dict) -> dict:
    host = net.host(ALICE)
    m = host.store_message(row, post, "out")
    host.store.add_job("deliver", row["account"], row["id"], host.now(), fold=True)
    return m


def delivery(net, row: dict, m: dict) -> tuple[str, str | None]:
    got = net.host(ALICE).message(row, m["id"])
    return got["delivery"], got["reason"]


async def test_signal_tries_for_sixty_seconds(net, alice, bob, fake):
    a, _ = await pair(net, alice, bob)
    row = await to_fake(net, a)
    fake.set("/inbox", 503)
    start = net.now
    m = queue(net, row, signal())
    text = queue(net, row, {"id": mid(), "kind": "text", "urgency": "hold", "text": "beside it"})
    tries = []
    seen = 0
    await net.tick()
    for _ in range(70):
        signal_posts = [b for p, b in fake.posts if p == "/inbox" and json.loads(b)["kind"] == "signal"]
        if len(signal_posts) > seen:
            tries.append(net.now - start)
            seen = len(signal_posts)
        if delivery(net, row, m)[0] == "failed":
            break
        await net.tick(1)
    assert tries == CALL["tries"]["tries"], tries
    assert delivery(net, row, m) == ("failed", "timeout")
    assert net.now - start == CALL["tries"]["stop"]
    # A text beside it keeps the 7-day schedule.
    assert delivery(net, row, text) == ("sent", None)


async def test_signals_one_at_a_time(net, alice, bob, fake):
    a, _ = await pair(net, alice, bob)
    row = await to_fake(net, a)
    fake.set("/inbox", 503)
    first = queue(net, row, signal())
    await net.tick()
    await net.tick(36)
    second = queue(net, row, signal())
    await net.tick()
    ids = {json.loads(b)["id"] for p, b in fake.posts if p == "/inbox"}
    assert ids == {first["id"]}, "the second went before the first was settled"
    fake.set("/inbox", 202)
    await net.tick(24)  # 60 seconds from the first
    assert delivery(net, row, first) == ("failed", "timeout")
    assert delivery(net, row, second) == ("delivered", None)


async def test_text_does_not_wait_on_signal(net, alice, bob, fake):
    """Decision 221: the two lanes do not wait on each other."""
    a, _ = await pair(net, alice, bob)
    row = await to_fake(net, a)
    fake.set("/inbox", 503)
    s = queue(net, row, signal())
    await net.tick()
    fake.set("/inbox", 202)
    t = queue(net, row, {"id": mid(), "kind": "text", "urgency": "hold", "text": "after the call"})
    await net.tick()
    assert delivery(net, row, t) == ("delivered", None)
    await net.tick(5)
    assert delivery(net, row, s) == ("delivered", None)


async def test_signal_notice_and_push(net, alice, bob, fake):
    a, _ = await pair(net, alice, bob)
    key, auth, sub = device()
    assert (await alice.post("/u/alice/pushes/add", json=sub)).status_code == 201
    fake.set("/push/1", 201)
    host = net.host(ALICE)
    row = host.connection("alice", a["id"])
    stream = host.open_stream("alice")
    for kind, urgency in (("signal", "interrupt"), ("text", "interrupt"), ("signal", "hold")):
        m = host.store_message(row, {"id": mid(), "kind": kind, "urgency": urgency}, "in")
        host.message_came(row, m)
    await net.tick()
    pushed = [(b, h) for (p, b), h in zip(fake.posts, fake.headers) if p == "/push/1"]
    assert len(pushed) == 2  # none at hold
    notices = [json.loads(webpush.decrypt(b, webpush.private_bytes(key), auth)) for b, _ in pushed]
    assert [n["kind"] for n in notices] == ["signal", "text"]
    assert [h["ttl"] for _, h in pushed] == ["60", "86400"]
    streamed = [stream.get_nowait() for _ in range(stream.qsize())]
    assert [n["kind"] for n in streamed] == ["signal", "text", "signal"]
    assert streamed[0] == notices[0]


async def test_ice_servers_none(net, alice):
    owner = (await alice.get("/u/alice")).json()
    url = owner["links"]["ice-servers"]["href"]
    data = await conform(alice, url)
    assert data["ice-servers"] == [] and "expires" not in data
    r = await alice.get(url)
    assert r.headers["cache-control"] == "no-store"
    assert (await net.client(ALICE).get(url)).status_code == 401


async def test_ice_servers_shared_secret(net):
    t = CALL["turn"]
    base = "http://127.0.0.1:8103"
    net.add(base, {"carol": "c"}, stun_urls=["stun:turn.a.example:3478"],
            turn_urls=t["ice-servers"][1]["urls"], turn_secret=t["secret"])
    carol = net.client(base, "c")
    url = base + "/u/carol/ice-servers"
    data = await conform(carol, url)
    host = net.host(base)
    ident = host.account_row("carol")["turn_id"]
    username, credential, expires = calls.turn_credential(t["secret"], ident, net.now)
    assert data["ice-servers"] == [t["ice-servers"][0], {"urls": t["ice-servers"][1]["urls"],
                                                         "username": username, "credential": credential}]
    assert data["expires"] == iso(expires)
    assert username == f"{int(net.now) + 86400}:{ident}" and "carol" not in ident
    # The same list again an hour on, and a new one after half a day.
    await net.tick(3600)
    assert (await carol.get(url)).json() == data
    await net.tick(12 * 3600)
    later = (await carol.get(url)).json()
    assert later["ice-servers"][1]["username"] == f"{int(net.now) + 86400}:{ident}"


async def test_ice_servers_cloudflare(net, fake, monkeypatch):
    monkeypatch.setattr(calls, "CF_API", FAKE + "/cf/{key}/generate")
    fake.set("/cf/k1/generate", 201, {"iceServers": [
        {"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:53"]},
        {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turn:turn.cloudflare.com:53?transport=udp"],
         "username": "cfuser", "credential": "cfpass"}]})
    base = "http://127.0.0.1:8104"
    net.add(base, {"dan": "d"}, cf_turn_key_id="k1", cf_turn_token="tok")
    dan = net.client(base, "d")
    data = await conform(dan, base + "/u/dan/ice-servers")
    assert data["ice-servers"] == [{"urls": ["stun:stun.cloudflare.com:3478"]},
                                   {"urls": ["turn:turn.cloudflare.com:3478?transport=udp"],
                                    "username": "cfuser", "credential": "cfpass"}]
    assert "expires" in data
    posts = [(b, h) for (p, b), h in zip(fake.posts, fake.headers) if p == "/cf/k1/generate"]
    assert len(posts) == 1  # the two reads of conform share one list
    assert json.loads(posts[0][0]) == {"ttl": 86400} and posts[0][1]["authorization"] == "Bearer tok"
    # Cloudflare down: an answer without it, and nothing kept.
    fake.set("/cf/k1/generate", 503)
    await net.tick(13 * 3600)
    assert (await dan.get(base + "/u/dan/ice-servers")).json()["ice-servers"] == []
    # A 201 with no iceServers is no answer either (238), and the next read asks again.
    fake.set("/cf/k1/generate", 201, {"result": "ok"})
    assert (await dan.get(base + "/u/dan/ice-servers")).json()["ice-servers"] == []
    fake.set("/cf/k1/generate", 201, {"iceServers": {"urls": "stun:stun.cloudflare.com:3478"}})
    assert (await dan.get(base + "/u/dan/ice-servers")).json()["ice-servers"] == [
        {"urls": ["stun:stun.cloudflare.com:3478"]}]


async def test_dev_clock(net, alice):
    host = net.host(ALICE)
    before = host.now()
    r = await net.client(ALICE).post("/dev/clock", json={"advance": 61})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert host.now() == before + 61
    assert (await net.client(ALICE).post("/dev/clock", json={"advance": -1})).status_code == 422
    host.config.dev = False
    assert (await net.client(ALICE).post("/dev/clock", json={"advance": 1})).status_code == 404
