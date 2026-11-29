# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "jsonschema>=4.18",
#     "referencing",
#     "beautifulsoup4",
#     "mf2py>=2.0",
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

# What a page does not show, from names.md, "Member types a page does not show".
INTEGERS = {"uses-left", "status", "peer-status"}
BOOLEANS = {"review", "one-sided"}
LISTS_ALWAYS = {
    "owner-card": {"entries"},
    "owner-view": {"entries"},
    "owner-view-summary": {"entries"},
    "owner-views": {"views"},
    "owner-invites": {"invites"},
    "owner-connections": {"connections"},
    "owner-connection": {"also", "except"},
    "export": {"entries", "views", "connections"},
}
LISTS_MAYBE = {
    "owner-connection": {"was"},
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


def read_members(scope: Tag, rtype: str | None, base: str, top: bool) -> dict:
    """Read the members in one scope: a resource (top=True) or an object member."""
    always = LISTS_ALWAYS.get(rtype, set()) if top else set()
    lists = always | (LISTS_MAYBE.get(rtype, set()) if top else set())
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
        return read_members(el, rtype, base, top=False)  # rule 4: an object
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

    print()
    if failures:
        print(f"{len(failures)} failed, {passed} passed")
        return 1
    print(f"{passed} passed: {len(examples)} examples, {len(schemas)} schemas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
