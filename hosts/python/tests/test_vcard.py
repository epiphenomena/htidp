"""11-card, section 6: the vCard form, held against the spec's own examples."""

import pytest

from conftest import ALICE, SPEC, check, conform, vcf_ok
from helpers import add, connect, setup_bob

pytestmark = pytest.mark.anyio


def unfold(raw: bytes) -> list[str]:
    return raw.decode("utf-8").replace("\r\n ", "").replace("\r\n\t", "").splitlines()


async def side_with(net, alice, bob, entries: list[dict]) -> dict:
    ids = [(await add(alice, "alice", **e))["id"] for e in entries]
    r = await alice.post("/u/alice/views/v2/update", json={"entries": ids})
    assert r.status_code == 200, r.text
    await setup_bob(bob)
    a, _ = await connect(net, alice, bob)
    return a


async def test_active_example_card(net, alice, bob, tmp_path):
    a = await side_with(net, alice, bob, [
        {"prop": "name", "value": "Alice Example"},
        {"prop": "tel", "value": "+15555550100"},
        {"prop": "email", "value": "alice@a.example"},
    ])
    visitor = net.client(ALICE)
    side = (await visitor.get(a["links"]["side"]["href"])).json()
    r = await visitor.get(side["links"]["vcard"]["href"])
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/vcard; charset=utf-8"
    assert r.headers["content-disposition"] == 'attachment; filename="Alice.vcf"'
    served = tmp_path / "connection.active.vcf"
    served.write_bytes(r.content)
    want = (SPEC / "examples" / "connection.active.vcf").read_bytes()
    assert unfold(served.read_bytes()) == unfold(want)  # property by property, in order
    vcf_ok("side", r.content, side)
    # The side resource itself answers text/vcard too, with the same body.
    same = await visitor.get(a["links"]["side"]["href"], headers={"Accept": "text/vcard"})
    assert same.content == r.content and same.headers["etag"] != (await visitor.get(a["links"]["side"]["href"])).headers["etag"]


async def test_labelled_example_card(net, alice, bob):
    a = await side_with(net, alice, bob, [
        {"prop": "photo", "value": "https://a.example/p/Tn4bV7cXq2Mw9KjR5sLh8A.jpg"},
        {"prop": "name", "value": "Alice Example"},
        {"prop": "tel", "value": "+15555550100", "label": "mobile"},
        {"prop": "email", "value": "alice@a.example"},
        {"prop": "email", "value": "alice@work.example", "label": "work"},
        {"prop": "adr", "label": "home", "street-address": "1 Main Street", "locality": "Springfield",
         "region": "IL", "postal-code": "62701", "country-name": "USA"},
        {"prop": "url", "value": "https://alice.example/"},
        {"prop": "bday", "value": "1990-04-12"},
    ])
    visitor = net.client(ALICE)
    side = await conform(visitor, a["links"]["side"]["href"])
    r = await visitor.get(side["links"]["vcard"]["href"])
    want = (SPEC / "examples" / "connection.labelled.vcf").read_bytes()
    assert unfold(r.content) == unfold(want)
    vcf_ok("side", r.content, side)


async def test_lines_end_in_crlf_and_fold_at_75(net, alice, bob):
    long_note = "x" * 300
    a = await side_with(net, alice, bob, [
        {"prop": "name", "value": "Alice Example"},
        {"prop": "note", "value": long_note},
    ])
    r = await net.client(ALICE).get(a["links"]["side"]["href"] + "/card.vcf")
    raw = r.content
    assert raw.endswith(b"\r\n")
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert all(len(line) <= 75 for line in raw.split(b"\r\n"))
    assert "NOTE:" + long_note in unfold(raw)
    check.failures.clear()
    check.read_vcf(raw)
