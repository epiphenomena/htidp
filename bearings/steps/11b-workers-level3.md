# step 11b: level 3 on the Workers host

Bring `hosts/ts` (Cloudflare Workers, D1, run locally with `wrangler dev`) to level 3: the same
behaviour step 11a gave the Python host. The spec is the authority (`spec/30-messages.md`,
`31-contact-form.md`, `32-delivery.md`, `12-owner.md` §11 and §12, decisions to 181); the
Python host (`hosts/python/src/htidp_host/inbox.py`, `messaging.py`, `webpush.py`) is a
reading of it, not the source. Where they disagree, the spec wins: fix the Python host too,
in this step, with the suite proving it, and record a numbered decision from 182 if the spec
text needed changing.

## Work

1. A D1 migration (`migrations/0003_messages.sql`) for policies, messages (with delivery
   state and retry times), file boxes, contact-form state and requests with their rate
   counts, push subscriptions, the host's VAPID key and pending digest notices. Mind D1's
   value size: a message body may be up to 1,500,000 bytes (decision 148); check it fits and
   say what you found.
2. Crypto with WebCrypto only: ECDH P-256, HKDF and AES-128-GCM for RFC 8291; ECDSA P-256
   (ES256) for the VAPID JWT. No npm crypto or web-push library. Unit tests run the RFC 8291
   encryption against `spec/vectors/push.json` byte for byte, and the inbox checks against
   the host cases of `message.json` and `message-refused.json`.
3. Everything in the 11a brief's "What the host does" list
   (`bearings/steps/11a-python-level3.md`), with JSON and HTML twins.
4. Outgoing inbox posts, retries, digest pushes and push sends from the fetch path and the
   cron (`/__scheduled`) path alike. The suite drives the cron the way it already does for
   `moved`; check how and follow it.
5. The event stream as decision 181 says: a Worker holds the response open while it polls D1,
   then ends at the wait (`HTIDP_EVENTS_WAIT`). Check that `wrangler dev` streams the body
   rather than buffering it.

## Done when

- `cd hosts/ts && npm test` passes.
- `cd suite && uv run pytest --hosts ts`: 364 passed and 3 skipped, as Python, the level 3
  tests no longer skipped.
- `--hosts python`: still 364 passed, 3 skipped (if the Python host changed).
- `--pair python:ts` and `--pair ts:python`: every level 3 test runs and passes.
- `--hosts go`: 334 passed, 33 skipped, unchanged.
- `uv run --script spec/check.py` passes. No servers left running.

Never run `wrangler deploy` or `wrangler login`. Never contact a real push service. House
rules: change files with the Edit tool, Write only for new files; never sed -i, awk, perl -pi,
heredocs or inline Python to change or write files, and no shell renames across files. Long
runs go in one background command; wait inside it. Do not commit or push. Report: files, spec
or Python changes with decision numbers, test counts, what is thin.
