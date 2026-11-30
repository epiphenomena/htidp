# The Python host

A level 4 host: the peer surface (invites, sides, the handshake, `changed`, `end`, `moved`), keys,
messages and calls, and the owner interface, each in HTML and JSON from the same URLs, plus the
vCard form. It follows
the host profile in [../README.md](../README.md).

Starlette and uvicorn serve it, jinja2 writes the pages, httpx makes the requests to other hosts,
and sqlite3 keeps the data. The pages have no script and load nothing from elsewhere.

## Run

```sh
PORT=8101 HTIDP_BASE_URL=http://127.0.0.1:8101 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a hosts/python/run
```

`run` calls `uv run`, which builds the environment on first use. Open
`http://127.0.0.1:8101/` in a browser and sign in with the token (`a`), or use the JSON form:

```sh
curl -H 'Authorization: Bearer a' -H 'Accept: application/json' http://127.0.0.1:8101/
```

With `HTIDP_DATA` unset the data lives in memory and is gone when the host stops. Set it to a
directory to keep `htidp.sqlite` there.

## Calls (level 4)

The host carries call setup through the inbox (40): `signal` is a kind the policy may list, and
the signals of a connection go one at a time, each tried for 60 seconds. The owner's
`ice-servers` resource lists STUN and TURN servers for the client, set by these variables:

| variable               | meaning                                                                          |
|------------------------|----------------------------------------------------------------------------------|
| `HTIDP_STUN_URLS`      | STUN URLs, separated by spaces.                                                  |
| `HTIDP_TURN_URLS`      | TURN URLs, separated by spaces, for a server with a shared secret (coturn).      |
| `HTIDP_TURN_SECRET`    | The shared secret. Credentials last 86,400 s; the username is `expiry:id`, with a random id kept per account, never the account's name. |
| `HTIDP_CF_TURN_KEY_ID` | A Cloudflare Realtime TURN key id. With `HTIDP_CF_TURN_TOKEN`, the host asks Cloudflare for credentials and leaves out its port 53 URLs. |
| `HTIDP_CF_TURN_TOKEN`  | The API token for that key.                                                      |

With none set the list is empty. A list is kept per account and given again until half its
life is gone, so the two forms of a page agree and Cloudflare is asked once in 12 hours. If
Cloudflare does not answer, its servers are left out and nothing is kept.

```sh
HTIDP_STUN_URLS='stun:turn.example:3478' \
HTIDP_TURN_URLS='turn:turn.example:3478?transport=udp turns:turn.example:443?transport=tcp' \
HTIDP_TURN_SECRET='the coturn static-auth-secret' \
PORT=8101 HTIDP_BASE_URL=http://127.0.0.1:8101 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a hosts/python/run
```

`./demo.sh` starts two hosts on 8101 (alice) and 8102 (bob), makes an invite on one, accepts it on
the other, prints the card each holds for the other, and stops them.

## Test

```sh
cd hosts/python
uv run pytest
```

The tests run two or three hosts in one process, wired to each other through one httpx
transport, with a clock the tests move by hand. Every page is read in both forms and held to
`spec/check.py`'s own reader and the schemas in `spec/schemas`.

## Layout

| file                       | what it holds                                                    |
|----------------------------|------------------------------------------------------------------|
| `src/htidp_host/app.py`    | HTTP: negotiation, headers, sign-in, the URL layout, dispatch     |
| `src/htidp_host/host.py`   | The protocol: handshake, checks, fetches, jobs, owner operations |
| `src/htidp_host/web.py`    | Accept, ETags, body parsing, field checks (00)                    |
| `src/htidp_host/cards.py`  | Cards: building, checking, HTML, vCard (11)                       |
| `src/htidp_host/fetch.py`  | Requests to other hosts, under the fetch rules (00, section 11)  |
| `src/htidp_host/store.py`  | sqlite3                                                          |
| `src/htidp_host/calls.py`  | Relay servers for calls: STUN, TURN shared secret, Cloudflare (40) |
| `src/htidp_host/render.py` | Form and member markup for the templates                         |
| `src/htidp_host/templates` | One template per resource type                                   |

URLs: `/i/<secret>` for invites, `/c/<secret>` for sides, `/u/<account>/...` for the owner.
Background work (the check of a new peer, `changed`, `end`, `moved`, refetches) runs in one
loop that wakes every second.
