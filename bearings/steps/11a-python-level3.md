# step 11a: level 3 on the Python host, and the level 3 suite

Step 11 is split by host, as step 8 was: 11a Python and the suite, 11b Workers, 11c Go.

Read first: `spec/30-messages.md`, `31-contact-form.md`, `32-delivery.md`, `12-owner.md` (§2,
§3, §5, §7, §11, §12), `10-connect.md` §4.2 and §9, `20-keys.md` §9, `names.md`,
`spec/vectors/README.md` (the level 3 table) and decisions 132 to 172; then `hosts/python/` and
`suite/` as they are. The spec is the authority. Where it is wrong or silent, fix it in
`spec/` (a numbered decision from 173, check.py still passing) and say so.

## What the host does

The host never reads a sealed message; it checks only what 30 lets it check.

1. **Policy** (30 §3, 12 §5 and §7): the view's policy and the connection's (`view` or `own`,
   `use-view`); defaults of decision 137; a policy change posts `changed` (138).
2. **Peer inbox** (30 §4, §5): the `inbox` link on a side only while `may-send`; its GET (signed
   200 when keyed, 140) with the `send` action offering only allowed kinds and urgencies; POST
   with the 422 order of 143, 202, idempotent ids and 409 (142), size caps (148), 401 for an
   unsigned post when both sides are keyed (20 §9.3), 404 when not shown, 410 after end.
3. **Owner side** (12 §12): conversations in pages of 50 with `earlier`/`later` and ETag, the
   message and its `file` link, `send` checked as the peer would (155), then posted to the
   peer's inbox signed; `sent`/`delivered`/`failed` with retries for 7 days (149, 150), sharing
   the retry machinery `moved` already uses.
4. **Contact form** (31): on, off, renew; the public form in HTML with no script and in JSON;
   rate limits (163); the requests list, capped at 500 (161); `invite` and delete on a request.
5. **Delivery** (32): push subscriptions (165), one VAPID key per host (166), notices encrypted
   per RFC 8291 and sent per RFC 8030 with VAPID (RFC 8292) at the urgency and digest times the
   spec gives; the event stream (171). Unit-test the RFC 8291 encryption against
   `push.json`. In tests the push service is a fake endpoint the suite serves; never contact
   a real push service.
6. **Export** leaves level 3 out (172).

Write RFC 8291 and the VAPID JWT with `cryptography`, no web-push library, so the three hosts
share one shape. Unit tests in `hosts/python/tests` run the inbox checks against every case of
`message.json` and `message-refused.json` (host cases) and the push encryption against
`push.json`, byte for byte where the vector is deterministic.

## The suite

Extend `suite/harness/` with the client side of level 3: build plain and sealed messages,
files and retracts from the spec (reuse the level 2 seal code), and decrypt a push notice. A
suite test that needs no host checks it against the level 3 vectors. New tests in
`suite/tests/test_messages.py`, `test_contact_form.py`, `test_delivery.py`, through JSON and
HTML as the rest. They skip, with a reason, when the owner has no `messages` link (or the
relevant link), so Workers and Go keep passing unchanged until 11b and 11c.

Cover at least:
- Policy: defaults; a view's policy reaches the peer's inbox `send` action; `own` and
  `use-view`; `may-send` false removes the inbox (404) and posts `changed`.
- Messages between two hosts, plain (one side unkeyed) and sealed (both keyed): sent, then
  delivered, shown in both conversations; each host-side 422 case from the vectors, in order;
  plaintext to keyed refused; the same id twice is one message, another body 409; unsigned
  post to a keyed inbox 401; post after end 410.
- Files: on a keyed connection, the `file` link returns the box; refused on an unkeyed one.
- Retract arrives as a message.
- Failure: a peer that answers 422 marks the message `failed` with the reason; a peer that is
  down leaves it `sent` and retries (test that a retry happens, not the 7 days).
- Paging: more than 50 messages gives an `earlier` link; ETag gives 304.
- Contact form: off by default (404), on, a note through HTML and JSON lands in requests,
  renew makes the old URL 410, rate limit 429, `invite` makes an invite and removes the note.
- Delivery: a push subscription to the suite's fake endpoint gets an RFC 8291 notice for an
  `interrupt` message that the suite decrypts and checks against the spec's notice schema,
  with valid VAPID headers; `hold` sends no push; the event stream sends a notice when a
  message arrives; the 21st subscription is 409.
- Must-ignore: a level 3 Python host paired with the level 2 Workers host connects, keys and
  exchanges cards as before, and shows no inbox for that peer. Run `--pair python:ts` and
  `--pair ts:python`.

## Done when

- `cd hosts/python && uv run pytest` passes.
- `cd suite && uv run pytest --hosts python`: all pass; report the counts, old (334 passed,
  1 skipped) and new.
- `--hosts ts` and `--hosts go`: 334 passed, 1 skipped, with the new tests skipped.
- `--pair python:python`, `python:ts` and `ts:python` pass.
- `uv run --script spec/check.py` passes.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Do not commit or push. Report: files, spec changes with decision
numbers, test counts, and what is thin.
