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
   the HTML by the rules of 00-principles.md and must hold the same type, members and card as
   the JSON, every link the JSON has, and the same actions. A form may leave out fields that
   are not required. What is read out must also pass the schema.

The HTML reader here covers what the HTML examples use: string members, a card, links and
actions. It does not read nested objects or lists.

Exit status is 0 when everything passes and 1 otherwise.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import urljoin

import mf2py
from bs4 import BeautifulSoup
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

HERE = Path(__file__).resolve().parent
SCHEMAS = HERE / "schemas"
EXAMPLES = HERE / "examples"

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


def member_value(el) -> str:
    """The value of a scalar member element."""
    if el.name == "time" and el.has_attr("datetime"):
        return el["datetime"].strip()
    if el.name == "data" and el.has_attr("value"):
        return el["value"].strip()
    return " ".join(el.get_text().split())


def field_of(control) -> dict:
    """The field declaration a form control stands for."""
    kind = (control.get("type") or "text").lower()
    if control.has_attr("data-field-type"):
        field = {"type": control["data-field-type"]}
    elif control.name == "input" and kind == "url":
        field = {"type": "url"}
    elif control.name == "input" and kind == "number":
        field = {"type": "integer"}
    elif control.name == "input" and kind == "checkbox":
        field = {"type": "boolean"}
    else:
        field = {"type": "text"}
    if control.has_attr("required"):
        field["required"] = True
    limit = control.get("max") if field["type"] == "integer" else control.get("maxlength")
    if limit is not None:
        field["max"] = int(limit)
    return field


def read_html(text: str) -> dict:
    """Read the root resource out of an HTML page."""
    soup = BeautifulSoup(text, "html.parser")
    root = soup.find(attrs={"data-type": True})
    if root is None:
        raise ValueError("no element with data-type")
    resource: dict = {"type": root["data-type"]}

    links: dict[str, dict] = {}
    for el in soup.find_all(["a", "link"], rel=True, href=True):
        for name in el["rel"]:
            links.setdefault(name, {"href": el["href"]})
    base = links.get("self", {}).get("href", "")
    for link in links.values():
        link["href"] = urljoin(base, link["href"])
    resource["links"] = links

    for el in root.find_all(attrs={"data-member": True}):
        name = el["data-member"]
        if "h-card" in (el.get("class") or []):
            items = mf2py.parse(doc=str(el), url=base or None)["items"]
            resource[name] = items[0]
        else:
            resource[name] = member_value(el)

    actions: dict[str, dict] = {}
    for form in soup.find_all("form", attrs={"data-action": True}):
        if (form.get("method") or "").lower() != "post":
            raise ValueError(f"form {form['data-action']} is not method=post")
        fields: dict[str, dict] = {}
        for control in form.find_all(["input", "textarea", "select"]):
            if not control.get("name") or (control.get("type") or "").lower() in ("hidden", "submit"):
                continue
            fields[control["name"]] = field_of(control)
        actions[form["data-action"]] = {"href": urljoin(base, form.get("action", "")), "fields": fields}
    resource["actions"] = actions
    return resource


def compare(where: str, html: dict, data: dict) -> bool:
    """Say where the HTML form and the JSON form of one resource disagree."""
    good = True

    def differ(why: str) -> None:
        nonlocal good
        good = False
        fail(where, why)

    members = lambda d: {k: v for k, v in d.items() if k not in ("links", "actions")}
    hm, jm = members(html), members(data)
    for name in sorted(set(hm) | set(jm)):
        if hm.get(name) != jm.get(name):
            differ(f"member {name}: HTML has {json.dumps(hm.get(name))}, JSON has {json.dumps(jm.get(name))}")
    for name, link in data.get("links", {}).items():
        if html["links"].get(name) != link:
            differ(f"link {name}: HTML has {html['links'].get(name)}, JSON has {link}")
    ha, ja = html["actions"], data.get("actions", {})
    for name in sorted(set(ha) | set(ja)):
        if name not in ha or name not in ja:
            differ(f"action {name}: only in {'HTML' if name in ha else 'JSON'}")
            continue
        if ha[name]["href"] != ja[name]["href"]:
            differ(f"action {name}: href differs")
        hf, jf = ha[name]["fields"], ja[name]["fields"]
        for field in sorted(set(hf) | set(jf)):
            if field not in jf:
                differ(f"action {name}: field {field} only in HTML")
            elif field not in hf:
                if jf[field].get("required"):
                    differ(f"action {name}: required field {field} missing from the form")
            elif hf[field] != jf[field]:
                differ(f"action {name}: field {field}: HTML has {hf[field]}, JSON has {jf[field]}")
    return good


def main() -> int:
    schemas, registry = load_schemas()
    used: set[str] = set()

    examples = sorted(p for p in EXAMPLES.iterdir() if p.is_file())
    for path in examples:
        where = f"examples/{path.name}"
        if path.suffix not in (".json", ".html"):
            fail(where, "examples are .json or .html files")
            continue
        name = path.name.split(".", 1)[0]
        schema = schemas.get(name)
        if schema is None:
            fail(where, f"no schema schemas/{name}.json")
            continue
        used.add(name)
        text = path.read_text(encoding="utf-8")

        if path.suffix == ".json":
            try:
                instance = json.loads(text)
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
            html = read_html(text)
            data = json.loads(twin.read_text(encoding="utf-8"))
        except ValueError as exc:
            fail(where, str(exc))
            continue
        valid = validate(where, html, schema, registry)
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
