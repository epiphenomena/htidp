"""Level 3: policy, the inbox, the conversation and its delivery (30), the contact form (31), and
notices by push and by the event stream (32).

A mixin of Host, as Keyed is: it uses the store, the clock, the fetcher and the side machinery of
host.py, and host.py calls into it where a level 3 host does more than a level 2 one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import inbox as I
from . import keys as K
from . import webpush
from .fetch import FetchFailed, url_allowed
from .keyed import link_href
from .keys import unb64u
from .store import new_secret
from .web import Problem, field_error

log = logging.getLogger("htidp")

DAY = 86400
DELIVERY_GIVE_UP = 7 * DAY  # 30, section 8
SIGNAL_GIVE_UP = 60  # 40, section 6
FIRST_GAP = 5
MOST_GAP = 3600
MOST_PUSHES = 20
MOST_REQUESTS = 500
NOTES_PER_HOUR = 3  # 31, section 6: from one client address
NOTES_PER_DAY = 50  # for one form
DIGEST_HOURS = [f"{h:02d}:00" for h in range(24)]
DEFAULT_DIGEST = ["18:00"]
POST_MEMBERS = ("id", "kind", "urgency", "sealed", "file", "text", "fields", "retracts")

F_FORM_SEND = {"name": {"type": "text", "required": True, "max": 80},
               "tel": {"type": "text", "max": 32},
               "email": {"type": "text", "max": 254},
               "message": {"type": "text", "required": True, "max": 2000}}
F_FORM_UPDATE = {"on": {"type": "boolean"}, "renew": {"type": "boolean"}}
F_PUSH_ADD = {"endpoint": {"type": "url", "required": True, "max": 2048},
              "p256dh": {"type": "text", "required": True, "max": 87},
              "auth": {"type": "text", "required": True, "max": 22},
              "name": {"type": "text", "max": 40}}
F_DIGEST = {"digest-times": {"type": "list", "options": [{"value": h, "label": h} for h in DIGEST_HOURS]},
            "zone": {"type": "text", "max": 64}}


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def zone_of(name: str | None) -> ZoneInfo | None:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return None


def next_digest(times: list[str], zone: str, after: float) -> float | None:
    """32, section 3: the first digest time after `after`, by the clock of `zone`. An hour that a
    change of clocks skips is skipped; one that comes twice counts once (the first)."""
    tz = zone_of(zone)
    if tz is None or not times:
        return None
    start = datetime.fromtimestamp(after, tz).date()
    best = None
    for day in range(-1, 3):
        d = start + timedelta(days=day)
        for hhmm in times:
            local = datetime(d.year, d.month, d.day, int(hhmm[:2]), tzinfo=tz, fold=0)
            utc = local.astimezone(timezone.utc)
            if utc.astimezone(tz).hour != local.hour:
                continue  # skipped by a change of clocks
            t = utc.timestamp()
            if t > after and (best is None or t < best):
                best = t
    return best


class Messaging:
    # ------------------------------------------------------------------------------------------
    # Policy (30, section 2.1; 12, sections 5 and 7)

    def view_policy(self, account: str, view_id: str | None) -> dict:
        row = self.store.one("SELECT policy FROM views WHERE account = ? AND id = ?", account, view_id)
        return I.clean_policy(row["policy"] if row else None)

    def policy_in_force(self, conn: dict) -> dict:
        if conn.get("policy"):
            return I.clean_policy(conn["policy"])
        return self.view_policy(conn["account"], conn["view"])

    def keyed(self, conn: dict) -> bool:
        """30, section 2: the owner has a key set and the host holds one from the peer."""
        return self.owner_keys(conn["account"]) is not None and self.peer_keys(conn) is not None

    def inbox_shown(self, conn: dict) -> bool:
        return (conn["state"] == "active" and not conn["one_sided"] and not conn["forwarded_to"]
                and self.policy_in_force(conn)["may-send"])

    def side_level3_marker(self, conn: dict) -> str:
        """What a side's ETag must follow and its body does not show: the policy. Empty for the
        default policy, so a side's tag is as it was before level 3 until the owner changes one."""
        policy = self.policy_in_force(conn)
        if policy == I.DEFAULT_POLICY:
            return ""
        return hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()[:20]

    def view_policy_json(self, view: dict) -> dict:
        return I.clean_policy(view.get("policy"))

    def set_view_policy(self, view: dict, got: dict) -> dict:
        new = I.policy_change(self.view_policy_json(view), got)
        if isinstance(new, str):
            raise field_error(new, "not among the options")
        self.store.update("views", {"account": view["account"], "id": view["id"]}, {"policy": new})
        view["policy"] = new
        self.notify_changes(view["account"])
        return view

    def connection_policy_from(self, conn: dict, got: dict) -> dict | None:
        """The own policy `policy` would set, or None to use the view's; `422` for a value not
        among the options."""
        if got.get("use-view"):
            return None
        new = I.policy_change(self.policy_in_force(conn), got)
        if isinstance(new, str):
            raise field_error(new, "not among the options")
        return new

    def set_connection_policy(self, conn: dict, new: dict | None) -> None:
        self.save(conn, policy=new)
        self.notify_changes(conn["account"])

    def connection_policy_members(self, conn: dict) -> dict:
        if conn["one_sided"]:
            return {}
        p = self.policy_in_force(conn)
        return {"policy": "own" if conn.get("policy") else "view", "may-send": p["may-send"],
                "kinds": p["kinds"], "urgency": p["urgency"]}

    # ------------------------------------------------------------------------------------------
    # The inbox on my side (30, sections 3 and 5)

    def inbox_url(self, conn: dict) -> str:
        return self.side_url(conn["secret"]) + "/inbox"

    def owner_devices(self, account: str) -> set[str]:
        ks = self.owner_keys(account)
        return {d["kid"] for d in ks.payload.get("devices", [])} if ks is not None else set()

    def inbox_json(self, conn: dict) -> dict:
        url = self.inbox_url(conn)
        fields = I.send_fields(self.policy_in_force(conn), self.keyed(conn))
        return {"type": "inbox", "links": {"self": self.link(url), "connection": self.link(self.side_url(conn["secret"]))},
                "actions": {"send": self.action(url, fields)}}

    def inbox_post_body(self, conn: dict, body) -> dict:
        """The members of a post, from a JSON body as sent or from a form read by the fields."""
        if body.kind == "json":
            return {k: body.data[k] for k in POST_MEMBERS if k in body.data}
        from .web import read_fields
        got = read_fields(self.inbox_json(conn)["actions"]["send"]["fields"], body)
        return {k: v for k, v in got.items() if v not in ("", [])}

    def take_message(self, conn: dict, post: dict) -> None:
        """30, section 5, from 422 on. Stores the message, or finds it already stored."""
        policy = dict(self.policy_in_force(conn), keyed=self.keyed(conn))
        refused = I.check_inbox(policy, post, self.owner_devices(conn["account"]))
        if refused is not None:
            status, name, why = refused
            if status == 422:
                raise field_error(name, why)
            raise Problem(status, why)
        held = self.message(conn, post["id"])
        if held is not None:
            if held["direction"] == "in" and I.same_body(self.full_body(held), post):
                return
            raise Problem(409, "A message with this id is already held, with another body.")
        row = self.store_message(conn, post, "in")
        self.message_came(conn, row)

    def full_body(self, m: dict) -> dict:
        body = dict(m["body"])
        if m["file"] is not None:
            body["file"] = m["file"]
        return body

    def store_message(self, conn: dict, post: dict, direction: str) -> dict:
        seq = self.store.db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE account = ? AND conn = ?",
                                    (conn["account"], conn["id"])).fetchone()[0]
        body = {k: v for k, v in post.items() if k != "file"}
        row = {"account": conn["account"], "conn": conn["id"], "seq": seq, "id": post["id"], "direction": direction,
               "kind": post["kind"], "urgency": post["urgency"], "at": self.now(), "body": body,
               "file": post.get("file"), "delivery": "sent" if direction == "out" else None, "reason": None}
        self.store.insert("messages", row)
        return row

    # ------------------------------------------------------------------------------------------
    # The peer's inbox, as held (30, section 3)

    async def after_side_200(self, conn: dict, data) -> None:
        await super().after_side_200(conn, data)
        await self.fetch_inbox(conn, link_href(data, "inbox"))

    async def fetch_inbox(self, conn: dict, href: str | None) -> None:
        held = conn.get("peer_inbox")
        if not href:
            if held is not None:
                self.save(conn, peer_inbox=None)
            return
        etag = held.get("etag") if held and held.get("url") == href else None
        try:
            answer = await self.get_from(conn["account"], href, etag)
        except FetchFailed:
            return  # keep what was held
        if answer.status == 304:
            return
        if answer.status in (404, 410):
            self.save(conn, peer_inbox=None)
            return
        data = answer.json() if answer.status == 200 else None
        send = ((data or {}).get("actions") or {}).get("send") if isinstance(data, dict) else None
        if not (isinstance(data, dict) and data.get("type") == "inbox" and isinstance(send, dict)
                and isinstance(send.get("href"), str) and isinstance(send.get("fields"), dict)):
            return
        keys = self.peer_keys(conn)
        if keys is not None and keys.lists(K.CARD, self.now()):
            if not K.check_response(answer.headers, 200, answer.body, answer.url, keys, self.now()):
                return  # 30, section 3: an unsigned inbox is a failed fetch
        if not url_allowed(send["href"], self.config.dev):
            return
        self.save(conn, peer_inbox={"url": href, "href": send["href"], "etag": answer.headers.get("etag"),
                                    "fields": send["fields"]})
    async def inbox_again(self, conn: dict) -> None:
        """After a 304 of their side: their inbox may still have changed, since its fields follow
        whether their host holds my key set (30, section 3)."""
        held = conn.get("peer_inbox")
        if held:
            await self.fetch_inbox(conn, held["url"])

    async def refetch_peer(self, conn: dict) -> None:
        """Read their side again, and with it their keys and inbox."""
        await self.peer_action_href(conn, "changed", fresh=True)

    # ------------------------------------------------------------------------------------------
    # The conversation (12, section 12)

    def messages_url(self, conn: dict) -> str:
        return self.u(conn["account"], "connections", conn["id"], "messages")

    def message(self, conn: dict, id_: str):
        return self.store.one("SELECT * FROM messages WHERE account = ? AND conn = ? AND id = ?",
                              conn["account"], conn["id"], id_)

    def message_json(self, conn: dict, m: dict) -> dict:
        url = f"{self.messages_url(conn)}/{m['id']}"
        out = {"type": "owner-message", "id": m["id"], "seq": m["seq"], "direction": m["direction"],
               "kind": m["kind"], "urgency": m["urgency"], "at": _iso(m["at"])}
        if m["direction"] == "out":
            out["delivery"] = m["delivery"]
            if m["delivery"] == "failed":
                out["reason"] = m["reason"]
        for name in ("sealed", "text", "fields", "retracts"):
            if name in m["body"]:
                out[name] = m["body"][name]
        links = {"self": self.link(url), "connection": self.link(self.u(conn["account"], "connections", conn["id"]))}
        if m["file"] is not None:
            links["file"] = self.link(url + "/file")
        out["links"] = links
        out["actions"] = {}
        return out

    def send_fields(self, conn: dict) -> dict | None:
        """12, section 12: `send` and its fields, the held inbox's, or None when not shown."""
        held = conn.get("peer_inbox")
        if (held is None or conn["state"] != "active" or conn["one_sided"] or conn["forwarded_to"]
                or not conn["peer"]):
            return None
        return held["fields"]

    def messages_json(self, conn: dict, before: int | None = None, after: int | None = None) -> dict:
        account, cid = conn["account"], conn["id"]
        if after is not None:
            rows = self.store.all("SELECT * FROM messages WHERE account = ? AND conn = ? AND seq > ? "
                                  "ORDER BY seq LIMIT ?", account, cid, after, I.PAGE)
            query = f"?after={after}"
        else:
            if before is not None:
                rows = self.store.all("SELECT * FROM messages WHERE account = ? AND conn = ? AND seq < ? "
                                      "ORDER BY seq DESC LIMIT ?", account, cid, before, I.PAGE)
                query = f"?before={before}"
            else:
                rows = self.store.all("SELECT * FROM messages WHERE account = ? AND conn = ? "
                                      "ORDER BY seq DESC LIMIT ?", account, cid, I.PAGE)
                query = ""
            rows.reverse()
        url = self.messages_url(conn)
        links = {"self": self.link(url + query), "connection": self.link(self.u(account, "connections", cid))}
        newest = True
        if rows:
            first, last = rows[0]["seq"], rows[-1]["seq"]
            if self.store.one("SELECT seq FROM messages WHERE account = ? AND conn = ? AND seq < ? LIMIT 1",
                              account, cid, first):
                links["earlier"] = self.link(f"{url}?before={first}")
            if self.store.one("SELECT seq FROM messages WHERE account = ? AND conn = ? AND seq > ? LIMIT 1",
                              account, cid, last):
                links["later"] = self.link(f"{url}?after={last}")
                newest = False
        elif before is not None or after is not None:
            newest = after is not None and self.store.one(
                "SELECT seq FROM messages WHERE account = ? AND conn = ? AND seq > ? LIMIT 1", account, cid, after) is None
        actions = {}
        fields = self.send_fields(conn)
        if newest and fields is not None:
            actions["send"] = self.action(url + "/send", fields)
        return {"type": "owner-messages", "messages": [self.message_json(conn, m) for m in rows],
                "links": links, "actions": actions}

    def owner_send(self, conn: dict, post: dict) -> tuple[int, dict]:
        """12, section 12, send: (200 or 201, the message)."""
        fields = self.send_fields(conn)
        if fields is None:
            raise Problem(409, "Their host takes no messages from you now.")
        policy = I.policy_of_fields(fields)
        held = self.peer_keys(conn)
        devices = {d["kid"] for d in held.payload.get("devices", [])} if held is not None else set()
        refused = I.check(policy, post, devices)
        if refused is not None:
            status, name, why = refused
            if status == 422:
                raise field_error(name, why)
            raise Problem(status, why)
        m = self.message(conn, post["id"])
        if m is not None:
            if m["direction"] == "out" and I.same_body(self.full_body(m), post):
                return 200, m
            raise Problem(409, "A message with this id is already held, with another body.")
        m = self.store_message(conn, post, "out")
        if m["kind"] != "signal":
            # As before level 4: a new message sets off a try of the one ahead of it at once. A
            # signal keeps its own lane's schedule of tries (40, section 6).
            self.store.run("UPDATE messages SET next_try = NULL WHERE account = ? AND conn = ? AND direction = 'out' "
                           "AND delivery = 'sent' AND kind != 'signal'", conn["account"], conn["id"])
        self.notice(conn["account"], self.message_notice(conn, m, "hold"))
        self.store.add_job("deliver", conn["account"], conn["id"], self.now(), fold=True)
        return 201, m

    def set_delivery(self, conn: dict, m: dict, delivery: str, reason: str | None = None) -> None:
        self.store.update("messages", {"account": m["account"], "conn": m["conn"], "seq": m["seq"]},
                          {"delivery": delivery, "reason": reason})
        m.update(delivery=delivery, reason=reason)
        self.notice(conn["account"], self.message_notice(conn, m, "hold"))

    def end_messages(self, conn: dict) -> None:
        """30, section 8: when the connection ends, every message still sent is failed, 410."""
        for m in self.store.all("SELECT * FROM messages WHERE account = ? AND conn = ? AND direction = 'out' "
                                "AND delivery = 'sent' ORDER BY seq", conn["account"], conn["id"]):
            self.set_delivery(conn, m, "failed", "410")
        self.store.drop_jobs(conn["account"], conn["id"], ("deliver",))

    def forget_messages(self, conn: dict) -> None:
        self.store.run("DELETE FROM messages WHERE account = ? AND conn = ?", conn["account"], conn["id"])

    async def run_deliver(self, conn: dict, job: dict) -> None:
        """30, section 8, and 40, section 6: post each message still sent, in seq order, in two
        lanes. Signals go one at a time and are tried for 60 seconds; every other kind goes one at a
        time and is tried for 7 days. Neither lane waits on the other (decision 221)."""
        wake = []
        for lane in ("signal", "other"):
            when = await self.deliver_lane(conn, lane)
            if when is None and self.connection(conn["account"], conn["id"]) is None:
                return
            if when is not None:
                wake.append(when)
        if wake and self.connection(conn["account"], conn["id"]) is not None:
            self.store.add_job("deliver", conn["account"], conn["id"], min(wake), fold=True)

    async def deliver_lane(self, conn: dict, lane: str) -> float | None:
        """Post the lane's messages until one must wait; the time it waits for, or None."""
        which = "kind = 'signal'" if lane == "signal" else "kind != 'signal'"
        give_up = SIGNAL_GIVE_UP if lane == "signal" else DELIVERY_GIVE_UP
        while True:
            conn = self.connection(conn["account"], conn["id"])
            if conn is None:
                return None
            if conn["state"] == "ended":
                self.end_messages(conn)
                return None
            m = self.store.one(f"SELECT * FROM messages WHERE account = ? AND conn = ? AND direction = 'out' "
                               f"AND delivery = 'sent' AND {which} ORDER BY seq LIMIT 1", conn["account"], conn["id"])
            if m is None:
                return None
            if self.now() - m["at"] >= give_up:
                self.set_delivery(conn, m, "failed", "timeout")
                continue
            if m["next_try"] is not None and m["next_try"] > self.now():
                return m["next_try"]
            status, wait = await self.post_message(conn, m)
            if status is not None and 200 <= status < 300:
                self.set_delivery(conn, m, "delivered")
                continue
            if status is None or status in (401, 429) or status >= 500:
                tries = m["tries"] or 0
                gap = wait if wait is not None else min(FIRST_GAP * 2 ** tries, MOST_GAP)
                # Never past the give-up time, so that a signal is failed at 60 seconds, not later.
                when = min(self.now() + gap, m["at"] + give_up)
                self.store.update("messages", {"account": m["account"], "conn": m["conn"], "seq": m["seq"]},
                                  {"tries": tries + 1, "next_try": when})
                return when
            self.set_delivery(conn, m, "failed", str(status))
            await self.refetch_peer(conn)

    async def post_message(self, conn: dict, m: dict) -> tuple[int | None, int | None]:
        """One try: (the peer's status or None for no answer, the wait it asked for)."""
        for again in (False, True):
            href = (conn.get("peer_inbox") or {}).get("href")
            if not href:
                return 404, None
            try:
                answer = await self.post_to(conn["account"], href, self.full_body(m))
            except FetchFailed as exc:
                return (exc.status if exc.status and exc.status < 500 else None), None
            if answer.status == 401 and not again:
                await self.refetch_peer(conn)  # 20, section 9.3: their keys, maybe ours reached them late
                conn = self.connection(conn["account"], conn["id"]) or conn
                continue
            if answer.status == 429:
                after = (answer.headers.get("retry-after") or "").strip()
                return 429, min(int(after), MOST_GAP) if after.isdigit() else None
            return answer.status, None
        return 401, None

    # ------------------------------------------------------------------------------------------
    # Notices (32, section 2)

    def message_notice(self, conn: dict, m: dict, urgency: str) -> dict:
        return {"type": "notice", "connection": conn["id"], "urgency": urgency, "seq": m["seq"], "kind": m["kind"],
                "at": _iso(self.now())}

    def message_came(self, conn: dict, m: dict) -> None:
        account = conn["account"]
        notice = self.message_notice(conn, m, m["urgency"])
        self.notice(account, notice)
        if m["urgency"] == "interrupt":
            self.queue_push(account, notice)
        elif m["urgency"] == "digest":
            row = self.account_row(account)
            changes = {"digest_count": (row["digest_count"] or 0) + 1}
            if row["next_digest"] is None:
                changes["next_digest"] = next_digest(self.digest_times(row), row["zone"] or "UTC", self.now())
            self.store.update("accounts", {"account": account}, changes)

    def notice(self, account: str, notice: dict) -> None:
        """The event stream: every open stream of the account gets it at once."""
        for q in list(self.streams.get(account, ())):
            try:
                q.put_nowait(notice)
            except asyncio.QueueFull:
                pass

    def open_stream(self, account: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.streams.setdefault(account, set()).add(q)
        return q

    def close_stream(self, account: str, q: asyncio.Queue) -> None:
        self.streams.get(account, set()).discard(q)

    def queue_push(self, account: str, notice: dict, push_id: str | None = None, attempt: int = 0,
                   due: float | None = None) -> None:
        if push_id is None and not self.store.one("SELECT id FROM pushes WHERE account = ? LIMIT 1", account):
            return
        self.store.insert("jobs", {"kind": "push", "account": account, "conn": "", "due": self.now() if due is None else due,
                                   "attempt": attempt, "data": {"notice": notice, "push": push_id}})

    async def run_push(self, job: dict) -> None:
        """32, section 2.1."""
        account, data = job["account"], job["data"] or {}
        rows = self.store.all("SELECT * FROM pushes WHERE account = ? ORDER BY added, rowid", account)
        if data.get("push"):
            rows = [r for r in rows if r["id"] == data["push"]]
        body = json.dumps(data["notice"], separators=(",", ":")).encode("utf-8")
        vapid = self.vapid_private()
        for r in rows:
            try:
                sealed = webpush.encrypt(body, unb64u(r["p256dh"]), unb64u(r["auth"]))
                ttl = webpush.SIGNAL_TTL if data["notice"].get("kind") == "signal" else webpush.TTL
                headers = webpush.headers(vapid, r["endpoint"], data["notice"]["urgency"], self.config.vapid_sub,
                                          self.now(), ttl)
                status = await self.fetcher.post_bytes(r["endpoint"], sealed, headers)
            except FetchFailed as exc:
                status = exc.status
            except ValueError:
                continue
            if status in (404, 410):
                self.store.run("DELETE FROM pushes WHERE account = ? AND id = ?", account, r["id"])
            elif (status is None or status == 429 or status >= 500) and job["attempt"] == 0:
                self.queue_push(account, data["notice"], r["id"], 1, self.now() + 10)

    # ------------------------------------------------------------------------------------------
    # Digest times (32, section 3)

    def account_row(self, account: str) -> dict:
        return self.store.one("SELECT * FROM accounts WHERE account = ?", account)

    @staticmethod
    def digest_times(row: dict) -> list[str]:
        return row["digest_times"] or DEFAULT_DIGEST

    def owner_level3(self, account: str) -> dict:
        row = self.account_row(account)
        return {"digest-times": self.digest_times(row), "zone": row["zone"] or "UTC"}

    def set_digest(self, account: str, got: dict) -> None:
        row = self.account_row(account)
        times = self.digest_times(row)
        zone = row["zone"] or "UTC"
        if "digest-times" in got:
            if not got["digest-times"]:
                raise field_error("digest-times", "at least one time")
            if len(got["digest-times"]) > 4:
                raise field_error("digest-times", "at most 4 times")
            times = sorted(got["digest-times"])
        if got.get("zone"):
            if zone_of(got["zone"]) is None:
                raise field_error("zone", "not a time zone this host knows")
            zone = got["zone"]
        self.store.update("accounts", {"account": account},
                          {"digest_times": times, "zone": zone, "next_digest": next_digest(times, zone, self.now())})

    async def run_digests(self) -> int:
        done = 0
        now = self.now()
        for row in self.store.all("SELECT * FROM accounts WHERE next_digest IS NOT NULL AND next_digest <= ?", now):
            account = row["account"]
            nxt = next_digest(self.digest_times(row), row["zone"] or "UTC", now)
            count = row["digest_count"] or 0
            self.store.update("accounts", {"account": account},
                              {"digest_count": 0, "next_digest": nxt if count else None})
            if count:
                notice = {"type": "notice", "urgency": "digest", "count": count, "at": _iso(now)}
                self.notice(account, notice)
                self.queue_push(account, notice)
                done += 1
        return done

    # ------------------------------------------------------------------------------------------
    # Push subscriptions (32, section 1)

    def vapid_private(self) -> bytes:
        row = self.store.one("SELECT value FROM host_values WHERE name = 'vapid'")
        if row is None:
            key = webpush.new_private()
            self.store.run("INSERT OR IGNORE INTO host_values (name, value) VALUES ('vapid', ?)",
                           json.dumps(key.hex()))  # value is a JSON column
            row = self.store.one("SELECT value FROM host_values WHERE name = 'vapid'")
        return bytes.fromhex(row["value"])

    def push_json(self, p: dict) -> dict:
        url = self.u(p["account"], "pushes", p["id"])
        out = {"type": "owner-push", "id": p["id"]}
        if p["name"]:
            out["name"] = p["name"]
        out.update({"endpoint": p["endpoint"], "added": _iso(p["added"]), "links": {"self": self.link(url)},
                    "actions": {"remove": self.action(url + "/remove")}})
        return out

    def pushes_json(self, account: str) -> dict:
        rows = self.store.all("SELECT * FROM pushes WHERE account = ? ORDER BY added, rowid", account)
        return {"type": "owner-pushes",
                "vapid": K.b64u(webpush.public_bytes(webpush.private_key(self.vapid_private()))),
                "pushes": [self.push_json(p) for p in rows],
                "links": {"self": self.link(self.u(account, "pushes")), "owner": self.link(self.u(account))},
                "actions": {"add": self.action(self.u(account, "pushes", "add"), F_PUSH_ADD)}}

    def push(self, account: str, id_: str):
        return self.store.one("SELECT * FROM pushes WHERE account = ? AND id = ?", account, id_)

    def add_push(self, account: str, got: dict) -> dict:
        endpoint = got["endpoint"]
        if not (endpoint.startswith("https://") or self.config.dev) or not url_allowed(endpoint, self.config.dev):
            raise field_error("endpoint", "an https URL this host may fetch")
        try:
            point = unb64u(got["p256dh"])
        except ValueError:
            point = b""
        if not webpush.point_ok(point):
            raise field_error("p256dh", "not a point on P-256")
        try:
            secret = unb64u(got["auth"])
        except ValueError:
            secret = b""
        if len(secret) != 16:
            raise field_error("auth", "not 16 bytes")
        held = self.store.one("SELECT id FROM pushes WHERE account = ? AND endpoint = ?", account, endpoint)
        if held:
            self.store.run("DELETE FROM pushes WHERE account = ? AND id = ?", account, held["id"])
        elif self.store.db.execute("SELECT COUNT(*) FROM pushes WHERE account = ?", (account,)).fetchone()[0] >= MOST_PUSHES:
            raise Problem(409, f"At most {MOST_PUSHES} push subscriptions. Remove one first.")
        row = {"account": account, "id": self.store.new_id(account, "p"), "name": got.get("name") or None,
               "endpoint": endpoint, "p256dh": got["p256dh"], "auth": got["auth"], "added": self.now()}
        self.store.insert("pushes", row)
        return row

    def remove_push(self, p: dict) -> None:
        self.store.run("DELETE FROM pushes WHERE account = ? AND id = ?", p["account"], p["id"])

    # ------------------------------------------------------------------------------------------
    # The contact form (31)

    def form_url(self, secret: str) -> str:
        return f"{self.base}/f/{secret}"

    def form_row(self, account: str) -> dict:
        row = self.store.one("SELECT * FROM contact_forms WHERE account = ?", account)
        return row or {"account": account, "secret": None, "is_on": 0}

    def owner_form_json(self, account: str) -> dict:
        row = self.form_row(account)
        out = {"type": "owner-contact-form", "on": bool(row["is_on"])}
        if row["is_on"]:
            out["url"] = self.form_url(row["secret"])
        out["links"] = {"self": self.link(self.u(account, "contact-form")), "owner": self.link(self.u(account)),
                        "requests": self.link(self.u(account, "requests"))}
        out["actions"] = {"update": self.action(self.u(account, "contact-form", "update"), F_FORM_UPDATE)}
        return out

    def update_form(self, account: str, got: dict) -> None:
        row = self.form_row(account)
        is_on = bool(got["on"]) if "on" in got else bool(row["is_on"])
        secret = row["secret"]
        if got.get("renew") and secret:
            self.store.bury(secret)
            self.store.run("DELETE FROM form_hits WHERE form = ?", secret)
            secret = None
        if secret is None and (is_on or got.get("renew")):
            secret = new_secret()
        self.store.run("INSERT OR REPLACE INTO contact_forms (account, secret, is_on) VALUES (?, ?, ?)",
                       account, secret, int(is_on))

    def form_by_secret(self, secret: str) -> dict:
        """404 while off or unknown; 410 once renewed (31, section 2)."""
        row = self.store.one("SELECT * FROM contact_forms WHERE secret = ?", secret)
        if row is None:
            if self.store.is_dead(secret):
                raise Problem(410, "This form has a new address now.")
            raise Problem(404, "Nothing here.")
        if not row["is_on"]:
            raise Problem(404, "Nothing here.")
        return row

    def form_json(self, row: dict) -> dict:
        url = self.form_url(row["secret"])
        return {"type": "contact-form", "name": self.owner_name(row["account"]), "links": {"self": self.link(url)},
                "actions": {"send": self.action(url + "/send", F_FORM_SEND)}}

    def form_sent_json(self, row: dict) -> dict:
        url = self.form_url(row["secret"])
        return {"type": "contact-sent", "name": self.owner_name(row["account"]),
                "links": {"self": self.link(url + "/sent"), "form": self.link(url)}, "actions": {}}

    def form_limit(self, row: dict, client: str) -> None:
        """31, section 6: 429 past 3 notes an hour from one address or 50 a day for the form, or
        while 500 requests are held."""
        now, secret = self.now(), row["secret"]
        self.store.run("DELETE FROM form_hits WHERE at <= ?", now - DAY)
        who = hashlib.sha256(f"{client} {secret}".encode()).hexdigest()
        hour = self.store.all("SELECT at FROM form_hits WHERE form = ? AND who = ? AND at > ? ORDER BY at",
                              secret, who, now - 3600)
        if len(hour) >= NOTES_PER_HOUR:
            wait = int(hour[0]["at"] + 3600 - now) + 1
            raise Problem(429, "Too many notes from here. Try later.", headers={"Retry-After": str(wait)})
        day = self.store.all("SELECT at FROM form_hits WHERE form = ? ORDER BY at", secret)
        if len(day) >= NOTES_PER_DAY:
            wait = int(day[0]["at"] + DAY - now) + 1
            raise Problem(429, "This form has taken all it takes today.", headers={"Retry-After": str(wait)})
        held = self.store.db.execute("SELECT COUNT(*) FROM requests WHERE account = ?", (row["account"],)).fetchone()[0]
        if held >= MOST_REQUESTS:
            raise Problem(429, "This form is full.", headers={"Retry-After": "3600"})

    def take_note(self, row: dict, client: str, got: dict) -> None:
        if not got.get("tel") and not got.get("email"):
            raise field_error("tel", "a phone number or an email address")
        if got.get("email") and "@" not in got["email"]:
            raise field_error("email", "must contain @")
        account = row["account"]
        who = hashlib.sha256(f"{client} {row['secret']}".encode()).hexdigest()
        self.store.insert("form_hits", {"form": row["secret"], "who": who, "at": self.now()})
        req = {"account": account, "id": self.store.new_id(account, "r"), "name": got["name"],
               "tel": got.get("tel") or None, "email": got.get("email") or None, "message": got["message"],
               "received": self.now()}
        self.store.insert("requests", req)
        count = self.store.db.execute("SELECT COUNT(*) FROM requests WHERE account = ?", (account,)).fetchone()[0]
        self.notice(account, {"type": "notice", "urgency": "hold", "requests": count, "at": _iso(self.now())})

    def request_row(self, account: str, id_: str):
        return self.store.one("SELECT * FROM requests WHERE account = ? AND id = ?", account, id_)

    def request_json(self, r: dict) -> dict:
        url = self.u(r["account"], "requests", r["id"])
        out = {"type": "owner-request", "id": r["id"], "name": r["name"]}
        if r["tel"]:
            out["tel"] = r["tel"]
        if r["email"]:
            out["email"] = r["email"]
        out.update({"message": r["message"], "received": _iso(r["received"]),
                    "links": {"self": self.link(url), "requests": self.link(self.u(r["account"], "requests"))},
                    "actions": {"invite": self.action(url + "/invite", {
                        "view": {"type": "text", "required": True, "options": self.view_options(r["account"])}}),
                        "delete": self.action(url + "/delete")}})
        return out

    def requests_json(self, account: str) -> dict:
        rows = self.store.all("SELECT * FROM requests WHERE account = ? ORDER BY received DESC, rowid DESC", account)
        return {"type": "owner-requests",
                "requests": [{"type": "owner-request-summary", "id": r["id"], "name": r["name"],
                              "received": _iso(r["received"]),
                              "links": {"self": self.link(self.u(account, "requests", r["id"]))}, "actions": {}}
                             for r in rows],
                "links": {"self": self.link(self.u(account, "requests")), "owner": self.link(self.u(account)),
                          "contact-form": self.link(self.u(account, "contact-form"))},
                "actions": {}}

    def invite_from_request(self, r: dict, got: dict) -> dict:
        inv = self.create_invite(r["account"], {"view": got["view"], "uses": 1, "expires": 604800, "review": False})
        self.delete_request(r)
        return inv

    def delete_request(self, r: dict) -> None:
        self.store.run("DELETE FROM requests WHERE account = ? AND id = ?", r["account"], r["id"])
