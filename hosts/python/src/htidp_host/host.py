"""The host: its resources as JSON objects, and everything that changes them.

The JSON objects built here are also what the HTML templates draw, so the two forms of a
resource cannot drift apart. Routing and request bodies are in app.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from typing import Callable

from . import cards
from .calls import Calls
from . import keys as K
from .cards import BadCard
from .config import Config
from .fetch import Answer, Fetcher, FetchFailed, url_allowed
from .keyed import Keyed, keyset
from .messaging import F_DIGEST, Messaging
from .store import Store, new_secret
from . import inbox as I
from .web import Problem, field_error

ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RESERVED_IDS = {"create", "accept", "add-entry"}  # path words that sit beside item ids
CHECK_GAPS = [1, 5, 30, 120, 600, 3600]  # 10, section 3, step 5
CHECK_GIVE_UP = 24 * 3600
FETCH_FIRST_RETRY = 60
DAY = 86400


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def max_age(answer: Answer) -> int:
    """00, section 12: rules 3 to 5."""
    for part in (answer.headers.get("cache-control") or "").split(","):
        part = part.strip().lower()
        if part.startswith("max-age="):
            try:
                return max(0, min(int(part[8:]), DAY))
            except ValueError:
                return DAY
    return DAY


# Field declarations that do not depend on the owner's data.
F_CONNECT = {"side": {"type": "url", "required": True, "max": 2048},
             "name": {"type": "text", "required": True, "max": 80},
             "note": {"type": "text", "max": 240},
             "keys": {"type": "json", "max": 16384}}
F_LEAVE_CARD = {"name": {"type": "text", "required": True, "max": 80},
                "tel": {"type": "text", "max": 32},
                "email": {"type": "text", "max": 254},
                "note": {"type": "text", "max": 240},
                "card": {"type": "json", "max": 16384}}
F_SIDE = {"side": {"type": "url", "required": True, "max": 2048}}
F_OWNER_UPDATE = {"name": {"type": "text", "required": True, "max": 80}}
F_IMPORT = {"data": {"type": "json", "required": True, "max": 4194304}}
F_ADR = {p: {"type": "text", "max": 200} for p in cards.ADR_PARTS}
F_ADD_ENTRY = {"property": {"type": "text", "required": True, "max": 64},
               "value": {"type": "text", "max": 1024},
               "label": {"type": "text", "max": 40}, **F_ADR}
F_RENAME = {"petname": {"type": "text", "max": 80}}
F_ADD_NOTE = {**F_ADD_ENTRY, "from": {"type": "text", "max": 64}}
MESSAGE_ID = re.compile(r"^[A-Za-z0-9_-]{22,64}$")  # a reply's id, the form of 30, section 4
MAX_NOTES = 100  # on one connection (12, section 7)


def entry_fields(prop: str) -> dict:
    """The update fields of an entry or a note (12, sections 4 and 7)."""
    if prop == "adr":
        return {"label": {"type": "text", "max": 40}, **F_ADR}
    return {"value": {"type": "text", "max": 1024}, "label": {"type": "text", "max": 40}}


def changed_entry(prop: str, old_value, old_label, fields: dict) -> tuple:
    """The value and label after update on an entry or a note: a field left out stays, an empty
    address part goes, an empty value is 422 (12, section 4)."""
    label = fields["label"] if "label" in fields else old_label
    if prop == "adr":
        value = dict(old_value)
        for part in cards.ADR_PARTS:
            if part in fields:
                if fields[part]:
                    value[part] = fields[part]
                else:
                    value.pop(part, None)
        value = {p: value[p] for p in cards.ADR_PARTS if p in value}
    else:
        if "value" in fields and fields["value"] == "":
            raise field_error("value", "required; to drop an entry, remove it")
        value = fields.get("value", old_value)
    why = cards.check_entry(prop, value, label)
    if why:
        name, detail = why.split(": ", 1)
        raise field_error(name, detail)
    return value, label or None


class Host(Calls, Messaging, Keyed):
    def __init__(self, config: Config, fetcher: Fetcher, clock: Callable[[], float] | None = None,
                 sleep: Callable | None = None):
        self.streams: dict = {}  # account: the queues of its open event streams
        self.config = config
        self.base = config.base_url
        self.store = Store(config.data_dir)
        self.fetcher = fetcher
        self.clock = clock or time.time
        self.sleep = sleep or asyncio.sleep
        self.clock_offset = 0.0  # moved only by POST /dev/clock, with HTIDP_DEV=1 (decision 220)
        for account, token in config.accounts.items():
            self.store.ensure_account(account, token)

    def now(self) -> float:
        return float(int(self.clock() + self.clock_offset))

    # ------------------------------------------------------------------------------------------
    # URLs (the layout is this host's own; the spec fixes none)

    def invite_url(self, secret: str) -> str:
        return f"{self.base}/i/{secret}"

    def side_url(self, secret: str) -> str:
        return f"{self.base}/c/{secret}"

    def owner_url(self, account: str) -> str:
        return f"{self.base}/u/{account}"

    def link(self, href: str) -> dict:
        return {"href": href}

    def action(self, href: str, fields: dict | None = None) -> dict:
        return {"href": href, "fields": fields or {}}

    # ------------------------------------------------------------------------------------------
    # Options (12, section 2)

    def entry_options(self, account: str) -> list[dict]:
        return [{"value": e["id"], "label": cards.entry_option_label(e)} for e in self.store.entries(account)]

    def view_options(self, account: str) -> list[dict]:
        return [{"value": v["id"], "label": cards.squash(v["name"])[:200] or v["id"]}
                for v in self.store.views(account)]

    def owner_name(self, account: str) -> str:
        return self.store.one("SELECT name FROM accounts WHERE account = ?", account)["name"]

    # ------------------------------------------------------------------------------------------
    # Cards (11, section 6)

    def view_ids(self, account: str, view_id: str) -> list[str]:
        view = self.store.one("SELECT entries FROM views WHERE account = ? AND id = ?", account, view_id)
        return view["entries"] if view else []

    def side_card(self, conn: dict) -> dict:
        ids = [i for i in self.view_ids(conn["account"], conn["view"]) + conn["also"] if i not in conn["except"]]
        return cards.build_card(self.store.entries(conn["account"]), ids, conn["name"])

    def invite_card(self, inv: dict) -> dict:
        if inv["review"]:
            return cards.name_card(inv["name"])
        return cards.build_card(self.store.entries(inv["account"]), self.view_ids(inv["account"], inv["view"]),
                                inv["name"])

    # ------------------------------------------------------------------------------------------
    # The peer surface: invites and sides (10)

    def invite_live(self, inv: dict) -> bool:
        return not inv["revoked"] and inv["uses_left"] > 0 and inv["expires"] > self.now()

    def invite_json(self, inv: dict) -> dict:
        url = self.invite_url(inv["secret"])
        out = {"type": "invite", "name": inv["name"]}
        if inv["note"]:
            out["note"] = inv["note"]
        out["expires"] = iso(inv["expires"])
        out["card"] = self.invite_card(inv)
        out["links"] = {"self": self.link(url), "vcard": self.link(url + "/card.vcf")}
        out["actions"] = {"connect": self.action(url + "/connect", F_CONNECT),
                          "leave-card": self.action(url + "/leave-card", F_LEAVE_CARD)}
        return out

    def side_json(self, conn: dict) -> dict:
        url = self.side_url(conn["secret"])
        out = {"type": "connection", "state": conn["state"], "name": conn["name"]}
        if conn["state"] == "active":
            out["card"] = self.side_card(conn)
        if conn["peer"]:
            out["peer"] = cards.digest(conn["peer"])
        out["links"] = {"self": self.link(url)}
        if conn["state"] == "active":
            out["links"]["vcard"] = self.link(url + "/card.vcf")
        out["links"].update(self.side_level2_links(conn, url))
        if self.inbox_shown(conn):
            out["links"]["inbox"] = self.link(url + "/inbox")
        actions = {}
        if conn["peer"]:
            actions["changed"] = self.action(url + "/changed")
            actions["moved"] = self.action(url + "/moved", F_SIDE)
        actions["end"] = self.action(url + "/end")
        out["actions"] = actions
        return out

    def side_actions_shown(self, conn: dict) -> set[str]:
        return set(self.side_json(conn)["actions"])

    def shown_hash(self, conn: dict) -> str:
        shown = self.side_json(conn)
        core = {k: shown.get(k) for k in ("state", "name", "card", "peer")}
        marker = self.side_level2_marker(conn)
        if marker:
            core["level2"] = marker  # empty for an account without keys: its hash is as it was
        marker = self.side_level3_marker(conn)
        if marker:
            core["level3"] = marker  # empty under the default policy
        if self.keyed(conn):
            core["keyed"] = True  # the inbox's send offer follows it (30, section 3; decision 224)
        return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()

    def connection(self, account: str, id_: str):
        return self.store.one("SELECT * FROM connections WHERE account = ? AND id = ?", account, id_)

    def save(self, conn: dict, **changes) -> dict:
        self.store.update("connections", {"account": conn["account"], "id": conn["id"]}, changes)
        conn.update(changes)
        return conn

    def new_connection(self, account: str, **fields) -> dict:
        now = self.now()
        conn = {"account": account, "id": self.store.new_id(account, "k"), "secret": new_secret(),
                "state": "active", "name": self.owner_name(account), "view": None, "also": [], "except": [],
                "one_sided": 0, "created": now, "petname": None, "peer": None, "was": [], "invite": None,
                "connect_side": None, "theirs": {}, "peer_etag": None, "peer_actions": {}, "checked": 1,
                "check_started": None, "forwarded_to": None, "next_fetch": None, "fetch_delay": None,
                "shown_hash": None, "peer_keys": None, "verified": None, "keys_fetched": None,
                "policy": None, "peer_inbox": None, "notes": []}
        conn.update(fields)
        conn["shown_hash"] = self.shown_hash(conn)
        self.store.insert("connections", conn)
        return conn

    async def connect(self, secret: str, read) -> tuple[dict, bool]:
        """10, section 3, step 3. read(fields) checks the body. Returns (Alice's side, new)."""
        inv = self.store.invite_by_secret(secret)
        if inv is None:
            raise Problem(404, "No such invite.")
        body = await read(None)  # 413, 415, 400
        side = body.form.get("side", [""])[0] if body.kind == "form" else body.data.get("side")
        if isinstance(side, str) and side.strip():
            repeat = self.store.one("SELECT * FROM connections WHERE account = ? AND invite = ? AND connect_side = ?",
                                    inv["account"], inv["id"], side.strip())
            if repeat:
                if repeat["state"] == "ended":
                    raise Problem(410, "That connection has ended.")
                return repeat, False
        if not self.invite_live(inv):
            raise Problem(410, "This invite has been used up, has expired or was revoked.")
        peer_keys = self.connect_keys(body, self.invite_url(secret) + "/connect", read.request.headers,
                                      await read.raw())
        fields = await read(F_CONNECT)
        if not url_allowed(fields["side"], self.config.dev):
            raise field_error("side", "must be an https URL this host may fetch")
        self.spend(inv)
        now = self.now()
        theirs = {"name": fields["name"]}
        if fields.get("note"):
            theirs["note"] = fields["note"]
        conn = self.new_connection(
            inv["account"], state="pending" if inv["review"] else "active", name=inv["name"], view=inv["view"],
            peer=fields["side"], invite=inv["id"], connect_side=fields["side"], theirs=theirs, checked=0,
            check_started=now, next_fetch=now + CHECK_GAPS[0], fetch_delay=CHECK_GAPS[0])
        if peer_keys is not None:
            self.hold(conn, peer_keys)
        return conn, True

    def spend(self, inv: dict) -> None:
        self.store.update("invites", {"account": inv["account"], "id": inv["id"]}, {"uses_left": inv["uses_left"] - 1})

    async def leave_card(self, secret: str, read) -> dict:
        """10, section 8."""
        inv = self.store.invite_by_secret(secret)
        if inv is None:
            raise Problem(404, "No such invite.")
        await read(None)
        if not self.invite_live(inv):
            raise Problem(410, "This invite has been used up, has expired or was revoked.")
        fields = await read(F_LEAVE_CARD)
        if fields.get("email") and "@" not in fields["email"]:
            raise field_error("email", "must contain @")
        if fields.get("card") not in (None, ""):
            try:
                card = cards.check_card(fields["card"])
            except BadCard as exc:
                raise field_error("card", str(exc))
            if "name" not in card["properties"]:
                card["properties"] = {"name": [fields["name"]], **card["properties"]}
        else:
            props = {"name": [fields["name"]]}
            if fields.get("tel"):
                props["tel"] = [fields["tel"]]
            if fields.get("email"):
                props["email"] = [fields["email"]]
            card = {"type": ["h-card"], "properties": props}
        self.spend(inv)
        theirs = {"name": fields["name"], "card": card, "fetched": self.now()}
        if fields.get("note"):
            theirs["note"] = fields["note"]
        return self.new_connection(inv["account"], state="pending" if inv["review"] else "active",
                                   name=inv["name"], view=inv["view"], invite=inv["id"], one_sided=1,
                                   theirs=theirs)

    def side_changed(self, conn: dict) -> None:
        """10, section 5.1: fetch within 60 seconds. Several notices fold into one fetch."""
        if conn["peer"] and conn["state"] != "ended":
            soon = self.now() + 1
            if conn["next_fetch"] is None or conn["next_fetch"] > soon:
                self.save(conn, next_fetch=soon)

    def side_ended_by_peer(self, conn: dict) -> None:
        theirs = dict(conn["theirs"] or {})
        if not conn["one_sided"]:
            theirs["state"] = "ended"
        self.end_locally(conn, theirs=theirs)

    def end_locally(self, conn: dict, **changes) -> None:
        self.save(conn, state="ended", next_fetch=None, peer_inbox=None, **changes)
        self.store.drop_jobs(conn["account"], conn["id"], ("changed", "moved"))
        self.end_messages(conn)

    def own_digests(self, conn: dict) -> set[str]:
        urls = [self.side_url(conn["secret"])] + list(conn["was"] or [])
        return {cards.digest(u) for u in urls}

    async def side_moved(self, conn: dict, fields: dict) -> None:
        """10, section 7, the receiver."""
        side = fields["side"]
        if not url_allowed(side, self.config.dev):
            raise field_error("side", "must be an https URL this host may fetch")
        if side == conn["peer"]:
            return
        try:
            answer = await self.get_from(conn["account"], side)
        except FetchFailed:
            raise Problem(409, "The new side could not be fetched.")
        data = answer.json() if answer.status == 200 else None
        if not (isinstance(data, dict) and data.get("type") == "connection"
                and data.get("peer") in self.own_digests(conn)):
            raise Problem(409, "The new side does not name this side as its peer.")
        if not await self.answer_signed(conn, answer, data):
            raise Problem(409, "The new side is not signed by a host key of their key set.")
        self.save(conn, peer=answer.url if answer.permanent else side, checked=1)
        self.take_copy(conn, answer, data)
        await self.after_side_200(conn, data)

    # ------------------------------------------------------------------------------------------
    # Reading the other side (10, sections 3 step 5 and 5)

    def take_copy(self, conn: dict, answer: Answer, data: dict) -> None:
        theirs = dict(conn["theirs"] or {})
        state = data.get("state")
        theirs["state"] = state if state in ("pending", "active") else "pending"
        if isinstance(data.get("name"), str) and data["name"].strip():
            theirs["name"] = data["name"].strip()[:80]
        theirs.pop("card", None)
        if theirs["state"] == "active" and "card" in data:
            try:
                theirs["card"] = cards.check_card(data["card"], limit=65536)
            except BadCard:
                pass
        theirs["fetched"] = self.now()
        actions = {}
        for name in ("changed", "moved", "end"):
            href = ((data.get("actions") or {}).get(name) or {}).get("href")
            if isinstance(href, str):
                actions[name] = href
        keys_href = ((data.get("links") or {}).get("keys") or {}).get("href")
        if isinstance(keys_href, str):
            actions["keys"] = keys_href  # 20, section 9.2: where to read their keys again
        self.save(conn, theirs=theirs, peer_etag=answer.headers.get("etag"), peer_actions=actions,
                  next_fetch=self.now() + max_age(answer), fetch_delay=None)

    async def read_peer(self, conn: dict) -> tuple[str, int | None]:
        """Fetch the peer's side once and apply what it says. Returns what happened, and the
        status the peer answered: ("ok"|"ended"|"failed"|"waiting", status)."""
        if not conn["checked"]:
            return await self._check_peer(conn)
        try:
            answer = await self.get_from(conn["account"], conn["peer"], conn["peer_etag"])
        except FetchFailed as exc:
            self._fetch_failed(conn)
            return "failed", exc.status
        if answer.status == 304:
            theirs = dict(conn["theirs"] or {})
            theirs["fetched"] = self.now()
            self.save(conn, theirs=theirs, next_fetch=self.now() + max_age(answer), fetch_delay=None)
            await self.inbox_again(conn)
            return "ok", 304
        if answer.status == 410:
            self.side_ended_by_peer(conn)
            return "ended", 410
        data = answer.json() if answer.status == 200 else None
        if (isinstance(data, dict) and data.get("type") == "connection" and data.get("peer") in self.own_digests(conn)
                and await self.answer_signed(conn, answer, data)):
            if answer.permanent:
                self.save(conn, peer=answer.url)
            self.take_copy(conn, answer, data)
            await self.after_side_200(conn, data)
            return "ok", 200
        self._fetch_failed(conn)
        return "failed", answer.status

    def _fetch_failed(self, conn: dict) -> None:
        delay = min((conn["fetch_delay"] or FETCH_FIRST_RETRY / 2) * 2, DAY)
        self.save(conn, fetch_delay=delay, next_fetch=self.now() + delay)

    async def _check_peer(self, conn: dict) -> tuple[str, int | None]:
        status = None
        try:
            answer = await self.get_from(conn["account"], conn["peer"])
            status = answer.status
        except FetchFailed as exc:
            answer = None
            status = exc.status
        if answer is not None and answer.status == 410:
            self.side_ended_by_peer(conn)
            return "ended", 410
        data = answer.json() if answer is not None and answer.status == 200 else None
        if (isinstance(data, dict) and data.get("type") == "connection" and "peer" in data
                and await self.answer_signed(conn, answer, data)):
            if data["peer"] in self.own_digests(conn):
                self.save(conn, checked=1)
                if answer.permanent:
                    self.save(conn, peer=answer.url)
                self.take_copy(conn, answer, data)
                await self.after_side_200(conn, data)
                return "ok", 200
            # A different digest: this side was named by someone who does not hold it. End it,
            # and post nothing to a URL that is not ours to tell.
            self.end_locally(conn)
            return "ended", status
        now = self.now()
        if now - (conn["check_started"] or now) >= CHECK_GIVE_UP:
            self.end_locally(conn)
            return "ended", status
        gap = conn["fetch_delay"] or CHECK_GAPS[0]
        later = [g for g in CHECK_GAPS if g > gap]
        gap = later[0] if later else CHECK_GAPS[-1]
        self.save(conn, fetch_delay=gap, next_fetch=now + gap)
        return "waiting", status

    # ------------------------------------------------------------------------------------------
    # Telling peers (changed, end, moved)

    def notify_changes(self, account: str) -> None:
        """Post `changed` to every peer whose view of my side changed (10, section 5.1)."""
        for conn in self.store.all("SELECT * FROM connections WHERE account = ? AND state != 'ended'", account):
            new = self.shown_hash(conn)
            if new != conn["shown_hash"]:
                self.save(conn, shown_hash=new)
                if conn["peer"] and not conn["forwarded_to"]:
                    self.store.add_job("changed", account, conn["id"], self.now(), fold=True)

    async def peer_action_href(self, conn: dict, name: str, fresh: bool = False) -> tuple[str | None, int | None]:
        href = (conn["peer_actions"] or {}).get(name)
        if href and not fresh:
            return href, None
        try:
            answer = await self.get_from(conn["account"], conn["peer"])
        except FetchFailed as exc:
            return None, exc.status
        if answer.status == 200 and answer.permanent:
            self.save(conn, peer=answer.url)
        data = answer.json() if answer.status == 200 else None
        if fresh and answer.status == 200:
            await self.after_side_200(conn, data)
        href = (((data or {}).get("actions") or {}).get(name) or {}).get("href") if isinstance(data, dict) else None
        return (href if isinstance(href, str) else None), answer.status

    async def post_peer_action(self, conn: dict, name: str) -> tuple[Answer | None, int | None]:
        """POST a peer's action. A 404 from a remembered href may mean the peer moved: fetch
        their side again, which follows the 308, and post to the href found there (10, section 7).
        A 401 means they hold a key set and want this signed: read their side and keys again, which
        may also find that our key set reached them late, and repeat (20, section 9.3)."""
        href, status = await self.peer_action_href(conn, name)
        for again in (False, True):
            if not href:
                return None, status
            try:
                answer = await self.post_to(conn["account"], href)
            except FetchFailed as exc:
                return None, exc.status
            if answer.status == 401 and not again:
                href, status = await self.peer_action_href(conn, name, fresh=True)
                continue
            if answer.status != 404 or again or status is not None:
                return answer, answer.status
            href, status = await self.peer_action_href(conn, name, fresh=True)
            if status in (404, 410):
                return None, status
        return None, status

    async def run_job(self, job: dict) -> None:
        kind = job["kind"]
        self.store.run("DELETE FROM jobs WHERE job = ?", job["job"])
        if kind == "push":
            await self.run_push(job)
            return
        conn = self.connection(job["account"], job["conn"])
        if conn is None or not conn["peer"]:
            return
        if kind == "deliver":
            await self.run_deliver(conn, job)
        elif kind == "changed":
            if conn["state"] == "ended" or conn["forwarded_to"]:
                return
            await self.post_peer_action(conn, "changed")  # not retried (10, section 5.1)
        elif kind == "end":
            answer, status = await self.post_peer_action(conn, "end")
            done = status in (404, 410) or (answer is not None and 200 <= answer.status < 300)
            if not done and job["attempt"] < 2:
                gap = [600, 3000][job["attempt"]]  # three tries over an hour
                self.store.insert("jobs", {"kind": "end", "account": job["account"], "conn": job["conn"],
                                           "due": self.now() + gap, "attempt": job["attempt"] + 1, "data": {}})
        elif kind == "moved":
            if conn["state"] == "ended" or conn["forwarded_to"]:
                return
            again = await self._post_moved(conn, job["data"]["side"])
            started = job["data"].get("started", self.now())
            if again and self.now() - started < 7 * DAY:
                gap = min(60 * 2 ** job["attempt"], DAY)
                self.store.insert("jobs", {"kind": "moved", "account": job["account"], "conn": job["conn"],
                                           "due": self.now() + gap, "attempt": job["attempt"] + 1,
                                           "data": {"side": job["data"]["side"], "started": started}})

    async def _post_moved(self, conn: dict, side: str) -> bool:
        """10, section 7, the sender. Returns True to try again later."""
        try:
            answer = await self.get_from(conn["account"], conn["peer"])
        except FetchFailed:
            return True
        if answer.status == 410:
            self.side_ended_by_peer(conn)
            return False
        data = answer.json() if answer.status == 200 else None
        href = (((data or {}).get("actions") or {}).get("moved") or {}).get("href") if isinstance(data, dict) else None
        if not isinstance(href, str):
            return True
        if answer.permanent:
            self.save(conn, peer=answer.url)
        if answer.status == 200:
            await self.after_side_200(conn, data)
        try:
            result = await self.post_to(conn["account"], href, {"side": side})
        except FetchFailed:
            return True
        if result.status == 410:
            self.side_ended_by_peer(conn)
            return False
        if result.status in (200, 204):
            if isinstance(data, dict) and data.get("type") == "connection" and data.get("peer") in self.own_digests(conn):
                self.take_copy(conn, answer, data)
            return False
        # 10, section 7: repeat on 409, 429, 5xx; and on 404, which may be an old action URL, so
        # the next try fetches the side again and posts to the href found there. And on 401: the
        # owner may not yet have published a key set that lists the new host key (20, section 9.3).
        return result.status in (401, 404, 409, 429) or result.status >= 500

    async def run_due(self) -> int:
        """Do the work that is due: posts to peers, and fetches of peers' sides. Returns the count."""
        done = 0
        for job in self.store.due_jobs(self.now()):
            await self.run_job(job)
            done += 1
        due = self.store.all("SELECT * FROM connections WHERE state != 'ended' AND peer IS NOT NULL "
                             "AND forwarded_to IS NULL AND next_fetch IS NOT NULL AND next_fetch <= ?", self.now())
        for conn in due:
            await self.read_peer(conn)
            done += 1
        done += await self.run_digests()
        return done

    # ------------------------------------------------------------------------------------------
    # The owner interface (12)

    def u(self, account: str, *path: str) -> str:
        return "/".join([self.owner_url(account), *path])

    def owner_json(self, account: str) -> dict:
        return {"type": "owner", "name": self.owner_name(account), **self.owner_level3(account),
                "links": {"self": self.link(self.u(account)), "card": self.link(self.u(account, "card")),
                          "views": self.link(self.u(account, "views")),
                          "invites": self.link(self.u(account, "invites")),
                          "connections": self.link(self.u(account, "connections")),
                          "keys": self.link(self.u(account, "keys")),
                          "vouches": self.link(self.u(account, "vouches")),
                          "requests": self.link(self.u(account, "requests")),
                          "contact-form": self.link(self.u(account, "contact-form")),
                          "pushes": self.link(self.u(account, "pushes")),
                          "events": self.link(self.u(account, "events")),
                          "ice-servers": self.link(self.u(account, "ice-servers"))},
                "actions": {"update": self.action(self.u(account, "update"), F_OWNER_UPDATE),
                            "digest": self.action(self.u(account, "digest"), F_DIGEST),
                            "export": self.action(self.u(account, "export")),
                            "import": self.action(self.u(account, "import"), F_IMPORT)}}

    async def ice_servers_json(self, account: str) -> dict:
        """40, section 9."""
        servers, expires = await self.ice_servers(account)
        out = {"type": "owner-ice-servers", "ice-servers": servers}
        if expires is not None:
            out["expires"] = iso(expires)
        out["links"] = {"self": self.link(self.u(account, "ice-servers")), "owner": self.link(self.u(account))}
        out["actions"] = {}
        return out

    def entry_json(self, entry: dict) -> dict:
        account = entry["account"]
        out = {"type": "owner-entry", "id": entry["id"], "property": entry["property"], "value": entry["value"]}
        if entry["label"]:
            out["label"] = entry["label"]
        url = self.u(account, "card", entry["id"])
        fields = entry_fields(entry["property"])
        out["links"] = {"self": self.link(url)}
        out["actions"] = {"update": self.action(url + "/update", fields), "remove": self.action(url + "/remove")}
        return out

    def owner_card_json(self, account: str) -> dict:
        return {"type": "owner-card", "entries": [self.entry_json(e) for e in self.store.entries(account)],
                "links": {"self": self.link(self.u(account, "card")), "owner": self.link(self.u(account))},
                "actions": {"add-entry": self.action(self.u(account, "card", "add-entry"), F_ADD_ENTRY)}}

    def view_json(self, view: dict) -> dict:
        account = view["account"]
        order = [e["id"] for e in self.store.entries(account)]
        url = self.u(account, "views", view["id"])
        entries = [i for i in order if i in view["entries"]]
        return {"type": "owner-view", "id": view["id"], "name": view["name"], "entries": entries,
                **self.view_policy_json(view),
                "links": {"self": self.link(url)},
                "actions": {"update": self.action(url + "/update", {
                    "name": {"type": "text", "max": 40},
                    "entries": {"type": "list", "options": self.entry_options(account)}}),
                    "policy": self.action(url + "/policy", I.policy_fields()),
                    "remove": self.action(url + "/remove")}}

    def view_summary_json(self, view: dict, order: list[str]) -> dict:
        """12, section 5: a view as the list holds it; its actions are at `self`."""
        url = self.u(view["account"], "views", view["id"])
        return {"type": "owner-view-summary", "id": view["id"], "name": view["name"],
                "entries": [i for i in order if i in view["entries"]],
                "links": {"self": self.link(url)}, "actions": {}}

    def views_json(self, account: str) -> dict:
        order = [e["id"] for e in self.store.entries(account)]
        return {"type": "owner-views", "views": [self.view_summary_json(v, order) for v in self.store.views(account)],
                "links": {"self": self.link(self.u(account, "views")), "owner": self.link(self.u(account))},
                "actions": {"create": self.action(self.u(account, "views", "create"), {
                    "name": {"type": "text", "required": True, "max": 40},
                    "entries": {"type": "list", "options": self.entry_options(account)}})}}

    def owner_invite_json(self, inv: dict) -> dict:
        url = self.u(inv["account"], "invites", inv["id"])
        out = {"type": "owner-invite", "id": inv["id"], "url": self.invite_url(inv["secret"]), "name": inv["name"]}
        if inv["note"]:
            out["note"] = inv["note"]
        out.update({"view": inv["view"], "review": bool(inv["review"]), "uses-left": inv["uses_left"],
                    "expires": iso(inv["expires"]), "created": iso(inv["created"]),
                    "links": {"self": self.link(url)},
                    "actions": {"revoke": self.action(url + "/revoke")}})
        return out

    def live_invites(self, account: str) -> list[dict]:
        rows = self.store.all("SELECT * FROM invites WHERE account = ? ORDER BY created DESC, rowid DESC", account)
        return [r for r in rows if self.invite_live(r)]

    def invites_json(self, account: str) -> dict:
        return {"type": "owner-invites", "invites": [self.owner_invite_json(i) for i in self.live_invites(account)],
                "links": {"self": self.link(self.u(account, "invites")), "owner": self.link(self.u(account))},
                "actions": {"create": self.action(self.u(account, "invites", "create"), self.invite_fields(account))}}

    def invite_fields(self, account: str) -> dict:
        return {"view": {"type": "text", "required": True, "options": self.view_options(account)},
                "name": {"type": "text", "max": 80},
                "uses": {"type": "integer", "max": 1000},
                "expires": {"type": "integer", "max": 2592000},
                "note": {"type": "text", "max": 240},
                "review": {"type": "boolean"}}

    def accept_fields(self, account: str) -> dict:
        return {"invite": {"type": "url", "required": True, "max": 2048},
                "view": {"type": "text", "required": True, "options": self.view_options(account)},
                "name": {"type": "text", "max": 80},
                "note": {"type": "text", "max": 240}}

    def share_fields(self, account: str) -> dict:
        entries = self.entry_options(account)
        return {"view": {"type": "text", "options": self.view_options(account)},
                "also": {"type": "list", "options": entries},
                "except": {"type": "list", "options": entries}}

    def connection_actions_shown(self, conn: dict) -> list[str]:
        state = conn["state"]
        if conn["forwarded_to"]:
            return ["rename", "remove"]
        shown = []
        if state == "pending":
            shown.append("approve")
        if state in ("pending", "active"):
            shown.append("share")
        if state != "ended" and not conn["one_sided"]:
            shown.append("policy")
        shown.append("rename")
        shown.append("add-note")
        if state != "ended" and not conn["one_sided"]:
            shown.append("refresh")
        if state != "ended" and self.peer_keys(conn) is not None:
            shown.append("verify")
        if state in ("pending", "active"):
            shown.append("end")
        if state == "ended":
            shown.append("remove")
        if state in ("pending", "active"):
            shown.append("forward")
        return shown

    def owner_connection_json(self, conn: dict) -> dict:
        account = conn["account"]
        url = self.u(account, "connections", conn["id"])
        theirs_row = conn["theirs"] or {}
        theirs = {}
        if theirs_row.get("state") and not conn["one_sided"]:
            theirs["state"] = theirs_row["state"]
        theirs["name"] = theirs_row.get("name") or "(no name)"
        if theirs_row.get("note"):
            theirs["note"] = theirs_row["note"]
        if theirs_row.get("card"):
            theirs["card"] = theirs_row["card"]
        if theirs_row.get("fetched"):
            theirs["fetched"] = iso(theirs_row["fetched"])
        held = self.theirs_keys_json(conn)
        if held:
            theirs["keys"] = held
            vouches = self.theirs_vouches_json(conn)
            if vouches:
                theirs["vouches"] = vouches
        out = {"type": "owner-connection", "id": conn["id"], "state": conn["state"], "name": conn["name"],
               "theirs": theirs}
        if held:
            out["verified"] = conn["verified"] or "no"
            number = self.safety_number(conn)
            if number:
                out["safety-number"] = number
        if conn["petname"]:
            out["petname"] = conn["petname"]
        out.update({"view": conn["view"], "also": conn["also"], "except": conn["except"],
                    "one-sided": bool(conn["one_sided"]), "created": iso(conn["created"])})
        if conn["was"]:
            out["was"] = conn["was"]
        out.update(self.connection_policy_members(conn))
        if conn.get("notes"):
            out["notes"] = [self.note_json(conn, n) for n in conn["notes"]]
        links = {"self": self.link(url)}
        if conn["state"] != "ended":
            links["side"] = self.link(self.side_url(conn["secret"]))
            if conn["peer"]:
                links["peer"] = self.link(conn["peer"])
        if not conn["one_sided"]:
            links["messages"] = self.link(url + "/messages")
        out["links"] = links
        out["actions"] = {name: self.action(f"{url}/{name}", self.connection_action_fields(conn, name))
                          for name in self.connection_actions_shown(conn)}
        return out

    def connection_action_fields(self, conn: dict, name: str) -> dict | None:
        """The fields a connection action takes, whether or not it is shown now: a bad field is
        `422` before the `409` of an action not shown (00 §7, decision 247)."""
        if name == "share":
            return self.share_fields(conn["account"])
        if name == "verify":
            return self.verify_fields(conn) if self.peer_keys(conn) is not None else None
        return {"rename": F_RENAME, "forward": F_SIDE, "policy": I.policy_fields(use_view=True),
                "add-note": F_ADD_NOTE}.get(name)

    def connection_summary_json(self, conn: dict, last: dict | None = None) -> dict:
        """12, section 7: a connection as the list holds it. What a row shows, the links that
        find a connection by its side, and no actions; those are at `self`. `last` is the
        conversation's newest message, for `last-message` (decision 182)."""
        url = self.u(conn["account"], "connections", conn["id"])
        theirs_row = conn["theirs"] or {}
        theirs = {}
        if theirs_row.get("state") and not conn["one_sided"]:
            theirs["state"] = theirs_row["state"]
        theirs["name"] = theirs_row.get("name") or "(no name)"
        if theirs_row.get("note"):
            theirs["note"] = theirs_row["note"]
        line = cards.summary_line(theirs_row.get("card"), theirs_row.get("note"))
        if line:
            theirs["summary"] = line
        photo = cards.photo_of(theirs_row.get("card"))
        if photo:
            theirs["photo"] = photo
        if theirs_row.get("fetched"):
            theirs["fetched"] = iso(theirs_row["fetched"])
        out = {"type": "owner-connection-summary", "id": conn["id"], "state": conn["state"], "theirs": theirs}
        if self.peer_keys(conn) is not None:
            out["verified"] = conn["verified"] or "no"
        if conn["petname"]:
            out["petname"] = conn["petname"]
        out["one-sided"] = bool(conn["one_sided"])
        if conn["was"]:
            out["was"] = conn["was"]
        if last:
            out["last-message"] = {"seq": last["seq"], "at": iso(last["at"]), "direction": last["direction"]}
        links = {"self": self.link(url)}
        if conn["state"] != "ended":
            links["side"] = self.link(self.side_url(conn["secret"]))
            if conn["peer"]:
                links["peer"] = self.link(conn["peer"])
        if not conn["one_sided"]:
            links["messages"] = self.link(url + "/messages")
        out["links"] = links
        out["actions"] = {}
        return out

    def connections_json(self, account: str) -> dict:
        rows = self.store.all("SELECT * FROM connections WHERE account = ? ORDER BY created DESC, rowid DESC", account)
        last = {m["conn"]: m for m in self.store.all(
            "SELECT conn, seq, at, direction FROM messages m WHERE account = ? AND seq = "
            "(SELECT MAX(seq) FROM messages WHERE account = m.account AND conn = m.conn)", account)}
        return {"type": "owner-connections",
                "connections": [self.connection_summary_json(c, last.get(c["id"])) for c in rows],
                "links": {"self": self.link(self.u(account, "connections")), "owner": self.link(self.u(account))},
                "actions": {"accept": self.action(self.u(account, "connections", "accept"),
                                                  self.accept_fields(account))}}

    # -- owner actions

    def update_owner(self, account: str, fields: dict) -> None:
        self.store.update("accounts", {"account": account}, {"name": fields["name"]})
        self.notify_changes(account)  # a card with no name entry shows the side's name, not this

    def entry(self, account: str, id_: str):
        return self.store.one("SELECT * FROM entries WHERE account = ? AND id = ?", account, id_)

    def add_entry(self, account: str, fields: dict) -> dict:
        prop = fields["property"]
        if prop == "adr":
            value = {p: fields[p] for p in cards.ADR_PARTS if fields.get(p)}
        else:
            value = fields.get("value", "")
        why = cards.check_entry(prop, value, fields.get("label"))
        if why:
            name, detail = why.split(": ", 1)
            raise field_error(name, detail)
        pos = self.store.db.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM entries WHERE account = ?",
                                    (account,)).fetchone()[0]
        entry = {"account": account, "id": self.store.new_id(account, "e"), "pos": pos, "property": prop,
                 "value": value, "label": fields.get("label") or None}
        self.store.insert("entries", entry)
        self.notify_changes(account)
        return entry

    def update_entry(self, entry: dict, fields: dict) -> dict:
        value, label = changed_entry(entry["property"], entry["value"], entry["label"], fields)
        self.store.update("entries", {"account": entry["account"], "id": entry["id"]},
                          {"value": value, "label": label})
        entry.update(value=value, label=label)
        self.notify_changes(entry["account"])
        return entry

    def remove_entry(self, entry: dict) -> None:
        account, id_ = entry["account"], entry["id"]
        self.store.run("DELETE FROM entries WHERE account = ? AND id = ?", account, id_)
        for view in self.store.views(account):
            if id_ in view["entries"]:
                self.store.update("views", {"account": account, "id": view["id"]},
                                  {"entries": [i for i in view["entries"] if i != id_]})
        for conn in self.store.all("SELECT * FROM connections WHERE account = ?", account):
            if id_ in conn["also"] or id_ in conn["except"]:
                self.save(conn, also=[i for i in conn["also"] if i != id_],
                          **{"except": [i for i in conn["except"] if i != id_]})
        self.notify_changes(account)

    def view(self, account: str, id_: str):
        return self.store.one("SELECT * FROM views WHERE account = ? AND id = ?", account, id_)

    def create_view(self, account: str, fields: dict) -> dict:
        pos = self.store.db.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM views WHERE account = ?",
                                    (account,)).fetchone()[0]
        view = {"account": account, "id": self.store.new_id(account, "v"), "pos": pos, "name": fields["name"],
                "entries": fields.get("entries", [])}
        self.store.insert("views", view)
        return view

    def update_view(self, view: dict, fields: dict) -> dict:
        changes = {}
        if "name" in fields:
            if fields["name"] == "":
                raise field_error("name", "a view needs a name")
            changes["name"] = fields["name"]
        if "entries" in fields:
            changes["entries"] = fields["entries"]
        if changes:
            self.store.update("views", {"account": view["account"], "id": view["id"]}, changes)
            view.update(changes)
            self.notify_changes(view["account"])
        return view

    def remove_view(self, view: dict) -> None:
        account = view["account"]
        used = self.store.one("SELECT id FROM connections WHERE account = ? AND view = ? AND state != 'ended'",
                              account, view["id"])
        if used or any(i["view"] == view["id"] for i in self.live_invites(account)):
            raise Problem(409, "A connection or a live invite uses this view. Move them to another view first.")
        self.store.run("DELETE FROM views WHERE account = ? AND id = ?", account, view["id"])
        for v in self.store.vouches(account):
            if view["id"] in v["views"]:
                self.store.update("vouches", {"account": account, "id": v["id"]},
                                  {"views": [i for i in v["views"] if i != view["id"]]})

    def invite(self, account: str, id_: str):
        inv = self.store.one("SELECT * FROM invites WHERE account = ? AND id = ?", account, id_)
        return inv if inv and self.invite_live(inv) else None

    def create_invite(self, account: str, fields: dict) -> dict:
        uses = fields.get("uses")
        uses = 1 if uses in (None, "") else uses
        if uses < 1:
            raise field_error("uses", "at least 1")
        expires = fields.get("expires")
        expires = 604800 if expires in (None, "") else expires
        if expires < 60:
            raise field_error("expires", "at least 60 seconds")
        now = self.now()
        inv = {"account": account, "id": self.store.new_id(account, "n"), "secret": new_secret(),
               "name": fields.get("name") or self.owner_name(account), "note": fields.get("note") or None,
               "view": fields["view"], "review": int(bool(fields.get("review"))), "uses_left": uses,
               "expires": now + expires, "created": now, "revoked": 0}
        self.store.insert("invites", inv)
        return inv

    def revoke_invite(self, inv: dict) -> None:
        self.store.update("invites", {"account": inv["account"], "id": inv["id"]}, {"revoked": 1})

    async def accept(self, account: str, fields: dict) -> dict:
        """12, accept: steps 2 to 4 of the handshake, as the invited side."""
        fields["invite"] = fields["invite"].split("#", 1)[0]  # 20, section 10.1: the #k= of a QR code
        if not url_allowed(fields["invite"], self.config.dev):
            raise field_error("invite", "must be an https URL this host may fetch")
        try:
            answer = await self.get_from(account, fields["invite"])
        except FetchFailed as exc:
            raise Problem(502, "The invite could not be fetched.", peer_status=exc.status)
        data = answer.json() if answer.status == 200 else None
        href = None
        if isinstance(data, dict) and data.get("type") == "invite":
            href = ((data.get("actions") or {}).get("connect") or {}).get("href")
        if not isinstance(href, str):
            detail = ("The invite has been used up or has expired." if answer.status == 410
                      else "That URL is not a live invite.")
            raise Problem(502, detail, peer_status=answer.status)

        name = fields.get("name") or self.owner_name(account)
        theirs = {"name": str(data.get("name") or "")[:80] or "(no name)"}
        if isinstance(data.get("note"), str) and data["note"].strip():
            theirs["note"] = data["note"].strip()[:240]
        conn = self.new_connection(account, name=name, view=fields["view"], theirs=theirs)
        side = self.side_url(conn["secret"])
        body = {"side": side, "name": name}
        if fields.get("note"):
            body["note"] = fields["note"]
        mine = self.owner_keys(account)
        if mine is not None:
            body["keys"] = mine.jws  # 20, section 8.2

        result, status = None, None
        for attempt in range(3):
            try:
                result = await self.post_to(account, href, body)
                status = result.status
            except FetchFailed as exc:
                result, status = None, exc.status
            if result is not None and result.status < 500:
                break
            if attempt < 2:
                await self.sleep(2)
        peer = None
        reply = result.json() if result is not None and result.status in (200, 201) else None
        if isinstance(reply, dict) and reply.get("type") == "connection":
            peer = result.headers.get("location") or ((reply.get("links") or {}).get("self") or {}).get("href")
        if not isinstance(peer, str) or not url_allowed(peer, self.config.dev):
            self.store.run("DELETE FROM connections WHERE account = ? AND id = ?", account, conn["id"])
            self.store.bury(conn["secret"])
            raise Problem(502, "The other host did not take the connection.", peer_status=status)
        self.save(conn, peer=peer, checked=1)
        self.take_copy(conn, result, reply)
        await self.after_side_200(conn, reply)  # 20, section 8.2: the inviter's key set
        self.save(conn, shown_hash=self.shown_hash(conn))
        return conn

    def approve(self, conn: dict) -> None:
        self.save(conn, state="active")
        self.notify_changes(conn["account"])

    def share(self, conn: dict, fields: dict) -> None:
        changes = {}
        if fields.get("view"):
            changes["view"] = fields["view"]
        for name in ("also", "except"):
            if name in fields:
                changes[name] = fields[name]
        if changes:
            self.save(conn, **changes)
            self.notify_changes(conn["account"])

    def rename(self, conn: dict, fields: dict) -> None:
        self.save(conn, petname=fields.get("petname") or None)

    # -- notes (12, section 7): the owner's alone; nothing here touches a side or a peer

    def note_json(self, conn: dict, note: dict) -> dict:
        url = self.u(conn["account"], "connections", conn["id"], "notes", note["id"])
        out = {"type": "owner-note", "id": note["id"], "property": note["property"], "value": note["value"]}
        if note.get("label"):
            out["label"] = note["label"]
        if note.get("from"):
            out["from"] = note["from"]
        out["at"] = note["at"]
        out["links"] = {"self": self.link(url)}
        out["actions"] = {} if conn["forwarded_to"] else {
            "update": self.action(url + "/update", entry_fields(note["property"])),
            "remove": self.action(url + "/remove")}
        return out

    def note(self, conn: dict, note_id: str) -> dict | None:
        return next((n for n in conn.get("notes") or [] if n["id"] == note_id), None)

    @staticmethod
    def new_note(fields: dict) -> dict:
        """The note add-note was given, with its 422 rules (12 §7): property, value, label, from."""
        prop = fields["property"]
        if prop == "adr":
            value = {p: fields[p] for p in cards.ADR_PARTS if fields.get(p)}
        else:
            value = fields.get("value", "")
        why = cards.check_entry(prop, value, fields.get("label"))
        if why:
            name, detail = why.split(": ", 1)
            raise field_error(name, detail)
        if fields.get("from") and not MESSAGE_ID.match(fields["from"]):
            raise field_error("from", "a message id: 22 to 64 characters of A-Z a-z 0-9 _ -")
        note = {"property": prop, "value": value}
        if fields.get("label"):
            note["label"] = fields["label"]
        if fields.get("from"):
            note["from"] = fields["from"]
        return note

    def add_note(self, conn: dict, new: dict) -> dict:
        """Keeps a note checked by new_note. The fields were checked first, then the limit, as
        the other hosts do (a bad field is 422 before any 409)."""
        notes = list(conn.get("notes") or [])
        if len(notes) >= MAX_NOTES:
            raise Problem(409, f"A connection holds at most {MAX_NOTES} notes.")
        note = {"id": self.store.new_id(conn["account"], "n"), **new, "at": iso(self.now())}
        self.save(conn, notes=notes + [note])
        return note

    @staticmethod
    def note_change(note: dict, fields: dict) -> tuple:
        """The value and label update would give the note, with the 422 rules of an entry's."""
        return changed_entry(note["property"], note["value"], note.get("label"), fields)

    def update_note(self, conn: dict, note: dict, change: tuple) -> dict:
        value, label = change
        note["value"] = value
        if label:
            note["label"] = label
        else:
            note.pop("label", None)
        # keep the members in their order: id, property, value, label, from, at
        tidy = {k: note[k] for k in ("id", "property", "value", "label", "from", "at") if k in note}
        self.save(conn, notes=[tidy if n["id"] == note["id"] else n for n in conn["notes"]])
        return tidy

    def remove_note(self, conn: dict, note: dict) -> None:
        self.save(conn, notes=[n for n in conn["notes"] if n["id"] != note["id"]])

    async def refresh(self, conn: dict) -> None:
        if not conn["checked"]:
            outcome, status = await self._check_peer(conn)
        else:
            outcome, status = await self.read_peer(conn)
        if outcome in ("failed", "waiting"):
            raise Problem(502, "Their side could not be fetched.", peer_status=status)
        if outcome == "ok" and status == 304:
            await self.fetch_keys(conn, (conn["peer_actions"] or {}).get("keys"))  # 12, refresh

    def end(self, conn: dict) -> None:
        self.end_locally(conn)
        if conn["peer"] and not conn["forwarded_to"]:
            self.store.add_job("end", conn["account"], conn["id"], self.now(), fold=True)

    def remove(self, conn: dict) -> None:
        self.store.run("DELETE FROM connections WHERE account = ? AND id = ?", conn["account"], conn["id"])
        self.store.drop_jobs(conn["account"], conn["id"])
        self.forget_messages(conn)
        if not conn["forwarded_to"]:
            self.store.bury(conn["secret"])  # an ended side answers 410 for good

    def forward(self, conn: dict, fields: dict) -> None:
        self.save(conn, forwarded_to=fields["side"], next_fetch=None)
        self.store.drop_jobs(conn["account"], conn["id"])

    # -- moving (12, section 8)

    def export(self, account: str) -> dict:
        entries = []
        for e in self.store.entries(account):
            item = {"id": e["id"], "property": e["property"], "value": e["value"]}
            if e["label"]:
                item["label"] = e["label"]
            entries.append(item)
        views = [{"id": v["id"], "name": v["name"], "entries": self.view_json(v)["entries"]}
                 for v in self.store.views(account)]
        conns = []
        rows = self.store.all("SELECT * FROM connections WHERE account = ? AND state != 'ended' "
                              "AND forwarded_to IS NULL ORDER BY created, rowid", account)
        for c in rows:
            item = {"id": c["id"], "state": c["state"], "name": c["name"]}
            if c["petname"]:
                item["petname"] = c["petname"]
            item.update({"view": c["view"], "also": c["also"], "except": c["except"],
                         "one-sided": bool(c["one_sided"]), "created": iso(c["created"]),
                         "side": self.side_url(c["secret"])})
            if c["peer"]:
                item["peer"] = c["peer"]
            if c["was"]:
                item["was"] = c["was"]
            theirs = self.owner_connection_json(c)["theirs"]
            theirs.pop("state", None)
            item["theirs"] = theirs
            if "keys" in theirs:
                item["verified"] = c["verified"] or "no"
            if c.get("notes"):
                item["notes"] = c["notes"]
            conns.append(item)
        out = {"type": "export", "exported": iso(self.now()), "name": self.owner_name(account)}
        mine = self.owner_keys(account)
        if mine is not None:
            out["keys"] = mine.jws
        out.update({"entries": entries, "views": views, "connections": conns})
        vouches = [{"id": v["id"], "chain": v["chain"], "views": v["views"]} for v in self.store.vouches(account)]
        if vouches:
            out["vouches"] = vouches
        return out

    def import_dump(self, account: str, data) -> None:
        if self.store.entries(account) or self.store.one("SELECT id FROM connections WHERE account = ?", account):
            raise Problem(409, "Import is for an owner with no entries and no connections.")
        dump = check_dump(data)
        now = self.now()

        def keep(old: str, prefix: str) -> str:
            if ID.match(old) and old not in RESERVED_IDS and self.store.claim_id(account, old):
                return old
            return self.store.new_id(account, prefix)

        self.store.update("accounts", {"account": account}, {"name": dump["name"]})
        if "keys" in dump:
            # 12, section 8: a key set already published here stays when it is the dump's root
            # with a higher seq; otherwise the dump's is served at once.
            published, given = self.owner_keys(account), keyset(dump["keys"])
            if not (published and published.payload["root"] == given.payload["root"] and published.seq > given.seq):
                self.store.update("account_keys", {"account": account}, {"jws": given.jws})
        entry_ids = {}
        for pos, e in enumerate(dump["entries"], 1):
            entry_ids[e["id"]] = keep(e["id"], "e")
            self.store.insert("entries", {"account": account, "id": entry_ids[e["id"]], "pos": pos,
                                          "property": e["property"], "value": e["value"],
                                          "label": e.get("label") or None})
        for inv in self.live_invites(account):
            self.revoke_invite(inv)  # they named views that are about to go
        self.store.run("DELETE FROM views WHERE account = ?", account)
        view_ids = {}
        for pos, v in enumerate(dump["views"], 1):
            view_ids[v["id"]] = keep(v["id"], "v")
            self.store.insert("views", {"account": account, "id": view_ids[v["id"]], "pos": pos,
                                        "name": v["name"], "entries": [entry_ids[i] for i in v["entries"]]})
        for c in dump["connections"]:
            theirs = dict(c.get("theirs") or {})
            if "fetched" in theirs:
                theirs["fetched"] = parse_time(theirs["fetched"]) or now
            held = theirs.pop("keys", None)
            peer_keys = {k: held[k] for k in ("jws", "conflict", "offered") if k in held} if held else None
            conn = self.new_connection(
                account, id=keep(c["id"], "k"), state=c["state"], name=c["name"], petname=c.get("petname"),
                view=view_ids[c["view"]], also=[entry_ids[i] for i in c["also"]],
                **{"except": [entry_ids[i] for i in c["except"]]}, one_sided=int(c["one-sided"]),
                created=parse_time(c["created"]) or now, peer=c.get("peer"),
                was=[c["side"]] + [u for u in c.get("was", []) if u != c["side"]], theirs=theirs,
                next_fetch=(now + 60) if c.get("peer") else None,
                peer_keys=peer_keys, verified=(c.get("verified") or "no") if peer_keys else None,
                notes=[dict(n, id=keep(n["id"], "n")) for n in c.get("notes", [])])
            if conn["peer"]:
                self.store.add_job("moved", account, conn["id"], now,
                                   {"side": self.side_url(conn["secret"]), "started": now})
        self.store.run("DELETE FROM vouches WHERE account = ?", account)
        for pos, v in enumerate(dump.get("vouches", []), 1):
            self.store.insert("vouches", {"account": account, "id": keep(v["id"], "vo"), "pos": pos,
                                          "chain": v["chain"], "views": [view_ids[i] for i in v["views"]]})
        for conn in self.store.all("SELECT * FROM connections WHERE account = ?", account):
            self.save(conn, shown_hash=self.shown_hash(conn))  # the peers learn it all from moved


def parse_time(text) -> float | None:
    import calendar
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return None


def check_notes(notes, where: str, bad) -> list[dict]:
    """12, section 8: a connection's notes in a dump, each checked as add-note does. Returns them
    with only their own members, in order."""
    if not isinstance(notes, list) or len(notes) > MAX_NOTES:
        raise bad(f"{where}: notes is a list of at most {MAX_NOTES}")
    out, seen = [], set()
    for n in notes:
        if not isinstance(n, dict) or not isinstance(n.get("id"), str) or n["id"] in seen:
            raise bad(f"{where}: a note without a unique id")
        seen.add(n["id"])
        at = f"{where}, note {n['id']}"
        prop, value, label = n.get("property"), n.get("value"), n.get("label")
        if not isinstance(prop, str) or len(prop) > 64:
            raise bad(f"{at}: no property")
        if prop == "adr":
            if not isinstance(value, dict) or set(value) - set(cards.ADR_PARTS) or not all(
                    isinstance(v, str) and len(v) <= 200 for v in value.values()):
                raise bad(f"{at}: an address is an object of parts of at most 200 characters")
            value = {p: value[p] for p in cards.ADR_PARTS if value.get(p)}
        elif not isinstance(value, str) or len(value) > 1024:
            raise bad(f"{at}: the value is a string of at most 1024 characters")
        if label is not None and (not isinstance(label, str) or not 1 <= len(label) <= 40):
            raise bad(f"{at}: a label is 1 to 40 characters")
        why = cards.check_entry(prop, value, label)
        if why:
            raise bad(f"{at}: {why}")
        if "from" in n and not (isinstance(n["from"], str) and MESSAGE_ID.match(n["from"])):
            raise bad(f"{at}: from is a message id")
        if parse_time(n.get("at")) is None:
            raise bad(f"{at}: at is a time")
        item = {"id": n["id"], "property": prop, "value": value}
        if label:
            item["label"] = label
        if "from" in n:
            item["from"] = n["from"]
        item["at"] = n["at"]
        out.append(item)
    return out


def check_dump(data) -> dict:
    """12, import: 422 when data is not a dump or refers to what it does not hold."""
    def bad(detail: str):
        return field_error("data", detail)

    if not isinstance(data, dict) or data.get("type") != "export":
        raise bad("not an export dump")
    name = data.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise bad("name: 1 to 80 characters")
    entries, views, conns = data.get("entries"), data.get("views"), data.get("connections")
    if not all(isinstance(x, list) for x in (entries, views, conns)):
        raise bad("entries, views and connections are lists")
    entry_ids = set()
    for e in entries:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or e["id"] in entry_ids:
            raise bad("an entry without a unique id")
        prop, value = e.get("property"), e.get("value")
        if not isinstance(prop, str):
            raise bad(f"entry {e['id']}: no property")
        if prop == "adr":
            if not isinstance(value, dict) or not all(isinstance(value.get(p, ""), str) for p in cards.ADR_PARTS):
                raise bad(f"entry {e['id']}: an address is an object of parts")
            value = {p: value[p].strip() for p in cards.ADR_PARTS if value.get(p, "").strip()}
        elif not isinstance(value, str):
            raise bad(f"entry {e['id']}: the value is a string")
        label = e.get("label")
        if label is not None and (not isinstance(label, str) or len(label) > 40):
            raise bad(f"entry {e['id']}: a label is at most 40 characters")
        why = cards.check_entry(prop, value, label)
        if why:
            raise bad(f"entry {e['id']}: {why}")
        e["value"] = value
        entry_ids.add(e["id"])
    view_ids = set()
    for v in views:
        if not isinstance(v, dict) or not isinstance(v.get("id"), str) or v["id"] in view_ids:
            raise bad("a view without a unique id")
        if not isinstance(v.get("name"), str) or not 1 <= len(v["name"]) <= 40:
            raise bad(f"view {v['id']}: a name is 1 to 40 characters")
        if not isinstance(v.get("entries"), list) or any(i not in entry_ids for i in v["entries"]):
            raise bad(f"view {v['id']}: refers to an entry the dump does not hold")
        view_ids.add(v["id"])
    seen = set()
    for c in conns:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or c["id"] in seen:
            raise bad("a connection without a unique id")
        seen.add(c["id"])
        if c.get("state") not in ("pending", "active"):
            raise bad(f"connection {c['id']}: state is pending or active")
        if not isinstance(c.get("name"), str) or not c["name"].strip():
            raise bad(f"connection {c['id']}: no name")
        if c.get("view") not in view_ids:
            raise bad(f"connection {c['id']}: refers to a view the dump does not hold")
        for key in ("also", "except"):
            if not isinstance(c.get(key), list) or any(i not in entry_ids for i in c[key]):
                raise bad(f"connection {c['id']}: {key} refers to an entry the dump does not hold")
        if not isinstance(c.get("one-sided"), bool):
            raise bad(f"connection {c['id']}: one-sided is true or false")
        if not isinstance(c.get("side"), str):
            raise bad(f"connection {c['id']}: no side")
        if "peer" in c and not isinstance(c["peer"], str):
            raise bad(f"connection {c['id']}: peer is a URL")
        if not isinstance(c.get("was", []), list):
            raise bad(f"connection {c['id']}: was is a list")
        theirs = c.get("theirs", {})
        if not isinstance(theirs, dict):
            raise bad(f"connection {c['id']}: theirs is an object")
        if "card" in theirs:
            try:
                theirs["card"] = cards.check_card(theirs["card"], limit=65536)
            except BadCard as exc:
                raise bad(f"connection {c['id']}: {exc}")
        held = theirs.get("keys")
        if held is not None:
            if not isinstance(held, dict) or not isinstance(held.get("jws"), str):
                raise bad(f"connection {c['id']}: theirs.keys holds a jws")
            for name in ("jws", "conflict", "offered"):
                if name in held:
                    check_key_set(held[name], f"connection {c['id']}: theirs.keys.{name}")
            if c.get("verified", "no") not in VERIFIED_VALUES:
                raise bad(f"connection {c['id']}: verified is no, safety-number or in-person")
        if "notes" in c:
            c["notes"] = check_notes(c["notes"], f"connection {c['id']}", bad)
    # Level 2 (12, section 8): the owner's key set, and the vouches, each checked as add does.
    mine = None
    if "keys" in data:
        mine = check_key_set(data["keys"], "keys")
    vouches = data.get("vouches", [])
    if not isinstance(vouches, list) or len(vouches) > 8:
        raise bad("vouches: a list of at most 8")
    vouch_ids = set()
    for v in vouches:
        if not isinstance(v, dict) or not isinstance(v.get("id"), str) or v["id"] in vouch_ids:
            raise bad("a vouch without a unique id")
        vouch_ids.add(v["id"])
        if mine is None:
            raise bad(f"vouch {v['id']}: a vouch needs the dump's keys")
        try:
            K.vouch_shape(v.get("chain"), mine.root_kid)
        except K.Refused as exc:
            raise bad(f"vouch {v['id']}: the chain fails 21, section 4.3: {exc.reason}")
        if not isinstance(v.get("views"), list) or any(i not in view_ids for i in v["views"]):
            raise bad(f"vouch {v['id']}: refers to a view the dump does not hold")
    return data


VERIFIED_VALUES = {"no", "safety-number", "in-person"}


def check_key_set(jws, where: str):
    try:
        return K.read_key_set(jws)
    except K.Refused as exc:
        raise field_error("data", f"{where}: the key set fails 20, section 7.3: {exc.reason}")
