# step 14b: level 4 on the Workers host, and the keyed-inbox fix in every host

Read first: `spec/40-calls.md`, `spec/41-data.md`, decisions 189 to 223,
`bearings/steps/14a-python-level4.md`, and the Python host's level 4 code (commit 9340ca1:
`hosts/python/src/htidp_host/calls.py`, and the level 4 changes to `inbox.py`, `messaging.py`,
`webpush.py` and `app.py`); then `hosts/ts/` as it is, and `suite/tests/test_calls.py`. The spec
is the authority. Where it is wrong or silent, fix it in `spec/` (a numbered decision from 224,
check.py still passing) and say so.

## Part 1: level 4 on the Workers host

The same as 14a, in TypeScript:
- `signal` in the policy's `kinds`, and the inbox's `send` action and step 2 as 40 §5 says;
  `reply` on every keyed connection;
- the notice's `kind`, and `TTL: 60` on a signal's push; the event stream carries `kind`;
- signals in their own lane, one at a time, tried at 0, 5, 15 and 35 seconds, then `failed`
  with `timeout` (40 §6, decision 221);
- the dev clock (decision 220) under the same dev setting the host already uses;
- `ice-servers`, JSON and HTML, `no-store`, configured from the Worker's environment with the
  same names as the Python host (`HTIDP_STUN_URLS`, `HTIDP_TURN_URLS`, `HTIDP_TURN_SECRET`,
  `HTIDP_CF_TURN_KEY_ID`, `HTIDP_CF_TURN_TOKEN`); the secret and the token are secrets
  (`wrangler secret`, and `.dev.vars` locally), documented in `hosts/ts/README.md`. HMAC-SHA1
  through Web Crypto. Unit-test the credential against the `call.json` vector byte for byte, and
  the Cloudflare path against a fake. Never call Cloudflare.
- Unit tests in `hosts/ts` for every host case of `call.json` and `call-refused.json`.

## Part 2: tell the peer when a connection becomes keyed, in all three hosts

14a found a gap in every host. When a host first holds its peer's key set, its inbox turns from
plain to sealed, but its side does not change and nothing tells the peer. A peer that read the
inbox just before keeps the plain copy (up to an hour by `max-age`) and cannot send sealed until
then. The suite works around it in `_keyed_pair` (`suite/tests/test_calls.py`) with a `refresh`
on both sides.

Fix: a host that comes to hold the peer's key set for the first time, or whose inbox's
`send` offer changes for any other reason, posts `changed` to the peer, as a policy change
already does (decision 138). Write it in the spec (30 §4 or §5, a decision), and make it in the
Python, Workers and Go hosts in this step, so all three stay alike (decision 58). Add a suite test
that keys two hosts and, with no refresh, sees the sealed offer in the peer's inbox within a few
seconds; remove the workaround from `_keyed_pair`. The Go change is only this; Go's level 4 is
step 14c.

## Done when

- `cd hosts/ts && npm test` passes; `cd hosts/python && uv run pytest` passes;
  `cd hosts/go && go test ./...` passes.
- `cd suite && uv run pytest --hosts ts`: all pass, nothing of `test_calls.py` skipped; report
  the counts, old (366 passed, 19 skipped) and new.
- `--hosts python`: all pass (old 380 passed, 5 skipped).
- `--hosts go`: all pass, `test_calls.py` skipped (old 366 passed, 19 skipped).
- `--pair python:ts` and `--pair ts:python` pass with nothing of `test_calls.py` skipped.
- `--pair go:ts` and `--pair ts:go` pass.
- `uv run --script spec/check.py` passes.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Never run `wrangler deploy` or
`wrangler login`. Long runs go in one background command; wait inside it. Do not commit or
push. Report: files, spec changes with decision numbers, test counts, and what is thin.
