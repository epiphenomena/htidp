# Hosts

Each directory here is one host of the protocol in `spec/`. They differ in language and in
everything the spec leaves to a host (URL layout, storage, sign-in pages), and agree on the
profile below, so that one conformance suite and one client can start and use any of them.

| host       | language                     | state        |
|------------|------------------------------|--------------|
| `python/`  | Python, Starlette, sqlite3   | level 3      |
| `ts/`      | TypeScript, Workers, D1      | level 3      |
| `go/`      | Go, net/http, modernc SQLite | level 3      |

## The host profile

**Start.** `hosts/<name>/run` is an executable that starts the host in the foreground and stops
on `SIGTERM` or `SIGINT`. It writes its log to standard error.

**Environment.**

| variable              | meaning                                                                                   |
|-----------------------|-------------------------------------------------------------------------------------------|
| `PORT`                | The port to listen on.                                                                    |
| `HTIDP_BASE_URL`      | The public base URL, with no trailing slash, e.g. `http://127.0.0.1:8101`. Every URL the host writes starts with it. |
| `HTIDP_DATA`          | A directory the host may write. Unset or empty: start fresh and keep nothing.             |
| `HTIDP_DEV`           | `1` allows `http` URLs and fetches to loopback addresses (00, section 11). Unset in production. |
| `HTIDP_CLIENT_ORIGIN` | The origin of the client, for CORS on the owner interface. May be a comma list.           |
| `HTIDP_ACCOUNTS`      | `alice:token1,bob:token2`. Accounts created at start, if missing, with these bearer tokens. |

**Owner.** `GET <base>/` with `Authorization: Bearer <token>` answers that account's owner
resource (12, section 3), or redirects to it. Without a token, an HTML request gets the sign-in
page and a JSON request gets `401`.

**Sign-in page.** Without a session, an owner page answers `401` with the sign-in page, or
`303` to it. The page holds a `<form method="post">` with a field named `token`; the right
token answers `303` and sets the session cookie (12, section 1). The suite's HTML run signs in
through this form.

**Rate limits.** With `HTIDP_DEV=1` a host raises or turns off its rate limits (10, section
9), so a suite run never meets a `429`. The contact form's limits (31, section 6) are the
exception: they stay on, counted per form URL and client address, and the suite tests them.

**Push.** With `HTIDP_DEV=1` a host also takes a push subscription whose endpoint is `http` to a
loopback address, so the suite can stand in for the push service (decision 173). Never a real
push service.

**Conformance.** `cd suite && uv run pytest --hosts <name>` must pass. A failed SHOULD fails
the suite too, where the suite README lists it: the conformance bar is higher than the
spec's MUST.

**Ready.** `GET <base>/healthz` answers `200` once the host takes requests.

## Two hosts for a test

```sh
PORT=8101 HTIDP_BASE_URL=http://127.0.0.1:8101 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a hosts/python/run &
PORT=8102 HTIDP_BASE_URL=http://127.0.0.1:8102 HTIDP_DEV=1 HTIDP_ACCOUNTS=bob:b hosts/python/run &
curl -H 'Authorization: Bearer a' -H 'Accept: application/json' http://127.0.0.1:8101/
```
