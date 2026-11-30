# HTIDP conformance suite

Starts real hosts and checks them over HTTP against `spec/`. It judges a host by what the spec
says, not by what the Python host does.

## Running it

```
cd suite
uv run pytest                          # Alice and Bob both on the Python host
uv run pytest --hosts python,ts,go     # every ordered pair of these kinds (nine pairs)
uv run pytest --pair python:go         # Alice on Python, Bob on Go
uv run pytest --third go               # the third host in the move test (default: Alice's kind)
uv run pytest tests/test_owner.py -k invite
```

A full run against python:python takes about 5 minutes (288 tests, 144 per run). Most of it is
waiting: for the 60-second invite to expire, for first checks, and for `changed` to arrive.

The one skip is expected: the HTML run cannot send `leave-card` with a `card`, because the page
may leave out a `json` field that only a program would fill (00 §4).

Every test runs twice, once per run:

- **json**: the owner sends `Authorization: Bearer <token>`, and every request asks for
  `application/json`.
- **html**: a browser's `Accept` header and a cookie session. The run signs in through the form on
  the page that `GET /` gives without a session, and then only follows links and submits the
  forms it finds (`form[data-action]`) with the values a browser would send. It builds no URL
  except the base URL and the invite URL. Actions must answer `303`, and the test reads the
  page the `Location` gives.

General checks run on every response, in both runs:

- the body against the schema for its `type` (the schemas and the mf2 reader come from
  `spec/check.py`);
- that the HTML and JSON forms of a resource give the same data;
- `Vary: Accept` on negotiated responses, and distinct ETags per form;
- the secret-URL headers (`Cache-Control: private`, `Referrer-Policy: no-referrer`; a missing
  `X-Robots-Tag: noindex` is a warning) on every URL learned as secret, and the owner headers
  on owner URLs;
- `application/problem+json` with a matching `status` on errors in the JSON run, `Allow` on
  `405`, `WWW-Authenticate` on a JSON `401`, an absolute `Location` on `201`, `303` and `308`;
- in pages: no third-party loads, and a hidden `_lists` field naming every list field of a form.

A SHOULD is checked as a warning (`ShouldWarning` in the summary), except for these, which the
suite fails on because the step that built it asked for them as tests, or because a test cannot
go on without them:

- the first check of a new side within 10 s (10 §3 step 5);
- a `changed` sent on every change, and fetched by the receiver within 60 s (10 §5.1);
- `end` posted to the peer, so its side ends too (10 §6);
- `308` from the old side after `forward` (10 §7, 12 §8);
- the vCard form of an active side and of an invite (11 §7);
- `max-age` on a side (00 §12);
- `errors` on a `422`, and `peer-status: 410` on the `502` for a dead invite (00 §7).

A host that leaves one of these out fails a test that the spec would let it pass.

## How hosts are started

Each host kind is a directory under `hosts/` with an executable `run`. The suite starts it with:

```
PORT=<a free port>
HTIDP_BASE_URL=http://127.0.0.1:<port>
HTIDP_DATA=<a new empty directory>
HTIDP_ACCOUNTS=alice:<token>,bob:<token>,carol:<token>
HTIDP_DEV=1                            # left out for the test that a production host refuses loopback
```

and waits up to 120 s (`HTIDP_SUITE_READY`) for `GET /healthz` to answer `200`. Alice's and
Bob's hosts are fresh for each test file and run, since owner pages list everything an account
holds and grow with every test. The move test starts three hosts of its own, the loopback test
a host without `HTIDP_DEV`, and the expiry tests one host kept for the session. Each host runs
in a process group of its own and is stopped with the whole group at the end of the session, on
an interrupt, or on `SIGTERM`. Logs go to pytest's temporary directory (`host-<label>-<kind>-<port>.log`).

A host's sign-in for the HTML run, as the suite expects it (12 §1): without a session, an owner
page answers `401` with a page holding a POST form with a `token` field (or a `303` to such a
page). Submitting the account's token with a same-origin `Origin` answers `303` and sets the
session cookie.

The suite also runs a fake peer of its own (`harness/fake.py`) for what two honest hosts never
do: a side with another digest, a side that answers `410`, a must-ignore field, a peer that is
not there yet.

## Files

- `conftest.py`: options, host and client fixtures.
- `harness/hosts.py`: starting and stopping hosts. `harness/client.py`: the two runs and the
  general checks. `harness/flows.py`: steps the tests share. `harness/fake.py`: the fake peer.
  `harness/spec.py`: the schemas and reader from `spec/`.
- `tests/test_representation.py`: negotiation and action bodies (00). `test_owner.py`: the owner
  interface (12). `test_connect.py`: invites, connect, accept, leave-card and the first check (10).
  `test_share.py`: views, also, except, `changed`. `test_end.py`: end, `410`, remove.
  `test_vcard.py`: vCards (11 §7). `test_move.py`: export, import on a third host, forward, `moved`.
  `test_fetch.py`: a host outside development mode refuses loopback.
  `test_aa_expiry_start.py` and `test_zz_expiry.py`: the 60 s invite, started first and checked last.
  `test_calls.py`: level 4 (40, 41 §5): the policy's `signal`, a call between two hosts, the
  inbox's refusals, replies, the order and 60 s of signals by the dev clock, and `ice-servers`
  on a host started with `HTIDP_STUN_URLS`, `HTIDP_TURN_URLS` and `HTIDP_TURN_SECRET`. It skips
  on a host whose owner has no `ice-servers` link.

## Not covered

- The long timers: retry and backoff after a failed check, the 24 h check of every side, the
  30-day limit on a pending connection, waiting out `max-age`, the 7 days of repeated `moved`.
- Rate limits and `429`. The suite makes many requests quickly, so a host with tight limits
  needs them raised in development mode.
- `multipart/form-data` bodies and photo upload; fetching and caching of photos.
- The fetch caps: three redirects, 64 KiB bodies, timeouts. Names that resolve to private
  addresses (only address literals and `localhost` are tried).
- That logs leave out secret URLs.
- CORS for a client served from another origin (only `Access-Control-Allow-Origin: *` on the
  invite and its absence on actions are checked).
- Every 422 field rule: a sample of each kind is checked, not every limit on every field.
- Signing in and out of the HTML session beyond the one sign-in, and session expiry.
