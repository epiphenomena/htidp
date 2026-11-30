"""Level 2 steps many tests share: an owner publishing a key set, keyed pairs, the keys of a side.

A host without level 2 has no `keys` link on its owner resource; `owner_keys` then skips the
test with that reason, so a level 1 host passes the suite with these tests skipped.
"""

from __future__ import annotations

import pytest

from . import flows
from . import keys as K
from .client import JSON, Client, Res

# The person behind each owner account, as the suite plays them: (host base, account) -> state.
RING: dict = {}


class Owner:
    def __init__(self, person: K.Person):
        self.person = person
        self.seq = 0
        self.jws: str | None = None


def owner_keys(c: Client) -> Res:
    owner = c.owner()
    if owner.link("keys") is None:
        pytest.skip(f"{c.base}: the owner resource has no keys link (level 1 host)")
    return c.follow(owner, "keys")


def host_key(c: Client) -> bytes:
    return K.unb64u(owner_keys(c)["host-key"])


def key_set_for(c: Client, o: Owner, seq: int, **kw) -> str:
    ks = owner_keys(c)
    hosts = kw.pop("hosts", None)
    if hosts is None:
        hosts = [K.host_entry(ks["host-key"])]
    return o.person.key_set(seq, hosts, **kw)


def publish(c: Client, jws: str, *, new_root: bool = False, expect="changed"):
    fields = {"jws": jws}
    if new_root:
        fields["new-root"] = True
    return c.act(owner_keys(c), "publish", fields, expect=expect)


def keyed(c: Client) -> Owner:
    """Make sure the account has published a key set of the suite's making; return its owner."""
    key = (c.base, c.account)
    o = RING.get(key)
    ks = owner_keys(c)
    if o is not None and ks.get("jws") == o.jws:
        return o
    if o is None:
        o = RING[key] = Owner(K.Person())
    held = ks.get("seq") if ks.get("root-kid") == o.person.kid else 0
    o.seq = max(o.seq, held or 0) + 1
    jws = key_set_for(c, o, o.seq)
    publish(c, jws, new_root=bool(ks.get("jws")) and ks.get("root-kid") != o.person.kid)
    o.jws = jws
    return o


def republish(c: Client, **kw) -> Owner:
    """A new key set with a higher seq, same root."""
    o = keyed(c)
    o.seq += 1
    jws = key_set_for(c, o, o.seq, **kw)
    publish(c, jws)
    o.jws = jws
    return o


def theirs_keys(c: Client, conn: Res) -> dict | None:
    return c.refetch(conn)["theirs"].get("keys")


def wait_theirs_keys(c: Client, conn: Res, pred, timeout: float = 15, what: str = "theirs.keys") -> dict:
    """Poll in the run's form alone, since the two forms may be read either side of the change;
    once `pred` holds, read once more with both forms, which must then agree."""
    def got():
        k = c.get(conn.self_url, agree=False)["theirs"].get("keys")
        return k if k and pred(k) else None
    flows.poll(got, timeout, what=what)
    return flows.poll(lambda: (lambda k: k if k and pred(k) else None)(theirs_keys(c, conn)), 5, what=what)


def side_get(visitor: Client, url: str):
    """A peer host's GET of a side: JSON, whatever the run."""
    return visitor.request("GET", url, accept=JSON)
