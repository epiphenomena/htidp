# step 16d: two loose ends from 16a and 16c

## 1. The Refresh check in the level 1 flow

Step 16a removed a check from `client/tests/flow.py`: after Alice shares a new phone number,
Bob did not see it until he pressed Refresh. It failed on go/ts because Alice's host can post
`changed` and Bob's host fetch the new card before the check runs. The step "Bob refreshes and
sees it" now passes whether Refresh does anything or not.

Make Refresh's effect testable again without a race. Find out how the flow can tell a card
fetched by Refresh from one fetched by `changed` (for one: hold Bob's host's notice handling,
or test Refresh where no `changed` is sent, such as after a change the peer's host cannot
announce, or check the connection's `fetched` time moves when Refresh is pressed and the page
shows it). Pick the simplest that proves Refresh fetches. No host change unless the spec
already calls for it.

## 2. Notes alike on all three hosts (decision 58)

Step 16c left two differences:
- The Workers and Go owner HTML pages draw notes with their generic renderer: no "Notes"
  heading, no Edit disclosure, no "Address" group around the address fields. Python's
  template has all three. Make Workers and Go match Python's page.
- The order of checks: on a forwarded connection, a bad field gets 409 from Python and 422 from
  Workers and Go. Decide the order from the spec's general rule for owner forms (12-owner;
  check what other forwarded-connection actions do), make the three hosts agree, and add a
  suite test for it. Record a decision (from 247) if the spec was silent.

Read first: `spec/12-owner.md` (the Notes subsection), decisions 239 to 246,
`hosts/python/src/htidp_host/templates/owner-note.html` and `parts.html`, the notes code in
`hosts/ts/src/html.ts` and `hosts/go/`, and `suite/tests/test_notes.py`.

## Done when

- `flow.py` passes for python/python, ts/go and go/ts, each twice in a row, with the Refresh
  check back.
- Unit tests pass in each host; `spec/check.py` passes.
- `cd suite && uv run pytest --hosts python`, `--hosts ts`, `--hosts go` all pass; counts old
  (388 passed, 5 skipped each) and new. Each takes about 20 minutes: run them in one background
  command and wait inside it.
- Screenshots or saved HTML of the owner connection page with notes from Workers and Go,
  checked against Python's.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Never run `wrangler deploy` or
`wrangler login`; never contact a real push service, STUN or TURN server, or Cloudflare. Do not
commit or push. Report: files, decisions, test counts, what is thin.
