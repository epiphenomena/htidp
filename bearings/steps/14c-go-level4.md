# step 14c: level 4 on the Go host

Read first: `spec/40-calls.md`, `spec/41-data.md`, decisions 189 to 224,
`bearings/steps/14a-python-level4.md` and `14b-workers-level4.md`, and the level 4 code of the
other two hosts (commits 9340ca1 and 55dd3ee: `hosts/python/src/htidp_host/calls.py`,
`hosts/ts/src/calls.ts` and `relay.ts`, and their changes to the inbox, messaging and push
code); then `hosts/go/` as it is, and `suite/tests/test_calls.py`. The spec is the authority.
Where it is wrong or silent, fix it in `spec/` (a numbered decision from 225, check.py still
passing) and say so.

## What the host does

The same as the other two, in Go:
- `signal` in the policy's `kinds`; the inbox's `send` action and step 2 as 40 §5 says; `reply`
  on every keyed connection;
- the notice's `kind`, and `TTL: 60` on a signal's push; the event stream carries `kind`;
- signals in their own lane, one at a time, tried at 0, 5, 15 and 35 seconds, then `failed`
  with `timeout` (40 §6, decision 221);
- the dev clock (decision 220) under the host's dev setting;
- `ice-servers`, JSON and HTML, `no-store`, from the same environment variables as the other
  hosts, reused until half its life is gone (222), with `expires` only when there are
  credentials. HMAC-SHA1 from the standard library. Unit-test the credential against the
  `call.json` vector byte for byte, the Cloudflare path against a fake (`httptest`), and the
  reuse and config-change rules. Never call Cloudflare.
- Unit tests for every host case of `call.json` and `call-refused.json`.
- Export leaves level 4 out.

## Done when

- `cd hosts/go && go test ./...` and `go vet ./...` pass.
- `cd suite && uv run pytest --hosts go`: all pass, no `test_calls.py` test skipped for lack of
  level 4; report the counts, old (368 passed, 19 skipped) and new.
- `--pair go:python`, `python:go`, `go:ts` and `ts:go` pass, with the mixed-level test the only
  `test_calls.py` skip (it needs a level 3 peer, and none is left).
- `--hosts python` and `--hosts ts` still pass (old: 382 passed, 5 skipped each).
- `uv run --script spec/check.py` passes.
- `hosts/README.md` shows go at level 4.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Do not commit or push. Report: files, spec changes with decision
numbers, test counts, and what is thin.
