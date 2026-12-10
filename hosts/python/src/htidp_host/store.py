"""Storage in one sqlite file. Lists and objects are kept as JSON text."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    account TEXT PRIMARY KEY, token TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (sid TEXT PRIMARY KEY, account TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS used_ids (account TEXT, id TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS entries (
    account TEXT, id TEXT, pos INTEGER, property TEXT, value TEXT, label TEXT,
    PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS views (
    account TEXT, id TEXT, pos INTEGER, name TEXT, entries TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS invites (
    account TEXT, id TEXT, secret TEXT UNIQUE, name TEXT, note TEXT, view TEXT, review INTEGER,
    uses_left INTEGER, expires REAL, created REAL, revoked INTEGER DEFAULT 0,
    PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS connections (
    account TEXT, id TEXT, secret TEXT UNIQUE, state TEXT, name TEXT, view TEXT,
    also TEXT, except_ TEXT, one_sided INTEGER, created REAL, petname TEXT,
    peer TEXT, was TEXT, invite TEXT, connect_side TEXT,
    theirs TEXT, peer_etag TEXT, peer_actions TEXT,
    checked INTEGER DEFAULT 0, check_started REAL, forwarded_to TEXT,
    next_fetch REAL, fetch_delay REAL, shown_hash TEXT,
    PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS dead_secrets (secret TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS jobs (
    job INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, account TEXT, conn TEXT, due REAL,
    attempt INTEGER DEFAULT 0, data TEXT);
CREATE TABLE IF NOT EXISTS account_keys (account TEXT PRIMARY KEY, seed TEXT, jws TEXT);
CREATE TABLE IF NOT EXISTS vouches (
    account TEXT, id TEXT, pos INTEGER, chain TEXT, views TEXT, PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS messages (
    account TEXT, conn TEXT, seq INTEGER, id TEXT, direction TEXT, kind TEXT, urgency TEXT, at REAL,
    body TEXT, file TEXT, delivery TEXT, reason TEXT,
    PRIMARY KEY (account, conn, seq), UNIQUE (account, conn, id));
CREATE TABLE IF NOT EXISTS contact_forms (account TEXT PRIMARY KEY, secret TEXT, is_on INTEGER);
CREATE TABLE IF NOT EXISTS requests (
    account TEXT, id TEXT, name TEXT, tel TEXT, email TEXT, message TEXT, received REAL,
    PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS form_hits (form TEXT, who TEXT, at REAL);
CREATE TABLE IF NOT EXISTS pushes (
    account TEXT, id TEXT, name TEXT, endpoint TEXT, p256dh TEXT, auth TEXT, added REAL,
    PRIMARY KEY (account, id));
CREATE TABLE IF NOT EXISTS host_values (name TEXT PRIMARY KEY, value TEXT);
"""

# Columns added to tables made before them: level 2 on connections, level 3 on three tables.
ADDED_COLUMNS = {
    "connections": {"peer_keys": "TEXT", "verified": "TEXT", "keys_fetched": "REAL", "policy": "TEXT",
                    "peer_inbox": "TEXT", "notes": "TEXT"},
    "views": {"policy": "TEXT"},
    "accounts": {"digest_times": "TEXT", "zone": "TEXT", "digest_count": "INTEGER", "next_digest": "REAL",
                 "turn_id": "TEXT", "ice": "TEXT"},
    "messages": {"tries": "INTEGER", "next_try": "REAL"},
}

JSON_COLUMNS = {"value", "entries", "also", "except_", "was", "theirs", "peer_actions", "data",
                "peer_keys", "chain", "views", "policy", "peer_inbox", "digest_times", "body", "file", "ice",
                "notes"}


def new_secret() -> str:
    """At least 128 bits, as 22 characters of base64url (00, section 10, rule 1)."""
    return secrets.token_urlsafe(16)


class Store:
    def __init__(self, data_dir: str = ""):
        if data_dir:
            os.makedirs(data_dir, exist_ok=True)
            path = os.path.join(data_dir, "htidp.sqlite")
        else:
            path = ":memory:"
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for table, columns in ADDED_COLUMNS.items():
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for col, kind in columns.items():
                if col not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")

    # -- plumbing

    def _row(self, row):
        if row is None:
            return None
        out = {}
        for key in row.keys():
            value = row[key]
            if key in JSON_COLUMNS and value is not None:
                value = json.loads(value)
            out[key] = value
        if "except_" in out:
            out["except"] = out.pop("except_")
        return out

    def one(self, sql: str, *args):
        return self._row(self.db.execute(sql, args).fetchone())

    def all(self, sql: str, *args) -> list[dict]:
        return [self._row(r) for r in self.db.execute(sql, args).fetchall()]

    def run(self, sql: str, *args):
        return self.db.execute(sql, args)

    def insert(self, table: str, row: dict) -> None:
        cols, vals = [], []
        for key, value in row.items():
            if key == "except":
                key = "except_"
            if key in JSON_COLUMNS and value is not None:
                value = json.dumps(value, ensure_ascii=False)
            cols.append(key)
            vals.append(value)
        self.db.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)

    def update(self, table: str, where: dict, changes: dict) -> None:
        sets, vals = [], []
        for key, value in changes.items():
            if key == "except":
                key = "except_"
            if key in JSON_COLUMNS and value is not None:
                value = json.dumps(value, ensure_ascii=False)
            sets.append(f"{key} = ?")
            vals.append(value)
        conds = [f"{k} = ?" for k in where]
        vals.extend(where.values())
        self.db.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {' AND '.join(conds)}", vals)

    # -- ids (00, section 13: never reused by its host)

    def new_id(self, account: str, prefix: str) -> str:
        n = self.db.execute("SELECT COUNT(*) FROM used_ids WHERE account = ? AND substr(id, 1, ?) = ?",
                            (account, len(prefix), prefix)).fetchone()[0] + 1
        while True:
            candidate = f"{prefix}{n}"
            if self.claim_id(account, candidate):
                return candidate
            n += 1

    def claim_id(self, account: str, id_: str) -> bool:
        try:
            self.db.execute("INSERT INTO used_ids (account, id) VALUES (?, ?)", (account, id_))
            return True
        except sqlite3.IntegrityError:
            return False

    # -- accounts

    def ensure_account(self, account: str, token: str) -> None:
        row = self.one("SELECT * FROM accounts WHERE account = ?", account)
        if row is None:
            self.insert("accounts", {"account": account, "token": token, "name": account.capitalize()})
            for pos, name in enumerate(["Everyone", "Friends", "Work"]):
                self.insert("views", {"account": account, "id": self.new_id(account, "v"), "pos": pos,
                                      "name": name, "entries": []})
        elif row["token"] != token:
            self.update("accounts", {"account": account}, {"token": token})

    def account_by_token(self, token: str) -> str | None:
        for row in self.all("SELECT account, token FROM accounts"):
            if secrets.compare_digest(row["token"].encode(), token.encode()):
                return row["account"]
        return None

    # -- the pieces of an account

    def entries(self, account: str) -> list[dict]:
        return self.all("SELECT * FROM entries WHERE account = ? ORDER BY pos", account)

    def views(self, account: str) -> list[dict]:
        return self.all("SELECT * FROM views WHERE account = ? ORDER BY pos", account)

    def account_keys(self, account: str) -> dict:
        """The account's host key seed (made on first need, 20 §6) and its published key set."""
        row = self.one("SELECT * FROM account_keys WHERE account = ?", account)
        if row is None:
            from .keys import new_seed
            row = {"account": account, "seed": new_seed().hex(), "jws": None}
            self.insert("account_keys", row)
        return row

    def vouches(self, account: str) -> list[dict]:
        return self.all("SELECT * FROM vouches WHERE account = ? ORDER BY pos", account)

    def connection_by_secret(self, secret: str):
        return self.one("SELECT * FROM connections WHERE secret = ?", secret)

    def invite_by_secret(self, secret: str):
        return self.one("SELECT * FROM invites WHERE secret = ?", secret)

    def is_dead(self, secret: str) -> bool:
        return self.one("SELECT secret FROM dead_secrets WHERE secret = ?", secret) is not None

    def bury(self, secret: str) -> None:
        self.run("INSERT OR IGNORE INTO dead_secrets (secret) VALUES (?)", secret)

    # -- jobs

    def add_job(self, kind: str, account: str, conn: str, due: float, data: dict | None = None,
                fold: bool = False) -> None:
        if fold:
            existing = self.one("SELECT job, due FROM jobs WHERE kind = ? AND account = ? AND conn = ?",
                                kind, account, conn)
            if existing:
                if due < existing["due"]:
                    self.update("jobs", {"job": existing["job"]}, {"due": due})
                return
        self.insert("jobs", {"kind": kind, "account": account, "conn": conn, "due": due, "attempt": 0,
                             "data": data or {}})

    def due_jobs(self, now: float) -> list[dict]:
        return self.all("SELECT * FROM jobs WHERE due <= ? ORDER BY due, job", now)

    def drop_jobs(self, account: str, conn: str, kinds: tuple[str, ...] | None = None) -> None:
        if kinds is None:
            self.run("DELETE FROM jobs WHERE account = ? AND conn = ?", account, conn)
        else:
            for kind in kinds:
                self.run("DELETE FROM jobs WHERE account = ? AND conn = ? AND kind = ?", account, conn, kind)
