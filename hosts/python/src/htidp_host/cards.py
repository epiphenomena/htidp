"""Cards: built from entries, written as h-card markup and as vCard. 11-card.md."""

from __future__ import annotations

import base64
import hashlib
import json
import re

from markupsafe import Markup, escape

ADR_PARTS = ["street-address", "locality", "region", "postal-code", "country-name"]
U_PROPS = {"photo", "url", "impp"}
DT_PROPS = {"bday"}
E164 = re.compile(r"^\+[1-9][0-9]{1,14}$")
TEL_SAFE = re.compile(r"^[+0-9()\-. ]+$")
PROPERTY_NAME = re.compile(r"^[a-z][a-z0-9-]*$")
BDAY = re.compile(r"^(?:[0-9]{4}|-)-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:\S+$")


def digest(url: str) -> str:
    """The peer digest of 10, section 4.2."""
    raw = hashlib.sha256(url.encode("utf-8")).digest()
    return "sha256:" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def squash(text: str) -> str:
    """White space as a microformats2 parser leaves it: trimmed, inner runs made one space."""
    return " ".join(text.split())


# ---------------------------------------------------------------------------------------------
# Entries (12, section 4)


def adr_item(parts: dict) -> dict:
    # Parts are squashed as a parser would read them out of the markup render_card writes.
    present = {p: [squash(parts[p])] for p in ADR_PARTS if parts.get(p) and squash(parts[p])}
    return {"type": ["h-adr"], "properties": present,
            "value": ", ".join(v[0] for v in present.values())}


def plain_of(value) -> str:
    """The plain string of a value: a string, an h-adr's value, a photo's URL."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("value", ""))
    return ""


def entry_value(entry: dict):
    """The card value one entry gives (11, section 6, step 3)."""
    value = adr_item(entry["value"]) if entry["property"] == "adr" else entry["value"]
    if entry.get("label"):
        return labelled(entry["label"], value, entry["property"])
    return value


def labelled(label: str, value, prop: str) -> dict:
    return {"type": ["h-x-labeled"], "properties": {"label": [label], "value": [value]},
            "value": outer_value(value, prop)}


def outer_value(value, prop: str) -> str:
    # What a microformats2 parser gives as the outer value of a labelled item, given the markup
    # that render_card writes: the text of the value, white space squashed.
    return squash(plain_of(value))


def entry_option_label(entry: dict) -> str:
    """12, section 2: `tel (mobile): +15555550100`."""
    if entry["property"] == "adr":
        text = ", ".join(entry["value"][p] for p in ADR_PARTS if entry["value"].get(p))
    else:
        text = entry["value"]
    head = entry["property"] + (f" ({entry['label']})" if entry.get("label") else "")
    label = squash(f"{head}: {text}")
    return label if len(label) <= 200 else label[:199] + "…"


def build_card(entries: list[dict], ids: list[str], fallback_name: str) -> dict:
    """11, section 6. entries are in the owner's order; ids say which to use."""
    wanted = set(ids)
    props: dict[str, list] = {}
    for entry in entries:
        if entry["id"] in wanted:
            props.setdefault(entry["property"], []).append(entry_value(entry))
    if "name" not in props:
        props = {"name": [fallback_name], **props}
    return {"type": ["h-card"], "properties": props}


def _first(card, prop: str) -> tuple[str, dict]:
    """The first value of a property that has text: its text, and its address parts if an adr."""
    props = (card or {}).get("properties") or {}
    raw = props.get(prop)
    for v in raw if isinstance(raw, list) else []:
        if isinstance(v, dict) and "h-x-labeled" in (v.get("type") or []):
            inner = (v.get("properties") or {}).get("value") or []
            v = inner[0] if inner else v.get("value", "")
        if isinstance(v, dict) and "h-adr" in (v.get("type") or []):
            parts = {p: x[0] for p in ADR_PARTS
                     if isinstance(x := (v.get("properties") or {}).get(p), list) and x and isinstance(x[0], str) and x[0]}
            text = ", ".join(parts.values()) or str(v.get("value", ""))
            if text:
                return text, parts
            continue
        text = str(v.get("value", "")) if isinstance(v, dict) else ("" if v is None else str(v))
        if text:
            return text, {}
    return "", {}


NANP = re.compile(r"^\+1(\d{3})(\d{3})(\d{4})$")


def show_tel(text: str) -> str:
    """North American numbers in the usual groups; any other number as written."""
    m = NANP.match(re.sub(r"[\s().-]", "", text))
    return f"+1 {m[1]}-{m[2]}-{m[3]}" if m else text


def summary_line(card, note: str | None = None, limit: int = 120) -> str:
    """12, section 7: one line for a list row. The first two of organisation, phone, email, web
    site and town, the line the client drew from the card before step 4b; else the note."""
    bits = []
    for prop in ("org", "tel", "email", "url", "adr"):
        text, parts = _first(card, prop)
        if not text:
            continue
        if prop == "adr":
            text = parts.get("locality") or text
        elif prop == "url":
            text = re.sub(r"/$", "", re.sub(r"^https?://", "", text))
        elif prop == "tel":
            text = show_tel(text)
        bits.append(text)
        if len(bits) == 2:
            break
    line = squash(" · ".join(bits)) or squash(note or "")
    return line if len(line) <= limit else line[:limit - 1] + "…"


def photo_of(card) -> str | None:
    """The first photo of a card, when it is an https URL."""
    text, _ = _first(card, "photo")
    return text if text.startswith("https://") and len(text) <= 2048 and " " not in text else None


def name_card(name: str) -> dict:
    return {"type": ["h-card"], "properties": {"name": [name]}}


def check_entry(prop: str, value, label) -> str | None:
    """The 422 rules of add-entry (12, section 4). Returns the field at fault and why, or None."""
    if not PROPERTY_NAME.match(prop):
        return "property: lower-case letters, digits and hyphens, starting with a letter"
    if prop == "adr":
        if not any(value.get(p) for p in ADR_PARTS):
            return "street-address: an address needs at least one part"
        return None
    if not value:
        return "value: required"
    if prop == "photo" and not value.startswith("https://"):
        return "value: a photo must be an https URL"
    if prop == "url" and not re.match(r"^https?://\S+$", value):
        return "value: must be an http or https URL"
    if prop == "impp" and not URI.match(value):
        return "value: must be a URI, such as xmpp:alice@a.example"
    if prop == "email" and "@" not in value:
        return "value: must contain @"
    if prop == "bday" and not BDAY.match(value):
        return "value: must be YYYY-MM-DD or --MM-DD"
    return None


# ---------------------------------------------------------------------------------------------
# Cards from elsewhere


class BadCard(ValueError):
    pass


def check_card(card, *, limit: int = 16384) -> dict:
    """Check a card someone sent (leave-card, a peer's side) and give it back tidied: the outer
    value of each nested item recomputed, as a reader of our own markup would find it."""
    if not isinstance(card, dict) or not isinstance(card.get("properties"), dict):
        raise BadCard("a card is an object with type and properties")
    if "h-card" not in (card.get("type") or []):
        raise BadCard("type must hold h-card")
    count = 0
    props: dict[str, list] = {}
    for prop, values in card["properties"].items():
        if not isinstance(prop, str) or not PROPERTY_NAME.match(prop):
            raise BadCard(f"property name {prop!r}")
        if not isinstance(values, list):
            raise BadCard(f"{prop}: every value is a list")
        out = []
        for v in values:
            count += 1
            out.append(_tidy_value(prop, v))
        if out:
            props[prop] = out
    if count > 100:
        raise BadCard("more than 100 values")
    tidy = {"type": ["h-card"], "properties": props}
    if len(json.dumps(tidy, ensure_ascii=False).encode("utf-8")) > limit:
        raise BadCard(f"larger than {limit} bytes")
    return tidy


def _tidy_string(prop: str, v) -> str:
    if not isinstance(v, str):
        raise BadCard(f"{prop}: a value must be a string")
    v = v.strip()
    if len(v) > 1024:
        raise BadCard(f"{prop}: a value is longer than 1024 characters")
    return v


def _tidy_value(prop: str, v, inner: bool = False):
    if isinstance(v, str):
        return _tidy_string(prop, v)
    if not isinstance(v, dict):
        raise BadCard(f"{prop}: a value is a string or an item")
    types = v.get("type") or []
    if prop == "photo" and "type" not in v and "value" in v:
        out = {"value": _tidy_string(prop, v["value"])}
        if isinstance(v.get("alt"), str):
            out["alt"] = v["alt"].strip()
        return out
    if "h-x-labeled" in types and not inner:
        p = v.get("properties") or {}
        label = (p.get("label") or [None])[0]
        value = (p.get("value") or [None])[0]
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 40:
            raise BadCard(f"{prop}: a label is 1 to 40 characters")
        return labelled(label.strip(), _tidy_value(prop, value, inner=True), prop)
    if "h-adr" in types and prop == "adr":
        p = v.get("properties") or {}
        parts = {}
        for part in ADR_PARTS:
            got = (p.get(part) or [None])[0]
            if got is not None:
                got = _tidy_string(prop, got)
                if got:
                    parts[part] = got[:200]
        if not parts:
            raise BadCard("adr: an address needs at least one part")
        return adr_item(parts)
    raise BadCard(f"{prop}: an item this host does not show")


# ---------------------------------------------------------------------------------------------
# h-card markup (11, sections 3 to 5 and 8)


def _text(cls: str, v: str) -> Markup:
    """A text value. Where white space would be squashed, the value goes in a data element."""
    if squash(v) == v:
        return Markup('<span class="{}">{}</span>').format(cls, v)
    return Markup('<data class="{}" value="{}">{}</data>').format(cls, v, squash(v))


def _safe_link(prop: str, v: str) -> str | None:
    """11, section 8: a link only from a scheme we know."""
    if prop == "url" and re.match(r"^https?://", v, re.I):
        return v
    if prop == "impp" and re.match(r"^(xmpp|sip|sips):", v, re.I):
        return v
    if prop == "tel" and TEL_SAFE.match(v):
        return "tel:" + v.replace(" ", "")
    if prop == "email" and "@" in v and not any(c.isspace() for c in v):
        return "mailto:" + v
    return None


def _plain_value(prop: str, v) -> Markup:
    """One value that is not labelled, as the element that carries the property class."""
    prefix = "u" if prop in U_PROPS else "dt" if prop in DT_PROPS else "p"
    cls = f"{prefix}-{prop}"
    if prop == "photo":
        url = v if isinstance(v, str) else v.get("value", "")
        if url.startswith("https://"):
            if isinstance(v, dict) and "alt" in v:
                return Markup('<img class="{}" src="{}" alt="{}" width="96" height="96">').format(cls, url, v["alt"])
            return Markup('<img class="{}" src="{}" width="96" height="96">').format(cls, url)
        return _text(cls, url)
    if prop == "adr" and isinstance(v, dict):
        return Markup('<span class="p-adr h-adr">{}</span>').format(_adr_parts(v))
    if prefix == "dt":
        return Markup('<time class="{}" datetime="{}">{}</time>').format(cls, v, v)
    href = _safe_link(prop, v)
    if href is not None and squash(v) == v:
        return Markup('<a class="{}" href="{}">{}</a>').format(cls, href, v)
    return _text(cls, v)


def _adr_parts(item: dict) -> Markup:
    p = item.get("properties", {})
    bits = [Markup('<span class="p-{}">{}</span>').format(part, p[part][0])
            for part in ADR_PARTS if p.get(part)]
    return Markup(", ").join(bits)


def _labelled_value(prop: str, item: dict) -> Markup:
    label = item["properties"]["label"][0]
    inner = item["properties"]["value"][0]
    prefix = "u" if prop in U_PROPS else "dt" if prop in DT_PROPS else "p"
    head = Markup('<p class="{}-{} h-x-labeled"><span class="p-label">{}</span> ').format(prefix, prop, label)
    if prop == "adr" and isinstance(inner, dict):
        return head + Markup('<span class="p-value value h-adr">{}</span></p>').format(_adr_parts(inner))
    text = plain_of(inner)
    href = _safe_link(prop, text)
    if href is not None and prop != "photo" and squash(text) == text:
        return head + Markup('<span class="p-value value"><a href="{}">{}</a></span></p>').format(href, text)
    if squash(text) == text:
        return head + Markup('<span class="p-value value">{}</span></p>').format(text)
    return head + Markup('<data class="p-value value" value="{}">{}</data></p>').format(text, squash(text))


def render_card(card: dict, member: str | None = "card", tag: str = "section") -> Markup:
    """The card as h-card markup. The name comes first; then the properties in card order."""
    props = card.get("properties", {})
    lines = []
    order = (["name"] if "name" in props else []) + [p for p in props if p != "name"]
    for prop in order:
        for v in props[prop]:
            if isinstance(v, dict) and "h-x-labeled" in (v.get("type") or []):
                lines.append(_labelled_value(prop, v))
            else:
                lines.append(Markup("<p>{}</p>").format(_plain_value(prop, v)))
    attr = Markup(' data-member="{}"').format(member) if member else Markup("")
    body = Markup("\n").join(Markup("  ") + line for line in lines)
    return Markup('<{} class="h-card"{}>\n{}\n</{}>').format(Markup(tag), attr, body, Markup(tag))


# ---------------------------------------------------------------------------------------------
# vCard (11, section 7)

SIMPLE = {"nickname": "NICKNAME", "email": "EMAIL", "url": "URL", "org": "ORG", "job-title": "TITLE",
          "note": "NOTE", "impp": "IMPP"}
URI_VALUED = {"URL", "IMPP", "PHOTO"}


def vescape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def fold(line: str) -> list[str]:
    """Fold at 75 bytes without splitting a character (RFC 6350 section 3.2)."""
    out: list[str] = []
    current = ""
    size = 0
    limit = 75
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > limit:
            out.append(current)
            current, size, limit = " ", 1, 75
        current += ch
        size += n
    out.append(current)
    return out


def vcard(card: dict, fallback_name: str) -> bytes:
    props = card.get("properties", {})
    lines = ["BEGIN:VCARD", "VERSION:4.0"]
    names = props.get("name") or [fallback_name]
    first = names[0]
    if isinstance(first, dict):
        first = plain_of(first) if "h-x-labeled" not in (first.get("type") or []) else first.get("value", "")
    lines.append("FN:" + vescape(first or fallback_name))
    for prop, values in props.items():
        if prop == "name":
            continue
        for item in values:
            label, inner = None, item
            if isinstance(item, dict) and "h-x-labeled" in (item.get("type") or []):
                label = item["properties"]["label"][0]
                inner = item["properties"]["value"][0]
            params = []
            if prop == "tel":
                text = plain_of(inner)
                if E164.match(text):
                    params.append("VALUE=uri")
            if label in ("home", "work"):
                params.append(f"TYPE={label}")
            elif label == "mobile" and prop == "tel":
                params.append("TYPE=cell")
            head = lambda name: name + "".join(";" + p for p in params) + ":"
            if prop == "photo":
                lines.append(head("PHOTO") + plain_of(inner))
            elif prop == "tel":
                text = plain_of(inner)
                lines.append(head("TEL") + (f"tel:{text}" if E164.match(text) else vescape(text)))
            elif prop == "adr":
                if isinstance(inner, str):
                    parts = [inner, "", "", "", ""]
                else:
                    parts = [(inner.get("properties", {}).get(p) or [""])[0] for p in ADR_PARTS]
                lines.append(head("ADR") + ";".join(["", ""] + [vescape(p) for p in parts]))
            elif prop == "bday":
                text = plain_of(inner)
                value = "--" + text[2:].replace("-", "") if text.startswith("--") else text.replace("-", "")
                lines.append(head("BDAY") + value)
            elif prop in SIMPLE:
                name = SIMPLE[prop]
                text = plain_of(inner)
                lines.append(head(name) + (text if name in URI_VALUED else vescape(text)))
    lines.append("END:VCARD")
    folded: list[str] = []
    for line in lines:
        folded.extend(fold(line))
    return ("\r\n".join(folded) + "\r\n").encode("utf-8")


def vcard_filename(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9 _.-]", "", name).strip() or "contact"
    return safe[:60] + ".vcf"
