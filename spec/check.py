# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "jsonschema>=4.18",
#     "referencing",
#     "beautifulsoup4",
#     "mf2py>=2.0",
#     "pynacl>=1.5",
#     "pycryptodome>=3.20",
# ]
# ///
"""Check the examples in spec/examples against the schemas in spec/schemas.

Run:  uv run --script spec/check.py

Rules (also stated in spec/README.md):

1. The schema of an example is named by the example's file name up to its first dot:
   examples/connection.active.json is checked against schemas/connection.json.
2. Every example must have a schema and every schema at least one example.
3. An .html example must have a .json example of the same name. The resource is read out of
   the HTML by the rules of 00-principles.md section 4 and must hold the same type, members and
   card as the JSON, every link the JSON has, and the same actions, nested resources included.
   A form may leave out fields that are not required. A field with options must show its current
   value ticked or selected, and nothing else. What is read out must also pass the schema.
4. A .vcf example must have a .json example of the same name. Its vCard is read strictly and
   compared, property by property, with the vCard that the mapping table of 11-card.md section 7
   makes of the JSON example's card. It must not hold the href of any link or action of the JSON
   example. Lines may end in LF or CRLF, not a mix.
5. Every vector in spec/vectors is read again here from the text of 20-keys.md to
   23-seal.md, by code that shares nothing with vectors/make.py: its own HKDF, BIP39,
   base64url, JWS reader, seq rule, RFC 9421 signature base, safety number, size count, vouch
   chain, signature and HPKE, with PyNaCl (libsodium) for Ed25519 and X25519 and pycryptodome
   for AES-128-GCM, where make.py uses `cryptography`. The HPKE here is built from those
   primitives and checked against RFC 9180 appendix A.1; it is not a library's HPKE. The
   vectors of 30-messages.md and 32-delivery.md are read the same way; the P-256 of Web Push
   (RFC 8291) is written out here in plain integers and checked against RFC 8291 appendix A,
   step by step. The vectors of 40-calls.md and 41-data.md are read by this file's own SDP
   check, signal and reply readers, level 4 inbox answer, data channel frame reader, and a
   SHA-1 and HMAC-SHA1 written out here and checked against FIPS 180's "abc" and RFC 2202,
   for the relay credential. Every key
   set in the examples must pass the reader, and the examples that repeat a vector must agree
   with it.

Exit status is 0 when everything passes and 1 otherwise.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

import mf2py
from bs4 import BeautifulSoup, Tag
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

HERE = Path(__file__).resolve().parent
SCHEMAS = HERE / "schemas"
EXAMPLES = HERE / "examples"
VECTORS = HERE / "vectors"

# What a page does not show, from names.md, "Member types a page does not show".
INTEGERS = {"uses-left", "status", "peer-status", "seq"}
BOOLEANS = {"review", "one-sided", "may-send", "on"}
LISTS_ALWAYS = {
    "owner-card": {"entries"},
    "owner-view": {"entries"},
    "owner-view-summary": {"entries"},
    "owner-views": {"views"},
    "owner-invites": {"invites"},
    "owner-connections": {"connections"},
    "owner-connection": {"also", "except"},
    "export": {"entries", "views", "connections", "vouches"},
    "vouches": {"vouches"},
    "owner-vouches": {"vouches"},
    "owner-vouch": {"chain", "views"},
    "owner-messages": {"messages"},
    "owner-requests": {"requests"},
    "owner-pushes": {"pushes"},
    "owner-ice-servers": {"ice-servers"},
}
# Lists inside an object member, by (resource type, member): a single item is still a list.
LISTS_NESTED = {
    ("owner-connection", "theirs"): {"vouches"},
    ("owner-message", "sealed"): {"to"},
    ("owner-ice-servers", "ice-servers"): {"urls"},
}
LISTS_MAYBE = {
    "owner": {"digest-times"},
    "owner-view": {"kinds"},
    "owner-message": {"fields"},
    "owner-connection": {"was", "kinds"},
    "owner-connection-summary": {"was"},
    "problem": {"errors"},
}

failures: list[str] = []
passed = 0


def fail(where: str, why: str) -> None:
    failures.append(f"{where}: {why}")
    print(f"FAIL {where}: {why}")


def ok(what: str) -> None:
    global passed
    passed += 1
    print(f"ok   {what}")


def load_schemas() -> tuple[dict[str, dict], Registry]:
    schemas: dict[str, dict] = {}
    registry = Registry()
    for path in sorted(SCHEMAS.glob("*.json")):
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
            Draft202012Validator.check_schema(schema)
        except Exception as exc:  # a broken schema is a failure, not a crash
            fail(f"schemas/{path.name}", f"not a valid schema: {exc}")
            continue
        schemas[path.stem] = schema
        # Schemas refer to each other by file name, e.g. {"$ref": "card.json"}.
        registry = registry.with_resource(path.name, Resource(contents=schema, specification=DRAFT202012))
    return schemas, registry


def validate(where: str, instance: object, schema: dict, registry: Registry) -> bool:
    validator = Draft202012Validator(schema, registry=registry)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    for error in errors:
        at = "/".join(str(part) for part in error.absolute_path) or "(root)"
        fail(where, f"at {at}: {error.message}")
    return not errors


# ---------------------------------------------------------------------------------------------
# The HTML reader: 00-principles.md section 4.


def text_of(el) -> str:
    """Text with leading and trailing white space removed and inner runs made one space."""
    return " ".join(el.get_text().split())


def scalar_text(el) -> str:
    """The value of a scalar member element (rule 3)."""
    if el.name == "time" and el.has_attr("datetime"):
        return el["datetime"].strip()
    if el.name == "data" and el.has_attr("value"):
        return el["value"].strip()
    return text_of(el)


def scoped_members(scope: Tag):
    """The data-member elements whose nearest data-type or data-member ancestor is scope (rule 6)."""
    for child in scope.children:
        if not isinstance(child, Tag):
            continue
        if child.has_attr("data-member"):
            yield child
        elif child.has_attr("data-type"):
            continue  # a resource that is not a member belongs to nobody here
        elif "h-card" in (child.get("class") or []):
            continue  # inside a card the microformats2 rules apply
        else:
            yield from scoped_members(child)


def owner_resource(el: Tag, root: Tag) -> Tag:
    """The nearest ancestor (or el itself) with data-type; the root for anything outside it."""
    node = el
    while node is not None and isinstance(node, Tag):
        if node.has_attr("data-type"):
            return node
        node = node.parent
    return root


def typed(name: str, text: str, rtype: str | None):
    if name in INTEGERS:
        if not re.fullmatch(r"-?[0-9]+", text):
            raise ValueError(f"member {name}: {text!r} is not an integer")
        return int(text)
    if name in BOOLEANS:
        if text not in ("true", "false"):
            raise ValueError(f"member {name}: {text!r} is not true or false")
        return text == "true"
    return text


def read_members(scope: Tag, rtype: str | None, base: str, top: bool, member: str | None = None) -> dict:
    """Read the members in one scope: a resource (top=True) or an object member."""
    always = LISTS_ALWAYS.get(rtype, set()) if top else set()
    lists = always | (LISTS_MAYBE.get(rtype, set()) if top else LISTS_NESTED.get((rtype, member), set()))
    out: dict = {}
    for el in scoped_members(scope):
        name = el["data-member"]
        value = read_value(el, rtype, base, name)
        if name in lists:
            out.setdefault(name, []).append(value)
        elif name in out:
            raise ValueError(f"member {name} appears twice and is not a list (names.md)")
        else:
            out[name] = value
    for name in always:
        out.setdefault(name, [])
    return out


def read_value(el: Tag, rtype: str | None, base: str, name: str):
    if el.has_attr("data-type"):
        return read_resource(el, el, base)  # rule 2: a nested resource
    if "h-card" in (el.get("class") or []):
        items = mf2py.parse(doc=str(el), url=base or None)["items"]
        if not items:
            raise ValueError(f"member {name}: no h-card parsed")
        return items[0]  # rule 7
    if any(True for _ in scoped_members(el)):
        return read_members(el, rtype, base, top=False, member=name)  # rule 4: an object
    return typed(name, scalar_text(el), rtype)  # rule 3


def label_of(control: Tag, soup) -> str:
    label = control.find_parent("label")
    if label is None and control.has_attr("id"):
        label = soup.find("label", attrs={"for": control["id"]})
    if label is None:
        raise ValueError(f"control {control.get('name')}={control.get('value')!r} has no label")
    return text_of(label)


def read_form(form: Tag, soup, base: str) -> dict:
    """An action (rule 9), with the current value of each field that has options."""
    if (form.get("method") or "").lower() != "post":
        raise ValueError(f"form {form['data-action']} is not method=post")
    action = form["data-action"]
    lists = [c.get("value", "") for c in form.find_all("input") if (c.get("type") or "").lower() == "hidden"
             and c.get("name") == "_lists"]
    groups: dict[str, list[Tag]] = {}
    for control in form.find_all(["input", "textarea", "select"]):
        kind = (control.get("type") or "").lower() if control.name == "input" else ""
        if not control.get("name") or kind in ("hidden", "submit", "button", "reset"):
            continue
        groups.setdefault(control["name"], []).append(control)
    for name in lists:
        groups.setdefault(name, [])
    fields: dict[str, dict] = {}
    current: dict[str, list[str]] = {}
    for name, controls in groups.items():
        kinds = {(c.get("type") or "text").lower() if c.name == "input" else c.name for c in controls}
        if name in lists:
            if kinds - {"checkbox"}:
                raise ValueError(f"action {action}: list field {name} has controls other than checkboxes")
            field = {"type": "list", "options": []}
            picked = []
            for c in controls:
                if not c.has_attr("value"):
                    raise ValueError(f"action {action}: a checkbox of {name} has no value")
                field["options"].append({"value": c["value"], "label": label_of(c, soup)})
                if c.has_attr("checked"):
                    picked.append(c["value"])
        elif kinds == {"select"}:
            if len(controls) > 1:
                raise ValueError(f"action {action}: two controls named {name}")
            select = controls[0]
            if select.has_attr("multiple"):
                raise ValueError(f"action {action}: select {name} is multiple; a list is checkboxes")
            field = {"type": "text", "options": []}
            picked = []
            for opt in select.find_all("option"):
                value = opt["value"] if opt.has_attr("value") else text_of(opt)
                if value == "":
                    if select.has_attr("required"):
                        raise ValueError(f"action {action}: required select {name} has an empty option")
                    continue
                field["options"].append({"value": value, "label": text_of(opt)})
                if opt.has_attr("selected"):
                    picked.append(value)
        elif kinds == {"radio"}:
            field = {"type": "text", "options": []}
            picked = []
            for c in controls:
                if not c.has_attr("value"):
                    raise ValueError(f"action {action}: a radio of {name} has no value")
                field["options"].append({"value": c["value"], "label": label_of(c, soup)})
                if c.has_attr("checked"):
                    picked.append(c["value"])
        else:
            if len(controls) > 1:
                raise ValueError(f"action {action}: {len(controls)} controls named {name}, and it is not in _lists")
            control = controls[0]
            kind = (control.get("type") or "text").lower()
            if control.has_attr("data-field-type"):
                field = {"type": control["data-field-type"]}
            elif control.name == "input" and kind == "url":
                field = {"type": "url"}
            elif control.name == "input" and kind == "number":
                field = {"type": "integer"}
            elif control.name == "input" and kind == "checkbox" and control.get("value") == "true":
                field = {"type": "boolean"}
            else:
                field = {"type": "text"}
            limit = control.get("max") if field["type"] == "integer" else control.get("maxlength")
            if limit is not None:
                field["max"] = int(limit)
            picked = None
        if any(c.has_attr("required") for c in controls):
            field["required"] = True
        fields[name] = field
        if picked is not None:
            current[name] = picked
    return {"href": urljoin(base, form.get("action", "")), "fields": fields, "_current": current}


def read_resource(el: Tag, root: Tag, base: str) -> dict:
    """Read one resource: the root of the page, or a nested one (rules 1, 2, 8, 9)."""
    soup = el
    while soup.parent is not None:
        soup = soup.parent
    rtype = el["data-type"]
    resource: dict = {"type": rtype}
    resource.update(read_members(el, rtype, base, top=True))

    links: dict[str, dict] = {}
    for a in soup.find_all(["a", "link"], rel=True, href=True):
        if owner_resource(a, root_of(soup)) is not el:
            continue
        for name in a["rel"]:
            links.setdefault(name, {"href": urljoin(base, a["href"])})
    resource["links"] = links

    actions: dict[str, dict] = {}
    for form in soup.find_all("form", attrs={"data-action": True}):
        if owner_resource(form, root_of(soup)) is not el:
            continue
        name = form["data-action"]
        if name in actions:
            raise ValueError(f"{rtype}: two forms for action {name}")
        actions[name] = read_form(form, soup, base)
    resource["actions"] = actions
    return resource


def root_of(soup) -> Tag:
    return soup.find(attrs={"data-type": True})


def read_html(text: str) -> dict:
    """Read the root resource out of an HTML page."""
    soup = BeautifulSoup(text, "html.parser")
    root = root_of(soup)
    if root is None:
        raise ValueError("no element with data-type")
    # Relative hrefs resolve against the page's URL, which is the root's self link.
    base = ""
    for el in soup.find_all(["a", "link"], rel=True, href=True):
        if "self" in el["rel"] and owner_resource(el, root) is root:
            base = el["href"]
            break
    return read_resource(root, root, base)


def without_current(resource):
    """The resource with the reader's _current notes taken out, for the schema."""
    if isinstance(resource, list):
        return [without_current(v) for v in resource]
    if not isinstance(resource, dict):
        return resource
    out = {}
    for key, value in resource.items():
        if key == "_current":
            continue
        out[key] = without_current(value)
    return out


def is_resource(value) -> bool:
    return isinstance(value, dict) and "links" in value and "actions" in value and "type" in value


def compare(where: str, html: dict, data: dict) -> bool:
    """Say where the HTML form and the JSON form of one resource disagree."""
    good = True

    def differ(why: str) -> None:
        nonlocal good
        good = False
        fail(where, why)

    def same_value(path: str, h, j) -> None:
        if is_resource(j) and is_resource(h):
            same_resource(f"{path}: ", h, j)
        elif isinstance(j, list) and isinstance(h, list) and any(is_resource(v) for v in j):
            if len(h) != len(j):
                differ(f"{path}: HTML has {len(h)} items, JSON has {len(j)}")
                return
            for i, (hv, jv) in enumerate(zip(h, j)):
                same_value(f"{path}[{i}]", hv, jv)
        elif isinstance(j, dict) and isinstance(h, dict) and "properties" not in j:
            for name in sorted(set(h) | set(j)):
                same_value(f"{path}.{name}", h.get(name), j.get(name))
        elif h != j:
            differ(f"{path}: HTML has {json.dumps(h)}, JSON has {json.dumps(j)}")

    def same_resource(path: str, h: dict, j: dict) -> None:
        members = lambda d: {k: v for k, v in d.items() if k not in ("links", "actions")}
        hm, jm = members(h), members(j)
        for name in sorted(set(hm) | set(jm)):
            same_value(f"{path}member {name}", hm.get(name), jm.get(name))
        for name, link in j.get("links", {}).items():
            if h["links"].get(name) != link:
                differ(f"{path}link {name}: HTML has {h['links'].get(name)}, JSON has {link}")
        ha, ja = h["actions"], j.get("actions", {})
        for name in sorted(set(ha) | set(ja)):
            if name not in ha or name not in ja:
                differ(f"{path}action {name}: only in {'HTML' if name in ha else 'JSON'}")
                continue
            if ha[name]["href"] != ja[name]["href"]:
                differ(f"{path}action {name}: href differs: HTML {ha[name]['href']}, JSON {ja[name]['href']}")
            hf, jf = ha[name]["fields"], ja[name]["fields"]
            for field in sorted(set(hf) | set(jf)):
                if field not in jf:
                    differ(f"{path}action {name}: field {field} only in HTML")
                elif field not in hf:
                    if jf[field].get("required"):
                        differ(f"{path}action {name}: required field {field} missing from the form")
                elif hf[field] != jf[field]:
                    differ(f"{path}action {name}: field {field}: HTML has {hf[field]}, JSON has {jf[field]}")
            # The current value (00 section 3): ticked or selected in the page.
            for field, picked in ha[name].get("_current", {}).items():
                if field in jm:
                    want = jm[field] if isinstance(jm[field], list) else [jm[field]]
                    if sorted(picked) != sorted(want):
                        differ(f"{path}action {name}: field {field}: page ticks {picked}, current value is {want}")
                elif picked:
                    differ(f"{path}action {name}: field {field} has no current value but the page ticks {picked}")

    same_resource("", html, data)
    return good


# ---------------------------------------------------------------------------------------------
# The vCard reader and the mapping of 11-card.md section 7.

E164 = re.compile(r"^\+[1-9][0-9]{1,14}$")
SIMPLE = {"nickname": "NICKNAME", "email": "EMAIL", "url": "URL", "org": "ORG", "job-title": "TITLE",
          "note": "NOTE", "impp": "IMPP"}
ADR_PARTS = ["street-address", "locality", "region", "postal-code", "country-name"]


def split_unescaped(text: str, sep: str) -> list[str]:
    parts, buf, i = [], "", 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            buf += text[i : i + 2]
            i += 2
            continue
        if ch == sep:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
        i += 1
    parts.append(buf)
    return parts


def unescape(text: str) -> str:
    out, i = "", 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out += "\n" if nxt in "nN" else nxt
            i += 2
        else:
            out += text[i]
            i += 1
    return out


def read_vcf(raw: bytes) -> list[tuple[str, dict, str]]:
    """Read one vCard 4 strictly: (NAME, {PARAM: value}, raw value) per line, unfolded."""
    text = raw.decode("utf-8")
    if "\r\n" in text:
        if "\n" in text.replace("\r\n", ""):
            raise ValueError("line ends mix CRLF and LF")
        lines = text.split("\r\n")
    else:
        lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    else:
        raise ValueError("the last line has no line end")
    for n, line in enumerate(lines, 1):
        if len(line.encode("utf-8")) > 75:
            raise ValueError(f"line {n} is longer than 75 bytes and not folded")
    unfolded: list[str] = []
    for line in lines:
        if line[:1] in (" ", "\t"):
            if not unfolded:
                raise ValueError("the first line is a continuation")
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    out = []
    for line in unfolded:
        # The value starts at the first colon outside a quoted parameter value.
        quoted, at = False, -1
        for i, ch in enumerate(line):
            if ch == '"':
                quoted = not quoted
            elif ch == ":" and not quoted:
                at = i
                break
        if at < 0:
            raise ValueError(f"no colon in {line!r}")
        head, value = line[:at], line[at + 1 :]
        name, *params = head.split(";")
        pdict: dict[str, str] = {}
        for p in params:
            if "=" not in p:
                raise ValueError(f"parameter {p!r} has no value in {line!r}")
            k, v = p.split("=", 1)
            if k.upper() in pdict:
                raise ValueError(f"parameter {k} twice in {line!r}")
            pdict[k.upper()] = v.strip('"').lower()
        out.append((name.upper(), pdict, value))
    if not out or out[0] != ("BEGIN", {}, "VCARD"):
        raise ValueError("does not start with BEGIN:VCARD")
    if len(out) < 2 or out[1] != ("VERSION", {}, "4.0"):
        raise ValueError("second line is not VERSION:4.0")
    if out[-1] != ("END", {}, "VCARD"):
        raise ValueError("does not end with END:VCARD")
    return out[2:-1]


def vcard_of(card: dict, fallback_name: str) -> dict[str, list[tuple[dict, str]]]:
    """The vCard properties the mapping table makes of a card: NAME -> [(params, value)]."""
    props = card.get("properties", {})
    out: dict[str, list[tuple[dict, str]]] = {}

    def add(name: str, params: dict, value: str) -> None:
        out.setdefault(name, []).append((params, value))

    names = props.get("name") or [fallback_name]
    first = names[0]
    add("FN", {}, first if isinstance(first, str) else first.get("value", ""))
    for prop, values in props.items():
        for item in values:
            label, inner = None, item
            if isinstance(item, dict) and "h-x-labeled" in item.get("type", []):
                label = item["properties"]["label"][0]
                inner = item["properties"]["value"][0]
            params: dict[str, str] = {}
            if label in ("home", "work"):
                params["TYPE"] = label
            elif label == "mobile" and prop == "tel":
                params["TYPE"] = "cell"
            if prop == "name":
                continue
            if prop == "photo":
                add("PHOTO", params, inner if isinstance(inner, str) else inner["value"])
            elif prop == "tel":
                if E164.match(inner):
                    add("TEL", {**params, "VALUE": "uri"}, f"tel:{inner}")
                else:
                    add("TEL", params, inner)
            elif prop == "adr":
                if isinstance(inner, str):
                    parts = [inner, "", "", "", ""]
                else:
                    parts = [(inner["properties"].get(p) or [""])[0] for p in ADR_PARTS]
                add("ADR", params, ";".join(["", ""] + parts))
            elif prop == "bday":
                add("BDAY", params, inner.replace("-", "") if not inner.startswith("--") else "--" + inner[2:].replace("-", ""))
            elif prop in SIMPLE:
                add(SIMPLE[prop], params, inner)
            # any other property is left out
    return out


def check_vcf(where: str, raw: bytes, data: dict) -> bool:
    good = True

    def differ(why: str) -> None:
        nonlocal good
        good = False
        fail(where, why)

    try:
        lines = read_vcf(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        differ(str(exc))
        return False
    got: dict[str, list[tuple[dict, str]]] = {}
    for name, params, value in lines:
        if name == "ADR":
            value = ";".join(unescape(p) for p in split_unescaped(value, ";"))
        else:
            value = unescape(value)
        got.setdefault(name, []).append((params, value))
    if "card" not in data:
        differ("the JSON example has no card")
        return False
    want = vcard_of(data["card"], data.get("name", ""))
    for name in sorted(set(got) | set(want)):
        if got.get(name, []) != want.get(name, []):
            differ(f"{name}: vCard has {got.get(name, [])}, the mapping gives {want.get(name, [])}")
    text = raw.decode("utf-8", "replace")
    hrefs = [l["href"] for l in data.get("links", {}).values()] + [a["href"] for a in data.get("actions", {}).values()]
    for href in hrefs:
        if href in text:
            differ(f"holds the URL {href}")
    return good


# ---------------------------------------------------------------------------------------------


# The vectors of 20-keys.md section 15. Everything below follows the text of 20-keys.md, not
# vectors/make.py. nacl is imported inside the functions, so that suite/harness/spec.py, which
# imports this module for the HTML reader, does not need it.

MAX_JWS = 16382
MAX_SEQ = 2**53 - 1
PKCS8_PREFIX = bytes.fromhex("302e020100300506032b657004220420")
TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
B64U_RE = re.compile(r"^[A-Za-z0-9_-]*$")
vector_checks = 0


def vok(what: str) -> None:
    global vector_checks
    vector_checks += 1
    ok(what)


class Refused(Exception):
    def __init__(self, reason: str, why: str = ""):
        super().__init__(f"{reason}: {why}" if why else reason)
        self.reason = reason


def b64u_decode(text: str) -> bytes:
    """Strict base64url (20 section 3, rule 3): no padding, and it must encode back to itself."""
    import base64

    if not isinstance(text, str) or not B64U_RE.match(text) or len(text) % 4 == 1:
        raise ValueError(f"not base64url: {text[:20]!r}")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != text:
        raise ValueError(f"not strict base64url: {text[:20]!r}")
    return raw


def b64u_encode(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def kid_of(key: bytes) -> str:
    import hashlib

    return "sha256:" + b64u_encode(hashlib.sha256(key).digest())


def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    """RFC 5869, by hand."""
    import hashlib
    import hmac

    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, block, i = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([i]), hashlib.sha256).digest()
        out += block
        i += 1
    return out[:length]


def wordlist() -> list[str]:
    return (VECTORS / "bip39-english.txt").read_text(encoding="ascii").split("\n")[:-1]


def phrase_of(entropy: bytes, words: list[str]) -> str:
    import hashlib

    bits = int.from_bytes(entropy + hashlib.sha256(entropy).digest()[:1], "big")
    return " ".join(words[(bits >> (11 * (23 - i))) & 0x7FF] for i in range(24))


def entropy_of(phrase: str, words: list[str]) -> bytes:
    import hashlib

    given = phrase.lower().split()
    if len(given) != 24:
        raise Refused("count", f"{len(given)} words")
    index = {w: i for i, w in enumerate(words)}
    bits = 0
    for w in given:
        if w not in index:
            raise Refused("word", w)
        bits = (bits << 11) | index[w]
    raw = bits.to_bytes(33, "big")
    entropy, checksum = raw[:32], raw[32]
    if hashlib.sha256(entropy).digest()[0] != checksum:
        raise Refused("checksum")
    return entropy


def root_seed_of(entropy: bytes) -> bytes:
    return hkdf_sha256(entropy, b"htidp root key", b"ed25519", 32)


def ed25519_public(seed: bytes) -> bytes:
    from nacl.signing import SigningKey

    return bytes(SigningKey(seed).verify_key)


def x25519_public(private: bytes) -> bytes:
    from nacl.public import PrivateKey

    return bytes(PrivateKey(private).public_key)


def ed25519_verifies(key: bytes, message: bytes, signature: bytes) -> bool:
    from nacl.exceptions import BadSignatureError
    from nacl.signing import VerifyKey

    try:
        VerifyKey(key).verify(message, signature)
        return True
    except (BadSignatureError, ValueError):
        return False


def strict_object(raw: bytes, part: str) -> dict:
    def no_twice(pairs):
        seen = {}
        for k, v in pairs:
            if k in seen:
                raise Refused("form", f"{part} names {k} twice")
            seen[k] = v
        return seen

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=no_twice)
    except (UnicodeDecodeError, ValueError) as exc:
        if isinstance(exc, Refused):
            raise
        raise Refused("form", f"{part} is not JSON in UTF-8")
    if not isinstance(value, dict):
        raise Refused("form", f"{part} is not an object")
    return value


def read_key_set(jws: str) -> dict:
    """20 section 7.3, in its order. Returns the payload, or raises Refused."""
    if len(jws.encode("utf-8")) > MAX_JWS:
        raise Refused("too-long", f"{len(jws.encode('utf-8'))} bytes")
    parts = jws.split(".")
    if len(parts) != 3:
        raise Refused("form", "not three parts")
    try:
        raw = [b64u_decode(p) for p in parts]
    except ValueError as exc:
        raise Refused("form", str(exc))
    header = strict_object(raw[0], "header")
    payload = strict_object(raw[1], "payload")

    if header.get("alg") != "EdDSA" or "kid" not in header or "crit" in header:
        raise Refused("header")

    def bad(why: str):
        raise Refused("payload", why)

    def is_int(v):
        return isinstance(v, int) and not isinstance(v, bool)

    def key(v, what):
        try:
            if len(b64u_decode(v)) != 32:
                bad(f"{what} is not 32 bytes")
        except ValueError:
            bad(f"{what} is not base64url")
        return v

    def kid(v, what):
        if not (isinstance(v, str) and len(v) == 50 and v.startswith("sha256:")):
            bad(f"{what} is not a kid")
        key(v[7:], what)

    def time(v, what):
        if not (isinstance(v, str) and TIME_RE.match(v)):
            bad(f"{what} is not a time")

    def items(name, most):
        v = payload.get(name)
        if not isinstance(v, list):
            bad(f"{name} is not a list")
        if len(v) > most:
            bad(f"{name} holds {len(v)}, at most {most}")
        return v

    for m in ("type", "root", "seq", "issued", "devices", "hosts", "revoked"):
        if m not in payload:
            bad(f"{m} missing")
    if payload["type"] != "key-set":
        bad("type")
    key(payload["root"], "root")
    if not is_int(payload["seq"]) or not 1 <= payload["seq"] <= MAX_SEQ:
        bad("seq out of range")
    time(payload["issued"], "issued")
    for d in items("devices", 16):
        if not isinstance(d, dict):
            bad("device is not an object")
        for m in ("kid", "name", "sign", "seal", "added"):
            if m not in d:
                bad(f"device {m} missing")
        kid(d["kid"], "device kid")
        if not isinstance(d["name"], str) or not 1 <= len(d["name"]) <= 40:
            bad("device name")
        key(d["sign"], "sign")
        key(d["seal"], "seal")
        time(d["added"], "added")
    for h in items("hosts", 4):
        if not isinstance(h, dict):
            bad("host key is not an object")
        for m in ("kid", "key", "may", "until"):
            if m not in h:
                bad(f"host {m} missing")
        kid(h["kid"], "host kid")
        key(h["key"], "host key")
        may = h["may"]
        if not isinstance(may, list) or not 1 <= len(may) <= 8 or not all(isinstance(x, str) for x in may):
            bad("may")
        time(h["until"], "until")
    for r in items("revoked", 32):
        kid(r, "revoked kid")

    root = b64u_decode(payload["root"])
    if header["kid"] != kid_of(root):
        raise Refused("kid")
    if not ed25519_verifies(root, (parts[0] + "." + parts[1]).encode("ascii"), raw[2]):
        raise Refused("signature")

    listed = [(d["kid"], d["sign"]) for d in payload["devices"]] + [(h["kid"], h["key"]) for h in payload["hosts"]]
    for k, v in listed:
        if k != kid_of(b64u_decode(v)):
            raise Refused("keys", f"{k} is not the kid of its key")
    kids = [k for k, _ in listed]
    if len(set(kids)) != len(kids):
        raise Refused("keys", "a kid twice")
    if set(payload["revoked"]) & set(kids):
        raise Refused("keys", "a revoked kid is listed")
    return payload


def seq_outcome(held: str | None, new: str) -> str:
    """20 section 8.3."""
    n = read_key_set(new)
    if held is None:
        return "accept"
    if held == new:
        return "same"
    h = read_key_set(held)
    if n["root"] != h["root"]:
        return "new-root"
    if n["seq"] > h["seq"]:
        return "accept"
    if n["seq"] == h["seq"]:
        return "conflict"
    return "lower"


def content_digest(body: bytes) -> str:
    import base64
    import hashlib

    return "sha-256=:" + base64.b64encode(hashlib.sha256(body).digest()).decode() + ":"


def signature_base(lines: list[tuple[str, str]], params: str) -> str:
    return "\n".join(f"{name}: {value}" for name, value in lines + [('"@signature-params"', params)])


def safety_number(a: bytes, b: bytes) -> tuple[bytes, str, str]:
    import hashlib

    joined = b"".join(sorted([a, b]))
    n = int.from_bytes(hashlib.sha256(joined).digest(), "big") % 10**60
    digits = f"{n:060d}"
    return joined, digits, " ".join(digits[i : i + 5] for i in range(0, 60, 5))


def jws_size(n_devices: int, n_hosts: int, n_revoked: int, name_bytes: int) -> int:
    """Counted from the lengths of the parts, not by building JSON (20 section 7.4)."""

    def b64u_len(n: int) -> int:
        return (4 * n + 2) // 3

    key, kid, time = 2 + 43, 2 + 50, 2 + 20  # with their quotation marks
    header = len('{"alg":"EdDSA","kid":}') + kid
    device = len('{"kid":,"name":,"sign":,"seal":,"added":}') + kid + (2 + name_bytes) + 2 * key + time
    host = len('{"kid":,"key":,"may":["peer-requests","card"],"until":}') + kid + key + time

    def joined(count: int, each: int) -> int:
        return 2 + count * each + max(count - 1, 0)

    payload = (len('{"type":"key-set","root":,"seq":,"issued":,"devices":,"hosts":,"revoked":}')
               + key + len(str(MAX_SEQ)) + time
               + joined(n_devices, device) + joined(n_hosts, host) + joined(n_revoked, kid))
    return b64u_len(header) + 1 + b64u_len(payload) + 1 + b64u_len(64)


# --- 21: vouches ---------------------------------------------------------------------------------

MAX_VOUCH = 2048
MOST_LINKS = 3
YEAR = 366 * 86400
SKEW = 300
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DOMAIN_RE = re.compile(rf"^(?=.{{1,253}}$){LABEL}(?:\.{LABEL})+$")


def seconds(t: str) -> int:
    from datetime import datetime, timezone

    return int(datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def is_key(v) -> bool:
    try:
        return isinstance(v, str) and len(b64u_decode(v)) == 32
    except ValueError:
        return False


def is_kid(v) -> bool:
    return isinstance(v, str) and len(v) == 50 and v.startswith("sha256:") and is_key(v[7:])


def is_text(v, most: int, least: int = 1) -> bool:
    # A Python str is a sequence of code points, so len() counts code points.
    return isinstance(v, str) and least <= len(v) <= most


def is_time(v) -> bool:
    return isinstance(v, str) and bool(TIME_RE.match(v))


def read_compact(token, most: int):
    """The common start of 20 section 7.3, steps 1 to 3: too-long, form, header."""
    if not isinstance(token, str):
        raise Refused("form", "not a string")
    if len(token.encode("utf-8")) > most:
        raise Refused("too-long", f"{len(token.encode('utf-8'))} bytes")
    parts = token.split(".")
    if len(parts) != 3:
        raise Refused("form", "not three parts")
    try:
        raw = [b64u_decode(p) for p in parts]
    except ValueError as exc:
        raise Refused("form", str(exc))
    header = strict_object(raw[0], "header")
    payload = strict_object(raw[1], "payload")
    if header.get("alg") != "EdDSA" or not is_kid(header.get("kid")) or "crit" in header:
        raise Refused("header")
    return (parts[0] + "." + parts[1]).encode("ascii"), raw[2], header, payload


def read_vouch(token) -> tuple[dict, bytes, bytes]:
    """21 section 4.3, steps 2 to 6, for one link."""
    signing_input, signature, header, p = read_compact(token, MAX_VOUCH)
    for m in ("type", "id", "org", "issuer", "subject", "subject-key", "role", "may-vouch", "issued", "until"):
        if m not in p:
            raise Refused("payload", f"{m} missing")
    if not (p["type"] == "vouch" and isinstance(p["id"], str) and ID_RE.match(p["id"])
            and isinstance(p["org"], str) and DOMAIN_RE.match(p["org"]) and is_kid(p["issuer"])
            and is_kid(p["subject"]) and is_key(p["subject-key"]) and is_text(p["role"], 80)
            and isinstance(p["may-vouch"], bool) and is_time(p["issued"]) and is_time(p["until"])):
        raise Refused("payload", "a member has the wrong form")
    span = seconds(p["until"]) - seconds(p["issued"])
    if not 0 < span <= YEAR:
        raise Refused("payload", f"until is {span} s after issued")
    if header["kid"] != p["issuer"] or kid_of(b64u_decode(p["subject-key"])) != p["subject"]:
        raise Refused("kid")
    return p, signing_input, signature


def read_org_file(f, domain: str) -> tuple[bytes, set]:
    """21 section 3.2. Any fault in the file is the one reason org."""
    if not isinstance(f, dict) or f.get("type") != "org" or f.get("domain") != domain:
        raise Refused("org", "not the org file of " + domain)
    revoked = f.get("revoked")
    if not (isinstance(revoked, list) and len(revoked) <= 512
            and all(isinstance(r, str) and ID_RE.match(r) for r in revoked)):
        raise Refused("org", "revoked")
    try:
        ks = read_key_set(f.get("keys"))
    except (Refused, AttributeError, TypeError) as exc:
        raise Refused("org", f"keys: {exc}")
    return b64u_decode(ks["root"]), set(revoked)


def check_chain(chain, org_file, now: str, root_kid: str) -> dict:
    """21 section 4.3, in its order. Returns what the client may show, or raises Refused."""
    if not isinstance(chain, list) or not 1 <= len(chain) <= MOST_LINKS:
        raise Refused("chain", "count")
    links = [read_vouch(t) for t in chain]
    ps = [p for p, _, _ in links]
    if len({p["org"] for p in ps}) != 1:
        raise Refused("chain", "the links name more than one org")
    for a, b in zip(ps, ps[1:]):
        if b["issuer"] != a["subject"]:
            raise Refused("chain", "a link's issuer is not the subject of the link before")
    kids = [ps[0]["issuer"]] + [p["subject"] for p in ps]
    if len(set(kids)) != len(kids):
        raise Refused("chain", "a kid twice")
    org_root, revoked = read_org_file(org_file, ps[0]["org"])
    if ps[0]["issuer"] != kid_of(org_root):
        raise Refused("org", "the first issuer is not the org's root")
    keys = [org_root] + [b64u_decode(p["subject-key"]) for p in ps[:-1]]
    for key, (_, signing_input, signature) in zip(keys, links):
        if not ed25519_verifies(key, signing_input, signature):
            raise Refused("signature")
    if not all(p["may-vouch"] for p in ps[:-1]):
        raise Refused("may-vouch")
    t = seconds(now)
    for p in ps:
        if not seconds(p["issued"]) - SKEW <= t < seconds(p["until"]):
            raise Refused("time")
    if any(p["id"] in revoked for p in ps):
        raise Refused("revoked")
    if ps[-1]["subject"] != root_kid:
        raise Refused("subject")
    until = min(ps, key=lambda p: seconds(p["until"]))["until"]
    org, role = ps[0]["org"], ps[-1]["role"]
    return {"org": org, "role": role, "until": until, "shown": f"{org} vouches: {role}, until {until[:10]}"}


def split_chains(vouches: list, root_kid: str) -> list[list[str]]:
    """21 section 5.1: a flat list, each chain ending at the link whose subject is the holder's root."""
    chains, current = [], []
    for token in vouches:
        current.append(token)
        try:
            payload = json.loads(b64u_decode(token.split(".")[1]))
        except (ValueError, IndexError, AttributeError):
            continue
        if isinstance(payload, dict) and payload.get("subject") == root_kid:
            chains.append(current)
            current = []
    return chains


# --- 22: signed documents and statements -------------------------------------------------------------


def read_signed(token, kind: str, held: str, document: bytes | None = None, opener_root: str | None = None,
                channel: bool = False) -> dict:
    """22 section 6, in its order. opener_root is given when the JWS came out of a sealed payload,
    or off a data channel (41 section 3), which sets channel."""
    import hashlib

    signing_input, signature, header, p = read_compact(token, MAX_JWS)

    def bad(why: str):
        raise Refused("payload", why)

    if p.get("type") != kind:
        bad(f"type is {p.get('type')!r}, not {kind}")
    if not is_kid(p.get("signer")) or not is_time(p.get("signed")):
        bad("signer or signed")
    if "to" in p or opener_root is not None:
        to = p.get("to")
        if not (isinstance(to, list) and 1 <= len(to) <= 16 and all(is_kid(k) for k in to)):
            bad("to")
    if kind == "document":
        size = p.get("size")
        if not (is_text(p.get("name"), 255) and isinstance(p.get("media-type"), str)
                and 1 <= len(p["media-type"]) <= 255 and p["media-type"].isascii()
                and isinstance(size, int) and not isinstance(size, bool) and 0 <= size <= MAX_SEQ
                and is_key(p.get("sha256")) and ("statement" not in p or is_text(p["statement"], 1000))):
            bad("a document member has the wrong form")
    elif kind == "message":
        read_message_members(p, bad, channel)
    else:
        about = p.get("about")
        if not is_text(p.get("text"), 2000) or ("about" in p and not is_text(about, 2048)):
            bad("a statement member has the wrong form")
        if "about" in p and not (about.startswith("https://") or (about.startswith("sha256:") and is_key(about[7:]))):
            bad("about is neither an https URL nor a hash")

    ks = read_key_set(held)
    found = [d for d in ks["devices"] if d["kid"] == header["kid"]]
    if kid_of(b64u_decode(ks["root"])) != p["signer"] or not found:
        raise Refused("device")
    if not ed25519_verifies(b64u_decode(found[0]["sign"]), signing_input, signature):
        raise Refused("signature")
    if kind == "document":
        if document is None or len(document) != p["size"] or b64u_encode(hashlib.sha256(document).digest()) != p["sha256"]:
            raise Refused("document")
    if opener_root is not None and opener_root not in p["to"] and opener_root != p["signer"]:
        raise Refused("to")
    return {"result": "verified", "signer": p["signer"], "device": found[0]["name"], "payload": p}


MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{22,64}$")
KIND_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
CARD_FIELDS = {"name", "nickname", "photo", "tel", "email", "url", "adr", "org", "job-title", "bday", "note", "impp"}
MAX_FILE = 1048576
MAX_CHANNEL_FILE = 67108864


def read_message_members(p: dict, bad, channel: bool = False) -> None:
    """30 section 4: the members of a signed message, by kind. An unknown kind passes; the client
    shows it as a message it cannot show. On a data channel a file has no key and may be up to
    64 MiB (41 section 4)."""
    if channel and p.get("kind") == "file":
        f = p.get("file")
        if not isinstance(f, dict) or "key" in f:
            raise Refused("file", "a file on the channel has no key")
        if not (is_text(f.get("name"), 255) and isinstance(f.get("media-type"), str)
                and 1 <= len(f["media-type"]) <= 255 and f["media-type"].isascii()
                and isinstance(f.get("size"), int) and not isinstance(f["size"], bool)
                and 0 <= f["size"] <= MAX_CHANNEL_FILE and is_key(f.get("sha256"))):
            raise Refused("file")
        # Checked here; the rest of this function reads it as a kind it does not know.
        p = {k: v for k, v in p.items() if k != "kind"} | {"kind": "file-on-the-channel"}
    if not (isinstance(p.get("id"), str) and MESSAGE_ID_RE.match(p["id"])):
        bad("id")
    kind = p.get("kind")
    if not (isinstance(kind, str) and KIND_RE.match(kind)):
        bad("kind")
    if "to" not in p:
        bad("a message names its readers in to")
    if "text" in p and not is_text(p["text"], 2000):
        bad("text")
    if kind == "text" and "text" not in p:
        bad("a text message without text")
    if kind == "file":
        f = p.get("file")
        if not (isinstance(f, dict) and is_text(f.get("name"), 255) and isinstance(f.get("media-type"), str)
                and 1 <= len(f["media-type"]) <= 255 and f["media-type"].isascii()
                and isinstance(f.get("size"), int) and not isinstance(f["size"], bool) and 0 <= f["size"] <= MAX_FILE
                and is_key(f.get("sha256")) and isinstance(f.get("key"), str)):
            bad("file")
        try:
            if len(b64u_decode(f["key"])) != 16:
                bad("file key")
        except ValueError:
            bad("file key")
    if kind == "request":
        fl = p.get("fields")
        if not (isinstance(fl, list) and 1 <= len(fl) <= len(CARD_FIELDS) and len(set(map(str, fl))) == len(fl)
                and all(x in CARD_FIELDS for x in fl)):
            bad("fields")
    if kind == "retract" and not (isinstance(p.get("retracts"), str) and MESSAGE_ID_RE.match(p["retracts"])):
        bad("retracts")


def verify_bundle(b, document: bytes, held: str | None, org_file, now: str) -> dict:
    """22 section 7.2."""
    if not (isinstance(b, dict) and b.get("type") == "signed-document" and isinstance(b.get("signature"), str)
            and isinstance(b.get("keys"), str)
            and isinstance(b.get("vouches", []), list) and all(isinstance(v, str) for v in b.get("vouches", []))):
        raise Refused("form")
    bundled = read_key_set(b["keys"])
    use, result = b["keys"], "root-only"
    if held is not None:
        h = read_key_set(held)
        if h["root"] != bundled["root"]:
            raise Refused("root")
        use = held if h["seq"] >= bundled["seq"] else b["keys"]
        result = "verified"
    got = read_signed(b["signature"], "document", use, document)
    shown = []
    for chain in split_chains(b.get("vouches", []), got["signer"]):
        try:
            shown.append(check_chain(chain, org_file, now, got["signer"])["shown"])
        except Refused:
            pass
    return {"result": result, "signer": got["signer"], "device": got["device"], "vouches": shown}


# --- 23: sealed payloads -------------------------------------------------------------------------

HEAD = "X25519-HKDF-SHA256-AES-128-GCM"
SEAL_INFO = b"htidp sealed"
KEM_SUITE = b"KEM" + (0x0020).to_bytes(2, "big")
HPKE_SUITE = b"HPKE" + (0x0020).to_bytes(2, "big") + (0x0001).to_bytes(2, "big") + (0x0001).to_bytes(2, "big")


def hmac_sha256(key: bytes, data: bytes) -> bytes:
    import hashlib
    import hmac

    return hmac.new(key, data, hashlib.sha256).digest()


def hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    out, block, i = b"", b"", 1
    while len(out) < length:
        block = hmac_sha256(prk, block + info + bytes([i]))
        out, i = out + block, i + 1
    return out[:length]


def labeled_extract(suite: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    """RFC 9180 section 4."""
    return hmac_sha256(salt, b"HPKE-v1" + suite + label + ikm)


def labeled_expand(suite: bytes, prk: bytes, label: bytes, info: bytes, length: int) -> bytes:
    return hkdf_expand(prk, length.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info, length)


def x25519(private: bytes, public: bytes) -> bytes:
    from nacl.bindings import crypto_scalarmult

    return crypto_scalarmult(private, public)


def hpke_schedule(dh: bytes, enc: bytes, pk_r: bytes, info: bytes) -> dict:
    """RFC 9180 sections 4.1 and 5.1, base mode, from the Diffie-Hellman output."""
    eae_prk = labeled_extract(KEM_SUITE, b"", b"eae_prk", dh)
    shared = labeled_expand(KEM_SUITE, eae_prk, b"shared_secret", enc + pk_r, 32)
    context = (b"\x00" + labeled_extract(HPKE_SUITE, b"", b"psk_id_hash", b"")
               + labeled_extract(HPKE_SUITE, b"", b"info_hash", info))
    secret = labeled_extract(HPKE_SUITE, shared, b"secret", b"")
    return {"shared_secret": shared, "key_schedule_context": context, "secret": secret,
            "key": labeled_expand(HPKE_SUITE, secret, b"key", context, 16),
            "base_nonce": labeled_expand(HPKE_SUITE, secret, b"base_nonce", context, 12)}


def aes128gcm_seal(key: bytes, iv: bytes, plaintext: bytes, aad: bytes) -> bytes:
    from Crypto.Cipher import AES

    assert len(key) == 16
    c = AES.new(key, AES.MODE_GCM, nonce=iv)
    c.update(aad)
    ct, tag = c.encrypt_and_digest(plaintext)
    return ct + tag


def aes128gcm_open(key: bytes, iv: bytes, ct: bytes, aad: bytes) -> bytes | None:
    from Crypto.Cipher import AES

    if len(key) != 16 or len(ct) < 16:
        return None
    c = AES.new(key, AES.MODE_GCM, nonce=iv)
    c.update(aad)
    try:
        return c.decrypt_and_verify(ct[:-16], ct[-16:])
    except ValueError:
        return None


def hpke_open(sk_r: bytes, enc: bytes, ct: bytes, info: bytes, aad: bytes) -> bytes | None:
    """RFC 9180 OpenBase, single shot, sequence number 0."""
    try:
        dh = x25519(sk_r, enc)
    except Exception:  # libsodium refuses a low-order point (an all-zero result)
        return None
    s = hpke_schedule(dh, enc, x25519_public(sk_r), info)
    return aes128gcm_open(s["key"], s["base_nonce"], ct, aad)


def open_sealed(s, kid: str, seal_private: bytes, opener_root: str, held: str, check_head: bool = True,
                kind: str = "statement") -> dict:
    """23 section 6, in its order. kind is the signed type the context expects (30 section 4)."""

    def raw(v, n: int | None = None, least: int = 0) -> bytes:
        try:
            out = b64u_decode(v)
        except ValueError:
            raise Refused("form", "not base64url")
        if (n is not None and len(out) != n) or len(out) < least:
            raise Refused("form", "wrong length")
        return out

    if not isinstance(s, dict) or s.get("type") != "sealed" or not isinstance(s.get("head"), str):
        raise Refused("form")
    to = s.get("to")
    if not (isinstance(to, list) and 1 <= len(to) <= 64 and all(isinstance(e, dict) for e in to)):
        raise Refused("form", "to")
    for e in to:
        if not is_kid(e.get("kid")):
            raise Refused("form", "to kid")
        raw(e.get("enc"), 32), raw(e.get("key"), 32)
    if len({e["kid"] for e in to}) != len(to):
        raise Refused("form", "a kid twice in to")
    iv, ct = raw(s.get("iv"), 12), raw(s.get("ct"), least=16)
    if check_head and s["head"] != HEAD:
        raise Refused("head")
    mine = [e for e in to if e["kid"] == kid]
    if not mine:
        raise Refused("not-for-me")
    content_key = hpke_open(seal_private, b64u_decode(mine[0]["enc"]), b64u_decode(mine[0]["key"]), SEAL_INFO, b"")
    if content_key is None or len(content_key) != 16:
        raise Refused("open")
    plaintext = aes128gcm_open(content_key, iv, ct, s["head"].encode("utf-8"))
    if plaintext is None:
        raise Refused("content")
    try:
        token = plaintext.decode("ascii")
    except UnicodeDecodeError:
        raise Refused("form", "the plaintext is not a compact JWS")
    got = read_signed(token, kind, held, opener_root=opener_root)
    if kind == "message":
        return {"signer": got["signer"], "device": got["device"], "payload": got["payload"]}
    return {"signer": got["signer"], "device": got["device"], "type": got["payload"]["type"],
            "text": got["payload"]["text"]}


def sign_size(caps: dict) -> tuple[int, int]:
    """22 section 4.4, counted without building the JSON's text: each member's bytes added up."""

    def b64u_len(n: int) -> int:
        return (4 * n + 2) // 3

    def string(n: int) -> int:
        return n + 2

    kid_s, key_s, time_s = string(50), string(43), string(20)
    header = b64u_len(len('{"alg":"EdDSA","kid":"sha256:') + 43 + 2)

    def obj(members: list[tuple[str, int]]) -> int:
        return 2 + sum(string(len(k)) + 1 + v for k, v in members) + len(members) - 1

    to = 2 + caps["to"] * kid_s + caps["to"] - 1
    common = [("signer", kid_s), ("signed", time_s), ("to", to)]
    doc = obj([("type", string(8))] + common + [
        ("name", string(4 * caps["name"])), ("media-type", string(caps["media-type"])),
        ("size", len(str(2**53 - 1))), ("sha256", key_s), ("statement", string(4 * caps["statement"]))])
    st = obj([("type", string(9))] + common + [("text", string(4 * caps["text"])), ("about", string(caps["about"]))])
    return header + 1 + b64u_len(doc) + 1 + 86, header + 1 + b64u_len(st) + 1 + 86


def check_vectors_2() -> None:
    """The vectors of 21, 22 and 23."""

    def load(name: str):
        return json.loads((VECTORS / name).read_text(encoding="utf-8"))

    def expect(where: str, got, want) -> bool:
        if got != want:
            fail(where, f"got {str(got)[:120]!r}, want {str(want)[:120]!r}")
            return False
        return True

    def refused(where: str, reason: str, run) -> None:
        try:
            run()
            fail(where, f"accepted; want {reason}")
        except Refused as exc:
            if expect(where, exc.reason, reason):
                vok(f"{where}: refused, {reason}")

    def accepted(where: str, run, want: dict, what: str) -> None:
        try:
            got = run()
        except Refused as exc:
            fail(where, f"refused: {exc}")
            return
        if expect(where, {k: got.get(k) for k in want}, want):
            vok(f"{where}: {what}")

    vouch = load("vouch.json")
    orgs = vouch["org-files"]
    for name, p in vouch["roots"].items():
        expect(f"vectors/vouch.json roots.{name}", kid_of(b64u_decode(p["key"])), p["kid"])
    for name, seed_hex in [("acme", vouch["inputs"]["acme-root-seed"]), ("other", vouch["inputs"]["other-root-seed"]),
                           ("carol", vouch["inputs"]["carol-root-seed"]), ("dana", vouch["inputs"]["dana-root-seed"]),
                           ("erin", vouch["inputs"]["erin-root-seed"])]:
        expect(f"vectors/vouch.json {name} root from its seed", b64u_encode(ed25519_public(bytes.fromhex(seed_hex))),
               vouch["roots"][name]["key"])
    for name, f in orgs.items():
        try:
            read_org_file(f, f["domain"])
            vok(f"vectors/vouch.json org-files.{name}: an org file that passes 21 section 3.2")
        except Refused as exc:
            fail(f"vectors/vouch.json org-files.{name}", str(exc))
    for c in vouch["cases"]:
        accepted(f"vectors/vouch.json {c['name']}", lambda c=c: check_chain(c["chain"], orgs[c["org-file"]], c["now"], c["root"]),
                 c["outcome"], f"a chain of {len(c['chain'])}, {c['outcome']['shown']}")
    for c in load("vouch-refused.json")["cases"]:
        refused(f"vectors/vouch-refused.json {c['name']}", c["reason"],
                lambda c=c: check_chain(c["chain"], orgs[c["org-file"]], c["now"], c["root"]))
    full_kid = "sha256:" + "A" * 43
    biggest = {"type": "vouch", "id": "x" * 64, "org": "a" * 253, "issuer": full_kid, "subject": full_kid,
               "subject-key": "A" * 43, "role": "\U0001F600" * 80, "may-vouch": False,
               "issued": "2026-11-29T18:00:00Z", "until": "2026-11-29T18:00:00Z"}
    head = b64u_encode(json.dumps({"alg": "EdDSA", "kid": full_kid}, separators=(",", ":")).encode())
    body = b64u_encode(json.dumps(biggest, separators=(",", ":"), ensure_ascii=False).encode())
    if all([expect("vectors/vouch.json size.at-the-caps", len(head) + 1 + len(body) + 1 + 86, vouch["size"]["at-the-caps"]),
            expect("vectors/vouch.json size.max-jws", vouch["size"]["max-jws"], MAX_VOUCH)]):
        vok("vectors/vouch.json: the largest vouch, counted again, fits in 2,048 bytes")

    sign = load("sign.json")
    for c in sign["cases"]:
        where = f"vectors/sign.json {c['name']}"
        doc = c.get("document", "").encode("utf-8")
        if c["as"] == "bundle":
            accepted(where, lambda c=c, doc=doc: verify_bundle(c["bundle"], doc, c["held"], orgs[c["org-file"]], c["now"]),
                     c["outcome"], f"bundle {c['outcome']['result']}")
            continue
        token = c["jws"]
        parts = token.split(".")
        exact = all([
            expect(f"{where} header", b64u_decode(parts[0]).decode(), c["header"]),
            expect(f"{where} payload", b64u_decode(parts[1]).decode(), c["payload"]),
            expect(f"{where} signing-input", parts[0] + "." + parts[1], c["signing-input"]),
            expect(f"{where} signature", parts[2], c["signature"]),
        ])
        seed_hex = sign["inputs"]["bob-phone" if c["name"] == "document" else "alice-new-phone"]["sign-seed"]
        from nacl.signing import SigningKey

        again = b64u_encode(SigningKey(bytes.fromhex(seed_hex)).sign(c["signing-input"].encode()).signature)
        if exact and expect(f"{where} signature made again", again, c["signature"]):
            vok(f"{where}: header, payload and signature exact")
        accepted(where, lambda c=c, doc=doc: read_signed(c["jws"], c["as"], c["held"], doc or None), c["outcome"],
                 f"{c['as']} {c['outcome']['result']} by {c['outcome']['device']}")
    for c in load("sign-refused.json")["cases"]:
        where = f"vectors/sign-refused.json {c['name']}"
        doc = c.get("document", "").encode("utf-8")
        if c["as"] == "bundle":
            refused(where, c["reason"], lambda c=c, doc=doc: verify_bundle(c["bundle"], doc, c["held"], orgs["acme"],
                                                                        "2026-12-01T12:00:00Z"))
        else:
            refused(where, c["reason"], lambda c=c, doc=doc: read_signed(c["jws"], c["as"], c["held"], doc or None))
    doc_max, st_max = sign_size(sign["size"]["caps"])
    if all([expect("vectors/sign.json size.document-at-the-caps", doc_max, sign["size"]["document-at-the-caps"]),
            expect("vectors/sign.json size.statement-at-the-caps", st_max, sign["size"]["statement-at-the-caps"]),
            doc_max <= MAX_JWS, st_max <= MAX_JWS]):
        vok(f"vectors/sign.json: a document ({doc_max} bytes) and a statement ({st_max}) at the caps fit")

    seal = load("seal.json")
    a1 = {k: bytes.fromhex(v) for k, v in seal["rfc9180-a1"].items() if k != "source"}
    dh = x25519(a1["skEm"], a1["pkRm"])
    s = hpke_schedule(dh, a1["pkEm"], a1["pkRm"], a1["info"])
    a1_ok = all([expect("RFC 9180 A.1 pkEm", x25519_public(a1["skEm"]), a1["pkEm"]),
                 expect("RFC 9180 A.1 pkRm", x25519_public(a1["skRm"]), a1["pkRm"]),
                 expect("RFC 9180 A.1 DH both ways", x25519(a1["skRm"], a1["pkEm"]), dh)]
                + [expect(f"RFC 9180 A.1 {k}", s[k], a1[k]) for k in s]
                + [expect("RFC 9180 A.1 ct", aes128gcm_seal(s["key"], s["base_nonce"], a1["pt"], a1["aad"]), a1["ct"]),
                   expect("RFC 9180 A.1 open", hpke_open(a1["skRm"], a1["pkEm"], a1["ct"], a1["info"], a1["aad"]), a1["pt"])])
    if a1_ok:
        vok("RFC 9180 A.1: this HPKE gives the RFC's shared secret, key, nonce and ciphertext, and opens it")
    expect("vectors/seal.json head", seal["head"], HEAD)
    expect("vectors/seal.json info", seal["info"].encode(), SEAL_INFO)
    for c in seal["cases"]:
        where = f"vectors/seal.json {c['name']}"
        accepted(where, lambda c=c: open_sealed(seal["sealed"], c["kid"], bytes.fromhex(c["seal-private"]), c["root"], c["held"]),
                 c["outcome"], f"opened, a statement by {c['outcome']['device']}")
    try:
        key = seal["inputs"]["content-key"]
        pt = aes128gcm_open(bytes.fromhex(key), bytes.fromhex(seal["inputs"]["iv"]), b64u_decode(seal["sealed"]["ct"]),
                            HEAD.encode())
        if expect("vectors/seal.json plaintext", pt.decode() if pt else None, seal["plaintext"]):
            vok("vectors/seal.json: the content key and iv given open ct to the plaintext given")
    except Refused as exc:
        fail("vectors/seal.json", str(exc))
    for c in load("seal-refused.json")["cases"]:
        where = f"vectors/seal-refused.json {c['name']}"
        refused(where, c["reason"],
                lambda c=c: open_sealed(c["sealed"], c["kid"], bytes.fromhex(c["seal-private"]), c["root"], c["held"]))
        if c["reason"] == "head":
            refused(f"{where} (head check skipped)", "content",
                    lambda c=c: open_sealed(c["sealed"], c["kid"], bytes.fromhex(c["seal-private"]), c["root"], c["held"],
                                            check_head=False))

    # Examples that repeat these vectors.
    def ex(name: str):
        return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))

    chain_1 = vouch["cases"][0]["chain"]
    chain_3 = vouch["cases"][1]["chain"]
    bob_kid = vouch["roots"]["bob"]["kid"]
    bundle = next(c for c in sign["cases"] if c["name"] == "bundle")["bundle"]
    sign_doc = next(c for c in sign["cases"] if c["name"] == "document")
    sign_st = next(c for c in sign["cases"] if c["name"] == "statement")
    pairs = [
        ("org.json", ex("org.json"), orgs["acme"]),
        ("vouch.json", ex("vouch.json"), json.loads(b64u_decode(chain_1[0].split(".")[1]))),
        ("vouches.json vouches", ex("vouches.json")["vouches"], chain_1 + chain_3),
        ("owner-vouch.json chain", ex("owner-vouch.json")["chain"], chain_3),
        ("signed-document.json", ex("signed-document.json"), bundle),
        ("document.json", ex("document.json"), json.loads(sign_doc["payload"])),
        ("statement.json", ex("statement.json"), json.loads(sign_st["payload"])),
        ("sealed.json", ex("sealed.json"), seal["sealed"]),
    ]
    for name, got, want in pairs:
        if expect(f"examples/{name}", got, want):
            vok(f"examples/{name}: the same as the vectors")
    shown = [check_chain(c, orgs["acme"], "2026-12-01T12:00:00Z", bob_kid)["shown"]
             for c in split_chains(ex("vouches.json")["vouches"], bob_kid)]
    if expect("examples/vouches.json chains", len(shown), 2):
        vok(f"examples/vouches.json: two chains, {shown[0]!r} and {shown[1]!r}")
    for name in ("owner-vouches.json", "owner-vouch.json"):
        data = ex(name)
        items = data["vouches"] if name == "owner-vouches.json" else [data]
        want = {"vo1": chain_1, "vo2": chain_3}
        good = True
        for item in items:
            got = check_chain(want[item["id"]], orgs["acme"], "2026-12-01T12:00:00Z", bob_kid)
            good &= expect(f"examples/{name} {item['id']}", {k: item[k] for k in ("org", "role", "until")},
                           {k: got[k] for k in ("org", "role", "until")})
        if good:
            vok(f"examples/{name}: org, role and until are those of the chain")


def check_vectors() -> None:
    import base64
    import hashlib

    def load(name: str):
        return json.loads((VECTORS / name).read_text(encoding="utf-8"))

    def expect(where: str, got, want) -> bool:
        if got != want:
            fail(where, f"got {str(got)[:90]!r}, the vector has {str(want)[:90]!r}")
            return False
        return True

    # The word list.
    raw = (VECTORS / "bip39-english.txt").read_bytes()
    words = wordlist()
    phrase_v = load("phrase.json")
    digest = hashlib.sha256(raw).hexdigest()
    stated = re.search(r"Its SHA-256 is\s+`([0-9a-f]{64})`", (HERE / "20-keys.md").read_text(encoding="utf-8"))
    if (expect("vectors/bip39-english.txt sha256", digest, phrase_v["wordlist-sha256"])
            and expect("20-keys.md, the word list's SHA-256", stated and stated.group(1), digest)
            and expect("vectors/bip39-english.txt", (len(words), len(set(words)), words == sorted(words),
                       len({w[:4] for w in words}), words[0], words[-1]), (2048, 2048, True, 2048, "abandon", "zoo"))):
        vok(f"vectors/bip39-english.txt: 2048 sorted words, unique in 4 letters, sha256 {digest[:16]}...")
    expect("vectors/phrase.json pkcs8-prefix", bytes.fromhex(phrase_v["pkcs8-prefix"]), PKCS8_PREFIX)

    # Phrases.
    roots: dict[str, bytes] = {}
    for c in phrase_v["cases"]:
        where = f"vectors/phrase.json {c['name']}"
        entropy = bytes.fromhex(c["entropy"])
        seed = root_seed_of(entropy)
        root = ed25519_public(seed)
        roots[c["name"]] = root
        try:
            back = entropy_of(c["phrase"], words)
        except Refused as exc:
            fail(where, f"refused: {exc}")
            continue
        if all([
            expect(where + " checksum", hashlib.sha256(entropy).digest()[:1].hex(), c["checksum"]),
            expect(where + " phrase", phrase_of(entropy, words), c["phrase"]),
            expect(where + " phrase back to entropy", back, entropy),
            expect(where + " root seed", seed.hex(), c["root-seed"]),
            expect(where + " pkcs8", (PKCS8_PREFIX + seed).hex(), c["pkcs8"]),
            expect(where + " root", b64u_encode(root), c["root"]),
            expect(where + " kid", kid_of(root), c["kid"]),
        ]):
            vok(f"{where}: entropy, phrase, root seed, pkcs8, root and kid")
    zero = next(c for c in phrase_v["cases"] if c["name"] == "zero")
    if expect("vectors/phrase.json zero", zero["phrase"], " ".join(["abandon"] * 23 + ["art"])):
        vok("vectors/phrase.json zero: abandon 23 times, then art")

    for c in load("phrase-refused.json")["cases"]:
        where = f"vectors/phrase-refused.json {c['name']}"
        try:
            entropy_of(c["phrase"], words)
            fail(where, "the phrase was read; the vector refuses it")
        except Refused as exc:
            if expect(where, exc.reason, c["reason"]):
                vok(f"{where}: refused ({exc.reason})")

    # Key sets.
    ks = load("key-set.json")
    inputs = ks["inputs"]
    sets: dict[str, dict] = {}
    if expect("vectors/key-set.json alice-root-seed", inputs["alice-root-seed"], next(
            c["root-seed"] for c in phrase_v["cases"] if c["name"] == "alice")) and expect(
            "vectors/key-set.json bob-root-seed", inputs["bob-root-seed"], next(
            c["root-seed"] for c in phrase_v["cases"] if c["name"] == "bob")):
        vok("vectors/key-set.json: the root seeds are those of vectors/phrase.json")
    made_keys = set()
    for group in ("devices", "bob-devices"):
        for d in inputs[group].values():
            made_keys.add(b64u_encode(ed25519_public(bytes.fromhex(d["sign-seed"]))))
            made_keys.add(b64u_encode(x25519_public(bytes.fromhex(d["seal-private"]))))
    for h in ("host-key-seed", "bob-host-key-seed"):
        made_keys.add(b64u_encode(ed25519_public(bytes.fromhex(inputs[h]))))
    for c in ks["cases"]:
        where = f"vectors/key-set.json {c['name']}"
        try:
            payload = read_key_set(c["jws"])
        except Refused as exc:
            fail(where, f"refused: {exc}")
            continue
        sets[c["name"]] = payload
        parts = c["jws"].split(".")
        listed = {d["sign"] for d in payload["devices"]} | {d["seal"] for d in payload["devices"]} | {
            h["key"] for h in payload["hosts"]}
        if all([
            expect(where + " header", b64u_decode(parts[0]).decode(), c["header"]),
            expect(where + " header form", c["header"], '{"alg":"EdDSA","kid":"%s"}' % kid_of(b64u_decode(payload["root"]))),
            expect(where + " payload", b64u_decode(parts[1]).decode(), c["payload"]),
            expect(where + " signing input", parts[0] + "." + parts[1], c["signing-input"]),
            expect(where + " signature", parts[2], c["signature"]),
            expect(where + " keys made from the inputs", listed - made_keys, set()),
        ]):
            vok(f"{where}: read and verified, seq {payload['seq']}, {len(c['jws'])} bytes")

    for c in load("key-set-refused.json")["cases"]:
        where = f"vectors/key-set-refused.json {c['name']}"
        try:
            read_key_set(c["jws"])
            fail(where, "the key set was read; the vector refuses it")
        except Refused as exc:
            if expect(where, exc.reason, c["reason"]):
                vok(f"{where}: refused ({exc.reason})")

    for c in load("seq.json")["cases"]:
        where = f"vectors/seq.json {c['name']}"
        try:
            got = seq_outcome(c["held"], c["offered"])
        except Refused as exc:
            fail(where, f"a key set was refused: {exc}")
            continue
        if expect(where, got, c["outcome"]):
            vok(f"{where}: {got}")

    # Signed requests and responses.
    def host_key_for(keyid: str, may: str) -> bytes | None:
        for payload in sets.values():
            for h in payload["hosts"]:
                if h["kid"] == keyid and may in h["may"]:
                    return b64u_decode(h["key"])
        return None

    for name, components in (("signed-request.json", None), ("signed-response.json", "response")):
        for c in load(name)["cases"]:
            where = f"vectors/{name} {c['name']}"
            body = c["body"].encode("utf-8")
            if components is None:
                lines = [('"@method"', c["method"]), ('"@target-uri"', c["target-uri"])]
                if body:
                    lines.append(('"content-digest"', content_digest(body)))
                may = "peer-requests"
            else:
                lines = [('"@status"', str(c["status"])), ('"content-digest"', content_digest(body)),
                         ('"@target-uri";req', c["request-target-uri"])]
                may = "card"
            params = "(" + " ".join(n for n, _ in lines) + f');created={c["created"]};keyid="{c["keyid"]}"'
            base = signature_base(lines, params)
            key = host_key_for(c["keyid"], may)
            sig = b64u_decode(c["signature-b64url"])
            want_headers = {"Signature-Input": "htidp=" + params,
                            "Signature": "htidp=:" + base64.b64encode(sig).decode() + ":"}
            if body:
                want_headers["Content-Digest"] = content_digest(body)
            got_headers = {k: v for k, v in c["headers"].items() if k != "Content-Type"}
            if all([
                expect(where + " signature base", base, c["signature-base"]),
                expect(where + " headers", got_headers, want_headers),
                expect(where + f" a host key with {may} in a key set", key is not None and b64u_encode(key), c["key"]),
                expect(where + " kid of the key", kid_of(b64u_decode(c["key"])), c["keyid"]),
                expect(where + " signature verifies", key is not None and ed25519_verifies(key, base.encode("ascii"), sig), True),
            ]):
                vok(f"{where}: base rebuilt, digest and signature verify")

    side = next(c for c in load("signed-response.json")["cases"] if c["name"] == "side")
    if expect("vectors/signed-response.json side body", json.loads(side["body"]),
              json.loads((EXAMPLES / "connection.keyed.json").read_text(encoding="utf-8"))):
        vok("vectors/signed-response.json side: its body is examples/connection.keyed.json")

    # Safety numbers.
    for c in load("safety-number.json")["cases"]:
        where = f"vectors/safety-number.json {c['name']}"
        joined, digits, shown = safety_number(b64u_decode(c["a"]), b64u_decode(c["b"]))
        again = safety_number(b64u_decode(c["b"]), b64u_decode(c["a"]))[2]
        if all([
            expect(where + " input", joined.hex(), c["input"]),
            expect(where + " sha256", hashlib.sha256(joined).hexdigest(), c["sha256"]),
            expect(where + " digits", digits, c["digits"]),
            expect(where + " shown", shown, c["shown"]),
            expect(where + " either order", again, shown),
        ]):
            vok(f"{where}: {shown}")

    # Size.
    size = load("size.json")
    wide = len("\U0001F600".encode("utf-8")) * 40
    count_ok = True
    for row in size["devices-that-fit"]:
        nb = 40 if row["name"].startswith("40 ASCII") else wide
        n = 0
        while jws_size(n + 1, row["hosts"], row["revoked"], nb) <= MAX_JWS:
            n += 1
        count_ok &= expect(f"vectors/size.json {row['hosts']} hosts, {row['revoked']} revoked, {row['name']}", n, row["devices"])
    count_ok &= expect("vectors/size.json at-the-caps", jws_size(16, 4, 32, wide), size["at-the-caps"]["bytes"])
    count_ok &= expect("vectors/size.json max-jws", size["max-jws"], MAX_JWS)
    if count_ok:
        vok("vectors/size.json: devices that fit and the size at the caps, counted again")

    # Examples that hold key sets or repeat a vector.
    def ex(name: str):
        return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))

    jwses = []
    for path in sorted(EXAMPLES.glob("*.json")):
        def walk(v, at):
            if isinstance(v, dict):
                for k, x in v.items():
                    if k in ("jws", "conflict", "offered", "keys") and isinstance(x, str):
                        jwses.append((f"examples/{path.name} {at}{k}", x))
                    walk(x, f"{at}{k}.")
        walk(json.loads(path.read_text(encoding="utf-8")), "")
    for where, jws in jwses:
        try:
            read_key_set(jws)
            vok(f"{where}: a key set that passes 20 section 7.3")
        except Refused as exc:
            fail(where, f"refused: {exc}")

    alice1 = next(c for c in ks["cases"] if c["name"] == "alice-1")
    bob1 = next(c for c in ks["cases"] if c["name"] == "bob-1")
    if expect("examples/key-set.json", ex("key-set.json"), json.loads(alice1["payload"])):
        vok("examples/key-set.json: the payload of vectors/key-set.json alice-1")

    ok_ = ex("owner-keys.json")
    p = read_key_set(ok_["jws"])
    hosts = {h["kid"]: h["key"] for h in p["hosts"]}
    if all([
        expect("examples/owner-keys.json seq", ok_["seq"], p["seq"]),
        expect("examples/owner-keys.json root-kid", ok_["root-kid"], kid_of(b64u_decode(p["root"]))),
        expect("examples/owner-keys.json host-kid", ok_["host-kid"], kid_of(b64u_decode(ok_["host-key"]))),
        expect("examples/owner-keys.json host key listed", hosts.get(ok_["host-kid"]), ok_["host-key"]),
    ]):
        vok("examples/owner-keys.json: seq, root-kid and host key agree with its key set")

    conn = ex("owner-connection.keyed.json")
    tk = conn["theirs"]["keys"]
    tp = read_key_set(tk["jws"])
    shown = safety_number(b64u_decode(read_key_set(alice1["jws"])["root"]), b64u_decode(tp["root"]))[2]
    if all([
        expect("examples/owner-connection.keyed.json theirs.keys", tk["jws"], bob1["jws"]),
        expect("examples/owner-connection.keyed.json theirs.keys.seq", tk["seq"], tp["seq"]),
        expect("examples/owner-connection.keyed.json theirs.keys.root-kid", tk["root-kid"], kid_of(b64u_decode(tp["root"]))),
        expect("examples/owner-connection.keyed.json safety-number", conn["safety-number"], shown),
    ]):
        vok("examples/owner-connection.keyed.json: theirs.keys and the safety number agree with the vectors")


# --- 30 and 32: messages and Web Push --------------------------------------------------------------

URGENCY = ["hold", "digest", "interrupt"]  # lowest first
FILE_AAD = b"htidp file"
MOST_WRAPS = 32
INBOX_CAP = 1500000

# P-256 (SEC 2 section 2.4.2), here only for RFC 8291. Affine points; None is the point at infinity.
P256_P = 2**256 - 2**224 + 2**192 + 2**96 - 1
P256_A = P256_P - 3
P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
P256_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
          0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def p256_add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0] and (a[1] + b[1]) % P256_P == 0:
        return None
    if a == b:
        m = (3 * a[0] * a[0] + P256_A) * pow(2 * a[1], -1, P256_P)
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], -1, P256_P)
    x = (m * m - a[0] - b[0]) % P256_P
    return x, (m * (a[0] - x) - a[1]) % P256_P


def p256_mul(k: int, pt):
    out = None
    while k:
        if k & 1:
            out = p256_add(out, pt)
        pt, k = p256_add(pt, pt), k >> 1
    return out


def p256_point(raw: bytes):
    """An uncompressed point (X9.62), refused unless it is on the curve."""
    if len(raw) != 65 or raw[0] != 4:
        raise Refused("form", "not an uncompressed P-256 point")
    x, y = int.from_bytes(raw[1:33], "big"), int.from_bytes(raw[33:], "big")
    if x >= P256_P or y >= P256_P or (y * y - x * x * x - P256_A * x - P256_B) % P256_P:
        raise Refused("form", "not on P-256")
    return x, y


def p256_bytes(pt) -> bytes:
    return b"\x04" + pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big")


def p256_public(private: bytes) -> bytes:
    return p256_bytes(p256_mul(int.from_bytes(private, "big"), P256_G))


def p256_ecdh(private: bytes, public: bytes) -> bytes:
    return p256_mul(int.from_bytes(private, "big"), p256_point(public))[0].to_bytes(32, "big")


def webpush_keys(ecdh: bytes, auth: bytes, ua_public: bytes, as_public: bytes, salt: bytes) -> dict:
    """RFC 8291 section 3.4 and RFC 8188 section 2.2, step by step."""
    prk_key = hmac_sha256(auth, ecdh)
    key_info = b"WebPush: info\x00" + ua_public + as_public
    ikm = hmac_sha256(prk_key, key_info + b"\x01")
    prk = hmac_sha256(salt, ikm)
    cek_info, nonce_info = b"Content-Encoding: aes128gcm\x00", b"Content-Encoding: nonce\x00"
    return {"PRK_key": prk_key, "key_info": key_info, "IKM": ikm, "PRK": prk, "cek_info": cek_info,
            "nonce_info": nonce_info, "CEK": hmac_sha256(prk, cek_info + b"\x01")[:16],
            "NONCE": hmac_sha256(prk, nonce_info + b"\x01")[:12]}


def webpush_open(body: bytes, ua_private: bytes, auth: bytes) -> bytes:
    """What the browser does with one push (RFC 8188 section 2, one record)."""
    if len(body) < 21 or len(body) > 4096:
        raise Refused("form", "length")
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    if idlen != 65 or rs < 18:
        raise Refused("form", "header")
    as_public, ct = body[21:86], body[86:]
    if len(ct) > rs:
        raise Refused("form", "more than one record")
    ua_public = p256_public(ua_private)
    k = webpush_keys(p256_ecdh(ua_private, as_public), auth, ua_public, as_public, salt)
    padded = aes128gcm_open(k["CEK"], k["NONCE"], ct, b"")
    if padded is None:
        raise Refused("content")
    end = padded.rstrip(b"\x00")
    if not end.endswith(b"\x02"):
        raise Refused("form", "no last-record delimiter")
    return end[:-1]


def sealed_form_ok(s) -> bool:
    """The part of 23 section 6 a host can check without a key: the form, and at most 32 wraps."""
    try:
        if not (isinstance(s, dict) and s.get("type") == "sealed" and isinstance(s.get("head"), str)
                and isinstance(s.get("to"), list) and 1 <= len(s["to"]) <= MOST_WRAPS
                and len(b64u_decode(s.get("iv", ""))) == 12 and len(b64u_decode(s.get("ct", ""))) >= 16):
            return False
        for e in s["to"]:
            if not (isinstance(e, dict) and is_kid(e.get("kid")) and len(b64u_decode(e.get("enc", ""))) == 32
                    and len(b64u_decode(e.get("key", ""))) == 32):
                return False
        return len({e["kid"] for e in s["to"]}) == len(s["to"])
    except (ValueError, TypeError):
        return False


def inbox_answer(policy: dict, body, seen: list, my_devices: set) -> int:
    """30 section 5: the status the receiver's host gives a post to an inbox, in its order."""
    if not isinstance(body, dict):
        return 400
    if not (isinstance(body.get("id"), str) and MESSAGE_ID_RE.match(body["id"])):
        return 422
    kind, urgency = body.get("kind"), body.get("urgency")
    if kind not in policy["kinds"] + ["retract"]:
        return 422
    if urgency not in URGENCY or URGENCY.index(urgency) > URGENCY.index(policy["urgency"]):
        return 422
    if policy["keyed"]:
        if any(k in body for k in ("text", "fields", "retracts")) or not sealed_form_ok(body.get("sealed")):
            return 422
        if not {e["kid"] for e in body["sealed"]["to"]} & my_devices:
            return 422
        if (kind == "file") != ("file" in body):
            return 422
        if kind == "file":
            f = body["file"]
            try:
                if not (isinstance(f, dict) and len(b64u_decode(f.get("iv", ""))) == 12
                        and 16 <= len(b64u_decode(f.get("ct", ""))) <= MAX_FILE + 16):
                    return 422
            except (ValueError, TypeError):
                return 422
    else:
        if "sealed" in body or "file" in body or kind == "file":
            return 422
        if kind == "text" and not is_text(body.get("text"), 2000):
            return 422
        if "text" in body and not is_text(body["text"], 2000):
            return 422
        if kind == "request" and not (isinstance(body.get("fields"), list) and body["fields"]
                                      and all(x in CARD_FIELDS for x in body["fields"])):
            return 422
        if kind == "retract" and not (isinstance(body.get("retracts"), str) and MESSAGE_ID_RE.match(body["retracts"])):
            return 422
    for old in seen:
        if old["id"] == body["id"]:
            return 202 if old == body else 409
    return 202


def open_message(post: dict, kid: str, seal_private: bytes, root: str, held: str) -> dict:
    """30 section 6: what the reader's client does with a sealed message from its host."""
    got = open_sealed(post.get("sealed"), kid, seal_private, root, held, kind="message")
    p = got["payload"]
    if post.get("id") != p["id"]:
        raise Refused("id")
    if post.get("kind") != p["kind"]:
        raise Refused("kind")
    out = {"signer": got["signer"], "device": got["device"], "id": p["id"], "kind": p["kind"]}
    for k in ("text", "fields", "retracts"):
        if k in p:
            out[k] = p[k]
    if p["kind"] == "file":
        box = post.get("file")
        if not isinstance(box, dict):
            raise Refused("file")
        try:
            data = aes128gcm_open(b64u_decode(p["file"]["key"]), b64u_decode(box["iv"]), b64u_decode(box["ct"]), FILE_AAD)
        except (ValueError, KeyError):
            data = None
        import hashlib

        if data is None or len(data) != p["file"]["size"] or b64u_encode(hashlib.sha256(data).digest()) != p["file"]["sha256"]:
            raise Refused("file")
        out["file"] = {"name": p["file"]["name"], "size": len(data), "bytes": data.decode("utf-8")}
    return out


def message_size(caps: dict) -> dict:
    """30 section 7, counted member by member as in sign_size."""

    def b64u_len(n: int) -> int:
        return (4 * n + 2) // 3

    def string(n: int) -> int:
        return n + 2

    def obj(members: list[tuple[str, int]]) -> int:
        return 2 + sum(string(len(k)) + 1 + v for k, v in members) + len(members) - 1

    wrap = obj([("kid", string(50)), ("enc", string(43)), ("key", string(43))])
    sealed = obj([("type", string(6)), ("head", string(len(HEAD))), ("to", 2 + caps["wraps"] * (wrap + 1) - 1),
                  ("iv", string(16)), ("ct", string(b64u_len(MAX_JWS + 16)))])
    box = obj([("iv", string(16)), ("ct", string(b64u_len(caps["file"] + 16)))])
    body = obj([("id", string(64)), ("kind", string(4)), ("urgency", string(9)), ("sealed", sealed), ("file", box)])
    return {"sealed-at-the-caps": sealed, "file-at-the-caps": box, "inbox-at-the-caps": body,
            "page-of-sealed-at-the-caps": caps["page"] * sealed}


def check_vectors_3() -> None:
    """The vectors of 30 and 32."""

    def load(name: str):
        return json.loads((VECTORS / name).read_text(encoding="utf-8"))

    def expect(where: str, got, want) -> bool:
        if got != want:
            fail(where, f"got {str(got)[:160]!r}, want {str(want)[:160]!r}")
            return False
        return True

    m = load("message.json")
    held = m["held"]
    alice_devices = {d["kid"] for d in read_key_set(held["alice"])["devices"]}

    # Each payload, read on its own, and each post opened by each reader.
    for name, p in m["payloads"].items():
        try:
            read_message_members(p, lambda why: (_ for _ in ()).throw(Refused("payload", why)))
            vok(f"vectors/message.json payloads.{name}: the members of a {p['kind']} message")
        except Refused as exc:
            fail(f"vectors/message.json payloads.{name}", str(exc))
    for c in m["cases"]:
        where = f"vectors/message.json {c['name']}"
        try:
            got = open_message(m["posts"][c["post"]], c["kid"], bytes.fromhex(c["seal-private"]), c["root"], held["bob"])
        except Refused as exc:
            fail(where, f"refused: {exc}")
            continue
        if expect(where, got, c["outcome"]):
            vok(f"{where}: opened, verified, {got['kind']}")

    # The host's answer to each post, keyed with Alice's current devices.
    policy = {"keyed": True, "kinds": ["text", "file", "request"], "urgency": "interrupt"}
    for name, post in m["posts"].items():
        if expect(f"vectors/message.json posts.{name} at the inbox", inbox_answer(policy, post, [], alice_devices), 202):
            vok(f"vectors/message.json posts.{name}: 202 at the inbox")
    plain = {"keyed": False, "kinds": ["text", "request"], "urgency": "digest"}
    if expect("vectors/message.json plain", inbox_answer(plain, m["plain"], [], set()), 202):
        vok("vectors/message.json plain: 202 where neither side is keyed")

    r = load("message-refused.json")
    for c in r["host"]:
        where = f"vectors/message-refused.json host {c['name']}"
        pol = {k: c[k] for k in ("keyed", "kinds", "urgency")}
        if expect(where, inbox_answer(pol, c["body"], c.get("seen", []), alice_devices), c["status"]):
            vok(f"{where}: {c['status']}")
    for c in r["client"]:
        where = f"vectors/message-refused.json client {c['name']}"
        try:
            open_message(c["post"], c["kid"], bytes.fromhex(c["seal-private"]), c["root"], held[c.get("held", "bob")])
            fail(where, f"opened; want {c['reason']}")
        except Refused as exc:
            if expect(where, exc.reason, c["reason"]):
                vok(f"{where}: refused, {exc.reason}")

    # The signed inbox POST: its body is the text post, and it verifies with Bob's host key.
    s = m["signed-request"]
    where = "vectors/message.json signed-request"
    body = s["body"].encode("utf-8")
    lines = [('"@method"', "POST"), ('"@target-uri"', m["inbox"]), ('"content-digest"', content_digest(body))]
    params = "(" + " ".join(n for n, _ in lines) + f');created={s["created"]};keyid="{s["keyid"]}"'
    base = signature_base(lines, params)
    hosts = [h for h in read_key_set(held["bob"])["hosts"] if h["kid"] == s["keyid"] and "peer-requests" in h["may"]]
    sig = b64u_decode(s["signature-b64url"])
    if all([
        expect(where + " body", json.loads(body), m["posts"]["text"]),
        expect(where + " target", s["target-uri"], m["inbox"]),
        expect(where + " base", base, s["signature-base"]),
        expect(where + " a host key of Bob's with peer-requests", len(hosts), 1),
        expect(where + " verifies", bool(hosts) and ed25519_verifies(b64u_decode(hosts[0]["key"]), base.encode("ascii"), sig), True),
    ]):
        vok(f"{where}: base rebuilt, signed by Bob's host")

    # Size.
    size = m["size"]
    counted = message_size(size["caps"])
    if all([expect(f"vectors/message.json size {k}", v, size[k]) for k, v in counted.items()]
           + [expect("vectors/message.json size max-jws", size["max-jws"], MAX_JWS),
              expect("vectors/message.json the inbox cap holds the largest body",
                     counted["inbox-at-the-caps"] <= INBOX_CAP <= size["caps"]["d1-value"], True),
              expect("vectors/message.json caps", (size["caps"]["wraps"], size["caps"]["inbox"]), (MOST_WRAPS, INBOX_CAP))]):
        vok(f"vectors/message.json size: {counted['inbox-at-the-caps']} bytes at the caps, counted again")

    # RFC 8291, from its own text, with this file's P-256, HMAC and AES-GCM.
    p = load("push.json")
    rfc = {k: b64u_decode(v) for k, v in p["rfc8291"].items() if k not in ("source", "record-size")}
    k = webpush_keys(p256_ecdh(rfc["as_private"], rfc["ua_public"]), rfc["auth_secret"], rfc["ua_public"],
                     rfc["as_public"], rfc["salt"])
    header = rfc["salt"] + (4096).to_bytes(4, "big") + bytes([65]) + rfc["as_public"]
    ct = aes128gcm_seal(k["CEK"], k["NONCE"], rfc["plaintext"] + b"\x02", b"")
    checks = [
        expect("vectors/push.json rfc8291 as_public", p256_public(rfc["as_private"]), rfc["as_public"]),
        expect("vectors/push.json rfc8291 ua_public", p256_public(rfc["ua_private"]), rfc["ua_public"]),
        expect("vectors/push.json rfc8291 ecdh_secret", p256_ecdh(rfc["ua_private"], rfc["as_public"]), rfc["ecdh_secret"]),
        expect("vectors/push.json rfc8291 header", header, rfc["header"]),
        expect("vectors/push.json rfc8291 padded", rfc["plaintext"] + b"\x02", rfc["padded"]),
        expect("vectors/push.json rfc8291 ciphertext", ct, rfc["ciphertext"]),
        expect("vectors/push.json rfc8291 body", header + ct, rfc["body"]),
        expect("vectors/push.json rfc8291 opened", webpush_open(rfc["body"], rfc["ua_private"], rfc["auth_secret"]),
               rfc["plaintext"]),
    ] + [expect(f"vectors/push.json rfc8291 {name}", k[name], rfc[name])
         for name in ("PRK_key", "key_info", "IKM", "PRK", "cek_info", "nonce_info", "CEK", "NONCE")]
    if all(checks):
        vok(f"vectors/push.json rfc8291: every step of RFC 8291 appendix A, {len(rfc['body'])} bytes")

    for c in p["cases"]:
        where = f"vectors/push.json {c['name']}"
        try:
            got = webpush_open(b64u_decode(c["body"]), b64u_decode(c["ua-private"]), b64u_decode(c["auth"]))
        except Refused as exc:
            fail(where, f"refused: {exc}")
            continue
        notice = json.loads(got)
        if all([
            expect(where + " ua-public", p256_public(b64u_decode(c["ua-private"])), b64u_decode(c["ua-public"])),
            expect(where + " as-public", p256_public(b64u_decode(c["as-private"])), b64u_decode(c["as-public"])),
            expect(where + " plaintext", got.decode("utf-8"), c["plaintext"]),
            expect(where + " a notice and no more", sorted(notice), ["at", "connection", "seq", "type", "urgency"]),
            expect(where + " Urgency header", c["headers"]["Urgency"], {"interrupt": "high", "digest": "normal"}[notice["urgency"]]),
            expect(where + " salt", b64u_decode(c["body"])[:16], b64u_decode(c["salt"])),
        ]):
            vok(f"{where}: opened by the browser's keys, {len(b64u_decode(c['body']))} bytes")
    try:
        p256_point(b64u_decode(p["vapid-public"]))
        vok("vectors/push.json vapid-public: a P-256 point")
    except Refused as exc:
        fail("vectors/push.json vapid-public", str(exc))

    # The examples repeat the vectors where they show the same thing.
    def ex(name: str):
        return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))

    post = m["posts"]["text"]
    for name, want in [
        ("message.json", m["payloads"]["text"]),
        ("message.file.json", m["payloads"]["file"]),
        ("inbox_send.json", post),
        ("inbox_send.plain.json", m["plain"]),
        ("owner-messages_send.json", m["plain"]),
        ("notice.json", json.loads(p["cases"][0]["plaintext"])),
    ]:
        if expect(f"examples/{name}", ex(name), want):
            vok(f"examples/{name}: the same as the vectors")
    om = ex("owner-message.json")
    if all([
        expect("examples/owner-message.json sealed", om["sealed"], post["sealed"]),
        expect("examples/owner-message.json id", om["id"], post["id"]),
        expect("examples/owner-message.json kind", om["kind"], post["kind"]),
        expect("examples/owner-message.json urgency", om["urgency"], post["urgency"]),
        expect("examples/owner-messages.json first", ex("owner-messages.json")["messages"][0], om),
        expect("examples/owner-messages.json second sealed", ex("owner-messages.json")["messages"][1]["sealed"],
               m["posts"]["retract"]["sealed"]),
        expect("examples/owner-pushes.json vapid", ex("owner-pushes.json")["vapid"], p["vapid-public"]),
    ]):
        vok("examples/owner-message.json, owner-messages.json and owner-pushes.json: as the vectors")


# --- 40 and 41: calls, the data channel, replies ---------------------------------------------------

SDP_CAP = 8192
FRESH = 60
CHUNK = 16384
STEPS = {"offer": {"sdp", "media"}, "answer": {"sdp"}, "hangup": {"seconds"}, "decline": set(), "busy": set()}
M_LINE_KIND = {"audio": "audio", "video": "video", "application": "data"}
MOST_PROPERTIES, MOST_VALUES = 12, 10


def sha1(data: bytes) -> bytes:
    """FIPS 180-4 section 6.1, written out; only for the relay credential (40 section 9)."""
    mask = 0xFFFFFFFF

    def rol(x: int, n: int) -> int:
        return ((x << n) | (x >> (32 - n))) & mask

    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    data = data + b"\x80" + b"\x00" * ((55 - len(data)) % 64) + (8 * len(data)).to_bytes(8, "big")
    for i in range(0, len(data), 64):
        w = [int.from_bytes(data[i + 4 * j:i + 4 * j + 4], "big") for j in range(16)]
        for j in range(16, 80):
            w.append(rol(w[j - 3] ^ w[j - 8] ^ w[j - 14] ^ w[j - 16], 1))
        a, b, c, d, e = h
        for j in range(80):
            if j < 20:
                f, k = (b & c) | (~b & d), 0x5A827999
            elif j < 40:
                f, k = b ^ c ^ d, 0x6ED9EBA1
            elif j < 60:
                f, k = (b & c) | (b & d) | (c & d), 0x8F1BBCDC
            else:
                f, k = b ^ c ^ d, 0xCA62C1D6
            a, b, c, d, e = (rol(a, 5) + f + e + k + w[j]) & mask, a, rol(b, 30), c, d
        h = [(x + y) & mask for x, y in zip(h, (a, b, c, d, e))]
    return b"".join(x.to_bytes(4, "big") for x in h)


def hmac_sha1(key: bytes, data: bytes) -> bytes:
    """RFC 2104, on the sha1 above."""
    if len(key) > 64:
        key = sha1(key)
    key = key.ljust(64, b"\x00")
    return sha1(bytes(k ^ 0x5C for k in key) + sha1(bytes(k ^ 0x36 for k in key) + data))


def sdp_problem(sdp) -> str | None:
    """40 section 4: what is wrong with an SDP, or None."""
    if not isinstance(sdp, str) or not 1 <= len(sdp) <= SDP_CAP:
        return "length"
    if any(not (0x20 <= ord(ch) <= 0x7E or ch in "\r\n") or ch in '"\\' for ch in sdp):
        return "a character outside printable ASCII, CR and LF, or a quote or backslash"
    if not sdp.startswith("v=0\r\n") or not sdp.endswith("\r\n"):
        return "does not start with v=0, or does not end in CR LF"
    lines = sdp[:-2].split("\r\n")
    if any("\r" in line or "\n" in line for line in lines):
        return "a line not ended by CR LF"
    if not any(line.startswith("a=fingerprint:sha-256 ") for line in lines):
        return "no a=fingerprint:sha-256 line"
    return None


def sdp_media(sdp: str) -> set:
    """The kinds the m= lines name, as members of media (40 section 4)."""
    return {M_LINE_KIND.get(line[2:].split(" ")[0], line) for line in sdp.split("\r\n") if line.startswith("m=")}


def read_signal(p: dict) -> None:
    """40 section 10: refuse a signal `signal`."""

    def bad(why: str):
        raise Refused("signal", why)

    step = p.get("step")
    if step not in STEPS:
        bad("step")
    if not (isinstance(p.get("call"), str) and MESSAGE_ID_RE.match(p["call"])):
        bad("call")
    if not (isinstance(p.get("to"), list) and len(p["to"]) == 1):
        bad("to holds other than one root")
    for m in ("text", "file", "fields", "retracts"):
        if m in p:
            bad(f"{m} on a signal")
    for m in ("sdp", "media", "seconds"):
        if (m in p) != (m in STEPS[step]):
            bad(f"{m} on {step}" if m in p else f"{step} without {m}")
    if "sdp" in p and (why := sdp_problem(p["sdp"])):
        bad(f"sdp: {why}")
    if "media" in p:
        media = p["media"]
        if not (isinstance(media, list) and all(m in ("audio", "video", "data") for m in media)
                and len(set(media)) == len(media) and "data" in media):
            bad("media")
        if sdp_media(p["sdp"]) != set(media):
            bad(f"the m= lines name {sorted(sdp_media(p['sdp']))}, media {sorted(media)}")
    if "seconds" in p and not (isinstance(p["seconds"], int) and not isinstance(p["seconds"], bool)
                               and 0 <= p["seconds"] <= MAX_SEQ):
        bad("seconds")


def card_value_ok(name: str, v) -> bool:
    """11 sections 1, 3 and 4, as 41 section 5 narrows them."""
    if isinstance(v, str):
        return len(v) <= 1024
    if not (isinstance(v, dict) and isinstance(v.get("type"), list) and isinstance(v.get("properties"), dict)
            and isinstance(v.get("value", ""), str)):
        return False
    props = v["properties"]
    if v["type"] == ["h-adr"]:
        return name == "adr" and all(isinstance(x, list) and all(isinstance(s, str) and len(s) <= 1024 for s in x)
                                     for x in props.values())
    if v["type"] == ["h-x-labeled"]:
        label, value = props.get("label"), props.get("value")
        return (isinstance(label, list) and label and all(is_text(s, 40) for s in label)
                and isinstance(value, list) and len(value) == 1 and card_value_ok(name, value[0]))
    return False


def read_reply(p: dict, requests: dict) -> None:
    """41 section 5. requests: the id of each request this device's owner sent on the connection,
    and the fields it asked for."""
    props = p.get("properties")
    if not (isinstance(p.get("replies"), str) and MESSAGE_ID_RE.match(p["replies"]) and isinstance(props, dict)
            and 1 <= len(props) <= MOST_PROPERTIES
            and all(isinstance(vs, list) and 1 <= len(vs) <= MOST_VALUES and all(card_value_ok(n, v) for v in vs)
                    for n, vs in props.items())):
        raise Refused("form", "a reply of the wrong shape")
    if p["replies"] not in requests:
        raise Refused("reply", "replies names no request of ours")
    if not set(props) <= set(requests[p["replies"]]):
        raise Refused("reply", f"not asked: {sorted(set(props) - set(requests[p['replies']]))}")


def open_level4(post: dict, kid: str, seal_private: bytes, root: str, held: str, requests: dict | None = None) -> dict:
    """30 section 6, then 40 section 10 for a signal and 41 section 5 for a reply."""
    got = open_sealed(post.get("sealed"), kid, seal_private, root, held, kind="message")
    p = got["payload"]
    if post.get("id") != p["id"]:
        raise Refused("id")
    if post.get("kind") != p["kind"]:
        raise Refused("kind")
    if p["kind"] == "signal":
        read_signal(p)
    if p["kind"] == "reply":
        read_reply(p, requests or {})
    return got


def inbox_answer_4(policy: dict, body, seen: list, my_devices: set) -> int:
    """40 section 5: 30 section 5 with step 2 changed."""
    if isinstance(body, dict) and body.get("kind") in ("signal", "reply"):
        if not policy["keyed"]:
            return 422
        if body["kind"] == "reply":
            policy = policy | {"kinds": policy["kinds"] + ["reply"]}
    return inbox_answer(policy, body, seen, my_devices)


def what_the_device_does(step: str, signer_is_owner: bool, made_offer: bool, urgency: str, signed: str, now: str,
                         busy: bool) -> str:
    """40 sections 7, 8 and 10: the device's own judgement once a signal opens."""
    if step == "offer":
        if signer_is_owner:
            return "ignore"
        if busy:
            return "busy"
        if urgency != "interrupt" or abs(seconds(now) - seconds(signed)) > FRESH:
            return "missed"
        return "ring"
    if step == "hangup":
        return "ended"
    if made_offer:
        return "connect" if step == "answer" else "ended"
    return "stop-ringing" if signer_is_owner else "ignore"


def read_frames(frames: list, root: str, held: str, requests: dict) -> list:
    """41 sections 3 and 4: what a device does with each frame, in order."""
    import hashlib

    out, seen, pending = [], set(), None
    for frame in frames:
        if isinstance(frame, dict):  # a binary frame, carried in the vector as base64url
            chunk = b64u_decode(frame["binary"])
            if pending is None or len(chunk) > CHUNK:
                out.append({"refuse": "file"})
                pending = None
                continue
            pending["bytes"] += chunk
            f = pending["payload"]["file"]
            if len(pending["bytes"]) < f["size"]:
                continue
            good = (len(pending["bytes"]) == f["size"]
                    and b64u_encode(hashlib.sha256(pending["bytes"]).digest()) == f["sha256"])
            out.append({"show": pending["show"]} if good else {"refuse": "file"})
            if good:
                seen.add(pending["payload"]["id"])
            pending = None
            continue
        if not isinstance(frame, str) or len(frame.encode("utf-8")) > MAX_JWS or frame.count(".") != 2:
            out.append({"refuse": "form"})
            continue
        try:
            got = read_signed(frame, "message", held, opener_root=root, channel=True)
        except Refused as exc:
            out.append({"refuse": exc.reason})
            continue
        p = got["payload"]
        if p["kind"] not in ("text", "file", "request", "reply"):
            out.append({"ignore": "kind"})
            continue
        if p["id"] in seen:
            out.append({"ignore": "seen"})
            continue
        show = {"signer": got["signer"], "device": got["device"], "id": p["id"], "kind": p["kind"]}
        for k in ("text", "fields", "replies", "properties"):
            if k in p:
                show[k] = p[k]
        if p["kind"] == "file":
            if pending is not None:
                out.append({"refuse": "file"})
            show["file"] = {k: p["file"][k] for k in ("name", "size", "sha256")}
            pending = {"payload": p, "show": show, "bytes": b""}
            if p["file"]["size"] == 0:
                out.append({"show": show})
                seen.add(p["id"])
                pending = None
            continue
        if p["kind"] == "reply":
            try:
                read_reply(p, requests)
            except Refused as exc:
                out.append({"refuse": exc.reason})
                continue
        seen.add(p["id"])
        out.append({"show": show})
    return out


def check_vectors_4() -> None:
    """The vectors of 40 and 41."""
    import base64

    def load(name: str):
        return json.loads((VECTORS / name).read_text(encoding="utf-8"))

    def expect(where: str, got, want) -> bool:
        if got != want:
            fail(where, f"got {str(got)[:160]!r}, want {str(want)[:160]!r}")
            return False
        return True

    c = load("call.json")
    held = c["held"]
    root_of = {kid_of(b64u_decode(read_key_set(ks)["root"])): name for name, ks in held.items()}
    devices_of = {name: {d["kid"]: d["name"] for d in read_key_set(ks)["devices"]} for name, ks in held.items()}

    # Each signal payload on its own.
    for name, p in c["payloads"].items():
        if p["kind"] != "signal":
            continue
        try:
            read_signal(p)
            vok(f"vectors/call.json payloads.{name}: a {p['step']} signal, {len(p.get('sdp', ''))} characters of SDP")
        except Refused as exc:
            fail(f"vectors/call.json payloads.{name}", str(exc))

    # Each post at the inbox it went to, by a level 4 host: signal listed, keyed.
    policy = {"keyed": True, "kinds": ["text", "signal"], "urgency": "interrupt"}
    for name, post in c["posts"].items():
        mine = set(devices_of[c["posted-to"][name]])
        if expect(f"vectors/call.json posts.{name} at {c['posted-to'][name]}'s inbox",
                  inbox_answer_4(policy, post, [], mine), 202):
            vok(f"vectors/call.json posts.{name}: 202 at {c['posted-to'][name]}'s inbox")

    # Each case: open the post, then decide as the device would.
    def opened_by(post_name: str, kid: str, sk: bytes, root: str):
        name = root_of[c["payloads"][post_name]["signer"]]
        return open_level4(c["posts"][post_name], kid, sk, root, held[name])

    for case in c["cases"]:
        where = f"vectors/call.json {case['name']}"
        sk = bytes.fromhex(case["seal-private"])
        owner = root_of[case["root"]]
        try:
            got = open_level4(c["posts"][case["post"]], case["kid"], sk, case["root"], held[case["held"]])
        except Refused as exc:
            fail(where, f"refused: {exc}")
            continue
        p = got["payload"]
        mine = case["kid"] in devices_of[owner]
        signer_is_owner = got["signer"] == case["root"]
        # Did this device make the offer? Find the call's offer among the posts this device opens.
        made = False
        for other in c["posts"]:
            try:
                o = opened_by(other, case["kid"], sk, case["root"])
            except Refused:
                continue
            q = o["payload"]
            if q["kind"] == "signal" and q["step"] == "offer" and q["call"] == p["call"]:
                made = o["signer"] == case["root"] and o["device"] == devices_of[owner].get(case["kid"])
        does = what_the_device_does(p["step"], signer_is_owner, made, c["posts"][case["post"]]["urgency"], p["signed"],
                                    case["now"], case.get("busy", False))
        if all([
            expect(where + " a device of the owner", mine, True),
            expect(where + " payload", p, c["payloads"][case["post"]]),
            expect(where + " direction", "out" if signer_is_owner else "in", case["direction"]),
            expect(where + " made the offer", made, case.get("signed-offer", False)),
            expect(where + " outcome", does, case["outcome"]),
        ]):
            vok(f"{where}: {p['step']} opened by {devices_of[owner][case['kid']]}, {does}")

    for case in c["replies"]:
        where = f"vectors/call.json {case['name']}"
        try:
            got = open_level4(c["posts"][case["post"]], case["kid"], bytes.fromhex(case["seal-private"]), case["root"],
                              held[case["held"]], case["requests"])
        except Refused as exc:
            fail(where, f"refused: {exc}")
            continue
        p = got["payload"]
        if expect(where, {"replies": p["replies"], "properties": p["properties"]}, case["outcome"]):
            vok(f"{where}: opened, answers {p['replies']} with {sorted(p['properties'])}")

    # The reply answers the request of message.json, and the reply JWS is the reply payload.
    m = load("message.json")
    _, _, header, reply_payload = read_compact(c["jws"]["reply"], MAX_JWS)
    if all([
        expect("vectors/call.json payloads.request", c["payloads"]["request"], m["payloads"]["request"]),
        expect("vectors/call.json replies the request", c["payloads"]["reply"]["replies"], m["payloads"]["request"]["id"]),
        expect("vectors/call.json jws.reply payload", reply_payload, c["payloads"]["reply"]),
        expect("vectors/call.json jws.reply signed by a device of Alice",
               header["kid"] in devices_of[root_of[reply_payload["signer"]]], True),
    ]):
        vok("vectors/call.json reply: answers the request of message.json; the JWS holds the payload")

    # Refused: the host's answers, then the client's.
    r = load("call-refused.json")
    for case in r["host"]:
        where = f"vectors/call-refused.json host {case['name']}"
        body = case["body"]
        name = next((c["posted-to"][n] for n, post in c["posts"].items() if post.get("sealed") == body.get("sealed")),
                    "alice")
        pol = {k: case[k] for k in ("keyed", "kinds", "urgency")}
        if expect(where, inbox_answer_4(pol, body, case.get("seen", []), set(devices_of[name])), case["status"]):
            vok(f"{where}: {case['status']}")
    for case in r["client"]:
        where = f"vectors/call-refused.json client {case['name']}"
        try:
            open_level4(case["post"], case["kid"], bytes.fromhex(case["seal-private"]), case["root"],
                        held[case["held"]], case.get("requests"))
            fail(where, f"opened; want {case['reason']}")
        except Refused as exc:
            if expect(where, exc.reason, case["reason"]):
                vok(f"{where}: refused, {exc}")

    # Tries: decision 180's gaps (5 seconds, doubling) cut off at 60 seconds.
    t, gap, tries = 0, 5, [0]
    while t + gap <= FRESH:
        t, gap = t + gap, gap * 2
        tries.append(t)
    if expect("vectors/call.json tries", c["tries"], {"tries": tries, "stop": FRESH,
                                                      "then": {"delivery": "failed", "reason": "timeout"}}):
        vok(f"vectors/call.json tries: {tries}, then failed")

    # Size: counted member by member, as message_size does.
    def b64u_len(n: int) -> int:
        return (4 * n + 2) // 3

    def string(n: int) -> int:
        return n + 2

    def obj(members: list[tuple[str, int]]) -> int:
        return 2 + sum(string(len(k)) + 1 + v for k, v in members) + len(members) - 1

    header_b64 = b64u_len(len('{"alg":"EdDSA","kid":"sha256:') + 43 + 2)
    room = (MAX_JWS - header_b64 - 2 - b64u_len(64)) * 3 // 4
    media = 2 + sum(string(len(x)) for x in ("audio", "video", "data")) + 2
    without = obj([("type", string(7)), ("signer", string(50)), ("to", 2 + string(50)), ("id", string(64)),
                   ("kind", string(6)), ("signed", string(20)), ("call", string(64)), ("step", string(5)),
                   ("media", media), ("sdp", string(0))])
    lines = SDP_CAP // len("a=x\r\n")
    worst = SDP_CAP + 2 * lines  # JSON writes CR and LF as two characters each
    size = c["size"]
    if all([expect(f"vectors/call.json size {k}", size[k], v) for k, v in [
        ("header-b64", header_b64), ("payload-room", room), ("payload-without-sdp", without),
        ("sdp-room", room - without), ("sdp-cap", SDP_CAP), ("sdp-worst-escaped", worst)]]
           + [expect("vectors/call.json the worst SDP fits", worst <= room - without, True)]
           + [expect(f"vectors/call.json jws {n} within the cap",
                     len(c["posts"][n]["sealed"]["ct"]) > 0 and len(json.dumps(c["payloads"][n])) <= room, True)
              for n in c["payloads"] if n != "request"]):
        vok(f"vectors/call.json size: {room - without} bytes of room for an SDP, {worst} at worst")

    # Glare: the lower id as a string wins, though the bytes sort the other way.
    g = c["glare"]
    win = min(g["alice-call"], g["bob-call"])
    if all([
        expect("vectors/call.json glare winner", g["winner"], win),
        expect("vectors/call.json glare loser", g["loser"], max(g["alice-call"], g["bob-call"])),
        expect("vectors/call.json glare ids", all(MESSAGE_ID_RE.match(x) for x in (g["alice-call"], g["bob-call"])), True),
        expect("vectors/call.json glare bytes sort the other way",
               b64u_decode(g["winner"]) > b64u_decode(g["loser"]), True),
    ]):
        vok(f"vectors/call.json glare: {win} wins")

    # The relay credential, by this file's own SHA-1 and HMAC, checked first against FIPS and RFC 2202.
    tu = c["turn"]
    known = [
        expect("SHA-1 of abc (FIPS 180 example)", sha1(b"abc").hex(), "a9993e364706816aba3e25717850c26c9cd0d89d"),
        expect("HMAC-SHA1 RFC 2202 case 1", hmac_sha1(b"\x0b" * 20, b"Hi There").hex(),
               "b617318655057264e28bc0b6fb378c8ef146be00"),
        expect("HMAC-SHA1 RFC 2202 case 2", hmac_sha1(b"Jefe", b"what do ya want for nothing?").hex(),
               "effcdf6ae5eb2fa2d27416d5f184df9c259a7c79"),
    ]
    if all(known):
        vok("SHA-1 and HMAC-SHA1: FIPS 180's abc and RFC 2202 cases 1 and 2")
    until = seconds(tu["now"]) + tu["ttl"]
    username = f"{until}:{tu['id']}"
    credential = base64.b64encode(hmac_sha1(tu["secret"].encode("utf-8"), username.encode("ascii"))).decode("ascii")
    from datetime import datetime, timezone

    expires = datetime.fromtimestamp(until, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    relays = [s for s in tu["ice-servers"] if "username" in s]
    if all([
        expect("vectors/turn now-unix", tu["now-unix"], seconds(tu["now"])),
        expect("vectors/turn ttl", tu["ttl"], 86400),
        expect("vectors/turn id", bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tu["id"])), True),
        expect("vectors/turn username", tu["username"], username),
        expect("vectors/turn credential", tu["credential"], credential),
        expect("vectors/turn expires", tu["expires"], expires),
        expect("vectors/turn relays carry it", [(s["username"], s["credential"]) for s in relays],
               [(username, credential)] * len(relays)),
        expect("vectors/turn urls", all(u.split(":", 1)[0] in ("stun", "turn", "turns")
                                        for s in tu["ice-servers"] for u in s["urls"]), True),
    ]):
        vok(f"vectors/call.json turn: {username}, {credential}")

    # The data channel.
    d = load("data.json")
    dheld = d["held"]
    if all([
        expect("vectors/data.json label", d["label"], "htidp"),
        expect("vectors/data.json caps", d["caps"], {"frame": MAX_JWS, "chunk": CHUNK, "file": MAX_CHANNEL_FILE}),
    ]):
        vok("vectors/data.json: label htidp; frames of 16,382 and 16,384 bytes; files to 64 MiB")
    for case in d["cases"]:
        where = f"vectors/data.json {case['name']}"
        try:
            got = read_frames(case["frames"], case["root"], dheld[case["held"]], case.get("requests", {}))
        except Exception as exc:
            fail(where, f"{type(exc).__name__}: {exc}")
            continue
        if expect(where, got, case["outcome"]):
            vok(f"{where}: {len(case['frames'])} frames, {', '.join(next(iter(e)) for e in got)}")
    by = {case["name"]: case for case in d["cases"]}
    chunks = b"".join(b64u_decode(f["binary"]) for f in by["file"]["frames"][1:])
    if all([
        expect("vectors/data.json file-bytes", chunks, b64u_decode(d["file-bytes"])),
        expect("vectors/data.json chunks", [len(b64u_decode(f["binary"])) for f in by["file"]["frames"][1:]],
               [CHUNK] * (len(chunks) // CHUNK) + ([len(chunks) % CHUNK] if len(chunks) % CHUNK else [])),
        expect("vectors/data.json reply is the inbox reply's JWS", by["reply"]["frames"][0], c["jws"]["reply"]),
        expect("vectors/data.json at-the-cap", len(by["at-the-cap"]["frames"][0].encode("utf-8")), MAX_JWS),
        expect("vectors/data.json too-long", len(by["too-long"]["frames"][0].encode("utf-8")), MAX_JWS + 1),
        expect("vectors/data.json too-long is a JWS", by["too-long"]["frames"][0].count("."), 2),
    ]):
        vok(f"vectors/data.json: a file of {len(chunks)} bytes in {len(by['file']['frames']) - 1} chunks; "
            "the reply frame is the inbox reply")

    # Every text frame's payload against schemas/channel-message.json. A file header with a key
    # is the one it refuses; message.json, the inbox's schema, refuses the keyless header instead.
    schemas, registry = load_schemas()

    def passes(schema: str, instance) -> bool:
        return Draft202012Validator(schemas[schema], registry=registry).is_valid(instance)

    def payload_of(frame: str) -> dict:
        return json.loads(b64u_decode(frame.split(".")[1]))

    texts = [(case["name"], i, payload_of(f)) for case in d["cases"]
             for i, f in enumerate(case["frames"]) if isinstance(f, str)]
    keyed_header = payload_of(by["file-with-key"]["frames"][0])
    keyless_header = payload_of(by["file"]["frames"][0])
    if all([
        *[expect(f"vectors/data.json {name} frame {i} -> schemas/channel-message.json",
                 passes("channel-message", p), (name, i) != ("file-with-key", 0)) for name, i, p in texts],
        expect("vectors/data.json file-with-key header -> schemas/message.json", passes("message", keyed_header), True),
        expect("vectors/data.json file header -> schemas/message.json", passes("message", keyless_header), False),
        expect("examples/channel-message.file.json", json.loads((EXAMPLES / "channel-message.file.json").read_text(encoding="utf-8")), keyless_header),
    ]):
        vok(f"vectors/data.json: {len(texts)} text frames against schemas/channel-message.json; "
            "a keyed file passes only message.json, a keyless one only channel-message.json")

    # The examples repeat the vectors.
    def ex(name: str):
        return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))

    ice = ex("owner-ice-servers.json")
    notice = ex("notice.call.json")
    if all([
        expect("examples/message.signal.json", ex("message.signal.json"), c["payloads"]["offer"]),
        expect("examples/message.reply.json", ex("message.reply.json"), c["payloads"]["reply"]),
        expect("examples/owner-ice-servers.json ice-servers", ice["ice-servers"], tu["ice-servers"]),
        expect("examples/owner-ice-servers.json expires", ice["expires"], tu["expires"]),
        expect("examples/notice.call.json", (notice["kind"], notice["urgency"]),
               (c["posts"]["offer"]["kind"], c["posts"]["offer"]["urgency"])),
    ]):
        vok("examples/message.signal.json, message.reply.json, owner-ice-servers.json and notice.call.json: as the vectors")


def main() -> int:
    schemas, registry = load_schemas()
    used: set[str] = set()

    examples = sorted(p for p in EXAMPLES.iterdir() if p.is_file())
    for path in examples:
        where = f"examples/{path.name}"
        if path.suffix not in (".json", ".html", ".vcf"):
            fail(where, "examples are .json, .html or .vcf files")
            continue
        name = path.name.split(".", 1)[0]
        schema = schemas.get(name)
        if schema is None:
            fail(where, f"no schema schemas/{name}.json")
            continue
        used.add(name)

        if path.suffix == ".json":
            try:
                instance = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                fail(where, f"not JSON: {exc}")
                continue
            if validate(where, instance, schema, registry):
                ok(f"{where} -> schemas/{name}.json")
            continue

        twin = path.with_suffix(".json")
        if not twin.exists():
            fail(where, f"no JSON example examples/{twin.name} to compare with")
            continue
        try:
            data = json.loads(twin.read_text(encoding="utf-8"))
        except ValueError as exc:
            fail(where, f"examples/{twin.name} is not JSON: {exc}")
            continue

        if path.suffix == ".vcf":
            if check_vcf(where, path.read_bytes(), data):
                ok(f"{where} agrees with the card of examples/{twin.name} (11 section 7)")
            continue

        try:
            html = read_html(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            fail(where, str(exc))
            continue
        valid = validate(where, without_current(html), schema, registry)
        same = compare(where, html, data)
        if valid and same:
            ok(f"{where} -> schemas/{name}.json, agrees with examples/{twin.name}")

    for name in sorted(set(schemas) - used):
        fail(f"schemas/{name}.json", "no example")

    for run in (check_vectors, check_vectors_2, check_vectors_3, check_vectors_4):
        try:
            run()
        except Exception as exc:  # a vector or example file that cannot be read at all
            fail("vectors", f"{type(exc).__name__}: {exc}")

    print()
    if failures:
        print(f"{len(failures)} failed, {passed} passed")
        return 1
    print(f"{passed} passed: {len(examples)} examples, {len(schemas)} schemas, {vector_checks} vector checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
