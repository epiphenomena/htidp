"""10 §2 and §3 step 6, after the 60 s invites of tests/test_aa_expiry_start.py have expired."""

from __future__ import annotations

import time

import pytest

from harness import flows

EXPIRES = 60


def test_expired_invite(long_alice, visitor, fake, expiring, run):
    alice = long_alice
    made = expiring.get((alice.base, run))
    if made is None:
        pytest.skip("tests/test_aa_expiry_start.py did not run in this session, so no invite is expiring")
    wait = made["made"] + EXPIRES + 1.5 - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    inv, page = made["invite"], made["page"]
    visitor.get(inv["url"], expect=410)
    alice.get(inv.self_url, expect=404)
    assert inv["id"] not in [i["id"] for i in flows.invites(alice).items("invites")], \
        "an expired invite leaves the owner's list (12 §6)"
    visitor.post(page.action("connect"), {"side": fake.side().url, "name": "Late"}, expect=410)
    visitor.post(page.action("leave-card"), {"name": "Late"}, expect=410)
    # 10 §3 step 6: a repeat still answers as the first time, after expiry.
    again = visitor.post(page.action("connect"), {"side": made["side"].url, "name": "Early"}, expect="created")
    assert again.location == made["location"]
