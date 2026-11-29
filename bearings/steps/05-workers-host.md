# step 5: the TypeScript host on Cloudflare Workers, level 1

Build `hosts/ts`: a second host, written from `spec/` alone, that runs on Cloudflare Workers
and passes the conformance suite. It is also the host that will be deployed for a public demo
later (the user decides when), so build it as it would be deployed, run locally with
`wrangler dev`.

Read first: `spec/` (all), `hosts/README.md` (the host profile), `suite/README.md`,
`bearings/plan.md`. Do **not** read `hosts/python/src`: the point of a second host is to find
what the spec leaves unclear. When you are stuck on what the spec means, decide from its
principles, fix the spec, and record it in `spec/decisions.md`. Reading the Python host's
templates for markup shape is allowed only after your own reading of the spec fails; say so
when you do.

## Shape

- TypeScript, no framework beyond a small router if wanted (Hono is fine). Wrangler from
  npm as a dev dependency (`npx wrangler`); `package.json`, `tsconfig.json`,
  `wrangler.toml`. Type-check with `tsc --noEmit`.
- Storage: D1 (SQLite) with migrations in `migrations/`. Use a Durable Object only if a
  rule needs serialising that D1 cannot give; say why if you do.
- Work after a response (the peer check, `changed`, `end`, `moved` retries): `ctx.waitUntil`
  for the first try; a Cron Trigger (every minute) for retries and refreshes, driven by a
  due-time column. In `wrangler dev`, cron can be fired by `/__scheduled`; the first peer
  check within 10 s must still happen without cron (waitUntil with a short delay, or a
  Durable Object alarm).
- HTML: render with template functions that escape by default; one stylesheet served from
  static assets; no script; the markup rules of 00 section 4 exactly. Owner pages follow
  `spec/examples/owner-*.html`. Owner lists hold summaries, not whole items (12 §2;
  decisions 39-46); the summary line is the host's own choice.
- SHA-256 and secure random from WebCrypto. vCard with CRLF.
- Fetch rules (00 section 11): Workers cannot see the connected address, so state in
  `hosts/ts/README.md` which checks are done on the name and literal address only, and what
  Cloudflare itself blocks. With `HTIDP_DEV=1` loopback is allowed.

## The host profile

`hosts/ts/run` starts `wrangler dev` in the foreground on `$PORT`, passing the profile's
environment as vars, `HTIDP_DATA` as `--persist-to` (unset: a fresh temporary directory
deleted on exit), applying D1 migrations first, creating `HTIDP_ACCOUNTS` at start (on first
request or by a setup call in `run`), and answering `/healthz`. It must stop cleanly on
SIGTERM, with no child process left. First run installs node modules if missing.

## Done when

- `cd hosts/ts && npx tsc --noEmit` is clean; its own tests (vitest with the Workers pool, or
  plain node tests of pure functions; your choice, at least the card, vCard, negotiation and
  form-reading code) pass.
- `cd suite && uv run pytest --hosts ts` passes, with the same skip as Python and no other.
- Cross-host: `--pair ts:python` and `--pair python:ts` both pass the connection tests
  (`-k "connect or share or end or move"` or the suite's own way of selecting them).
- `hosts/README.md` table lists the ts host. `hosts/ts/README.md` says how to run, test and
  deploy (deploy steps written, not run).
- `client/tests/flow.py` passes with Alice on the ts host and Bob on the Python host (add an
  option to flow.py for which host runs where, if it lacks one).
- Every spec change has a line in `spec/decisions.md`.

Touch only `hosts/ts/`, `hosts/README.md`, `spec/`, and the host-choice option in
`suite/`/`client/tests/` if needed. Never run `wrangler deploy` or `wrangler login`. Do not
commit. Report: files, every check's result with counts, each spec change and why, each time
you had to look at the Python host and why, and what is thin.
