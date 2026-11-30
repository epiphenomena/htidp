# The Workers host

A host of the protocol in `spec/`, in TypeScript for Cloudflare Workers. It was written from the
spec alone. It runs locally under `wrangler dev`, which needs no Cloudflare account.

## Layout

| path              | what it holds                                                                 |
|-------------------|-------------------------------------------------------------------------------|
| `src/index.ts`    | The Worker: `fetch` and `scheduled`.                                          |
| `src/app.ts`      | Routing, sign-in, CORS, and one handler per resource and action.              |
| `src/jobs.ts`     | Peer checks, fetches and posts, with their retries.                           |
| `src/model.ts`    | The resources (00 §3, 10, 12) built from rows.                                |
| `src/store.ts`    | D1 rows, queries, and the accounts made from `HTIDP_ACCOUNTS`.                |
| `src/net.ts`      | Fetching supplied URLs by the rules of 00 §11.                                |
| `src/html.ts`     | HTML from template functions that escape by default (00 §4).                  |
| `src/http.ts`     | Negotiated answers, ETags, 304, problems.                                     |
| `src/body.ts`     | Reading JSON and form bodies against an action's fields.                      |
| `src/card.ts`     | Cards: building, checking, summaries. `src/vcard.ts`: vCard 4.0 with CRLF.    |
| `migrations/`     | The D1 schema.                                                                |
| `public/`         | The one stylesheet. No page carries script.                                   |

URLs: each account's owner interface is under `/u/<account>`, so another signed-in account
gets 404 there; invites are under `/i/<secret>`, sides under `/c/<secret>`, sign-in at
`/signin`.

## Run

```sh
PORT=8121 HTIDP_BASE_URL=http://127.0.0.1:8121 HTIDP_DEV=1 HTIDP_ACCOUNTS=alice:a hosts/ts/run
```

`run` follows the profile in `hosts/README.md`. It installs the node modules on the first run,
applies the migrations in `migrations/` to a local D1 database, and starts `wrangler dev` on
127.0.0.1:$PORT. The profile's variables become Worker vars through an env file in the data
directory. With `HTIDP_DATA` set, the database lives in `$HTIDP_DATA/wrangler`; unset, it lives
in a temporary directory that is removed on exit. `SIGTERM` or `SIGINT` stops everything it
started.

Retries run from a Cron Trigger every minute, driven by the `due` column of the `jobs` table.
`wrangler dev` does not fire cron, so `run` calls `/__scheduled` every 2 seconds. The first try of
any background job runs at once in `ctx.waitUntil`, and the first peer check is tried about 0.1,
0.4, 1.1, 2.6 and 6.1 seconds after connect, so it lands inside 10 seconds without cron.

`wrangler dev` stays local. `run` sets `WRANGLER_SEND_METRICS=false` and
`CLOUDFLARE_CF_FETCH_ENABLED=false`, so wrangler sends no usage reports and does not fetch the
`request.cf` data from Cloudflare. No login is needed and none is made.

No Durable Object is used. Every write that must not race (spending an invite use, claiming a
job) is one conditional `UPDATE` in D1, which is enough.

## Test

```sh
cd hosts/ts && npm install && npm run check && npm test   # tsc, then node tests
cd suite && uv run pytest --hosts ts                      # the conformance suite
cd suite && uv run pytest --pair ts:python -k "connect or share or end or move"
uv run --script client/tests/flow.py --alice ts --bob python
```

The node tests in `test/` cover cards, vCards, negotiation and form reading.

## Fetching supplied URLs

00 §11 rule 2 asks a host to refuse a URL whose host resolves to a loopback, private,
link-local or other special address. A Worker cannot resolve a name or see the address it
connected to, so this host checks rule 2 on the name and on literal addresses only:

- `localhost` and names under `.localhost` are refused;
- literal IPv4 addresses in 0/8, 10/8, 100.64/10, 127/8, 169.254/16, 172.16/12, 192.168/16 and
  224/4 and above are refused;
- literal IPv6 `::`, `::1`, fc00::/7, fe80::/10, ff00::/8, and IPv4-mapped forms of the refused
  IPv4 ranges are refused.

A name that resolves to a private address passes this check. In production that is left to
the platform: a deployed Worker's `fetch` goes out from Cloudflare's network, which does not
route to private or loopback addresses, and Cloudflare refuses a fetch to a bare IP address
of its own network. This was not tested here, since nothing was deployed.

`HTIDP_DEV=1` allows `http` on `localhost` and `127.0.0.1` (rule 1), and fetches to loopback
names and addresses (rule 2). A URL on this host's own base is answered in-process instead of
fetched, since a Worker cannot fetch its own zone through the network.

## Deploy

Not run. These are the steps, for when there is an account.

1. `npx wrangler login`.
2. `npx wrangler d1 create htidp`, and put the `database_id` it prints into `wrangler.toml`.
3. `npx wrangler d1 migrations apply htidp --remote`.
4. Set the vars in `wrangler.toml` (`HTIDP_BASE_URL` to the public https URL, `HTIDP_DEV`
   empty, `HTIDP_CLIENT_ORIGIN` to the client's origin), and the accounts as a secret:
   `npx wrangler secret put HTIDP_ACCOUNTS`.
5. `npx wrangler deploy`. Add a custom domain or route for the base URL in the dashboard.

The Cron Trigger in `wrangler.toml` deploys with the Worker.

## What is thin

- No rate limits (10 §9); `HTIDP_DEV` has nothing to turn off.
- Rule 2 is checked on names and literals only, as above.
- 00 §11 rule 3 asks for 5 seconds to connect and 10 for the whole exchange. A Worker cannot
  time the connect apart, so every fetch has one 10-second limit.
- Sessions do not expire; the `sessions` table only grows.
- The forced early check tries use up the retry count: after the fifth, the next waits about
  7 minutes. That still meets "5 tries over 10 minutes", with little to spare.
- A property name ending in a digit is accepted, but its `p-` class does not parse back in
  microformats2.
- A `photo` value of the form `{value, alt}` whose URL is not https cannot round-trip.
