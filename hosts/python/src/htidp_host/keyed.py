"""Level 2 on the host: the owner's key set and host key, the peer's key set as held, signed
requests and responses, `verify`, and vouches (20 and 21; 12, sections 7, 9 and 10).

Host takes these methods by inheritance, so they use its store, fetcher and clock.
"""

from __future__ import annotations

import hashlib
import json
import re

from . import keys as K
from .fetch import Answer, FetchFailed, url_allowed
from .keys import KeySet, Refused
from .web import Problem, field_error

VERIFIED = [("no", "Not verified"), ("safety-number", "Safety numbers match"), ("in-person", "Met in person")]
F_PUBLISH = {"jws": {"type": "text", "required": True, "max": K.MAX_JWS}, "new-root": {"type": "boolean"}}
MOST_VOUCHES = 8
REFETCH_GAP = 60  # 20, section 9.2: at most once a minute for one connection
UNAUTHORIZED = {"WWW-Authenticate": "Signature",
                "Accept-Signature": 'htidp=("@method" "@target-uri" "content-digest");keyid'}

_sets: dict[str, KeySet] = {}


def keyset(jws) -> KeySet | None:
    """A key set this host already checked by 20, section 7.3, read again from its JWS."""
    if not jws:
        return None
    ks = _sets.get(jws)
    if ks is None:
        ks = K.read_key_set(jws)
        if len(_sets) > 4096:
            _sets.clear()
        _sets[jws] = ks
    return ks


VOUCH_SHAPE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{86}")


def link_href(data, name: str) -> str | None:
    href = (((data or {}).get("links") or {}).get(name) or {}).get("href") if isinstance(data, dict) else None
    return href if isinstance(href, str) else None


def vouch_facts(chain) -> dict:
    """org, role and until of a chain whose shape was checked when it was added."""
    return K.vouch_shape(chain, K.read_vouch(chain[-1])["subject"])


class Keyed:
    # ------------------------------------------------------------------------------------------
    # The owner's key set and this account's host key (12, section 9; 20, section 6)

    def owner_keys(self, account: str) -> KeySet | None:
        return keyset(self.store.account_keys(account)["jws"])

    def host_seed(self, account: str) -> bytes:
        return bytes.fromhex(self.store.account_keys(account)["seed"])

    def host_kid(self, account: str) -> str:
        return K.kid_of(K.public_of(self.host_seed(account)))

    def signing_key(self, account: str, may: str) -> tuple[bytes, str] | None:
        """The host key, when the owner's current key set lists it for `may` (20, section 6)."""
        ks = self.owner_keys(account)
        if ks is None:
            return None
        seed = self.host_seed(account)
        kid = K.kid_of(K.public_of(seed))
        return (seed, kid) if ks.host_key(kid, may, self.now()) is not None else None

    def signer(self, account: str):
        key = self.signing_key(account, K.PEER_REQUESTS)
        if key is None:
            return None
        seed, kid = key

        def sign(method: str, url: str, body: bytes | None) -> dict:
            return K.sign_request(seed, kid, method, url, body, int(self.now()))
        return sign

    def response_signature(self, account: str, status: int, body: bytes, request_uri: str) -> dict:
        """20, section 9.4: headers that sign a 200 JSON answer of a side or keys resource."""
        key = self.signing_key(account, K.CARD)
        if key is None:
            return {}
        return K.sign_response(key[0], key[1], status, body, request_uri, int(self.now()))

    async def get_from(self, account: str, url: str, etag: str | None = None) -> Answer:
        return await self.fetcher.get(url, etag, signer=self.signer(account))

    async def post_to(self, account: str, url: str, data: dict | None = None) -> Answer:
        return await self.fetcher.post(url, data, signer=self.signer(account))

    def owner_keys_json(self, account: str) -> dict:
        url = self.u(account, "keys")
        out: dict = {"type": "owner-keys"}
        ks = self.owner_keys(account)
        if ks:
            out.update({"jws": ks.jws, "seq": ks.seq, "root-kid": ks.root_kid})
        public = K.public_of(self.host_seed(account))
        out.update({"host-key": K.b64u(public), "host-kid": K.kid_of(public),
                    "links": {"self": self.link(url), "owner": self.link(self.u(account))},
                    "actions": {"publish": self.action(url + "/publish", F_PUBLISH)}})
        return out

    def publish(self, account: str, fields: dict) -> None:
        """12, publish."""
        try:
            ks = K.read_key_set(fields["jws"])
        except Refused as exc:
            raise field_error("jws", f"the key set fails 20, section 7.3: {exc.reason}")
        held = self.owner_keys(account)
        if held is not None:
            if held.payload["root"] != ks.payload["root"]:
                if not fields.get("new-root"):
                    raise field_error("jws", "another root; send new-root true to replace the root")
            elif ks.seq <= held.seq:
                raise field_error("jws", f"seq must be higher than {held.seq}")
        if ks.host_key(self.host_kid(account), K.PEER_REQUESTS, self.now()) is None:
            raise field_error("jws", "hosts must list host-key with peer-requests and an until still to come")
        self.store.update("account_keys", {"account": account}, {"jws": ks.jws})
        self.notify_changes(account)

    # ------------------------------------------------------------------------------------------
    # What a side shows of keys and vouches (20, section 8.1; 21, section 5.1)

    def shown_vouches(self, account: str, view: str | None) -> list[list[str]]:
        """The chains a view shows: in the view, for the current root, not yet run out."""
        ks = self.owner_keys(account)
        if ks is None or view is None:
            return []
        out = []
        for v in self.store.vouches(account):
            if view not in v["views"]:
                continue
            try:
                facts = K.vouch_shape(v["chain"], ks.root_kid)
            except Refused:
                continue  # it names a root the owner has since replaced
            if K.seconds(facts["until"]) > self.now():
                out.append(v["chain"])
        return out

    def side_level2_links(self, conn: dict, url: str) -> dict:
        links = {}
        if self.owner_keys(conn["account"]) is not None:
            links["keys"] = self.link(url + "/keys")
        if self.shown_vouches(conn["account"], conn["view"]):
            links["vouches"] = self.link(url + "/vouches")
        return links

    def side_level2_marker(self, conn: dict) -> str:
        """What a side's body may not show but its ETag must follow: the key set and vouches."""
        ks = self.owner_keys(conn["account"])
        if ks is None:
            return ""
        core = {"keys": ks.jws, "vouches": self.shown_vouches(conn["account"], conn["view"])}
        return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:20]

    def side_keys_json(self, conn: dict) -> dict:
        url = self.side_url(conn["secret"]) + "/keys"
        return {"type": "keys", "jws": self.owner_keys(conn["account"]).jws,
                "links": {"self": self.link(url)}, "actions": {}}

    def side_vouches_json(self, conn: dict) -> dict:
        url = self.side_url(conn["secret"]) + "/vouches"
        flat = [link for chain in self.shown_vouches(conn["account"], conn["view"]) for link in chain]
        return {"type": "vouches", "vouches": flat[:24], "links": {"self": self.link(url)}, "actions": {}}

    # ------------------------------------------------------------------------------------------
    # The peer's key set, as held (20, section 8.3)

    def peer_keys(self, conn: dict) -> KeySet | None:
        return keyset((conn.get("peer_keys") or {}).get("jws"))

    def hold(self, conn: dict, ks: KeySet) -> str:
        before = conn.get("peer_keys") or {}
        pk = dict(before)
        held = keyset(pk.get("jws"))
        outcome = K.seq_outcome(held, ks)
        changes = {}
        if outcome == "accept":
            pk["jws"] = ks.jws
            pk.pop("conflict", None)
            if held is None:
                changes["verified"] = "no"
        elif outcome == "conflict":
            pk["conflict"] = ks.jws
        elif outcome == "new-root":
            offered = keyset(pk.get("offered"))
            if offered is None or offered.payload["root"] != ks.payload["root"] or ks.seq > offered.seq:
                pk["offered"] = ks.jws
        if pk != before or changes:
            self.save(conn, peer_keys=pk, **changes)
        if held is None and outcome == "accept":
            self.notify_changes(conn["account"])  # the inbox's send offer may turn sealed (30, section 3)
        return outcome

    def theirs_keys_json(self, conn: dict) -> dict | None:
        pk = conn.get("peer_keys") or {}
        held = keyset(pk.get("jws"))
        if held is None:
            return None
        out = {"jws": held.jws, "seq": held.seq, "root-kid": held.root_kid}
        for name in ("conflict", "offered"):
            if pk.get(name):
                out[name] = pk[name]
        return out

    async def fetch_keys(self, conn: dict, href: str | None) -> str | None:
        """GET a peer's keys resource and hold what it serves (20, sections 8.1 and 9.4).
        Returns the outcome of 8.3, "same" for a 304, or None when nothing could be read."""
        if not href or not url_allowed(href, self.config.dev):
            return None
        pk = conn.get("peer_keys") or {}
        etag = pk.get("etag") if pk.get("href") == href and pk.get("jws") else None
        try:
            answer = await self.get_from(conn["account"], href, etag)
        except FetchFailed:
            return None
        self.save(conn, keys_fetched=self.now())
        if answer.status == 304:
            return "same"
        data = answer.json() if answer.status == 200 else None
        if not (isinstance(data, dict) and data.get("type") == "keys" and isinstance(data.get("jws"), str)):
            return None
        try:
            ks = K.read_key_set(data["jws"])
        except Refused:
            return None
        # Adopted only when signed by a card host key that this very key set lists.
        if not K.check_response(answer.headers, 200, answer.body, answer.url, ks, self.now()):
            return None
        outcome = self.hold(conn, ks)
        pk = dict(conn.get("peer_keys") or {})
        pk.update(href=href, etag=answer.headers.get("etag"))
        self.save(conn, peer_keys=pk)
        return outcome

    async def answer_signed(self, conn: dict, answer: Answer, data) -> bool:
        """20, section 9.4: once the held key set lists a card host key, an unsigned 200 of their
        side is a failed fetch. A signature by a key the held set does not know may mean a new host
        key, so their keys are read once more (a key set proves itself) and the check repeated."""
        held = self.peer_keys(conn)
        if held is None or not held.lists(K.CARD, self.now()):
            return True
        if K.check_response(answer.headers, 200, answer.body, answer.url, held, self.now()):
            return True
        if await self.fetch_keys(conn, link_href(data, "keys")) == "accept":
            held = self.peer_keys(conn)
            return K.check_response(answer.headers, 200, answer.body, answer.url, held, self.now())
        return False

    async def after_side_200(self, conn: dict, data) -> None:
        """20, section 8.1: read `keys` after any 200 of the side; then `vouches` (decision 123)."""
        href = link_href(data, "keys")
        if href:
            await self.fetch_keys(conn, href)
        await self.fetch_vouches(conn, link_href(data, "vouches"))

    async def fetch_vouches(self, conn: dict, href: str | None) -> None:
        """Decision 123: hold their side's flat list of vouches for the owner's client, which checks
        every chain itself (21, section 5.2). Only once a key set is held; cleared when the side
        has no `vouches` link. The host checks the shape of the list, not the chains."""
        pk = dict(conn.get("peer_keys") or {})
        held = keyset(pk.get("jws"))
        if held is None:
            return
        if not href or not url_allowed(href, self.config.dev):
            if any(name in pk for name in ("vouches", "vouches-href", "vouches-etag")):
                for name in ("vouches", "vouches-href", "vouches-etag"):
                    pk.pop(name, None)
                self.save(conn, peer_keys=pk)
            return
        etag = pk.get("vouches-etag") if pk.get("vouches-href") == href else None
        try:
            answer = await self.get_from(conn["account"], href, etag)
        except FetchFailed:
            return
        if answer.status == 304:
            return
        data = answer.json() if answer.status == 200 else None
        if not (isinstance(data, dict) and data.get("type") == "vouches" and isinstance(data.get("vouches"), list)):
            return
        flat = data["vouches"]
        if len(flat) > 24 or not all(isinstance(v, str) and len(v) <= 2048 and VOUCH_SHAPE.fullmatch(v) for v in flat):
            return
        if held.lists(K.CARD, self.now()) and not K.check_response(
                answer.headers, 200, answer.body, answer.url, held, self.now()):
            return
        pk = dict(conn.get("peer_keys") or {})
        pk.update({"vouches": flat, "vouches-href": href, "vouches-etag": answer.headers.get("etag")})
        if not flat:
            pk.pop("vouches")
        self.save(conn, peer_keys=pk)

    def theirs_vouches_json(self, conn: dict) -> list | None:
        pk = conn.get("peer_keys") or {}
        if keyset(pk.get("jws")) is None:
            return None
        return pk.get("vouches") or None

    # ------------------------------------------------------------------------------------------
    # Checking signed requests (20, sections 8.2, 9.2 and 9.3)

    def connect_keys(self, body, uri: str, headers, raw: bytes) -> KeySet | None:
        """20, section 8.2, steps 1 to 3."""
        if body.kind == "form":
            value = (body.form.get("keys") or [None])[0]
            try:
                value = json.loads(value) if value is not None else None
            except ValueError:
                value = None  # not JSON: read_fields says so, after the 410 and in its turn
        else:
            value = body.data.get("keys")
        if not isinstance(value, str):
            return None
        try:
            ks = K.read_key_set(value)
        except Refused as exc:
            raise field_error("keys", f"the key set fails 20, section 7.3: {exc.reason}")
        why = K.check_request(headers, "POST", uri, raw, self.now(), ks)
        if why:
            raise Problem(401, f"Sign connect with a host key of this key set ({why}).", headers=UNAUTHORIZED)
        return ks

    async def check_signed(self, conn: dict, method: str, uri: str, headers, raw: bytes,
                           moved_to: str | None = None) -> None:
        """20, section 9.3: 401 for an unsigned changed, end or moved, once both sides are keyed."""
        if self.owner_keys(conn["account"]) is None:
            return
        held = self.peer_keys(conn)
        if held is None:
            return
        why = K.check_request(headers, method, uri, raw, self.now(), held)
        if why == "keyid":
            fresh = await self.keys_again(conn, moved_to)
            if fresh is not None:
                why = K.check_request(headers, method, uri, raw, self.now(), fresh)
        if why:
            raise Problem(401, f"Sign this request with your host key ({why}).", headers=UNAUTHORIZED)

    async def keys_again(self, conn: dict, moved_to: str | None) -> KeySet | None:
        """An unknown keyid: read the peer's keys again (20, section 9.2). For moved, from the
        new side, and only a key set with outcome accept or same counts."""
        if moved_to:
            if not url_allowed(moved_to, self.config.dev):
                return None
            try:
                answer = await self.get_from(conn["account"], moved_to)
            except FetchFailed:
                return None
            data = answer.json() if answer.status == 200 else None
            outcome = await self.fetch_keys(conn, link_href(data, "keys"))
            return self.peer_keys(conn) if outcome in ("accept", "same") else None
        last = conn.get("keys_fetched")
        if last is not None and self.now() - last < REFETCH_GAP:
            return None
        href = (conn.get("peer_actions") or {}).get("keys")
        if not href:
            try:
                answer = await self.get_from(conn["account"], conn["peer"])
            except FetchFailed:
                self.save(conn, keys_fetched=self.now())
                return None
            href = link_href(answer.json() if answer.status == 200 else None, "keys")
        if await self.fetch_keys(conn, href) is None:
            self.save(conn, keys_fetched=self.now())
            return None
        return self.peer_keys(conn)

    # ------------------------------------------------------------------------------------------
    # verify and the safety number (12, section 7; 20, section 10)

    def verify_fields(self, conn: dict) -> dict:
        pk = conn.get("peer_keys") or {}
        kids = [keyset(pk["jws"]).root_kid]
        offered = keyset(pk.get("offered"))
        if offered is not None and offered.root_kid not in kids:
            kids.append(offered.root_kid)
        return {"verified": {"type": "text", "required": True,
                             "options": [{"value": v, "label": label} for v, label in VERIFIED]},
                "root-kid": {"type": "text", "required": True,
                             "options": [{"value": k, "label": k} for k in kids]}}

    def verify(self, conn: dict, fields: dict) -> None:
        pk = dict(conn.get("peer_keys") or {})
        held = keyset(pk.get("jws"))
        offered = keyset(pk.get("offered"))
        if fields["root-kid"] == held.root_kid:
            self.save(conn, verified=fields["verified"])
        elif offered is not None and fields["root-kid"] == offered.root_kid:
            pk["jws"] = offered.jws
            pk.pop("offered", None)
            pk.pop("conflict", None)
            self.save(conn, peer_keys=pk, verified=fields["verified"])
        else:
            raise field_error("root-kid", "not the root held or offered")

    def safety_number(self, conn: dict) -> str | None:
        mine, theirs = self.owner_keys(conn["account"]), self.peer_keys(conn)
        if mine is None or theirs is None:
            return None
        return K.safety_number(mine.root, theirs.root)

    # ------------------------------------------------------------------------------------------
    # Vouches (12, section 10)

    def vouch(self, account: str, id_: str):
        return self.store.one("SELECT * FROM vouches WHERE account = ? AND id = ?", account, id_)

    def vouch_views_field(self, account: str) -> dict:
        return {"type": "list", "options": self.view_options(account)}

    def vouch_summary_json(self, v: dict) -> dict:
        facts = vouch_facts(v["chain"])
        return {"type": "owner-vouch-summary", "id": v["id"], **facts,
                "links": {"self": self.link(self.u(v["account"], "vouches", v["id"]))}, "actions": {}}

    def vouch_json(self, v: dict) -> dict:
        url = self.u(v["account"], "vouches", v["id"])
        views = set(v["views"])
        return {"type": "owner-vouch", "id": v["id"], **vouch_facts(v["chain"]), "chain": v["chain"],
                "views": [o["value"] for o in self.view_options(v["account"]) if o["value"] in views],
                "links": {"self": self.link(url)},
                "actions": {"update": self.action(url + "/update", {"views": self.vouch_views_field(v["account"])}),
                            "remove": self.action(url + "/remove")}}

    def vouches_json(self, account: str) -> dict:
        url = self.u(account, "vouches")
        return {"type": "owner-vouches", "vouches": [self.vouch_summary_json(v) for v in self.store.vouches(account)],
                "links": {"self": self.link(url), "owner": self.link(self.u(account))},
                "actions": {"add": self.action(url + "/add", self.vouch_add_fields(account))}}

    def vouch_add_fields(self, account: str) -> dict:
        return {"chain": {"type": "json", "required": True, "max": 8192},
                "views": self.vouch_views_field(account)}

    def check_chain(self, account: str, chain) -> None:
        ks = self.owner_keys(account)
        try:
            K.vouch_shape(chain, ks.root_kid)
        except Refused as exc:
            raise field_error("chain", f"the chain fails 21, section 4.3: {exc.reason}")

    def add_vouch(self, account: str, fields: dict) -> dict:
        if self.owner_keys(account) is None:
            raise Problem(409, "Publish a key set first: a vouch names your root.")
        held = self.store.vouches(account)
        if len(held) >= MOST_VOUCHES:
            raise Problem(409, f"You hold {MOST_VOUCHES} vouches, the most there may be. Remove one first.")
        self.check_chain(account, fields["chain"])
        pos = max([v["pos"] for v in held], default=0) + 1
        v = {"account": account, "id": self.store.new_id(account, "vo"), "pos": pos, "chain": fields["chain"],
             "views": fields.get("views", [])}
        self.store.insert("vouches", v)
        self.notify_changes(account)
        return v

    def update_vouch(self, v: dict, fields: dict) -> dict:
        if "views" in fields:
            self.store.update("vouches", {"account": v["account"], "id": v["id"]}, {"views": fields["views"]})
            v["views"] = fields["views"]
            self.notify_changes(v["account"])
        return v

    def remove_vouch(self, v: dict) -> None:
        self.store.run("DELETE FROM vouches WHERE account = ? AND id = ?", v["account"], v["id"])
        self.notify_changes(v["account"])
