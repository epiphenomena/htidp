# step 14a: level 4 on the Python host, and the level 4 suite

Step 14 is split by host, as steps 8 and 11 were: 14a Python and the suite, 14b Workers, 14c Go.

Read first: `spec/40-calls.md`, `spec/41-data.md`, `spec/30-messages.md` (§2, §5, §8),
`spec/32-delivery.md` (§2), `spec/12-owner.md` (the ice-servers section), `names.md`,
`spec/vectors/README.md` (the level 4 table) and decisions 189 to 219; then `hosts/python/` and
`suite/` as they are. The spec is the authority. Where it is wrong or silent, fix it in `spec/`
(a numbered decision from 220, check.py still passing) and say so.

The host never reads a sealed signal or reply. Most of level 4 is the client's (step 15). The
host's part is small, and must not change anything a level 3 peer sees.

## What the host does

1. **Policy** (40 §5): `signal` is a `kinds` option at level 4; a new view does not list it. The
   inbox's `send` action offers `signal` only when the policy lists it and the connection is
   keyed, and `reply` on every keyed connection.
2. **Inbox checks** (40 §5, 30 §5): step 2 of the 422 order as 40 §5 changes it. Every host case
   of `call-refused.json` refused with its reason, in order; every accepted case of `call.json`
   accepted.
3. **Notice** (32 §2, 40 §5): the notice carries `kind`; a signal's push goes with `TTL: 60`.
   The event stream carries the same notice.
4. **Sending signals** (40 §6): a connection's signals go one at a time in `seq` order, each
   after the one before is `delivered` or `failed`; tries at 0, 5, 15 and 35 seconds, then
   `failed` with `timeout`. Other kinds keep the 7-day schedule. Reuse the retry machinery; add a
   clock the tests can move rather than sleeping 60 seconds.
5. **Relay credentials** (40 §9): the owner resource `ice-servers`, JSON and HTML, `no-store`.
   Configuration by environment, documented in `hosts/python/README.md`:
   - `HTIDP_STUN_URLS`: space-separated `stun:` URLs;
   - `HTIDP_TURN_URLS` and `HTIDP_TURN_SECRET`: relay URLs and the shared secret, giving
     draft-uberti credentials that live 86,400 seconds, with a per-account id that names
     nothing (store it; do not derive it from the account name);
   - `HTIDP_CF_TURN_KEY_ID` and `HTIDP_CF_TURN_TOKEN`: Cloudflare's relay through its API,
     leaving out port 53 URLs. Unit-test this against a fake; never call Cloudflare.
   With none set the list is empty and there is no `expires`. Unit-test the credential against
   the vector in `call.json`, byte for byte.
6. **Export** leaves level 4 out, as it leaves out level 3.

The same 40 and 41 rules apply to the Workers and Go hosts in 14b and 14c: keep the Python code
plain enough to port.

## The suite

Extend `suite/harness/` with building signal and reply messages from the spec (reuse the level 3
seal code, and the vector SDP). New tests in `suite/tests/test_calls.py`, through JSON and HTML
as the rest. They skip, with a reason, when the owner has no `ice-servers` link, so Workers and
Go keep passing unchanged until 14b and 14c.

Cover at least:
- Policy: a new view has no `signal`; listing it puts `signal` in the peer's `send` action on a
  keyed connection and not on an unkeyed one; `reply` is offered on every keyed connection.
- A sealed offer, answer and hangup between two hosts, delivered in order and shown in both
  conversations; the push notice for the offer decrypts, names `kind` `signal`, and was sent with
  `TTL: 60`; at `hold` no push.
- Each host case of `call-refused.json`, in the vectors' order: signal not in kinds, signal or
  reply on an unkeyed connection, a plain signal to a keyed inbox.
- A reply to a request delivered without any policy entry for `reply`.
- Order and timeout: a signal to a peer that is down blocks the next signal; after the moved
  clock passes 60 seconds the first is `failed` with `timeout` and the next goes.
- `ice-servers`: empty when nothing is set; with a test secret, the credential checks against
  HMAC-SHA1 computed in the suite; `Cache-Control: no-store`; JSON and HTML agree.
- Must-ignore: a level 4 Python host with a level 3 Workers host. Cards, keys and level 3
  messages work as before; the level 3 host's inbox never offers `signal` and refuses one, and
  the level 4 side offers no call to it. Run `--pair python:ts` and `--pair ts:python`.

Also fix the flaky `test_keys.py::test_keyed_move` (it failed on step 13's run): the HTML and
JSON reads of one connection differed because a background key refresh landed between them
(`theirs.keys.seq` 1 against 2). Make the test wait for the refresh, or compare after it, and do
not loosen what it checks. Run it 10 times in one command to show it holds.

## Done when

- `cd hosts/python && uv run pytest` passes.
- `cd suite && uv run pytest --hosts python`: all pass; report the counts, old (365 passed,
  1 failed, 3 skipped) and new.
- `--hosts ts` and `--hosts go`: 366 passed, 3 skipped, with the new tests skipped.
- `--pair python:python`, `python:ts` and `ts:python` pass.
- `uv run --script spec/check.py` passes.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Do not commit or push. Report: files, spec changes with decision
numbers, test counts, and what is thin.
