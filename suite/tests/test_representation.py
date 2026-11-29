"""00: the two forms at one URL, action request bodies, errors, lists, caching."""

from __future__ import annotations

import json

import pytest

from harness import flows
from harness.client import FORM, JSON, negotiate

NEGOTIATION = [
    ("application/json", "json"),
    ("text/html", "html"),
    ("*/*", "html"),
    ("application/*", "html"),
    ("text/*", "html"),
    ("application/xml", "html"),
    ("application/json;q=0", "html"),
    ("application/json;q=0.5, text/html", "html"),
    ("text/html;q=0.5, application/json", "json"),
    ("text/html;q=0.5, application/json;q=0.5", "json"),
    ("text/html, application/json", "json"),
    ("text/vcard", "vcard"),
    ("text/vcard;q=0.9, application/json;q=0.9", "json"),
    ("text/vcard, text/html;q=0.9", "vcard"),
    ("text/html, text/vcard", "vcard"),
    ("application/json;q=0.1, */*", "json"),
    ("APPLICATION/JSON", "json"),
]

TYPES = {"json": "application/json", "html": "text/html", "vcard": "text/vcard"}


def _form_of(r) -> str:
    ctype = r.headers.get("content-type", "")
    for form, media in TYPES.items():
        if ctype.startswith(media):
            return form
    return ctype


def _vcard_offered(c, url) -> bool:
    return c.request("GET", url, accept="text/vcard", check=False).headers.get(
        "content-type", "").startswith("text/vcard")


@pytest.mark.parametrize("accept,expect", NEGOTIATION, ids=[a or "none" for a, _ in NEGOTIATION])
def test_negotiation_owner(alice, accept, expect):
    """The owner resource has no vCard form, so text/vcard is ignored there (00 §2 rule 1)."""
    alice.sign_in()
    want = negotiate(accept, vcard=False)
    # The base URL is the host profile's, not a resource of the spec, and may redirect to the owner
    # resource whatever Accept says; the owner resource is what is tested.
    r = alice.request("GET", alice.base + "/", accept=accept, check=False)
    if r.status_code in (302, 303, 307):
        r = alice.request("GET", r.headers["location"], accept=accept)
    assert r.status_code == 200, r.text[:300]
    assert _form_of(r) == want, f"Accept {accept!r} got {r.headers.get('content-type')}, expected {want}"


@pytest.mark.parametrize("accept,expect", NEGOTIATION, ids=[a or "none" for a, _ in NEGOTIATION])
def test_negotiation_invite(alice, visitor, accept, expect, request):
    inv = _shared_invite(alice, request)
    offered = _vcard_offered(visitor, inv["url"])
    want = negotiate(accept, vcard=offered)
    if expect == "vcard" and not offered:
        assert want != "vcard"
    r = visitor.request("GET", inv["url"], accept=accept)
    assert r.status_code == 200, f"Accept {accept!r} got {r.status_code}"
    assert _form_of(r) == want, f"Accept {accept!r} got {r.headers.get('content-type')}, expected {want}"


_INVITES: dict = {}


def _shared_invite(alice, request):
    key = (alice.base, alice.run)
    if key not in _INVITES:
        e = flows.add_entry(alice, "email", "neg@a.example")
        v = flows.make_view(alice, "Negotiation", [e["id"]])
        _INVITES[key] = flows.make_invite(alice, v["id"], uses=1000)
    return _INVITES[key]


def test_no_accept_header_gets_html(alice, visitor, request):
    inv = _shared_invite(alice, request)
    req = visitor.anon.build_request("GET", inv["url"])  # httpx adds Accept: */*; take it out
    del req.headers["accept"]
    r = visitor.anon.send(req)
    assert r.status_code == 200 and _form_of(r) == "html"
    assert "accept" in r.headers.get("vary", "").lower()


def test_head(alice, visitor, request):
    inv = _shared_invite(alice, request)
    g = visitor.request("GET", inv["url"])
    h = visitor.request("HEAD", inv["url"])
    assert h.status_code == 200
    assert h.content == b""
    assert h.headers.get("etag") == g.headers.get("etag")
    assert h.headers.get("content-type") == g.headers.get("content-type")


def test_wrong_method(alice, visitor, request):
    inv = visitor.get(_shared_invite(alice, request)["url"])
    for method in ("PUT", "DELETE", "PATCH"):
        r = visitor.request(method, inv.url)
        assert r.status_code == 405, f"{method} {inv.url} answered {r.status_code}"
        assert "GET" in r.headers["allow"]
    action = inv.action("leave-card")
    if action.href != inv.url:
        r = visitor.request("GET", action.href)
        assert r.status_code == 405, f"GET {action.href} (an action URL) answered {r.status_code}"
        assert "POST" in r.headers["allow"]
    o = alice.owner()
    r = alice.request("DELETE", o.url)
    assert r.status_code == 405 and "GET" in r.headers["allow"]


def test_must_ignore_unknown_fields(alice):
    """00 §5 rule 9 and §8: a field the host does not know is ignored."""
    the_card = flows.card(alice)
    before = {e["id"] for e in the_card.items("entries")}
    out = alice.act(the_card, "add-entry", {"property": "nickname", "value": "Al"}, expect="created",
                    extra={"https://suite.example/extra": "x", "zzz-unknown": "y"})
    after = flows.card(alice)
    new = [e for e in after.items("entries") if e["id"] not in before]
    assert len(new) == 1 and new[0]["value"] == "Al"
    if alice.run == "json":
        assert out.res["value"] == "Al"


def test_form_and_json_bodies(alice):
    """00 §5 rule 2: both bodies are accepted; the answer's form follows Accept, not the body."""
    the_card = flows.card(alice)
    href = the_card.action("add-entry").href
    other = "form" if alice.run == "json" else "json"
    if other == "form":
        body, ctype = b"property=nickname&value=Formy", FORM
    else:
        body, ctype = json.dumps({"property": "nickname", "value": "Jsony"}).encode(), JSON
    out = alice.post_raw(href, body, ctype, expect="created")
    value = "Formy" if other == "form" else "Jsony"
    assert any(e["value"] == value for e in flows.card(alice).items("entries"))
    if alice.run == "json":
        assert out.res["value"] == value


def test_413(alice):
    href = flows.card(alice).action("add-entry").href
    big = "x" * 70000
    if alice.run == "json":
        body, ctype = json.dumps({"property": "note", "value": big}).encode(), JSON
    else:
        body, ctype = ("property=note&value=" + big).encode(), FORM
    out = alice.post_raw(href, body, ctype, expect=413)
    assert out.status == 413


def test_415(alice):
    href = flows.card(alice).action("add-entry").href
    alice.post_raw(href, b"property=note&value=x", "text/plain", expect=415)


@pytest.mark.parametrize("body", [b"{", b"[1, 2]", b'"text"', b"\xff\xfe"], ids=["broken", "array", "string", "not-utf8"])
def test_400(alice, body):
    href = flows.card(alice).action("add-entry").href
    alice.post_raw(href, body, JSON, expect=400)


def test_422_with_errors(alice):
    """00 §7: 422 SHOULD carry `errors`; the brief asks for them, so they are required here."""
    the_card = flows.card(alice)
    out = alice.act(the_card, "add-entry", {"property": "Not A Name", "value": "x"}, expect=422)
    errors = out.problem.get("errors")
    assert errors, "a 422 without errors (00 §7, SHOULD)"
    assert any(e.get("field") == "property" for e in errors), errors


def test_422_repeated_field_in_form(alice):
    """00 §5 rule 5: a field that is not a list, sent twice in a form body, gets 422."""
    href = flows.card(alice).action("add-entry").href
    alice.post_raw(href, b"property=nickname&property=note&value=x", FORM, expect=422)


def test_422_required_missing(alice):
    href = flows.card(alice).action("add-entry").href
    body, ctype = (b"{}", JSON) if alice.run == "json" else (b"value=x", FORM)
    alice.post_raw(href, body, ctype, expect=422)


def test_trim_and_empty(alice):
    """00 §5 rules 7 and 8: trimming; empty clears on change, absent leaves alone."""
    e = flows.add_entry(alice, "nickname", "  Spaced  ", label="  home ")
    assert e["value"] == "Spaced" and e.get("label") == "home"
    out = alice.act(e, "update", {"value": "Changed"})
    e = alice.refetch(e)
    assert e["value"] == "Changed" and e.get("label") == "home", "a field left out must stay as it was"
    alice.act(e, "update", {"label": ""})
    e = alice.refetch(e)
    assert "label" not in e.data, "an empty label must remove the label (12 §4)"
    alice.act(e, "update", {"value": ""}, expect=422)
    assert out is not None


def test_list_fields(alice):
    """00 §3 lists and §5 rule 5: dedup, empty items, `_lists`, absent versus empty."""
    e1 = flows.add_entry(alice, "nickname", "L1")
    e2 = flows.add_entry(alice, "nickname", "L2")
    view = flows.make_view(alice, "Lists", [e1["id"], e2["id"]])
    assert sorted(view["entries"]) == sorted([e1["id"], e2["id"]])
    href = view.action("update").href

    # absent: unchanged
    alice.act(view, "update", {"name": "Lists renamed"})
    view = alice.refetch(view)
    assert sorted(view["entries"]) == sorted([e1["id"], e2["id"]]) and view["name"] == "Lists renamed"

    # duplicates and empty items
    if alice.run == "json":
        body, ctype = json.dumps({"entries": [e1["id"], "", e1["id"], " "]}).encode(), JSON
    else:
        body = f"_lists=entries&entries={e1['id']}&entries=&entries={e1['id']}&entries=+".encode()
        ctype = FORM
    alice.post_raw(href, body, ctype, expect="changed")
    view = alice.refetch(view)
    assert view["entries"] == [e1["id"]]

    # every box unticked: the form still carries _lists, so the list empties
    alice.act(view, "update", {"entries": []})
    view = alice.refetch(view)
    assert view["entries"] == [], "unticking every box must empty the list (00 §5 rule 5)"

    if alice.run == "html":
        # neither the field nor _lists: left as it was
        alice.act(view, "update", {"entries": [e2["id"]]})
        alice.post_raw(href, b"name=No+lists", FORM, expect="changed")
        view = alice.refetch(view)
        assert view["entries"] == [e2["id"]] and view["name"] == "No lists"

    # an item not among the options
    alice.act(alice.refetch(view), "update", {}, expect="changed")
    bad = json.dumps({"entries": ["no-such-entry"]}).encode() if alice.run == "json" else \
        b"_lists=entries&entries=no-such-entry"
    alice.post_raw(href, bad, JSON if alice.run == "json" else FORM, expect=422)


def test_list_field_options_and_current_value(alice):
    """12 §2: an entries field lists every entry in card order; the current value is the view's."""
    e1 = flows.add_entry(alice, "nickname", "Opt")
    view = flows.make_view(alice, "Options", [e1["id"]])
    field = view.action("update").fields["entries"]
    the_card = flows.card(alice)
    assert [o["value"] for o in field["options"]] == [e["id"] for e in the_card.items("entries")]
    if alice.run == "html":
        form = view.action("update").form
        ticked = [v for k, v in form.pairs if k == "entries"]
        assert ticked == [e1["id"]], "the page must show the view's entries ticked (00 §3 current value)"


def test_empty_action_body(alice):
    """00 §5 rule 6: an action with no fields takes an empty body, any Content-Type, or {}."""
    view = flows.make_view(alice, "Doomed")
    href = view.action("remove").href
    alice.post_raw(href, b"", None, expect="none" if alice.run == "json" else "changed")
    view2 = flows.make_view(alice, "Doomed 2")
    alice.post_raw(view2.action("remove").href, b"{}", JSON, expect="none" if alice.run == "json" else "changed")


def test_etag_and_304(alice):
    the_card = flows.card(alice)
    tag = the_card.response.headers["etag"]
    r = alice.request("GET", the_card.url, headers={"If-None-Match": tag})
    assert r.status_code == 304 and r.content == b""
    flows.add_entry(alice, "nickname", "Tag change")
    r = alice.request("GET", the_card.url, headers={"If-None-Match": tag})
    assert r.status_code == 200 and r.headers["etag"] != tag


def test_ids_and_hrefs(alice):
    """00 §3: every href absolute; actions of one resource have different hrefs."""
    for res in (alice.owner(), flows.card(alice), flows.views(alice)):
        hrefs = [a["href"] for a in res["actions"].values()]
        assert len(hrefs) == len(set(hrefs)), f"{res.type} has two actions with one href"
