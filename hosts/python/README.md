# The Python host

A level 1 host: the peer surface (invites, sides, the handshake, `changed`, `end`, `moved`) and
the owner interface, each in HTML and JSON from the same URLs, plus the vCard form. It follows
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
| `src/htidp_host/render.py` | Form and member markup for the templates                         |
| `src/htidp_host/templates` | One template per resource type                                   |

URLs: `/i/<secret>` for invites, `/c/<secret>` for sides, `/u/<account>/...` for the owner.
Background work (the check of a new peer, `changed`, `end`, `moved`, refetches) runs in one
loop that wakes every second.
