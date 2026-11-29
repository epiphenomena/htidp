"""Steps many tests share, done the way the run does them: by links and actions from the owner.

In the JSON run the result of a `create` is the `201` body. In the HTML run the `303` leads to a
page (a list, or the new thing), so the new item is found by comparing ids before and after.
"""

from __future__ import annotations

import time

from .client import Client, Res


def poll(fn, timeout: float, every: float = 0.25, what: str = "the condition"):
    """Call fn until it returns something true, or fail after `timeout` seconds with the last value."""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        last = fn()
        if last:
            return last
        if time.monotonic() > deadline:
            raise AssertionError(f"{what} did not happen within {timeout} s; last: {last!r}")
        time.sleep(every)


def plain(values) -> list:
    """A card property's values without labels (11 §3: a labelled value is an h-x-labeled object)."""
    return [v.get("value") if isinstance(v, dict) else v for v in values or []]


def card(c: Client) -> Res:
    return c.follow(c.owner(), "card")


def views(c: Client) -> Res:
    return c.follow(c.owner(), "views")


def invites(c: Client) -> Res:
    return c.follow(c.owner(), "invites")


def connections(c: Client) -> Res:
    return c.follow(c.owner(), "connections")


def _created(c: Client, before: set, list_res, member: str, outcome) -> Res:
    if c.run == "json":
        return outcome.res
    after = list_res()
    new = [it for it in after.items(member) if it.get("id") not in before]
    assert len(new) == 1, f"expected one new item in {member}, found {[i.get('id') for i in new]}"
    return c.get(new[0].self_url)


def add_entry(c: Client, prop: str, value: str | None = None, label: str | None = None, **parts) -> Res:
    the_card = card(c)
    before = {e["id"] for e in the_card.items("entries")}
    fields = {"property": prop}
    if value is not None:
        fields["value"] = value
    if label is not None:
        fields["label"] = label
    fields.update({k.replace("_", "-"): v for k, v in parts.items()})
    out = c.act(the_card, "add-entry", fields, expect="created")
    return _created(c, before, lambda: card(c), "entries", out)


def make_view(c: Client, name: str, entries: list[str] = ()) -> Res:
    vs = views(c)
    before = {v["id"] for v in vs.items("views")}
    fields = {"name": name}
    if entries:
        fields["entries"] = list(entries)
    out = c.act(vs, "create", fields, expect="created")
    return _created(c, before, lambda: views(c), "views", out)


def make_invite(c: Client, view: str, **fields) -> Res:
    inv = invites(c)
    before = {i["id"] for i in inv.items("invites")}
    out = c.act(inv, "create", {"view": view, **fields}, expect="created")
    return _created(c, before, lambda: invites(c), "invites", out)


def accept(c: Client, invite_url: str, view: str, **fields) -> Res:
    cs = connections(c)
    before = {x["id"] for x in cs.items("connections")}
    out = c.act(cs, "accept", {"invite": invite_url, "view": view, **fields}, expect="created")
    return _created(c, before, lambda: connections(c), "connections", out)


def find_connection(c: Client, **match) -> Res | None:
    """The owner's connection whose links match (side=..., peer=...), or None."""
    for item in connections(c).items("connections"):
        if all(item.link(k) == v for k, v in match.items()):
            return item
    return None


def connection_by_peer(c: Client, peer_url: str, timeout: float = 5) -> Res:
    item = poll(lambda: find_connection(c, peer=peer_url), timeout, what=f"a connection with peer {peer_url}")
    return c.get(item.self_url)


def wait_checked(alice: Client, conn: Res, timeout: float = 12) -> Res:
    """Wait for Alice's host to fetch Bob's side (10 section 3 step 5): `theirs.fetched` appears."""
    return poll(lambda: (lambda r: r if r["theirs"].get("fetched") else None)(alice.refetch(conn)), timeout,
                what=f"the first check of {conn.url}")


class Pair:
    """A connection made by the handshake: Alice's and Bob's owner-connections and both sides."""

    def __init__(self, alice: Client, bob: Client, a_conn: Res, b_conn: Res, view: Res, entries: dict):
        self.alice, self.bob = alice, bob
        self.a, self.b = a_conn, b_conn
        self.view = view
        self.entries = entries

    @property
    def a_side(self) -> str:
        return self.a.link("side")

    @property
    def b_side(self) -> str:
        return self.b.link("side")

    def fresh(self) -> "Pair":
        self.a = self.alice.refetch(self.a)
        self.b = self.bob.refetch(self.b)
        return self


def connect_pair(alice: Client, bob: Client, tag: str, *, review: bool = False, b_view: str | None = None) -> Pair:
    """Alice makes a view with one entry and an invite on it; Bob accepts. Returns both ends."""
    tel = add_entry(alice, "tel", "+1555555" + str(abs(hash(tag)) % 10000).zfill(4), label="mobile")
    note = add_entry(alice, "note", f"Alice for {tag}")
    view = make_view(alice, f"View {tag}"[:40], [tel["id"], note["id"]])
    invite = make_invite(alice, view["id"], review=review, note=f"note {tag}") if review else \
        make_invite(alice, view["id"], note=f"note {tag}")
    if b_view is None:
        b_entry = add_entry(bob, "email", f"bob-{abs(hash(tag)) % 100000}@b.example")
        b_view = make_view(bob, f"Bob {tag}"[:40], [b_entry["id"]])["id"]
    b_conn = accept(bob, invite["url"], b_view, note=f"Bob says {tag}")
    a_conn = connection_by_peer(alice, b_conn.link("side"))
    return Pair(alice, bob, a_conn, b_conn, view, {"tel": tel, "note": note})
