"""HTML pages, drawn from the JSON form of each resource (00, section 4).

Each page template receives the resource's JSON object as `r`. Forms are drawn from the
action's own field declarations, so a form cannot say something the JSON does not.
"""

from __future__ import annotations

import time
from pathlib import Path

import jinja2
from markupsafe import Markup, escape

from . import cards

TEMPLATES = Path(__file__).parent / "templates"

# A label for each field name, when the page does not give its own.
LABELS = {
    "side": "Your side", "name": "Name", "note": "Note", "tel": "Phone", "email": "Email",
    "card": "Card (JSON)", "keys": "Keys (JSON)", "property": "Property", "value": "Value", "label": "Label",
    "street-address": "Street", "locality": "City", "region": "State or region",
    "postal-code": "Postal code", "country-name": "Country", "entries": "Entries", "view": "View",
    "uses": "Uses", "expires": "Open for (seconds)", "review": "Review each connection before it is active",
    "invite": "Invite URL", "also": "Also show", "except": "Never show", "petname": "Your name for them",
    "data": "Export (JSON)", "jws": "Key set", "new-root": "New root", "verified": "Verified",
    "root-kid": "Root", "chain": "Chain", "views": "Shown in",
    # level 3
    "use-view": "Use the view's policy", "may-send": "May send", "kinds": "Kinds", "urgency": "At most",
    "kind": "Kind", "text": "Text", "file": "File", "file-name": "File name", "file-type": "File type",
    "sealed": "Sealed", "retracts": "Message to take back", "fields": "Fields asked for",
    "id": "Id", "on": "On", "renew": "New address", "message": "Message", "endpoint": "Endpoint",
    "p256dh": "Public key", "auth": "Auth secret", "digest-times": "Digest times", "zone": "Time zone",
}
TEXTAREAS = {"note", "card", "keys", "data", "jws", "chain"}
INPUT_TYPES = {"tel": "tel", "email": "email"}


def member(name: str, value, tag: str = "span") -> Markup:
    """A scalar member (00, section 4, rule 3). Text whose white space the reader would squash
    goes in a data element's value."""
    if isinstance(value, bool):
        value = "true" if value else "false"
    value = "" if value is None else str(value)
    if cards.squash(value) != value:
        return Markup('<data data-member="{}" value="{}">{}</data>').format(name, value, cards.squash(value))
    return Markup('<{0} data-member="{1}">{2}</{0}>').format(Markup(tag), name, value)


def when(name: str, stamp: str) -> Markup:
    """A time member: the datetime attribute is the value; the text is for people."""
    shown = stamp
    try:
        shown = time.strftime("%-d %B %Y, %H:%M UTC", time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        pass
    return Markup('<time data-member="{}" datetime="{}">{}</time>').format(name, stamp, shown)


def option_member(name: str, value: str, options: list[dict]) -> Markup:
    """An id member shown with the label of the option it names."""
    label = next((o["label"] for o in options if o["value"] == value), value)
    return Markup('<data data-member="{}" value="{}">{}</data>').format(name, value, label)


def form(name: str, action: dict, button: str, current: dict | None = None, values: dict | None = None,
         labels: dict | None = None, omit: tuple = (), hints: dict | None = None, legend: dict | None = None) -> Markup:
    """One action as a form (00, section 4, rules 9 and 10).

    current: the value of each field with options, ticked or selected.
    values: what text inputs start with (the reader ignores it).
    omit: fields left out of the page (only fields that are not required).
    hints: per field, extra attributes such as autocomplete.
    legend: per field, a fieldset of its own around these fields: {legend: [names]}.
    """
    current = current or {}
    values = values or {}
    labels = {**LABELS, **(labels or {})}
    hints = hints or {}
    fields = {k: v for k, v in action["fields"].items() if k not in omit}
    grouped = {n: lg for lg, names in (legend or {}).items() for n in names}
    out = [Markup('<form method="post" action="{}" data-action="{}">').format(action["href"], name)]
    for fname, f in fields.items():
        if f["type"] == "list":
            out.append(Markup('  <input type="hidden" name="_lists" value="{}">').format(fname))
    open_group = None
    for fname, f in fields.items():
        group = grouped.get(fname)
        if group != open_group:
            if open_group:
                out.append(Markup("  </fieldset>"))
            if group:
                out.append(Markup("  <fieldset>\n    <legend>{}</legend>").format(group))
            open_group = group
        out.append(_control(fname, f, labels[fname] if fname in labels else fname, current.get(fname),
                            values.get(fname), hints.get(fname, {})))
    if open_group:
        out.append(Markup("  </fieldset>"))
    out.append(Markup("  <p><button>{}</button></p>\n</form>").format(button))
    return Markup("\n").join(out)


def _attrs(f: dict, extra: dict) -> Markup:
    bits = []
    if f.get("required"):
        bits.append(Markup(" required"))
    if "max" in f:
        attr = "max" if f["type"] == "integer" else "maxlength"
        bits.append(Markup(' {}="{}"').format(Markup(attr), f["max"]))
    for k, v in extra.items():
        bits.append(Markup(' {}="{}"').format(Markup(k), v))
    return Markup("").join(bits)


def _esc(x) -> str:
    return str(escape(x))


def _control(name: str, f: dict, label: str, current, value, extra: dict) -> Markup:
    kind = f["type"]
    # Options are written with escape() and plain strings, not Markup.format: a connections
    # list draws every entry twice per row, and Markup.format (a pure-Python formatter) was
    # most of the time of that page. The output is the same text.
    if kind == "list":
        picked = set(current or [])
        n = _esc(name)
        rows = "\n".join(
            f'    <p><label><input type="checkbox" name="{n}" value="{_esc(o["value"])}"'
            f'{" checked" if o["value"] in picked else ""}> {_esc(o["label"])}</label></p>'
            for o in f["options"])
        return Markup(f"  <fieldset>\n    <legend>{_esc(label)}</legend>\n{rows}\n  </fieldset>")
    if "options" in f:
        rows = []
        if not f.get("required") and current is None:
            rows.append('      <option value=""></option>')
        for o in f["options"]:
            sel = " selected" if o["value"] == current else ""
            rows.append(f'      <option value="{_esc(o["value"])}"{sel}>{_esc(o["label"])}</option>')
        req = " required" if f.get("required") else ""
        joined = "\n".join(rows)
        return Markup(f'  <p><label>{_esc(label)}\n    <select name="{_esc(name)}"{req}>\n{joined}\n    </select></label></p>')
    if kind == "boolean":
        checked = Markup(" checked") if value else Markup("")
        return Markup('  <p><label><input type="checkbox" name="{}" value="true"{}> {}</label></p>').format(
            name, checked, label)
    if kind == "json" or name in TEXTAREAS:
        typed = Markup(' data-field-type="json"') if kind == "json" else Markup("")
        return Markup('  <p><label>{} <textarea name="{}"{}{}>{}</textarea></label></p>').format(
            label, name, typed, _attrs(f, extra), value or "")
    input_type = {"url": "url", "integer": "number"}.get(kind) or INPUT_TYPES.get(name)
    type_attr = Markup(' type="{}"').format(input_type) if input_type else Markup("")
    val = Markup(' value="{}"').format(value) if value else Markup("")
    return Markup('  <p><label>{} <input name="{}"{}{}{}></label></p>').format(
        label, name, type_attr, _attrs(f, extra), val)


def json_member(name: str, value, depth: int = 0) -> Markup:
    """Any JSON member by rules 3 to 5: an object holds its members, a list is one element per
    item. Used for a sealed payload, which a page shows but cannot open."""
    pad = Markup("  " * depth)
    if isinstance(value, dict):
        inner = Markup("\n").join(json_member(k, v, depth + 1) for k, v in value.items())
        return Markup('{}<div data-member="{}">\n{}\n{}</div>').format(pad, name, inner, pad)
    if isinstance(value, list):
        return Markup("\n").join(json_member(name, v, depth) for v in value)
    return pad + Markup("<p>") + member(name, value, "code") + Markup("</p>")


def adr(name: str, value: dict) -> Markup:
    """An address entry's value: an object member of its parts (rule 4)."""
    def part(p):
        return Markup('<span data-member="{}">{}</span>').format(p, value[p]) if value.get(p) else Markup("")
    line2 = Markup(" ").join(x for x in [Markup(", ").join(x for x in [part("locality"), part("region")] if x),
                                         part("postal-code")] if x)
    lines = [x for x in [part("street-address"), line2, part("country-name")] if x]
    return Markup('<address data-member="{}">\n      {}\n    </address>').format(
        name, Markup("<br>\n      ").join(lines))


class Pages:
    def __init__(self):
        self.env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), autoescape=True,
                                      trim_blocks=True, lstrip_blocks=True)
        self.env.globals.update(member=member, when=when, form=form, card=cards.render_card, adr=adr,
                                option_member=option_member, entry_label=cards.entry_option_label,
                                json_member=json_member)

    def page(self, template: str, **context) -> str:
        return self.env.get_template(template).render(**context)
