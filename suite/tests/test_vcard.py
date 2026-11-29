"""11 §7: the vCard form of an invite and of an active side (SHOULD; skipped when not offered)."""

from __future__ import annotations

import pytest

from harness import flows, spec


def _vcard_link(res):
    href = res.link("vcard")
    if href is None:
        pytest.skip(f"{res.type} at {res.url} shows no vcard link: the host has no vCard form (11 §7, SHOULD)")
    return href


def _check(visitor, url, data, secret_urls):
    r = visitor.request("GET", url, accept="text/vcard")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/vcard"), r.headers["content-type"]
    assert "charset=utf-8" in r.headers["content-type"].lower().replace(" ", "")
    cd = r.headers.get("content-disposition", "")
    assert cd.startswith("attachment") and ".vcf" in cd, f"Content-Disposition {cd!r}"
    assert "private" in r.headers.get("cache-control", "") and r.headers.get("referrer-policy") == "no-referrer"
    assert "etag" in r.headers
    raw = r.content
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), "vCard lines end in CRLF"
    for line in raw.split(b"\r\n"):
        assert len(line) <= 75, f"vCard line over 75 bytes: {line[:80]!r}"
    errs = spec.vcard_errors(url, raw, data)
    assert not errs, "\n".join(errs)
    unfolded = raw.replace(b"\r\n ", b"").replace(b"\r\n\t", b"")
    for s in secret_urls:
        assert s.encode() not in unfolded, f"the vCard holds the secret URL {s}"
    return r


def _rich(alice, tag):
    ids = [flows.add_entry(alice, "name", "Alice Vcard")["id"],
           flows.add_entry(alice, "tel", "+15555550100", label="mobile")["id"],
           flows.add_entry(alice, "tel", "ext. 12, ask for Al")["id"],
           flows.add_entry(alice, "email", "alice@work.example", label="work")["id"],
           flows.add_entry(alice, "adr", label="home", street_address="1 Main Street; Rear", locality="Springfield",
                           region="IL", postal_code="62701", country_name="USA")["id"],
           flows.add_entry(alice, "bday", "--04-12")["id"],
           flows.add_entry(alice, "note", "A long note, with commas; semicolons and a backslash \\ " * 3)["id"],
           flows.add_entry(alice, "x-shoe", "44")["id"]]
    return flows.make_view(alice, f"vCard {tag}"[:40], ids)


def test_invite_vcard(alice, visitor, request):
    view = _rich(alice, request.node.name)
    inv = flows.make_invite(alice, view["id"])
    page = visitor.get(inv["url"])
    href = _vcard_link(page)
    _check(visitor, href, page.data, [inv["url"], href])
    r = visitor.request("GET", href, accept="application/json")
    assert r.headers["content-type"].startswith("text/vcard"), "the vcard link answers vCard whatever Accept says"
    # Accept: text/vcard on the invite's own URL
    r = _check(visitor, inv["url"], page.data, [inv["url"]])
    tags = {visitor.request("GET", inv["url"], accept=a).headers["etag"]
            for a in ("text/vcard", "application/json", "text/html")}
    assert len(tags) == 3, "the three forms have different ETags (00 §12)"


def test_side_vcard(alice, bob, visitor, request):
    p = flows.connect_pair(alice, bob, request.node.name)
    view = alice.get(p.view.url)
    alice.act(view, "update", {"entries": _rich(alice, request.node.name)["entries"]})
    side = visitor.get(p.a_side)
    href = _vcard_link(side)
    r = _check(visitor, href, side.data, [p.a_side, p.b_side, href])
    text = r.content.decode()
    assert "TEL;VALUE=uri;TYPE=cell:tel:+15555550100" in text or "TEL;TYPE=cell;VALUE=uri:tel:+15555550100" in text
    assert "FN:Alice Vcard" in text
    alice.act(p.fresh().a, "end")
    assert visitor.request("GET", href).status_code == 410, "an ended side's vcard URL answers 410 (11 §7)"


def test_vcard_name_fallback(pair, visitor):
    """11 §7: FN is the side's name when the card has no name entry."""
    side = visitor.get(pair.a_side)
    href = _vcard_link(side)
    text = visitor.request("GET", href).content.decode()
    assert f"FN:{side['name']}" in text.replace("\r\n ", "")
