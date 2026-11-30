"""31: the contact form. Off by default, on, notes in the run's form, renew, limits, requests,
invite and delete. Skips on a host without level 3 (no contact-form link on the owner)."""

from __future__ import annotations

import pytest

from harness import flows
from harness import messages as M


def _form(alice):
    return alice.get(M.owner_link(alice, "contact-form"))


def _fields(outcome) -> list:
    return [e.get("field") for e in (outcome.problem.get("errors") or [])]


def _fresh(alice):
    """The form on, at a new URL, so earlier notes count against no limit here."""
    f = _form(alice)
    alice.act(f, "update", {"on": True, "renew": True})
    f = alice.refetch(f)
    assert f["on"] is True and f["url"]
    return f


def note(visitor, url: str, expect="none", **fields):
    page = visitor.get(url)
    body = {"name": "Dana Visitor", "email": "dana@example.org", "message": "Your dog is in my yard.", **fields}
    body = {k: v for k, v in body.items() if v is not None}
    if visitor.run == "html" and expect == "none":
        out = visitor.act(page, "send", body, expect="changed")
        assert out.res.type == "contact-sent" and out.res.link("form") == url
        return out
    return visitor.act(page, "send", body, expect=expect)


def test_off_by_default(alice, visitor):
    f = _form(alice)
    assert f.type == "owner-contact-form" and f.link("requests")
    assert f["on"] is False and "url" not in f, "a new owner's form is off (31 §2)"
    assert alice.owner().link("requests")


def test_notes_and_requests(alice, visitor):
    f = _fresh(alice)
    url = f["url"]
    page = visitor.get(url)
    assert page.type == "contact-form" and page["name"]
    assert "card" not in page, "the form shows no card (31 §3)"
    fields = page.action("send").fields
    assert {"name", "tel", "email", "message"} <= set(fields)

    out = note(visitor, url, email=None, tel=None, expect=422)
    assert "tel" in _fields(out) or "email" in _fields(out), "a note with no tel and no email is 422"
    out = note(visitor, url, email="no-at-sign", expect=422)
    assert "email" in _fields(out)
    note(visitor, url, name="Dana Visitor", message=f"left by {visitor.run}")

    reqs = alice.follow(alice.owner(), "requests")
    first = reqs.items("requests")[0]
    assert first["name"] == "Dana Visitor"
    r = alice.get(first.self_url)
    assert r.type == "owner-request" and r["email"] == "dana@example.org" and r["message"] == f"left by {visitor.run}"
    assert r.link("requests")

    # invite: one use, the request gone
    view = flows.make_view(alice, "For notes", [])
    inv = alice.act(r, "invite", {"view": view["id"]}, expect="created").res
    assert inv.type == "owner-invite" and inv["uses-left"] == 1
    alice.get(first.self_url, expect=404)

    # delete
    note(visitor, url, message="a second note")
    second = alice.follow(alice.owner(), "requests").items("requests")[0]
    alice.act(alice.get(second.self_url), "delete", expect="none")
    alice.get(second.self_url, expect=404)


def test_renew_and_off(alice, visitor):
    old = _fresh(alice)["url"]
    f = _fresh(alice)
    assert f["url"] != old
    visitor.get(old, expect=410)
    url = f["url"]
    visitor.get(url)
    alice.act(f, "update", {"on": False})
    f = alice.refetch(f)
    assert f["on"] is False and "url" not in f
    assert visitor.request("GET", url).status_code == 404, "while the form is off its URL answers 404 (31 §2)"
    alice.act(f, "update", {"on": True})
    assert alice.refetch(f)["url"] == url, "off and on again keeps the URL"


def test_rate_limit(alice, visitor):
    """31 §6: past 3 notes an hour from one address, 429 with Retry-After."""
    url = _fresh(alice)["url"]
    for i in range(3):
        note(visitor, url, message=f"note {i}")
    page = visitor.get(url)
    out = visitor.act(page, "send", {"name": "Dana", "email": "d@example.org", "message": "one too many"},
                      expect=429)
    retry = out.response.headers.get("retry-after", "")
    assert retry.isdigit() and int(retry) > 0, "a 429 carries Retry-After"


@pytest.fixture(autouse=True)
def _form_off(alice):
    yield
    href = alice.owner().link("contact-form")
    if href is not None:
        f = alice.get(href)
        if f["on"]:
            alice.act(f, "update", {"on": False})
