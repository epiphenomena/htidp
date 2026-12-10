# 12 The owner interface

The owner interface is what an owner's client uses to talk to the owner's own host: edit the
card, choose who sees what, make invites, accept invites, look after connections. It is
specified so that one client works with any host.

The rules of [00-principles.md](00-principles.md) apply: two forms at one URL, links and actions,
the same status codes. A client finds everything from one URL, the **owner URL**, by following
links. It builds no URLs.

## 1. Signing in

How an owner proves who they are is the host's business. Whatever the host does:

- A request that is not signed in gets `401` in the JSON form, with a `WWW-Authenticate` header.
  In the HTML form the host MAY answer `303` to its sign-in page instead.
- Every owner response carries `Cache-Control: private, no-cache` and `Referrer-Policy:
  no-referrer`. The one exception is `ice-servers` (40, section 9), which carries
  `Cache-Control: no-store` instead, since it holds a live credential.
- A host that signs HTML requests in by cookie MUST refuse a POST whose `Origin` header names
  another origin, or use a hidden form token (00, section 4, rule 10), or both. A refused POST is
  treated as not signed in: `401`. A POST with no `Origin` header is not refused for that alone;
  the session cookie is `SameSite=Lax`, which a cross-site POST does not carry.

The proof-of-concept hosts in this repository all do the following, and a client MAY rely on it
with them:

- JSON: `Authorization: Bearer <token>`. The token is set in the host's configuration.
- HTML: a cookie session, started on a sign-in page that takes the same token. Without a session
  an owner page answers `401` with that page (or `303` to it, as above). It holds a POST form
  with a field named `token`; a right token answers `303` and sets the session cookie.
- CORS, for one client origin named in the host's configuration: `Access-Control-Allow-Origin:
  <that origin>`, `Access-Control-Allow-Headers: Authorization, Content-Type, If-None-Match`,
  `Access-Control-Allow-Methods: GET, HEAD, POST`, `Access-Control-Expose-Headers: ETag,
  Location`, `Vary: Origin`. A preflight `OPTIONS` gets `204`.

## 2. Resources at a glance

| resource     | `type`              | reached by                    | actions                                   |
|--------------|---------------------|-------------------------------|-------------------------------------------|
| owner        | `owner`             | the owner URL                 | `update`, `export`, `import`, `digest` (level 3) |
| card         | `owner-card`        | link `card`                   | `add-entry`                               |
| entry        | `owner-entry`       | item of the card; link `self` | `update`, `remove`                        |
| views        | `owner-views`       | link `views`                  | `create`                                  |
| view summary | `owner-view-summary` | item of views                | none                                      |
| view         | `owner-view`        | link `self` of its summary    | `update`, `remove`, `policy` (level 3)    |
| invites      | `owner-invites`     | link `invites`                | `create`                                  |
| invite       | `owner-invite`      | item of invites; link `self`  | `revoke`                                  |
| connections  | `owner-connections` | link `connections`            | `accept`                                  |
| connection summary | `owner-connection-summary` | item of connections | none                                |
| connection   | `owner-connection`  | link `self` of its summary    | `approve`, `share`, `rename`, `add-note`, `refresh`, `end`, `remove`, `forward`, `verify`, `policy` |
| note         | `owner-note`        | item of a connection's `notes`; link `self` | `update`, `remove`          |
| keys         | `owner-keys`        | link `keys` (level 2)         | `publish`                                 |
| vouches      | `owner-vouches`     | link `vouches` (level 2)      | `add`                                     |
| vouch summary | `owner-vouch-summary` | item of vouches             | none                                      |
| vouch        | `owner-vouch`       | link `self` of its summary    | `update`, `remove`                        |
| messages     | `owner-messages`    | link `messages` of a connection (level 3) | `send`                        |
| message      | `owner-message`     | item of messages; link `self` | none                                      |
| contact form | `owner-contact-form` | link `contact-form` (level 3) | `update`                                 |
| requests     | `owner-requests`    | link `requests` (level 3)     | none                                      |
| request summary | `owner-request-summary` | item of requests        | none                                      |
| request      | `owner-request`     | link `self` of its summary    | `invite`, `delete`                        |
| pushes       | `owner-pushes`      | link `pushes` (level 3)       | `add`                                     |
| push         | `owner-push`        | item of pushes; link `self`   | `remove`                                  |
| events       | (a stream)          | link `events` (level 3)       | none                                      |
| relay servers | `owner-ice-servers` | link `ice-servers` (level 4) | none                                      |

Rules for all of them:

- A list resource holds either its items whole or **summaries** of them; each list says which.
  An item held whole is the same object a GET of the item's `self` gives.
- A **summary** is what a list screen needs to show an item, and a `self` link to the full item.
  Its `type` is the item's `type` with `-summary` added (`owner-connection-summary`). Its
  `actions` is `{}`: the actions, and their options, are on the full item, where they can be
  used. A client that wants to act on an item, or to show more of it, GETs its `self`.
- A list holds summaries where whole items would carry something that grows with anything but
  the item itself: the connections list and the views list, whose items carry one option per
  entry of the card. The card's entries, the invites and a connection's notes are held whole;
  their actions grow with nothing. So the size of every list is bounded by its length.
- A list's `ETag` changes whenever any item or summary in it changes, so that a client that
  polls the list sees every change it shows.
- Lists are not paged at this level. The one exception is level 3's conversation (section 12),
  which grows without bound.
- Every list resource has the links `self` and `owner`.
- Every resource carries an `ETag`. A client learns of changes by asking again with
  `If-None-Match`; there is no push at this level. A client SHOULD NOT poll one resource more
  often than once in 5 seconds. Level 3 adds push and an event stream (32), which tell a client
  when to ask again.
- An id (00, section 13) names its item for as long as the item lives and is never used again.
- An unknown item URL answers `404`. So does any owner URL of another account, to an owner who
  is signed in: one account's URLs, the card's included, are never another's.
- Any change that alters what a peer would see on a side (an entry, a view, a connection's
  `share`) takes effect on that side at once: its `ETag` changes, and the host posts `changed` to
  the peer (10, section 5.1).
- A field that chooses entries or a view carries `options` (00, section 3), so that a page
  offers checkboxes or a menu and nobody types an id:
  - **Entries** (`list`): one option per entry of the card, in the card's order. The value is the
    entry's id. The label SHOULD be the property, the entry's label in brackets when it has one,
    a colon, a space, and the value; an address gives its parts joined by a comma and a space:
    `tel (mobile): +15555550100`, `adr (home): 1 Main Street, Springfield, IL, 62701, USA`.
  - **A view** (`text`): one option per view, in the order of the views list. The value is the
    view's id; the label is its name.

  Because the options name every entry or view, a resource that carries such a field changes
  (and its `ETag` with it) whenever an entry or view is added, changed or removed. A summary
  carries no fields, so a list of summaries changes only when one of its summaries, or one of
  the list's own actions, does.

## 3. Owner

The entry resource. Schema [schemas/owner.json](schemas/owner.json), example
[examples/owner.json](examples/owner.json).

| member | type   | meaning                                                                     |
|--------|--------|-----------------------------------------------------------------------------|
| `type` | string | `owner`                                                                     |
| `name` | string | The owner's name for themselves. 1 to 80 characters.                        |

`name` is the default `name` of new invites and sides, and the `name` of a card that has no
`name` entry (11, section 6). A new host sets it when the owner is set up; the hosts in this
repository start it from the account's name in `HTIDP_ACCOUNTS` (hosts/README.md); a client
SHOULD NOT rely on its exact form.

Links: `self`, `card`, `views`, `invites`, `connections`. All required. A level 2 host also
shows `keys` (section 9) and `vouches` (section 10). A level 3 host also shows `requests` and
`contact-form` (31), `pushes` and `events` (32). A level 4 host also shows `ice-servers` (40,
section 9).

A level 3 host also shows `digest-times` and `zone`, and the action `digest`, which sets them
(32, section 3). Example: [owner.messages.json](examples/owner.messages.json).

### `update`

| field  | type | required | max |
|--------|------|----------|-----|
| `name` | text | yes      | 80  |

Result: the owner, `200`. Sides already made keep the `name` they have.

`export` and `import` are optional. They are in section 8.

## 4. Card

The owner's whole card: every entry, shared with anyone or not. Schema
[schemas/owner-card.json](schemas/owner-card.json), example
[examples/owner-card.json](examples/owner-card.json).

| member    | type | meaning                                             |
|-----------|------|-----------------------------------------------------|
| `type`    | string | `owner-card`                                      |
| `entries` | list of entries | In the owner's order: the order they were added. |

An **entry** is one value of one property. Schema [schemas/owner-entry.json](schemas/owner-entry.json),
examples [owner-entry.json](examples/owner-entry.json), [owner-entry.adr.json](examples/owner-entry.adr.json).

| member     | type             | required | meaning                                               |
|------------|------------------|----------|-------------------------------------------------------|
| `type`     | string           | yes      | `owner-entry`                                         |
| `id`       | id               | yes      | Stable for the life of the entry.                     |
| `property` | string           | yes      | A card property (11, section 2): `tel`, `email`, ...  |
| `value`    | string or object | yes      | The value. For `adr`, an object of the address parts. |
| `label`    | string           | no       | The label (11, section 3). 1 to 40 characters.        |

For `adr`, `value` is `{"street-address": ..., "locality": ..., "region": ..., "postal-code": ...,
"country-name": ...}`, each a string of at most 200 characters, absent when empty.

A new entry is in no view. Nobody sees it until the owner puts it in a view or adds it to a
connection.

### `add-entry` (on the card)

| field            | type | required | max   | meaning                                         |
|------------------|------|----------|-------|-------------------------------------------------|
| `property`       | text | yes      | 64    | Lower-case letters, digits, hyphens; starts with a letter. |
| `value`          | text | no       | 1,024 | The value. Required unless `property` is `adr`. |
| `label`          | text | no       | 40    |                                                 |
| `street-address` | text | no       | 200   | For `adr` only.                                 |
| `locality`       | text | no       | 200   | For `adr` only.                                 |
| `region`         | text | no       | 200   | For `adr` only.                                 |
| `postal-code`    | text | no       | 200   | For `adr` only.                                 |
| `country-name`   | text | no       | 200   | For `adr` only.                                 |

The address parts are flat fields, in the form body and in the JSON body alike, so that a plain
HTML form can send them. For `adr`, `value` is ignored and at least one part MUST be given. For
any other property the parts are ignored.

The host answers `422` when: `property` is not a valid name; `value` is missing or empty for a
property other than `adr`; an `adr` has no parts; `photo` is not an `https` URL; `url` is not an
`http` or `https` URL; `impp` is not a URI; `email` has no `@`; `bday` is not `YYYY-MM-DD` or
`--MM-DD`. Other properties take any text.

Result: the new entry, `201`. To an HTML request, `303` to the card.

Examples: [owner-card_add-entry.json](examples/owner-card_add-entry.json),
[owner-card_add-entry.adr.json](examples/owner-card_add-entry.adr.json).

### `update` (on an entry)

Fields: `value` and `label` for an entry that is not `adr`; `label` and the five address parts
for one that is. None is required. A field left out stays as it was. An empty `label` removes the
label. An empty address part removes that part. An empty `value` gets `422`; to drop an entry,
remove it. `property` cannot be changed.

Result: the entry, `200`. To an HTML request, `303` to the card. The same `422` rules as
`add-entry`. Example: [owner-entry_update.json](examples/owner-entry_update.json).

### `remove` (on an entry)

No fields. The entry is deleted, and its id is taken out of every view and every connection's
`also` and `except`. Answer `204`; to an HTML request, `303` to the card.

## 5. Views

A view is a named set of entries. Every invite and every connection has one view. Schema
[schemas/owner-views.json](schemas/owner-views.json), [schemas/owner-view.json](schemas/owner-view.json),
[schemas/owner-view-summary.json](schemas/owner-view-summary.json);
examples [owner-views.json](examples/owner-views.json), [owner-view.json](examples/owner-view.json),
[owner-view-summary.json](examples/owner-view-summary.json).

The list: `type: "owner-views"`, `views`: list of view summaries (section 2). A view summary
has `type: "owner-view-summary"` and the view's `id`, `name` and `entries`, as below; its one
link is `self`, the view. The view's `update` and `remove` are on the view itself.

| member    | type        | meaning                                                  |
|-----------|-------------|----------------------------------------------------------|
| `type`    | string      | `owner-view`                                             |
| `id`      | id          |                                                          |
| `name`    | string      | 1 to 40 characters. Names need not be unique.            |
| `entries` | list of ids | The entries in the view. Order does not matter.          |

A new owner starts with three views named `Everyone`, `Friends` and `Work`, each empty. They are
ordinary views: the owner can rename or remove them, and their names mean nothing to the host.

Adding an entry to a view shares it, at once, with every connection on that view and on every
live invite that uses it. Taking it out stops showing it from the next fetch on.

### `create` (on views)

| field     | type | required | max    | meaning                                       |
|-----------|------|----------|--------|-----------------------------------------------|
| `name`    | text | yes      | 40     |                                               |
| `entries` | list | no       |        | Entry ids, with options (section 2). Default: empty. |

Result: the new view, `201`. To an HTML request, `303` to the views list. `422` when an id in
`entries` is not an entry of the card.

### `update` (on a view)

Fields `name` (text, max 40) and `entries` (list, with options), neither required. A field left
out stays as it was. `entries` replaces the whole set; its current value is the view's
`entries`, so the page shows the view's entries ticked. An empty `name` gets `422`.

Result: the view, `200`. To an HTML request, `303` to the views list.

### `remove` (on a view)

No fields. `409` while any connection that has not ended, or any live invite, uses the view; the
owner moves them first. Otherwise `204`; to an HTML request, `303` to the views list. A view
removed is taken out of the `views` of every vouch (section 10).

Examples: [owner-views_create.json](examples/owner-views_create.json),
[owner-view_update.json](examples/owner-view_update.json).

### Message policy (level 3)

A level 3 host shows on each view the policy its connections use by default (30, section 2.1):

| member     | type    | meaning                                                         |
|------------|---------|-----------------------------------------------------------------|
| `may-send` | boolean | Whether contacts on this view may send messages.                |
| `kinds`    | list    | The kinds they may send: `text`, and any of `file` and `request`; at level 4 also `signal`, "may call me" (40, section 5). |
| `urgency`  | string  | The highest urgency they may use: `interrupt`, `digest` or `hold`. |

A new view, and every view of an owner when the host first comes to level 3, has `may-send`
true, `kinds` `["text"]` and `urgency` `digest`. A view summary does not carry the policy.

### `policy` (on a view, level 3)

| field      | type    | required | meaning                                                   |
|------------|---------|----------|-----------------------------------------------------------|
| `may-send` | boolean | no       |                                                           |
| `kinds`    | list    | no       | Options: `text`, `file`, `request`; and `signal` at level 4. |
| `urgency`  | text    | no       | Options: `interrupt`, `digest`, `hold`.                   |

A field left out stays as it was; `text` is put back into `kinds` when it is left out of the
list. `422` for a kind or urgency not among the options. Every connection that uses the view's
policy changes with it, and the host posts `changed` to each of their peers (30, section 2.1).

Result: the view, `200`. To an HTML request, `303` to the view.

Schema: [schemas/owner-view_policy.json](schemas/owner-view_policy.json). Examples:
[owner-view.policy.json](examples/owner-view.policy.json) and its HTML twin
[owner-view.policy.html](examples/owner-view.policy.html),
[owner-view_policy.json](examples/owner-view_policy.json).

## 6. Invites

The owner's invites that can still be used. An invite that is spent, expired or revoked leaves
the list, and its item URL answers `404`. Connections already made from it are not affected.
Schema [schemas/owner-invites.json](schemas/owner-invites.json),
[schemas/owner-invite.json](schemas/owner-invite.json); examples
[owner-invites.json](examples/owner-invites.json), [owner-invite.json](examples/owner-invite.json).

The list: `type: "owner-invites"`, `invites`: list of invites, newest first.

| member      | type    | required | meaning                                                     |
|-------------|---------|----------|-------------------------------------------------------------|
| `type`      | string  | yes      | `owner-invite`                                              |
| `id`        | id      | yes      |                                                             |
| `url`       | URL     | yes      | The invite URL to hand over (10, section 2). The client draws the QR code from it. |
| `name`      | string  | yes      | The name the invite shows.                                  |
| `note`      | string  | no       | The note the invite shows.                                  |
| `view`      | id      | yes      | The view a connection made from it gets.                    |
| `review`    | boolean | yes      | Whether the owner approves each connection.                 |
| `uses-left` | integer | yes      | 1 or more.                                                  |
| `expires`   | time    | yes      |                                                             |
| `created`   | time    | yes      |                                                             |

The invite refers to its view; it is not a copy. Changing the view changes what the invite shows
and what its connections will get.

### `create` (on invites)

| field     | type    | required | max       | default        | meaning                             |
|-----------|---------|----------|-----------|----------------|-------------------------------------|
| `view`    | text    | yes      |           |                | A view id, with options (section 2). |
| `name`    | text    | no       | 80        | the owner's `name` | What the invite calls the owner. |
| `uses`    | integer | no       | 1,000     | 1              | At least 1.                         |
| `expires` | integer | no       | 2,592,000 | 604,800        | Seconds from now. At least 60.      |
| `note`    | text    | no       | 240       | none           |                                     |
| `review`  | boolean | no       |           | `false`        |                                     |

Result: the new invite, `201`. To an HTML request, `303` to the new invite's page. `422` for an
unknown view or a number out of range.

Examples: [owner-invites_create.json](examples/owner-invites_create.json),
[owner-invites_create.minimal.json](examples/owner-invites_create.minimal.json).

### `revoke` (on an invite)

No fields. The invite URL answers `410` from now on. Answer `204`; to an HTML request, `303` to
the invites list.

## 7. Connections

Schema [schemas/owner-connections.json](schemas/owner-connections.json),
[schemas/owner-connection-summary.json](schemas/owner-connection-summary.json),
[schemas/owner-connection.json](schemas/owner-connection.json). Examples
[owner-connections.json](examples/owner-connections.json) (and its HTML twin
[owner-connections.html](examples/owner-connections.html)),
[owner-connection-summary.json](examples/owner-connection-summary.json),
[owner-connection.json](examples/owner-connection.json),
[owner-connection.pending.json](examples/owner-connection.pending.json),
[owner-connection.one-sided.json](examples/owner-connection.one-sided.json),
[owner-connection.ended.json](examples/owner-connection.ended.json).

The list: `type: "owner-connections"`, `connections`: list of connection summaries (section 2),
newest first. It holds ended connections too, until the owner removes them.

A **connection summary** is what a contacts list shows:

| member      | type        | required | meaning                                                       |
|-------------|-------------|----------|---------------------------------------------------------------|
| `type`      | string      | yes      | `owner-connection-summary`                                    |
| `id`        | id          | yes      | The connection's id.                                          |
| `state`     | string      | yes      | As on the connection.                                         |
| `one-sided` | boolean     | yes      | As on the connection.                                         |
| `petname`   | string      | no       | As on the connection.                                         |
| `theirs`    | object      | yes      | Cut down (below).                                             |
| `was`       | list of URLs | no      | As on the connection.                                         |
| `verified`  | string      | no       | As on the connection (level 2).                               |
| `last-message` | object   | no       | Level 3: the newest message of the conversation (section 12), absent while it is empty: its `seq`, `at` and `direction`. |

Its `theirs` holds `name`, `state`, `note` and `fetched` as the connection's `theirs` does, and
two members made from their card in place of the card itself:

| member    | type   | required | meaning                                                          |
|-----------|--------|----------|------------------------------------------------------------------|
| `summary` | string | no       | One line about them, 1 to 120 code points, for a list row: for example their organisation and first phone number. The host makes it from their card; when the card gives nothing, it MAY use `theirs.note`. How the line is made is the host's choice, and a client shows it as it is. |
| `photo`   | URL    | no       | The URL of the first `photo` of their card, when it is an `https` URL. |

Its links are the connection's `self`, `side`, `peer` and `messages`, shown when the connection
shows them. They and `was` are carried so that a client can find a connection by its side
(section 8) without a GET for each item, and so that a list of conversations, with
`last-message`, needs no GET for each item either. Its `actions` is `{}`.

A summary changes whenever what it carries changes: a petname, a state, a fetch that changes
their card, a move, a message sent or taken. The list's `ETag` changes with it. A change of
`delivery` on a message alone does not change the summary.

A **connection**, at the `self` of its summary:

| member      | type        | required | meaning                                                       |
|-------------|-------------|----------|---------------------------------------------------------------|
| `type`      | string      | yes      | `owner-connection`                                            |
| `id`        | id          | yes      |                                                               |
| `state`     | string      | yes      | The state of my side: `pending`, `active` or `ended`.         |
| `name`      | string      | yes      | What I call myself on my side.                                |
| `theirs`    | object      | yes      | What I know of them (below).                                  |
| `petname`   | string      | no       | My own name for them. They never see it. 1 to 80 characters.  |
| `view`      | id          | yes      | The view they get.                                            |
| `also`      | list of ids | yes      | Entries shared with them beyond the view. May be empty.       |
| `except`    | list of ids | yes      | Entries of the view withheld from them. May be empty.         |
| `one-sided` | boolean     | yes      | `true` for a visitor who left a card (10, section 8).         |
| `created`   | time        | yes      |                                                               |
| `was`       | list of URLs | no      | URLs my side had before a move (section 8).                   |
| `verified`  | string      | with `theirs.keys` | Level 2: `no`, `safety-number` or `in-person` (20, section 10). Set by `verify`; `no` until then. |
| `safety-number` | string  | no       | Level 2: the safety number of my root and theirs (20, section 10.2), when I have published a key set and `theirs.keys` is held. |
| `policy`    | string      | level 3, unless one-sided | `view` when the view's message policy applies, `own` when this connection has its own. |
| `may-send`  | boolean     | with `policy` | The policy in force (30, section 2.1): the view's or its own. |
| `kinds`     | list        | with `policy` | As `may-send`.                                       |
| `urgency`   | string      | with `policy` | As `may-send`.                                       |
| `notes`     | list of notes | no      | What I keep about them (below), in the order added. Absent while there are none. |

`theirs`:

| member    | type   | required | meaning                                                          |
|-----------|--------|----------|------------------------------------------------------------------|
| `state`   | string | no       | The state of their side as last fetched: `pending`, `active`, or `ended` once it answered `410`. Absent when `one-sided`, and before the first fetch. |
| `name`    | string | yes      | Their name: from their side as last fetched; before that, from `connect` or the invite. |
| `note`    | string | no       | The note that came with `connect`, `leave-card` or the invite.   |
| `card`    | card   | no       | Their card as last fetched; for a visitor, the card they left.   |
| `fetched` | time   | no       | When their side last answered `200` or `304`; for a visitor, when they left the card. |
| `keys`    | object | no       | Level 2: their key set as held (20, section 8.3), below. Absent until one is held. |
| `vouches` | list of JWSs | no | Level 2: the flat list of their side's `vouches` resource (21, section 5.1) as last fetched. Present only with `keys`; absent when their side shows no `vouches` link. The host has checked its shape, not the chains: the client checks every chain (21, section 5.2). |

`theirs.keys`:

| member     | type    | required | meaning                                                          |
|------------|---------|----------|------------------------------------------------------------------|
| `jws`      | string  | yes      | The key set held for them: the one in force.                     |
| `seq`      | integer | yes      | Its `seq`.                                                       |
| `root-kid` | kid     | yes      | The kid of its root.                                             |
| `conflict` | string  | no       | Another key set with the same root and `seq` (outcome `conflict`). Cleared by a higher `seq`. |
| `offered`  | string  | no       | The newest key set seen under another root (outcome `new-root`). Not in force until adopted by `verify`. |

A client parses `jws` to show their devices. The host has checked every key set it shows here by
20, section 7.3. Example of a keyed connection:
[owner-connection.keyed.json](examples/owner-connection.keyed.json) and its HTML twin
[owner-connection.keyed.html](examples/owner-connection.keyed.html).

What they see is the card built from `view`, `also` and `except` (11, section 6): the entries of
the view, plus `also`, minus `except`. `except` wins over `also`.

Links:

| link   | when shown                             | target                               |
|--------|----------------------------------------|--------------------------------------|
| `self` | always                                 | this connection                      |
| `side` | unless ended                           | my side, as they see it (10, section 4) |
| `peer` | when the peer is known and not ended   | their side. The owner interface shows the URL; a side shows only its digest (10, section 4.2). |
| `messages` | level 3, unless one-sided          | the conversation (section 12)        |

Actions, and when each is shown. Posting an action that is not shown gets `409`.

| action    | shown when                                               |
|-----------|----------------------------------------------------------|
| `approve` | `state` is `pending`                                     |
| `share`   | `state` is `pending` or `active`                         |
| `rename`  | always                                                   |
| `add-note` | the connection has not been forwarded                   |
| `refresh` | `state` is not `ended` and the connection is not one-sided |
| `end`     | `state` is `pending` or `active`                         |
| `remove`  | `state` is `ended`                                       |
| `forward` | optional (section 8); `state` is `pending` or `active`   |
| `verify`  | level 2; `theirs.keys` is held and `state` is not `ended` |
| `policy`  | level 3; not one-sided and `state` is not `ended`        |

Once a connection has been forwarded (section 8), only `rename` and `remove` are shown, and its
notes show no actions.

When a connection ends, by either owner, the host keeps the item with `state: "ended"` and what
it last held of `theirs`, until the owner removes it.

### `accept` (on connections)

Runs the handshake of 10, section 3, as the invited side.

| field    | type | required | max   | default            | meaning                                |
|----------|------|----------|-------|--------------------|----------------------------------------|
| `invite` | url  | yes      | 2,048 |                    | The invite URL the owner was given.    |
| `view`   | text | yes      |       |                    | The view the inviter will get, with options (section 2). |
| `name`   | text | no       | 80    | the owner's `name` | What I call myself to them.            |
| `note`   | text | no       | 240   | none               | A line to them.                        |

The host does steps 2 to 4 of the handshake before it answers. A level 2 host first removes a
fragment from `invite` (20, section 10.1), and sends the owner's key set in `connect` when there
is one (20, section 8.2).

| outcome                                                                  | answer                         |
|--------------------------------------------------------------------------|--------------------------------|
| The handshake worked.                                                    | `201`, the new connection      |
| `invite` is not a URL the host may fetch (it fails rule 1 of 00 §11, or its host is an address literal that rule 2 refuses); unknown view; a field too long. | `422` |
| The invite could not be fetched, is not an invite, or `connect` failed.  | `502`, with `peer-status` when the other host answered (a dead invite gives `peer-status: 410`) |

To an HTML request, success is `303` to the new connection. On `502` nothing is left behind but
the side made for the attempt, which answers `410` from then on (10, section 3): no connection is
listed.

The new connection has `state: "active"`, and `theirs` filled from the side the other host
returned: `theirs.state` is `pending` when the inviter reviews. `theirs.note` is the invite's
`note`. Accepting the same invite twice makes two connections and spends two uses.

Example: [owner-connections_accept.json](examples/owner-connections_accept.json).

### `approve`

No fields. My side goes from `pending` to `active` and shows its card. Result: the connection,
`200`.

### `share`

| field    | type | required | meaning                                          |
|----------|------|----------|--------------------------------------------------|
| `view`   | text | no       | A view id, with options (section 2).             |
| `also`   | list | no       | Entry ids, with options (section 2).             |
| `except` | list | no       | Entry ids, with options (section 2).             |

A field left out stays as it was. A list replaces the old list. The current values are the
connection's `view`, `also` and `except`: the page shows the connection's view selected and its
`also` and `except` entries ticked. An empty `view` is the same as leaving it out; a connection
always has a view. `422` for an unknown view or entry id. The HTML form carries
`_lists=also` and `_lists=except` (00, section 4, rule 10), so that unticking every box empties
the list. Result: the connection, `200`. On a `pending` connection it sets what will show once
approved.

Example: [owner-connection_share.json](examples/owner-connection_share.json).

### `rename`

| field     | type | required | max | meaning                                      |
|-----------|------|----------|-----|----------------------------------------------|
| `petname` | text | no       | 80  | Empty or left out: remove the petname.       |

Result: the connection, `200`. Example: [owner-connection_rename.json](examples/owner-connection_rename.json).

### Notes

A note is something the owner keeps about the other person: most often a value they sent in a
reply (41, section 5), such as an address given during a call. It has the shape of a card entry
(section 4). Schema [schemas/owner-note.json](schemas/owner-note.json), examples
[owner-note.json](examples/owner-note.json), [owner-note.adr.json](examples/owner-note.adr.json);
a connection with notes: [owner-connection.notes.json](examples/owner-connection.notes.json) and
its HTML twin [owner-connection.notes.html](examples/owner-connection.notes.html).

| member     | type             | required | meaning                                               |
|------------|------------------|----------|-------------------------------------------------------|
| `type`     | string           | yes      | `owner-note`                                          |
| `id`       | id               | yes      | Stable for the life of the note.                      |
| `property` | string           | yes      | A card property (11, section 2).                      |
| `value`    | string or object | yes      | As an entry's: for `adr`, an object of the address parts. |
| `label`    | string           | no       | 1 to 40 characters.                                   |
| `from`     | string           | no       | The id of the `reply` message (30, section 4.1) the value came in. |
| `at`       | time             | yes      | When the host stored the note.                        |

Link: `self`. Actions: `update` and `remove`, shown unless the connection has been forwarded.

Notes are the owner's alone, as `petname` is. No side, card, vCard, inbox or message carries
them, and the host sends them nowhere. Adding, changing or removing a note changes nothing a peer
sees: no side's `ETag` changes, and no `changed` is posted. The connection's `ETag` changes; the
summary does not carry notes, so the connections list does not.

A connection holds at most 100 notes. They stay while the connection is ended, and go when it is
removed.

#### `add-note` (on a connection)

The fields of `add-entry` (section 4), and one more:

| field  | type | required | max | meaning                                                   |
|--------|------|----------|-----|-----------------------------------------------------------|
| `from` | text | no       | 64  | The id of the reply the value came in: 22 to 64 characters of `A-Z a-z 0-9 _ -`. |

The host answers `422` as `add-entry` does, and when `from` is not of that form. It checks the
form only: a reply that came over the data channel (41, section 3) never reached the host. It
answers `409` when the connection already holds 100 notes. It does not refuse a note that repeats
one it holds; a client that does not want two leaves it out.

Result: the new note, `201`. To an HTML request, `303` to the connection. Schema
[schemas/owner-connection_add-note.json](schemas/owner-connection_add-note.json). Examples:
[owner-connection_add-note.json](examples/owner-connection_add-note.json),
[owner-connection_add-note.adr.json](examples/owner-connection_add-note.adr.json).

#### `update` (on a note)

As `update` on an entry (section 4): `value` and `label` for a note that is not `adr`, `label`
and the five address parts for one that is. `property`, `from` and `at` cannot be changed. Result:
the note, `200`. To an HTML request, `303` to the connection. Example:
[owner-note_update.json](examples/owner-note_update.json).

#### `remove` (on a note)

No fields. Answer `204`; to an HTML request, `303` to the connection.

### `refresh`

No fields. The host fetches their side now, whatever `max-age` it holds, and applies the result
as 10, section 5 says, before it answers.

| the fetch                    | answer                                                        |
|------------------------------|---------------------------------------------------------------|
| `200` or `304`               | `200`, the connection, with `theirs` up to date               |
| `410`                        | `200`, the connection, now with `state: "ended"`              |
| failed                       | `502`; the connection is unchanged                            |

At level 2, `refresh` also fetches their `keys` (20, section 8.1).

### `verify` (level 2)

Records how the owner checked their root (20, section 10), and adopts an offered new root.

| field      | type | required | meaning                                                         |
|------------|------|----------|-----------------------------------------------------------------|
| `verified` | text | yes      | Options `no` ("Not verified"), `safety-number` ("Safety numbers match"), `in-person` ("Met in person"). The current value is the connection's `verified`. |
| `root-kid` | text | yes      | The root this is about. Options: `theirs.keys.root-kid`, then `theirs.keys.offered`'s root kid when there is one; each labelled with its kid. |

- `root-kid` the current root: sets `verified`.
- `root-kid` the offered root: the offered key set takes the place of the held one, `offered` and
  `conflict` are cleared, and `verified` is set as posted. This is the only way a connection
  takes a new root.
- `root-kid` anything else: `422`. It names the root the owner was looking at, so a root that
  changed in the meantime is not verified by mistake.

Result: the connection, `200`. Example:
[owner-connection_verify.json](examples/owner-connection_verify.json).

### `policy` (level 3)

Sets the message policy of this one connection (30, section 2.1).

| field      | type    | required | meaning                                                   |
|------------|---------|----------|-----------------------------------------------------------|
| `use-view` | boolean | no       | `true`: go back to the view's policy, and ignore the other fields. |
| `may-send` | boolean | no       |                                                           |
| `kinds`    | list    | no       | Options: `text`, `file`, `request`; and `signal` at level 4. |
| `urgency`  | text    | no       | Options: `interrupt`, `digest`, `hold`.                   |

Without `use-view`, the connection gets its own policy (`policy` `own`): the policy in force,
with the fields given put in. A field left out stays as it was, and `text` is always in `kinds`.
`422` for a kind or urgency not among the options. A change of view does not undo an own policy.
The host posts `changed` to the peer (30, section 2.1).

Blocking a contact is `may-send` false: their host then finds no `inbox` link on my side.

Result: the connection, `200`. To an HTML request, `303` to the connection.

Schema: [schemas/owner-connection_policy.json](schemas/owner-connection_policy.json). Examples:
[owner-connection.messages.json](examples/owner-connection.messages.json) and its HTML twin
[owner-connection.messages.html](examples/owner-connection.messages.html),
[owner-connection_policy.json](examples/owner-connection_policy.json).

### `end`

No fields. Ends the connection as 10, section 6 says: my side answers `410` at once, and the host
tells the peer. Result: the connection, `200`, with `state: "ended"`.

### `remove`

No fields. Deletes an ended connection and everything held of `theirs`. Answer `204`; to an HTML
request, `303` to the connections list.

## 8. Moving to another host (optional)

A host MAY offer `export` and `import` on the owner resource, and `forward` on each connection.
A host that offers one SHOULD offer all three. Together they are how an owner moves.

### `export` (on the owner)

No fields. Answer: `200` with the dump as `application/json` and `Content-Disposition:
attachment; filename="htidp-export.json"`, to every request, whatever its `Accept`. This is the
one action whose HTML answer is not a `303`: the browser saves the file.

The dump (schema [schemas/export.json](schemas/export.json), example
[examples/export.json](examples/export.json)):

| member        | meaning                                                                     |
|---------------|-----------------------------------------------------------------------------|
| `type`        | `export`                                                                    |
| `exported`    | time                                                                        |
| `name`        | the owner's `name`                                                          |
| `entries`     | list of `{id, property, value, label?}`, in order                           |
| `views`       | list of `{id, name, entries}`                                               |
| `connections` | list, one per connection that is `pending` or `active` (below)              |

Each connection: `id`, `state`, `name`, `petname?`, `view`, `also`, `except`, `one-sided`,
`created`, `side` (the URL of my side), `peer?` (the URL of theirs), `was?`, `verified?`,
`theirs?` (`name`, `note?`, `card?`, `fetched?`, `keys?`), and `notes?`, a list of `{id, property,
value, label?, from?, at}` in order (section 7), absent while there are none. Invites and ended
connections are not exported.

Import checks each note as `add-note` does, and `422` for one that fails or for more than 100 on
one connection. It keeps each note's `from` and `at`, and its id where it can.

At level 2 the dump also holds `keys`, the owner's key set as a JWS, when there is one. Import
serves it at once and holds each connection's `theirs.keys` and `verified` as given, after
checking every key set by 20, section 7.3 (`422` when one fails). It does not check that the
owner's key set lists the new host's key: the owner publishes one that does (20, section 12). A
key set the owner has already published at this host stays when it has the dump's root and a
higher `seq`; a published key set does not make the owner "not empty".

At level 2 the dump also holds `vouches`, a list of `{id, chain, views}`, one for each vouch
(section 10). Import checks each chain as `add` does and keeps its views; a vouch that fails is
`422`.

The dump holds every side URL. It is as secret as all of them together.

### `import` (on the owner)

| field  | type | required | max       | meaning          |
|--------|------|----------|-----------|------------------|
| `data` | json | yes      | 4,194,304 | An export dump.  |

The request body may be up to 4 MiB plus 64 KiB.

- `409` if the owner already has a connection or an entry. Import is for a new, empty owner.
- `422` if `data` is not a dump, or refers to an entry or view it does not hold.
- A missing or oversized `data` is `422` before the `409`. Whether `data` is a dump is read
  only after it: an owner who is not empty gets `409` whatever the dump holds.
- Otherwise the host sets `name`, replaces the views with those of the dump, and creates the
  entries and connections. It keeps the ids of the dump where it can; where it cannot, it keeps
  every reference pointing at the same thing. It revokes the owner's live invites first, since
  they name views that are about to be replaced.

For each connection the host makes a new side with a new secret URL, in the state the dump gives,
with the dump's `peer` as its peer, so that the side's `peer` member is the digest of that URL
(10, section 4.2). It records the dump's `side`, and anything in the
dump's `was`, in the connection's `was`.

Result: the owner, `200`. To an HTML request, `303` to the owner.

After it answers, the host posts `moved` (10, section 7) to each `peer`, with the new side URL,
and repeats as that section says.

Example: [owner_import.json](examples/owner_import.json).

### `forward` (on a connection, at the old host)

| field  | type | required | max   | meaning                              |
|--------|------|----------|-------|--------------------------------------|
| `side` | url  | yes      | 2,048 | The new URL of my side.              |

From now on the old host answers a GET of the old side URL with `308` to `side`, and `404` on the
old side's action URLs. It stops posting to the peer for this connection, and stops fetching
theirs. Result: the connection, `200`. Example:
[owner-connection_forward.json](examples/owner-connection_forward.json).

A forwarded connection keeps its `state` and its links, and shows only `rename` and `remove`; every
other action gets `409`. It is not exported again. `remove` ends the forwarding: the old side URL
then answers `404`, not `410`, because the connection did not end.

### The move, start to finish

1. The client posts `export` at the old host and keeps the dump.
2. The client posts `import` at the new host with the dump.
3. The client reads the connections list at the new host. Each summary has a `side` link (the
   new URL) and a `was` list (the old URL).
4. For each, the client finds the summary in the old host's list whose `side` link is in `was`,
   follows its `self`, and posts `forward` there with the new URL.
5. The new host tells every peer with `moved`. Peers that fetch the old URL in the meantime are
   sent on by the `308`.

A visitor's bookmark to a one-sided side keeps working only through the `308`, for as long as the
old host forwards.

At level 2 the client also publishes, at the new host, a key set that lists the new host key
(20, section 12).

## 9. Keys (level 2)

The owner's key set, and this account's host key. Reached by the owner's link `keys`. Schema
[schemas/owner-keys.json](schemas/owner-keys.json), examples
[owner-keys.json](examples/owner-keys.json) and its HTML twin
[owner-keys.html](examples/owner-keys.html).

| member     | type    | required          | meaning                                                   |
|------------|---------|-------------------|-----------------------------------------------------------|
| `type`     | string  | yes               | `owner-keys`                                              |
| `jws`      | string  | once published    | The owner's current key set (20, section 7).              |
| `seq`      | integer | once published    | Its `seq`.                                                |
| `root-kid` | kid     | once published    | The kid of its root.                                      |
| `host-key` | key     | yes               | The public half of the key this host would sign with for this account. A key set the owner publishes must list it. |
| `host-kid` | kid     | yes               | The kid of `host-key`.                                    |

Links: `self`, `owner`. The host never holds the root or any device key, and this resource
never shows a private key.

`host-key` changes when the host rotates its key (20, section 6). Until a published key set lists
the new one, the host goes on signing with the old.

### `publish`

| field      | type    | required | max    | meaning                                                  |
|------------|---------|----------|--------|----------------------------------------------------------|
| `jws`      | text    | yes      | 16,382 | The new key set.                                         |
| `new-root` | boolean | no       |        | `true` to replace the root: a new identity (20, section 11). |

The host answers `422`, with `errors` naming `jws`, when:

- the key set fails 20, section 7.3 (the `detail` MAY give the reason name);
- a key set is already published, its root differs, and `new-root` is not `true`;
- the root is the same and `seq` is not higher than the published one;
- `hosts` does not list `host-key` with `peer-requests`, with an `until` still to come.

Otherwise the host stores it, serves it at the `keys` link of every side (20, section 8.1),
changes the `ETag` of every side, and posts `changed` to every peer. Result: the keys resource,
`200`; to an HTML request, `303` to it.

Example: [owner-keys_publish.json](examples/owner-keys_publish.json).

## 10. Vouches (level 2)

The vouches the owner holds: chains by which an organisation stands behind the owner's root (21).
Reached by the owner's link `vouches`. Schemas
[schemas/owner-vouches.json](schemas/owner-vouches.json),
[schemas/owner-vouch-summary.json](schemas/owner-vouch-summary.json),
[schemas/owner-vouch.json](schemas/owner-vouch.json); examples
[owner-vouches.json](examples/owner-vouches.json) and
[owner-vouches.html](examples/owner-vouches.html),
[owner-vouch-summary.json](examples/owner-vouch-summary.json),
[owner-vouch.json](examples/owner-vouch.json) and [owner-vouch.html](examples/owner-vouch.html).

The list: `type: "owner-vouches"`, `vouches`: list of vouch summaries (section 2), at most 8.
Summaries, because each vouch carries one option per view. A summary has `type:
"owner-vouch-summary"` and the vouch's `id`, `org`, `role` and `until`; its one link is `self`.

| member  | type        | meaning                                                         |
|---------|-------------|-----------------------------------------------------------------|
| `type`  | string      | `owner-vouch`                                                   |
| `id`    | id          | The host's id for this vouch, not the `id` of any link.         |
| `org`   | string      | The `org` of the chain.                                         |
| `role`  | string      | The `role` of its last link.                                    |
| `until` | time        | The earliest `until` of its links.                              |
| `chain` | list of JWSs | The chain, the organisation's end first (21, section 4.3).     |
| `views` | list of ids | The views whose connections see it. Order does not matter.      |

`org`, `role` and `until` are what the chain says, read by the host without fetching the
domain. They are for the owner's lists. A client that wants to know the chain is good checks it
itself (21, section 5.2).

A vouch is shown **per view only**. A connection sees every vouch whose `views` holds the
connection's view; a connection's `also` and `except` choose entries, and do not touch vouches.
A vouch in no view is held and shown to nobody. Any change to which vouches a view shows takes
effect on its sides at once, as section 2 says for entries: the side's `vouches` link appears or
goes, its `ETag` changes, and the host posts `changed`.

### `add` (on vouches)

| field   | type | required | max   | meaning                                                   |
|---------|------|----------|-------|-----------------------------------------------------------|
| `chain` | json | yes      | 8,192 | The chain: a list of 1 to 3 vouch JWSs, the organisation's end first. |
| `views` | list | no       |       | View ids, with options (section 2). Default: none.        |

The host answers:

- `409` when the owner has not published a key set (section 9): there is no root to vouch for.
- `409` when the owner already holds 8 vouches.
- `422`, with `errors` naming `chain`, when the chain fails steps 1 to 7 of 21, section 4.3, or
  its last subject is not the owner's root kid. The `detail` MAY give the reason name. The host
  need not fetch the domain, and SHOULD NOT refuse a chain only because the domain is down.
- `422` when an id in `views` is not a view.

Otherwise `201` with the new vouch; to an HTML request, `303` to the vouches list.

A host MAY drop a vouch whose `until` has passed, and SHOULD NOT show one on any side.

After a `publish` with `new-root` (section 9), a vouch whose last subject is the old root is
shown on no side, since a peer holding the new root would refuse it at `subject`. The host keeps
it in the owner's list until the owner removes it, so the owner can see what to ask for again.

### `update` (on a vouch)

Field `views` (list, with options), not required. Left out, it stays as it was. Its current
value is the vouch's `views`, so the page shows them ticked. Result: the vouch, `200`; to an HTML
request, `303` to the vouches list.

### `remove` (on a vouch)

No fields. `204`; to an HTML request, `303` to the vouches list. The host stops showing it at
once. Anyone who kept a copy still holds a vouch that counts until it runs out or the
organisation revokes it (21, section 4.5).

## 11. Requests, push and events (level 3)

The contact form and its requests are in 31, sections 2 and 5. Push subscriptions, digest times
and the event stream are in 32. They follow the rules of section 2: the requests list holds
summaries, and the push list holds its few items whole.

At level 4, `ice-servers` (40, section 9) holds the relay servers and their credentials for
calls. It has no items of its own to summarise and no actions. Schema
[schemas/owner-ice-servers.json](schemas/owner-ice-servers.json). Examples:
[owner-ice-servers.json](examples/owner-ice-servers.json) and its HTML twin
[owner-ice-servers.html](examples/owner-ice-servers.html).

## 12. Messages (level 3)

Each connection that is not one-sided has a conversation, at its link `messages`: every message
sent and received on it, in the order the host stored them (30). Schema
[schemas/owner-messages.json](schemas/owner-messages.json),
[schemas/owner-message.json](schemas/owner-message.json).

The conversation:

| member     | type   | meaning                                                         |
|------------|--------|-----------------------------------------------------------------|
| `type`     | string | `owner-messages`                                                |
| `messages` | list   | Up to 50 messages, whole, oldest first.                         |

The URL of the `messages` link gives the newest 50. Links: `self`, `connection`; `earlier`, to the
50 before the first one here, when there are any; `later`, on a page that is not the newest, to
the 50 after the last one here. A client follows the links and builds no URL. To catch up, it
GETs the newest page with `If-None-Match`, and follows `earlier` until it reaches a `seq` it
holds. Its `ETag` changes when a message comes or goes out, and when a `delivery` changes.

The items are whole, not summaries (section 2): the client must open every message to show it,
and a message carries no field that grows with anything else. A page is bounded by its 50
messages (30, section 7).

A message:

| member      | type    | required          | meaning                                              |
|-------------|---------|-------------------|------------------------------------------------------|
| `type`      | string  | yes               | `owner-message`                                      |
| `id`        | string  | yes               | The message's id (30, section 4.1).                  |
| `seq`       | integer | yes               | Its place in this conversation: 1, then one more for each message stored, either way. |
| `direction` | string  | yes               | `in`, from the peer; `out`, from the owner.          |
| `kind`      | string  | yes               | As posted.                                           |
| `urgency`   | string  | yes               | As posted.                                           |
| `at`        | time    | yes               | When this host stored it.                            |
| `delivery`  | string  | `out` only        | `sent`, `delivered` or `failed` (30, section 8).     |
| `reason`    | string  | with `failed`     | The peer's status in decimal, or `timeout`.          |
| `sealed`    | object  | keyed             | The sealed payload, for the client to open (30, section 6). |
| `text`, `fields`, `retracts` | | not keyed | As posted (30, section 4.5).                   |

Links: `self`; `connection`; and `file`, on a sealed message of kind `file`, to its file box. The
box is served as `application/json`, the object `{"iv": ..., "ct": ...}` exactly as posted, with an
`ETag` that never changes. It is data, like a `vcard`, not a resource with links. It stays out of
the conversation so that a page of 50 is not a page of 50 files. Actions: none.

A message is neither changed nor deleted, except that `delivery` and `reason` move on. A
`retract` is a message of its own (30, section 4.4). When the connection ends, the conversation
stays, with no `send`, until the owner removes the connection; then it goes with it.

At level 4 the conversation is also the call log. A call's `signal` messages stay in it as any
message does, and the client shows them as one entry: missed, declined, busy, or answered and how
long, from the `hangup`'s `seconds` (40, section 11). The host adds no member for calls.

Examples: [owner-messages.json](examples/owner-messages.json) and its HTML twin
[owner-messages.html](examples/owner-messages.html): a sealed text from Bob and his retract of
it; [owner-message.json](examples/owner-message.json) and its HTML twin
[owner-message.html](examples/owner-message.html).

### `send` (on the conversation)

Shown on the newest page when the connection is `active`, not one-sided and not forwarded, and
the host holds the peer's inbox (30, section 3). Its fields are the fields of that inbox's `send`:
the same kinds, urgencies and form. So the owner's client offers only what the peer allows, and
seals exactly when the peer's inbox asks for `sealed`. In a plain HTML page, a plain text needs
no script; a sealed message needs a client that holds keys.

The body is what the peer's inbox takes (30, section 5), and may be as large. The host checks it
as 30, section 5 does, against the peer's inbox as held, with one change: on a keyed connection
at least one wrap must be for a device in the key set it holds for the peer. Then:

- an id this conversation already holds, with the same body: `200`, the message as it stands;
- an id it holds, with another body: `409`;
- otherwise the host stores the message with `direction` `out` and `delivery` `sent`, and posts
  it to the peer (30, section 8).

Result: the new message, `201`. To an HTML request, `303` to the conversation.

Schema: [schemas/owner-messages_send.json](schemas/owner-messages_send.json). Example:
[owner-messages_send.json](examples/owner-messages_send.json).

`export` (section 8) does not carry messages, policies, requests or push subscriptions at this
level. A move starts the conversations afresh. It does carry a connection's notes (section 7).

Examples: [owner-vouches_add.json](examples/owner-vouches_add.json),
[owner-vouch_update.json](examples/owner-vouch_update.json).
