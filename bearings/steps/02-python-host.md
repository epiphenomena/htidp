# step 2: the Python host, level 1

Build `hosts/python`: a host that implements all of `spec/` (peer surface and owner
interface, HTML and JSON) for level 1. The spec is the authority. Where the spec is silent,
wrong or contradicts itself, fix the spec in the same step, add a line to
`spec/decisions.md`, and keep `uv run --script spec/check.py` passing.

Read first: `spec/README.md` and everything it indexes; `bearings/plan.md`.

## Shape

- A uv project in `hosts/python` (`pyproject.toml`, Python 3.12 or later, package
  `htidp_host`). Dependencies: starlette, uvicorn, jinja2, httpx. Storage: stdlib `sqlite3`.
  Tests: pytest, run with `uv run pytest` from `hosts/python`.
- Many accounts per host. The URL layout is the host's own business (the spec fixes none);
  use `/i/<secret>` invites, `/c/<secret>` sides, `/u/<account>/...` owner resources.
- Outbound requests (handshake, the peer-link check, `changed`, `end`, `moved`, refresh) go
  through one injectable httpx client, so tests can wire two apps together in-process.
  Work that follows a response (the first fetch of the peer's side, pings) runs as
  background tasks with the retry and backoff the spec gives. A periodic task refreshes
  peers within the caching rules.
- HTML: jinja2 templates, one small stylesheet served by the host, no script, nothing from
  third parties. Plain and legible; the PWA is the showpiece, not these pages. Every page
  follows the spec's HTML rules exactly (`data-type`, `data-member`, `rel`, `data-action`,
  h-card), because the suite will parse them.
- Owner sign-in: `Authorization: Bearer <token>` for JSON; for HTML a sign-in form that takes
  the token and sets a cookie session. CORS for the configured client origin.

## The host profile (write it as `hosts/README.md`; every host will follow it)

So one suite and one client can start and use any host:
- `hosts/<name>/run` is an executable that starts the host in the foreground.
- Environment: `PORT`; `HTIDP_BASE_URL` (public base, e.g. `http://127.0.0.1:8101`);
  `HTIDP_DATA` (a directory the host may write; empty means start fresh); `HTIDP_DEV=1`
  (allow http and loopback fetches); `HTIDP_CLIENT_ORIGIN` (CORS origin of the client, may
  be a comma list); `HTIDP_ACCOUNTS` (`alice:token1,bob:token2`: accounts created at start
  with these bearer tokens if missing).
- `GET <base>/` with a bearer token answers (or redirects to) that account's owner
  resource. Without one, HTML gets the sign-in page and JSON gets `401`.
- `GET <base>/healthz` answers `200` when ready.

## Tests (in `hosts/python/tests`)

Two app instances, A and B, wired to each other. At least:
- invite create, preview, spent, expired, revoked (`410`);
- handshake both directions; idempotent `connect`; review on (`pending`, then `approve`);
- the peer-link check: absent then present (retry), and wrong (ended);
- card through a view; `also` and `except`; an entry added to a view reaches the peer after
  `changed`; ETag and `304`;
- `end` from each side, and the untold peer finding `410`;
- `moved`: accepted when the new side links back, `409` when not;
- `leave-card` and the one-sided connection;
- every action through a form body and through a JSON body; HTML requests get `303`;
- `text/vcard`;
- must-ignore: unknown members, fields and actions do not break anything;
- fetch rules: private addresses refused when `HTIDP_DEV` is unset, size cap, redirect cap;
- owner interface without a token: `401`; another account's resources: `404`.

## Done when

- `uv run pytest` passes in `hosts/python`, and the test list above is covered.
- `PORT=8101 HTIDP_BASE_URL=http://127.0.0.1:8101 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a
  hosts/python/run` and the same on 8102 for `bob:b` start two hosts; a scripted run with
  curl (kept as `hosts/python/demo.sh`) makes an invite on one, accepts it on the other and
  prints each one's view of the other's card.
- `hosts/python/README.md` says how to run and test it.
- Spec changes, if any, are listed in `spec/decisions.md` and reported.

Do not commit. Report: files, test output (counts), the demo output, every spec change and
why, and anything left thin.
