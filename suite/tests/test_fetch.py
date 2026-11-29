"""00 §1 and §11: outside development mode, no plain http and no loopback, before any connection."""

from __future__ import annotations

import secrets
import time

import pytest

from harness import flows
from harness.fake import Tripwire


@pytest.fixture
def prod(hosts, pair_kinds, run):
    """Alice's kind of host, started without HTIDP_DEV. The suite still reaches it over loopback
    http; the rules under test are about what it fetches and accepts, not how it is served."""
    h = hosts.start(pair_kinds[0], f"nodev-{run}", dev=False)
    yield h
    h.stop()


def test_no_loopback_outside_dev(prod, people, run, host_a):
    bob = people.owner(prod, "bob", run)
    view = flows.views(bob).items("views")[0]["id"]
    trip = Tripwire()
    try:
        cs = flows.connections(bob)
        secret = secrets.token_urlsafe(16)
        # A URL the host may not fetch is 422 (12 §7): plain http fails rule 1, and an address
        # literal fails rule 2 without a lookup. A name that resolves to loopback is found only on
        # connecting, so 502 is allowed for it too.
        for url, allowed in ((f"http://127.0.0.1:{trip.port}/i/{secret}", {422}),
                             (f"https://127.0.0.1:{trip.port}/i/{secret}", {422}),
                             (f"https://[::1]:{trip.port}/i/{secret}", {422}),
                             (f"http://localhost:{trip.port}/i/{secret}", {422}),
                             (f"https://localhost:{trip.port}/i/{secret}", {422, 502})):
            out = bob.act(cs, "accept", {"invite": url, "view": view}, expect="any")
            assert out.status in allowed, f"accept of {url} outside dev answered {out.status}, not {allowed}"
            cs = flows.connections(bob)
        assert trip.count == 0, f"the host connected to loopback {trip.count} times outside development mode"
        assert flows.connections(bob).items("connections") == []
    finally:
        trip.close()


def test_connect_with_loopback_side_outside_dev(prod, people, run, visitor):
    alice = people.owner(prod, "alice", run)
    view = flows.views(alice).items("views")[0]["id"]
    inv = flows.make_invite(alice, view)
    page = visitor.get(inv["url"])
    trip = Tripwire()
    try:
        # 10 §3 step 3 rule 5: a side that fails rule 1 of the fetch rules is 422.
        visitor.post(page.action("connect"), {"side": f"http://127.0.0.1:{trip.port}/c/{secrets.token_urlsafe(16)}",
                                              "name": "Loopback"}, expect=422)
        assert alice.get(inv.self_url)["uses-left"] == 1
        # An https loopback literal passes rule 1, so the host may take it (201) or refuse it
        # (422); either way it must never connect to it when it checks the side (rule 2).
        out = visitor.post(page.action("connect"), {"side": f"https://127.0.0.1:{trip.port}/c/{secrets.token_urlsafe(16)}",
                                                    "name": "Loopback"}, expect="any")
        assert out.status in (201, 303, 422), out.status
        if out.status != 422:
            time.sleep(12)  # past the first check, which SHOULD come within 10 s
        assert trip.count == 0, f"the host connected to loopback {trip.count} times outside development mode"
    finally:
        trip.close()
