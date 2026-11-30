"""The rules of level 3 that need no store: policy, and the check of a post to an inbox (30, section 5)."""

from __future__ import annotations

import json
import re

from .keys import is_kid, unb64u

URGENCY = ["hold", "digest", "interrupt"]  # lowest first
POLICY_KINDS = ["text", "file", "request", "signal"]  # signal: level 4 (40, section 5)
KEYED_ONLY = ("signal", "reply")
DEFAULT_POLICY = {"may-send": True, "kinds": ["text"], "urgency": "digest"}
MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{22,64}$")
CARD_FIELDS = ["name", "nickname", "photo", "tel", "email", "url", "adr", "org", "job-title", "bday",
               "note", "impp"]
MOST_WRAPS = 32
MAX_FILE = 1048576
INBOX_CAP = 1500000
MAX_TEXT = 2000
PAGE = 50

KIND_LABELS = {"text": "Text", "file": "Files", "request": "Requests for card details", "signal": "Calls"}
SEND_KIND_LABELS = {"text": "Text", "file": "File", "request": "Request", "signal": "Call", "reply": "Reply",
                    "retract": "Retract"}
URGENCY_LABELS = {"interrupt": "Interrupt", "digest": "Digest", "hold": "Hold"}


def clean_policy(p: dict | None) -> dict:
    """A policy as stored, with text always among the kinds and the kinds in their usual order."""
    p = dict(DEFAULT_POLICY if p is None else p)
    kinds = set(p.get("kinds") or []) | {"text"}
    return {"may-send": bool(p.get("may-send", True)), "kinds": [k for k in POLICY_KINDS if k in kinds],
            "urgency": p.get("urgency", "digest")}


def policy_fields(use_view: bool = False) -> dict:
    """The fields of a `policy` action (12, sections 5 and 7)."""
    fields = {}
    if use_view:
        fields["use-view"] = {"type": "boolean"}
    fields["may-send"] = {"type": "boolean"}
    fields["kinds"] = {"type": "list", "options": [{"value": k, "label": KIND_LABELS[k]} for k in POLICY_KINDS]}
    fields["urgency"] = {"type": "text", "options": [{"value": u, "label": URGENCY_LABELS[u]}
                                                     for u in ("interrupt", "digest", "hold")]}
    return fields


def policy_change(current: dict, got: dict) -> dict | str:
    """The policy with the fields given put in, or the name of the field that is wrong."""
    new = dict(current)
    if "may-send" in got and got["may-send"] is not None:
        new["may-send"] = bool(got["may-send"])
    if "kinds" in got and got["kinds"] is not None:
        kinds = got["kinds"]
        if not isinstance(kinds, list) or any(k not in POLICY_KINDS for k in kinds):
            return "kinds"
        new["kinds"] = kinds
    if got.get("urgency") not in (None, ""):
        if got["urgency"] not in URGENCY:
            return "urgency"
        new["urgency"] = got["urgency"]
    return clean_policy(new)


def send_fields(policy: dict, keyed: bool) -> dict:
    """The fields of an inbox's `send` (30, section 3; 40, section 5): `signal` only when the policy
    lists it and the connection is keyed, `reply` on every keyed connection."""
    kinds = [k for k in policy["kinds"] if keyed or k not in KEYED_ONLY] + (["reply"] if keyed else []) + ["retract"]
    top = URGENCY.index(policy["urgency"])
    fields = {
        "id": {"type": "text", "required": True, "max": 64},
        "kind": {"type": "text", "required": True,
                 "options": [{"value": k, "label": SEND_KIND_LABELS[k]} for k in kinds]},
        "urgency": {"type": "text", "required": True,
                    "options": [{"value": u, "label": URGENCY_LABELS[u]} for u in reversed(URGENCY[:top + 1])]},
    }
    if keyed:
        fields["sealed"] = {"type": "json", "required": True, "max": 65536}
        if "file" in kinds:
            fields["file"] = {"type": "json", "max": 1400000}
    else:
        fields["text"] = {"type": "text", "max": MAX_TEXT}
        if "request" in kinds:
            fields["fields"] = {"type": "list", "options": [{"value": f, "label": f} for f in CARD_FIELDS]}
        fields["retracts"] = {"type": "text", "max": 64}
    return fields


def policy_of_fields(fields: dict) -> dict:
    """Read a held inbox's `send` fields back into what `check` needs."""
    kinds = [o["value"] for o in fields.get("kind", {}).get("options", []) if isinstance(o, dict)]
    urgencies = [o["value"] for o in fields.get("urgency", {}).get("options", []) if isinstance(o, dict)]
    known = [u for u in urgencies if u in URGENCY]
    top = max(known, key=URGENCY.index) if known else "hold"
    return {"kinds": [k for k in kinds if k != "retract"], "urgency": top, "keyed": "sealed" in fields}


def _b64_len(v) -> int:
    if not isinstance(v, str):
        return -1
    try:
        return len(unb64u(v))
    except ValueError:
        return -1


def sealed_form_ok(s) -> bool:
    """23 section 6, row 1, with at most 32 wraps: what a host can check without a key."""
    if not (isinstance(s, dict) and s.get("type") == "sealed" and isinstance(s.get("head"), str)
            and isinstance(s.get("to"), list) and 1 <= len(s["to"]) <= MOST_WRAPS
            and _b64_len(s.get("iv")) == 12 and _b64_len(s.get("ct")) >= 16):
        return False
    for e in s["to"]:
        if not (isinstance(e, dict) and is_kid(e.get("kid")) and _b64_len(e.get("enc")) == 32
                and _b64_len(e.get("key")) == 32):
            return False
    return len({e["kid"] for e in s["to"]}) == len(s["to"])


def _text_ok(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= MAX_TEXT


def check(policy: dict, body, devices: set) -> tuple[int, str, str] | None:
    """30 section 5: None when the body may be taken, else (status, field, why) in the spec's order.
    `policy` has `kinds`, `urgency` and `keyed`; `devices` are the kids a wrap must reach."""
    if not isinstance(body, dict):
        return 400, "", "The body is not a JSON object."
    if not (isinstance(body.get("id"), str) and MESSAGE_ID_RE.match(body["id"])):
        return 422, "id", "Not a message id."
    kind, urgency = body.get("kind"), body.get("urgency")
    if kind not in policy["kinds"] + ["retract"]:
        return 422, "kind", "Not a kind this contact may send."
    if urgency not in URGENCY or URGENCY.index(urgency) > URGENCY.index(policy["urgency"]):
        return 422, "urgency", "Not an urgency this contact may use."
    if policy["keyed"]:
        for name in ("text", "fields", "retracts"):
            if name in body:
                return 422, name, "Not taken beside a seal."
        if not sealed_form_ok(body.get("sealed")):
            return 422, "sealed", "Not a sealed payload."
        if not {e["kid"] for e in body["sealed"]["to"]} & devices:
            return 422, "sealed", "No wrap is for a current device."
        if (kind == "file") != ("file" in body):
            return 422, "file", "A file goes with kind file, and only then."
        if kind == "file":
            f = body["file"]
            if not (isinstance(f, dict) and _b64_len(f.get("iv")) == 12 and 16 <= _b64_len(f.get("ct")) <= MAX_FILE + 16):
                return 422, "file", "Not a file box."
    else:
        if "sealed" in body:
            return 422, "sealed", "This connection is not keyed."
        if "file" in body or kind == "file":
            return 422, "file", "Files go only on a keyed connection."
        if (kind == "text" or "text" in body) and not _text_ok(body.get("text")):
            return 422, "text", "1 to 2000 characters."
        if kind == "request":
            fl = body.get("fields")
            if not (isinstance(fl, list) and 1 <= len(fl) <= len(CARD_FIELDS)
                    and all(isinstance(x, str) and x in CARD_FIELDS for x in fl) and len(set(fl)) == len(fl)):
                return 422, "fields", "1 to 12 card properties, none twice."
        if kind == "retract" and not (isinstance(body.get("retracts"), str) and MESSAGE_ID_RE.match(body["retracts"])):
            return 422, "retracts", "Not a message id."
    return None


def check_inbox(policy: dict, body, devices: set) -> tuple[int, str, str] | None:
    """40 section 5: the receiver's check, 30 section 5 with step 2 changed. A signal or reply needs
    a keyed connection, and a reply is taken there without the policy naming it."""
    # Step 2 of 30 section 5, after the id: unkeyed, neither kind is taken; keyed, reply always is.
    if policy["keyed"]:
        kinds = policy["kinds"] + ["reply"]
    else:
        kinds = [k for k in policy["kinds"] if k not in KEYED_ONLY]
    return check(dict(policy, kinds=kinds), body, devices)


def same_body(a: dict, b: dict) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
