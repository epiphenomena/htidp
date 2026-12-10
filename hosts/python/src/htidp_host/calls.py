"""Level 4 on the host: relay servers and their credentials (40, section 9).

Signals need little else from the host: the inbox check (inbox.check_inbox), the notice's `kind`
and push TTL, and the 60-second lane of delivery live in messaging.py.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets

from .fetch import FetchFailed

TURN_TTL = 86400  # 40, section 9: the draft's own suggestion
REUSE = TURN_TTL // 2  # a credential is given out again until half its life is gone
CF_API = "https://rtc.live.cloudflare.com/v1/turn/keys/{key}/credentials/generate-ice-servers"
URL_RE = re.compile(r"^(stun|turns?):[^\s]{1,2040}$")


def turn_credential(secret: str, ident: str, now: float, ttl: int = TURN_TTL) -> tuple[str, str, int]:
    """draft-uberti-behave-turn-rest-00, section 2.2: (username, credential, expiry in Unix seconds)."""
    expires = int(now) + ttl
    username = f"{expires}:{ident}"
    mac = hmac.new(secret.encode("utf-8"), username.encode("ascii"), hashlib.sha1).digest()
    return username, base64.b64encode(mac).decode("ascii"), expires


def new_turn_id() -> str:
    """An id for the account that names nothing: 12 random characters of base64url."""
    return secrets.token_urlsafe(9)


def port_of(url: str) -> int | None:
    """The port of a stun:, turn: or turns: URL (RFC 7064, RFC 7065), or None when none is given."""
    rest = url.split(":", 1)[1] if ":" in url else ""
    rest = rest.split("?", 1)[0]
    if rest.startswith("["):
        rest = rest[rest.find("]") + 1:]
    if ":" not in rest:
        return None
    tail = rest.rsplit(":", 1)[1]
    return int(tail) if tail.isdigit() else None


def from_cloudflare(data) -> list[dict]:
    """The `iceServers` of Cloudflare's answer, with the URLs on port 53 left out (browsers block
    them), and any server left with no URL dropped."""
    found = data.get("iceServers") if isinstance(data, dict) else None
    if isinstance(found, dict):
        found = [found]
    out = []
    for s in found if isinstance(found, list) else []:
        if not isinstance(s, dict):
            continue
        urls = s.get("urls")
        urls = [urls] if isinstance(urls, str) else urls
        urls = [u for u in urls or [] if isinstance(u, str) and URL_RE.match(u) and port_of(u) != 53]
        if not urls:
            continue
        server = {"urls": urls}
        if isinstance(s.get("username"), str) and isinstance(s.get("credential"), str):
            server["username"], server["credential"] = s["username"], s["credential"]
        out.append(server)
    return out


class Calls:
    """A mixin of Host, as Messaging is."""

    def config_mark(self) -> str:
        """What the relay settings are, so that a change of them is not hidden by a stored list."""
        c = self.config
        return hashlib.sha256(json.dumps([c.stun_urls, c.turn_urls, c.turn_secret, c.cf_turn_key_id,
                                          c.cf_turn_token]).encode()).hexdigest()[:16]

    def turn_id(self, account: str) -> str:
        row = self.account_row(account)
        if row.get("turn_id"):
            return row["turn_id"]
        ident = new_turn_id()
        self.store.update("accounts", {"account": account}, {"turn_id": ident})
        return ident

    async def ice_servers(self, account: str) -> tuple[list[dict], float | None]:
        """The servers and when their credentials expire. One list is given out until half its life
        is gone, so that two reads close together say the same thing."""
        c, now, mark = self.config, self.now(), self.config_mark()
        held = self.account_row(account).get("ice")
        if held and held.get("mark") == mark and now < held["made"] + REUSE:
            return held["servers"], held["expires"]
        servers: list[dict] = []
        expires = None
        complete = True
        if c.stun_urls:
            servers.append({"urls": list(c.stun_urls)})
        if c.turn_urls and c.turn_secret:
            username, credential, expires = turn_credential(c.turn_secret, self.turn_id(account), now)
            servers.append({"urls": list(c.turn_urls), "username": username, "credential": credential})
        if c.cf_turn_key_id and c.cf_turn_token:
            got = await self.cloudflare_servers()
            if got is None:
                complete = False
            elif got:
                servers += got
                if any("username" in s for s in got):
                    expires = min(expires, now + TURN_TTL) if expires is not None else now + TURN_TTL
        if complete:
            self.store.update("accounts", {"account": account},
                              {"ice": {"mark": mark, "made": now, "servers": servers, "expires": expires}})
        return servers, expires

    async def cloudflare_servers(self) -> list[dict] | None:
        """Cloudflare's relay (40, section 9), or None when its API did not answer: no response, a
        status other than 200 or 201, or a body with no `iceServers` object or list (decision 238)."""
        url = CF_API.format(key=self.config.cf_turn_key_id)
        try:
            answer = await self.fetcher.send("POST", url, data={"ttl": TURN_TTL},
                                             headers={"Authorization": f"Bearer {self.config.cf_turn_token}"})
        except FetchFailed:
            return None
        if answer.status not in (200, 201):
            return None
        try:
            data = answer.json()
        except ValueError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("iceServers"), (dict, list)):
            return None
        return from_cloudflare(data)
