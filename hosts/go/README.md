# The Go host

A host of the protocol in `spec/`, in Go. It was written from the spec alone, as the third host,
to find what the spec leaves unsaid. It is one binary with its data in one SQLite file.

## Layout

| file           | what it holds                                                                  |
|----------------|--------------------------------------------------------------------------------|
| `main.go`      | The environment, the store, the HTTP server, shutdown on `SIGTERM` or `SIGINT`. |
| `server.go`    | Routing, headers, CORS, sign-in, negotiated answers, ETags, problems.          |
| `owner.go`     | The owner interface (12): card, views, invites, connections, export, import.   |
| `public.go`    | Invites and sides, the secret URLs (10 §3, §4, §8).                            |
| `peer.go`      | Accept, refresh, moved, and the jobs that check, fetch and post to peers.      |
| `resources.go` | The resources (00 §3, 10, 12) built from rows.                                 |
| `render.go`    | HTML from `html/template`, and the one stylesheet. No page carries script.     |
| `negotiate.go` | `Accept` negotiation, and reading JSON and form bodies against fields.         |
| `fetch.go`     | Fetching supplied URLs by the rules of 00 §11.                                 |
| `card.go`      | Cards: building, checking, HTML, summaries, vCard 4.0 with CRLF.               |
| `store.go`     | SQLite tables and queries.                                                     |
| `messaging.go` | Level 3 (30 to 32): policy, inboxes, messages, events, push, contact form.     |
| `inbox.go`     | The checks of a posted message and policy fields, digest times; no store.      |
| `webpush.go`   | Web Push from the standard library: RFC 8291 encryption, RFC 8292 VAPID.       |
| `calls.go`     | Level 4 (40 §9): relay servers, TURN credentials, Cloudflare's relay.          |

URLs: an account's owner interface is under `/o/<account>`; invites are under `/i/<secret>`,
sides under `/c/<secret>`, sign-in at `/signin`.

## Build, run, test

Go 1.27 or later.

```sh
cd hosts/go
go build -o htidp-server .        # or let run do it
PORT=8131 HTIDP_BASE_URL=http://127.0.0.1:8131 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a ./run
go vet ./... && go test ./...
cd ../../suite && uv run pytest --hosts go
```

`run` follows the profile in `hosts/README.md`: it builds `htidp-server` (ignored by git) and
execs it. With `HTIDP_DATA` set, the database is `$HTIDP_DATA/htidp.sqlite`; unset, it lives in
a temporary directory removed on exit.

Work after a response, such as checking a new peer's side, runs first in a goroutine. Each piece
is a row in the `jobs` table with a due time, and a loop that wakes each second runs the rows that
are due, so retries survive a restart. Delivery of messages is two rows per connection, one
for each lane (decision 221): `deliver-signal` for signals, tried for 60 seconds, and `deliver`
for every other kind, tried for 7 days. Each is rescheduled after a failure that may pass, never
past the give-up time of the message it waits on. Pushes and digests run on the same loop.

## Calls (level 4)

`signal` is a kind the policy may list; the inbox offers it only on a keyed connection, and
`reply` on every keyed one (40 §5). A notice carries the message's `kind`, and a signal's push
goes with `TTL: 60`. The owner's `ice-servers` resource lists STUN and TURN servers for the
client, from `HTIDP_STUN_URLS`, `HTIDP_TURN_URLS` with `HTIDP_TURN_SECRET`, and
`HTIDP_CF_TURN_KEY_ID` with `HTIDP_CF_TURN_TOKEN` (`hosts/README.md`). A list is kept per account
and given again until half its life is gone or the settings change (decision 222). If Cloudflare
does not answer, its servers are left out and nothing is kept. Export leaves all of this out.

With `HTIDP_DEV=1`, `POST /dev/clock` moves the host's clock forward (decision 220).

`HTIDP_EVENTS_WAIT` (seconds, default 25) is how long the event stream stays open;
`HTIDP_VAPID_SUB` (default `mailto:operator@htidp.invalid`) is the `sub` of VAPID tokens.

## Dependencies

- `modernc.org/sqlite` v1.56.0: SQLite in pure Go, so the build needs no C compiler. Everything
  else is the standard library.
