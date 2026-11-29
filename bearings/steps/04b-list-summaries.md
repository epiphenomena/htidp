# step 4b: lists carry summaries, not whole resources

Found in step 4: every item in the owner's connections list carries the connection's full
actions, including `share` with one option per card entry. The list grows as connections x
entries: at 200 connections and 100 entries it is 4.4 MB of HTML and 2.3 MB of JSON. Fix it in
the spec before two more hosts copy it.

## The rule (decided 2026-11-29)

An owner list holds **summaries**. A summary is what a list screen needs and a `self` link to
the full item; it carries no actions. The full item, fetched at its own URL, carries the
actions and their options. This keeps the hypermedia rule (an action appears where it can be
used) and bounds a list by its length alone.

- `owner-connections` items: `id`, `state`, `one-sided`, `petname?`, `theirs` cut to `name`,
  `state`, and `summary` (one line the host makes from their card, at most 120 code points:
  for example org and first tel), `photo?` (their photo URL if any), `fetched`, and `links.self`.
- Apply the same rule to every other owner list that carries per-item actions (invites,
  views, card entries): check each, and change it only where an item's actions or options
  grow with something other than the item itself. Say which you changed and which you left.
- The list's ETag changes when any summary changes, so polling still sees changes.
- No paging at level 1; add a line to `spec/decisions.md` saying why (summaries bound the
  size; paging can be added as a link later without breaking anyone, by must-ignore).

## Work

1. Spec: 12-owner, names, schemas, examples (JSON and HTML twins), decisions.md (39 on).
   `uv run --script spec/check.py` passes.
2. Python host: lists give summaries. Host tests pass (`cd hosts/python && uv run pytest`).
3. Suite: tests that used list items' actions follow `self` first. Add a test that a list
   item carries no actions. `cd suite && uv run pytest` passes (about 5 minutes; run it in
   the background and wait, do not poll).
4. Client: the contacts list renders from summaries; the contact screen fetches the full
   item. `uv run --script client/tests/flow.py` passes.
5. Show the size: the connections list at 200 connections and 100 entries, before and after,
   in bytes for both forms.

Touch only `spec/`, `hosts/python/`, `suite/`, `client/`. Do not commit. Report: files, each
spec change, test counts for all four checks, the before and after sizes, and anything left thin.
