# step 1b: spec patch before any host is built

Three changes to `spec/`, found when checking step 1. Keep `uv run --script spec/check.py`
passing; record each change in `spec/decisions.md` (2026-11-29), and amend any earlier
decision there that it overrides rather than leaving two that disagree.

## 1. Lists as clicks, not typed ids

The user's rule: every feature works by clicking around a web page with no script. Today a
view's `entries` and a connection's `also`/`except` are `json` fields holding entry ids, so a
bare page makes the owner type ids. Fix:

- `00-principles.md`: add a field type `list` (of text tokens). In JSON it is an array of
  strings. In a form it is the same name repeated (`entries=e1&entries=e3`); none present
  means the empty list. An action field of type `list` MAY carry `options`: an array of
  `{value, label}`; the HTML form shows them as checkboxes named by the field, labelled by
  `label`, ticked when currently in the list. Because "none ticked" and "field left off the
  form" look the same, a form that carries a `list` field MUST also carry a hidden input
  `_lists=<field name>` naming it; a list named in `_lists` and absent is the empty list, a
  list neither named nor present is unchanged. JSON bodies need no `_lists`.
- Use `list` with `options` for view `create`/`update` `entries`, connection `share` `also`
  and `except`, and anywhere else a set of ids is chosen. `share`'s `view` becomes a choice:
  add `options` to text fields too, shown as a `<select>` (or radios).
- Update schemas, names.md and examples.

## 2. Stop showing the peer's secret URL

A side's `links.peer` lets whoever holds one secret URL learn the other. Both uses of it
(the step 5 check and the `moved` check) only test equality. Replace `links.peer` on a side
with a member `peer` holding `sha256:` + base64url (no padding) of the SHA-256 of the exact
peer URL string. The checks compare digests. The `moved` check compares against the digests
of every URL the receiver's side has had. HTML: `<data data-member="peer" value="...">`.
Update 10-connect (every mention), 12-owner where relevant, names, schemas, examples, the
security section (what a leaked side URL now exposes), decisions.md, and README.md if it
mentions this. The owner interface (owner to own host) may still show both URLs.

## 3. HTML examples for the owner interface, and a checker that reads them

- Add HTML examples, each with its JSON twin agreeing: `owner-card.html`, `owner-view.html`
  (with the `entries` checkboxes), `owner-connection.html` (with `share`, `rename`, `end`).
  These pages will be copied by three hosts: make them clean, honest markup a person could
  use (labels, legends, a heading), still no script.
- Teach `check.py`'s HTML reader the nested-object and list rules in 00 section 4, `list`
  fields with options, `_lists`, and `<select>`. Prove the reader with one deliberately
  broken twin in the scratchpad, as before.
- Add `spec/examples/connection.active.vcf` and have `check.py` parse it (a vCard 4 parser
  from PyPI, or a small strict reader) and compare it with the JSON card by the mapping
  table in 11-card.

Do not touch anything outside `spec/` and `README.md`. Do not commit. Report: files changed,
check output, each change to decisions.md, and anything you think is wrong in this brief.
