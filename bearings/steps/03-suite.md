# step 3: the conformance suite, level 1

Build `suite/`: a black-box test suite that starts real hosts by the host profile
(`hosts/README.md`) and checks them against `spec/` over HTTP. It must not import any host's
code. It is what the TypeScript and Go hosts will be held to in steps 5 and 6, so a test
belongs here when a second implementer could get the thing wrong.

Read first: `spec/` (all), `hosts/README.md`, `bearings/plan.md`. Read
`hosts/python/tests` for ideas, but test only through HTTP.

## Shape

- A uv project in `suite/` with pytest and httpx. Run as
  `uv run pytest --hosts python` (default) or `--hosts python,ts,go`; `--pair python:go`
  picks the two hosts for the connection tests (first is Alice's, second is Bob's).
- A fixture starts each host with `hosts/<name>/run` on a free port, fresh temporary
  `HTIDP_DATA`, `HTIDP_DEV=1`, accounts `alice:<token>`, `bob:<token>`, `carol:<token>`,
  waits for `/healthz`, and stops it at the end. Two instances of one host count as two
  hosts, so `python:python` is the first pair.
- Reuse `spec/check.py`'s HTML reader and schema loading by importing it from its path
  (do not copy it). If it needs a small change to be importable, make that change and keep
  `uv run --script spec/check.py` passing.
- **Every test runs twice**: once as a JSON client, once as a browser would, getting pages
  and submitting the forms found in them (form-encoded, following `303`). The HTML run finds
  actions by `data-action` and fills fields by name, never by knowing URLs. It must not
  build a URL itself except the base URL and the invite URL it was given. Parametrise the
  two runs, so a failure names the run.
- Every response is checked by the general rules on top of what the test asks: schema of
  the JSON body; HTML and JSON forms agree (the reader); `Vary: Accept`; `ETag`; caching and
  `Referrer-Policy` on secret URLs; problem bodies on errors; `303` for HTML actions.
- Time-dependent rules (retries, expiry, the 24-hour check) cannot wait in real time. Test
  what can be seen within seconds: an invite made with the smallest allowed life expires;
  the first peer check lands within 10 s. Leave long timers to each host's own tests, and
  list them in `suite/README.md` as not covered.

## Tests (at least)

- Representation: negotiation table; must-ignore (unknown members, fields, actions in
  requests); form and JSON bodies; `413`, `415`, `422` with `errors`; `list` fields with
  `_lists`.
- Owner: sign-in rules (`401`, another account's resource `404`, cookie Origin check);
  card entries create/update/remove; views with entries; invites create/revoke.
- Connect across the pair: accept, both cards visible, the `peer` digest matches,
  review on (`pending` then `approve`), idempotent `connect`, spent and expired invites,
  `leave-card` both with and without review, the visitor's one-sided side staying current.
- Sharing: view change reaches the peer after `changed`; `also` and `except`; `304`.
- `end` from each side; `410` afterwards everywhere it should be.
- `moved` and `forward`, with `export` and `import` from Alice's host to a third host
  (carol's account on a third instance), and Bob's host following.
- vCard: `text/vcard` and the `vcard` link; CRLF; the mapping.
- Fetch rules a black box can see: a `connect` naming a loopback `side` is refused when
  `HTIDP_DEV` is unset (start one host that way for this test).

## Done when

- `uv run pytest` in `suite/` passes against `python:python`, both runs, with the count
  reported; nothing skipped without a reason printed.
- `suite/README.md` says how to run it, how hosts are started, and what it does not cover.
- Where the suite finds the Python host or the spec wrong, fix them in this step (host
  tests and `spec/check.py` still pass), and list each fix with a line in
  `spec/decisions.md` when it changes the spec.

Touch only `suite/`, `hosts/python/` and `spec/`. Do not commit. Report: files, test counts
per run, each host or spec fix, and what is not covered.
