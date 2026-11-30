"""Settings, from the environment as hosts/README.md (the host profile) gives them."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Config:
    base_url: str = "http://127.0.0.1:8101"
    data_dir: str = ""  # empty: keep everything in memory
    dev: bool = False
    client_origins: list[str] = field(default_factory=list)
    accounts: dict[str, str] = field(default_factory=dict)  # account -> bearer token
    port: int = 8101
    side_max_age: int = 3600
    events_wait: float = 25  # 32, section 4: how long one GET of the event stream stays open
    vapid_sub: str = "mailto:operator@htidp.invalid"  # 32, section 2.1: the host's operator
    # 40, section 9: relay servers. None set: an empty list.
    stun_urls: list[str] = field(default_factory=list)
    turn_urls: list[str] = field(default_factory=list)
    turn_secret: str = ""
    cf_turn_key_id: str = ""
    cf_turn_token: str = ""

    @property
    def secure(self) -> bool:
        return self.base_url.startswith("https://")

    @classmethod
    def from_env(cls, env=os.environ) -> "Config":
        port = int(env.get("PORT") or 8101)
        accounts = {}
        for pair in (env.get("HTIDP_ACCOUNTS") or "").split(","):
            if ":" in pair:
                name, token = pair.split(":", 1)
                if name.strip() and token.strip():
                    accounts[name.strip()] = token.strip()
        return cls(
            base_url=(env.get("HTIDP_BASE_URL") or f"http://127.0.0.1:{port}").rstrip("/"),
            data_dir=env.get("HTIDP_DATA") or "",
            dev=env.get("HTIDP_DEV") == "1",
            client_origins=[o.strip() for o in (env.get("HTIDP_CLIENT_ORIGIN") or "").split(",") if o.strip()],
            accounts=accounts,
            port=port,
            events_wait=float(env.get("HTIDP_EVENTS_WAIT") or 25),
            vapid_sub=env.get("HTIDP_VAPID_SUB") or "mailto:operator@htidp.invalid",
            stun_urls=(env.get("HTIDP_STUN_URLS") or "").split(),
            turn_urls=(env.get("HTIDP_TURN_URLS") or "").split(),
            turn_secret=env.get("HTIDP_TURN_SECRET") or "",
            cf_turn_key_id=env.get("HTIDP_CF_TURN_KEY_ID") or "",
            cf_turn_token=env.get("HTIDP_CF_TURN_TOKEN") or "",
        )
