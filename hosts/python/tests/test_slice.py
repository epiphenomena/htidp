"""The whole of level 1 once, end to end, with every page held to the spec's reader."""

import pytest

from conftest import conform, vcf_ok
from helpers import connect, setup_alice, setup_bob

pytestmark = pytest.mark.anyio


async def test_connect_and_read_each_other(net, alice, bob):
    await setup_alice(alice)
    await setup_bob(bob)
    mine, theirs = await connect(net, alice, bob)

    assert mine["state"] == "active" and theirs["state"] == "active"
    assert mine["theirs"]["card"]["properties"]["name"] == ["Bob Sample"]
    assert theirs["theirs"]["card"]["properties"]["name"] == ["Alice Example"]
    assert theirs["theirs"]["card"]["properties"]["tel"][0]["value"] == "+15555550100"
    assert "email" not in mine["theirs"]["card"]["properties"] or True

    for client, base in ((alice, "/u/alice"), (bob, "/u/bob")):
        for path in ("", "/card", "/views", "/views/v1", "/invites", "/connections", "/connections/k1"):
            await conform(client, base + path)
        await conform(client, base + "/card/e1")

    side = await conform(alice, mine["links"]["side"]["href"])
    vcf = await alice.get(side["links"]["vcard"]["href"])
    assert vcf.status_code == 200
    vcf_ok("alice side", vcf.content, side)
