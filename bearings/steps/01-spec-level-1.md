# step 1: the level 1 spec

Write `spec/` for level 1 and a new `README.md`. The design below is settled; the job is to
write it out exactly, find the holes, fill them in the spirit of the principles, and list
every hole filled in `spec/decisions.md` (date, what, why). Do not build any host or client.

Read first: `bearings/plan.md` (principles and levels).

## Files to write

- `README.md`: what HTIDP is, the Alice and Bob story (keep the old README's "Goals" prose,
  `git show 843d700:README.md`), the four levels in a few lines each, repository layout,
  status. Short. State plainly what level 1 does not do (a shared phone number cannot be
  taken back).
- `spec/README.md`: index, reading order, conventions (MUST/SHOULD per RFC 2119).
- `spec/00-principles.md`: representation rules (below).
- `spec/10-connect.md`: invite, handshake, sides, states, changed, end, moved, visitors.
- `spec/11-card.md`: the card.
- `spec/12-owner.md`: the owner interface.
- `spec/names.md`: every link name, action name, `type` value and field, one line each.
- `spec/schemas/*.json`: JSON Schema (2020-12) for every JSON body, requests and responses.
- `spec/examples/*.json`: one or more examples per schema, plus `spec/examples/*.html` for
  the invite page and an active side.
- `spec/decisions.md`.
- `spec/check.py`: a uv script (inline dependencies) that validates every example against
  its schema and exits non-zero on failure. It must pass.

## Representation rules (00-principles)

- HTTPS only; `http://localhost` and `http://127.0.0.1` allowed for development.
- Every resource has two forms at one URL. `Accept: application/json` gets JSON. Anything
  else gets HTML. Responses carry `Vary: Accept`. A side and an invite also answer
  `Accept: text/vcard` with vCard 4 (SHOULD).
- JSON body shape: an object with `type` (string), data members, `links` (object: name ->
  `{href}`) and `actions` (object: name -> `{href, fields}`; `fields` is name ->
  `{type: text|url|json|boolean|integer, required?, max?}`). Every action is a POST.
- HTML form of the same: root element carries `data-type`; a scalar member is an element
  with `data-member="<name>"` whose text is the value; a link is `<a rel="<name>" href>` or
  `<link>`; an action is `<form method="post" action data-action="<name>">` whose inputs
  are named by the fields; a card is an h-card. Pages need no script and load nothing from
  third parties.
- Action requests: hosts MUST accept both `application/x-www-form-urlencoded` and
  `application/json` bodies. A field of type `json` in a form is a JSON string.
- Action responses: to an HTML request, `303 See Other` to the resulting resource. To a JSON
  request, the resulting resource directly (`200`, or `201` with `Location` when created);
  `204` where there is nothing to show.
- Errors: RFC 9457 `application/problem+json`, or an HTML page; same status code either way.
- Must-ignore: unknown members, links, actions, fields and `type` values are ignored, never
  an error. Names defined by this spec are plain tokens; anyone else's are full URLs.
- No version numbers anywhere. A capability exists where its link or action is shown.
- Secret URLs: at least 128 bits from a secure random source in the path; `Cache-Control:
  private`; `Referrer-Policy: no-referrer`; never written to logs in full.
- Fetching a URL someone else supplied: https only, refuse private and loopback addresses
  outside development, short timeouts, size cap (64 KiB for JSON), at most 3 redirects.
- Caching: `ETag` on every GET, `If-None-Match` honoured, `Cache-Control: max-age` says how
  long a peer may wait before asking again; with none, a peer asks at most daily.

## Connect (10-connect)

Terms. A connection between Alice and Bob has two **sides**. Alice's side is a resource on
Alice's host with a secret URL, made for Bob: Bob's host reads it and posts to it. Bob's side
is the mirror. Each host stores its own side and the URL of the other, the **peer**.
Holding a side's URL is the only authentication at level 1.

Invite. Alice's host makes `https://a.example/<path>/<secret>`. It has a use count (default
1) and an expiry (default 7 days). A spent or expired invite answers `410`. JSON:
`type: "invite"`, `name`, `note?` (max 240), `card?` (what Alice shows any holder of the
invite; may be only the name), links `self`, actions `connect` and `leave-card`. Invite
resources send `Access-Control-Allow-Origin: *` so a client can preview one.

Handshake.
1. Bob gives the invite URL to his host (owner interface). Giving it is Bob's approval.
2. Bob's host GETs the invite as JSON, creates Bob's side (secret URL, state `active`, no
   peer yet), and POSTs `connect` with `side` (URL of Bob's side, required), `name`
   (required, max 80), `note?` (max 240), `keys?` (type json; reserved for level 2; level 1
   hosts ignore it).
3. Alice's host checks the invite, creates Alice's side in state `active`, or `pending` when
   the invite was made with review on. It answers `201`, `Location:` Alice's side, body:
   Alice's side.
4. Bob's host stores that URL as the peer. Bob's side now shows `links.peer`.
5. Alice's host, on its first fetch of Bob's side, MUST find `type: "connection"` and
   `links.peer.href` equal to Alice's side URL. If the link is absent it retries with
   backoff; if it stays absent or differs, the connection is treated as ended. This ties the
   two sides together and bounds what a liar can make a host fetch.
6. `connect` is idempotent on `side`: a repeat with the same `side` returns the same
   result and does not spend another use.

A side. JSON: `type: "connection"`, `state` (`pending` | `active`), `name` (what this side's
owner calls themselves to this peer), `card` (present only when `active`; the view this
owner chose for this peer), links `self`, `peer?`, actions `changed`, `end`, `moved`.
`pending` means this side's owner has not approved yet: no card. An ended side answers
`410` for good.

Actions a peer posts to my side:
- `changed`: no fields. "My side changed; fetch it again when convenient." Answer `204`.
  Carries no data, so a forged or replayed one costs a fetch. Receivers may rate limit.
  Senders SHOULD send it when the card, state or peer link changes.
- `end`: no fields. The connection is over. Both sides answer `410` from then on. The ender
  also ends its own side and SHOULD tell the peer; a peer that was never told finds out at
  its next fetch.
- `moved`: field `side` (url, required). "My side for you is now at this URL." The receiver
  MUST fetch the new URL and find `links.peer.href` equal to its own side URL before
  replacing the stored peer; otherwise `409`. The old URL SHOULD answer `308` to the new one
  while the old host still cooperates.

Freshness: conditional GET within the caching rules above; `changed` is the shortcut.

Visitor without a host. The invite page shows the card, offers the vCard, and has the
`leave-card` form: `name` (required), `tel?`, `email?`, `note?`, or one `card` field (json)
in place of the three. It answers with a one-sided connection: a side with no `peer`,
`state: active`, which the visitor can bookmark and which stays current. Alice sees the
visitor as a one-sided contact holding what they typed. `leave-card` spends a use like
`connect`.

Security section: what a leaked side URL exposes and how to end it; the fetch rules; rate
limits on invite and action endpoints; why `changed` carries nothing.

## Card (11-card)

- Model: microformats2 h-card. JSON form is the parsed mf2 item:
  `{"type":["h-card"],"properties":{"name":["Alice Example"],"tel":["+15555550100"],...}}`.
  HTML form is the h-card markup. Every property value is an array.
- Properties level 1 names: `name`, `nickname`, `photo` (URL, fetchable by the peer),
  `tel`, `email`, `url`, `adr` (nested `h-adr`: `street-address`, `locality`, `region`,
  `postal-code`, `country-name`), `org`, `job-title`, `bday`, `note`, `impp`. Any other mf2
  property passes through and is shown or ignored.
- Labelled values: a value is either a string or a nested item
  `{"type":["h-x-labeled"],"properties":{"label":["mobile"],"value":["+1555..."]},"value":"+1555..."}`.
  Consumers MUST accept both. Give the matching HTML. Labels are free text; suggest
  `mobile`, `home`, `work`.
- `tel` in E.164 where possible; `email` bare address, no `mailto:`.
- Mapping table to vCard 4 for the `text/vcard` form.
- The card a peer sees is whatever the owner's view gives that peer; there is no field-level
  request in the protocol.

## Owner interface (12-owner)

Same representation rules. How the owner signs in is the host's business; the
proof-of-concept hosts accept `Authorization: Bearer <token>` for JSON and a cookie session
for HTML, and CORS for a configured client origin. Resources:

- **owner** (the entry URL): `type: "owner"`, `name`, links `card`, `views`, `invites`,
  `connections`.
- **card**: `type: "owner-card"`, `entries`: list of `{id, property, value, label?}` (for
  `adr`, `value` is an object of the h-adr parts). Actions `add-entry`, and per entry
  `update` and `remove` (each entry is its own resource, linked). Entry ids are stable.
- **views**: named sets of entry ids (`Everyone`, `Friends`, `Work` are seeded). A view is
  `{id, name, entries:[id...]}`; actions `create`, `update`, `remove`. Adding an entry to a
  view shares it with every connection on that view.
- **invites**: list; action `create` with `view` (required), `uses?`, `expires?`, `note?`,
  `review?` (boolean). An invite item shows its `url`, uses left, expiry, action `revoke`.
  The client draws the QR code.
- **connections**: list; action `accept` with `invite` (url, required), `view` (required),
  `name?`, `note?`: the host runs the handshake and answers with the new connection. Each
  connection: `type: "owner-connection"`, `id`, `state`, `theirs` (their state, name and
  card as last fetched, with `fetched` time), `petname?` (my own name for them), `view`,
  `also` (entry ids shared beyond the view), `except` (entry ids withheld), `one-sided`
  (boolean), links, actions `approve` (when my side is `pending`), `share` (set `view`,
  `also`, `except`), `rename` (petname), `refresh` (fetch their side now), `end`.
- Lists carry `ETag`; the client polls them at level 1.
- Optional: `export` and `import` on the owner resource (a JSON dump of card, views and
  connections with both URLs of each), which is how a move to a new host is done; after
  import the new host posts `moved` to every peer.

## Done when

- Every file above exists; `uv run --script spec/check.py` passes.
- A reader with only `spec/` could write a host and a client for level 1. Every status code,
  field limit and state change a second implementer would have to guess is written down.
- Examples cover: invite, connect request, side pending, side active, side with labelled
  values, problem, each owner resource and each owner action request.
- `spec/decisions.md` lists every choice made beyond this brief.
- Nothing mentions levels 2 to 4 except the reserved `keys` field and one paragraph in
  `spec/README.md` saying they are to come.

## Style

Plain, short sentences. No "simple", "powerful", "seamless", "robust". Times in examples in
UTC ISO 8601 with `Z`. Example hosts `a.example` and `b.example`. Wrap prose at 100 columns.
Do not commit; report what you wrote, the holes you filled, and anything in this brief you
think is wrong and why.
