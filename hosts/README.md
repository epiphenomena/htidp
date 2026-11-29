# Hosts

Each directory here is one host of the protocol in `spec/`. They differ in language and in
everything the spec leaves to a host (URL layout, storage, sign-in pages), and agree on the
profile below, so that one conformance suite and one client can start and use any of them.

| host       | language                    | state        |
|------------|-----------------------------|--------------|
| `python/`  | Python, Starlette, sqlite3  | level 1      |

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

**Ready.** `GET <base>/healthz` answers `200` once the host takes requests.

## Two hosts for a test

```sh
PORT=8101 HTIDP_BASE_URL=http://127.0.0.1:8101 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a hosts/python/run &
PORT=8102 HTIDP_BASE_URL=http://127.0.0.1:8102 HTIDP_DEV=1 HTIDP_ACCOUNTS=bob:b hosts/python/run &
curl -H 'Authorization: Bearer a' -H 'Accept: application/json' http://127.0.0.1:8101/
```
