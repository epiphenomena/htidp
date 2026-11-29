"""Starts the clock for tests/test_zz_expiry.py: invites that expire in 60 s (10 §2), made first so
the suite does not wait for them. One connection is made through each before it expires."""

from __future__ import annotations

import time

from harness import flows


def test_make_expiring_invite(long_alice, visitor, fake, expiring, run):
    alice = long_alice
    view = flows.make_view(alice, f"Expiring {run}")
    inv = flows.make_invite(alice, view["id"], uses=5, expires=60)
    made = time.monotonic()
    page = visitor.get(inv["url"])
    side = fake.side(name=f"Early {run}")
    out = visitor.act(page, "connect", {"side": side.url, "name": "Early"}, expect="created")
    expiring[(alice.base, run)] = {"invite": inv, "page": page, "side": side, "made": made,
                                   "location": out.location}
