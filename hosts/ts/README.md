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
| `src/keys.ts`     | Level 2: key sets, JWS, host keys, signed requests (WebCrypto).               |
| `src/messaging.ts`| Level 3: inboxes, messages, delivery, contact form, requests, push, events.   |
| `src/inbox.ts`    | The inbox policy and the check of a post (30 §2-§5), pure.                    |
| `src/webpush.ts`  | Web Push: RFC 8291 encryption and RFC 8292 VAPID, WebCrypto only.             |
| `src/digest.ts`   | Digest times by a zone's clock (32 §3), pure.                                 |
| `src/calls.ts`    | Level 4: relay credentials and Cloudflare's answer (40 §9), pure.             |
| `src/relay.ts`    | Level 4: the `ice-servers` resource, its stored list and turn id.             |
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
job, taking a message's place in a connection) is one conditional statement in D1, which is
enough.

Two more vars, both with defaults in `wrangler.toml` and `run`:

- `HTIDP_EVENTS_WAIT` (default 25): seconds an event stream stays open (decision 181). The
  stream polls the `notices` table every 500 ms, sends a comment every 15 s, and ends at the
  limit; the client reconnects. Under `wrangler dev` a streamed response arrives line by line.
- `HTIDP_VAPID_SUB` (default `mailto:operator@htidp.invalid`): the VAPID subject sent to push
  services. The host's VAPID key is made on first use and kept in `host_values`.

Outgoing posts, retries, digests and pushes run as jobs: tried at once in `ctx.waitUntil`, and
again from `/__scheduled`. Signals (level 4) go in their own lane of a connection's delivery
job, tried at 0, 5, 15 and 35 seconds and failed at 60, and pushed with `TTL: 60`; the two
lanes never wait on each other.

### Level 4: relay servers and the dev clock

The relay vars of `hosts/README.md` (`HTIDP_STUN_URLS`, `HTIDP_TURN_URLS`, `HTIDP_TURN_SECRET`,
`HTIDP_CF_TURN_KEY_ID`, `HTIDP_CF_TURN_TOKEN`) pass through `run` to the Worker. Two are secrets:
`HTIDP_TURN_SECRET` and `HTIDP_CF_TURN_TOKEN`. Deployed, set them with `npx wrangler secret put`;
in local work outside `run`, put them in `.dev.vars`, which is not committed. The URLs and the
key id may be plain vars in `wrangler.toml`.

`GET /u/<account>/ice-servers` answers the list, `no-store`. A shared-secret TURN server gets a
credential per account: HMAC-SHA1 over `expiry:id`, a day long, `id` a random 12 characters
kept on the account. A Cloudflare key is asked for its servers by a POST with the token; URLs on
port 53 are left out, and if the API fails its servers are left out and nothing is kept. A list
is kept on the account and served again until half its life is gone, or the vars change.

With `HTIDP_DEV=1`, `POST /dev/clock` with `{"advance": seconds}` moves this host's clock
forward. The offset is kept in `host_values` and read at the start of each request and each
scheduled run, since a Worker's module state does not outlast its isolate.

### D1 value size

Cloudflare documents a limit of 2,000,000 bytes for a string, blob or row, 100,000 bytes for an
SQL statement, and 100 bound parameters. Local D1 under wrangler 4.169.1 does not enforce the
first: a probe stored and read back text values of 2,000,001 and 3,000,000 bytes, and refused
only a 20,000,000-byte one (`SQLITE_TOOBIG`). An inbox takes 1,500,000 bytes (30 §3), which fits
under the documented limit, so every value goes in as a bound parameter and a message's file box
has its own row in `message_files`, apart from the message.

## Test

```sh
cd hosts/ts && npm install && npm run check && npm test   # tsc, then node tests
cd suite && uv run pytest --hosts ts                      # the conformance suite
cd suite && uv run pytest --pair ts:python -k "connect or share or end or move"
uv run --script client/tests/flow.py --alice ts --bob python
```

The node tests in `test/` cover cards, vCards, negotiation, form reading, the key vectors, the
message vectors, RFC 8291 appendix A, VAPID, digest times across changes of clocks, the call
vectors (the inbox check and the TURN credential), and Cloudflare's answer through a fake API.
`test/relay.test.ts` runs the `ice-servers` list against D1 played by `node:sqlite`, a fake clock
and a fake fetch: reuse until half its life (222), a change of settings, Cloudflare's request and
failures (238), and `no-store` (223). It is type-checked with the Workers types, by
`test/tsconfig.workers.json`.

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
   `npx wrangler secret put HTIDP_ACCOUNTS`. For calls, the relay secrets the same way:
   `npx wrangler secret put HTIDP_TURN_SECRET`, `npx wrangler secret put HTIDP_CF_TURN_TOKEN`.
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
- Each open event stream reads D1 every 500 ms. That is cheap for one owner with a few devices,
  and nothing more was measured. Notices are kept an hour, so a client away longer misses them
  and should read the lists again.
- Digests go out from the cron (once a minute once deployed) or on the owner's next request,
  so a digest can be up to a minute late.
- The production D1 limits (2,000,000 bytes a value or row) are not enforced locally, so a full
  1,500,000-byte message has been stored only under `wrangler dev`.
- The contact form's limit of 3 notes an hour counts by `CF-Connecting-IP`. Behind another proxy
  it would count the proxy.
- Web Push was tested against the vectors and a fake push service only; no real push service
  was contacted.
