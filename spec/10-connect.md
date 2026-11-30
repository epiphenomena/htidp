# 10 Connect: invites, the handshake and sides

This document defines the peer surface: what one host shows to another host, and to a visitor
who has no host. The rules of [00-principles.md](00-principles.md) apply throughout.

## 1. Terms

- **Owner.** The person a host acts for. Alice is the owner at `a.example`, Bob at `b.example`.
- **Connection.** An agreement between two owners to show each other a card.
- **Side.** A connection has two sides. Alice's side is a resource on Alice's host with a secret
  URL, made for Bob alone. Bob's host reads it and posts actions to it. Bob's side is the mirror.
- **Peer.** Each host stores its own side and the URL of the other side. That URL is the peer.
  A side never shows its peer URL. It shows a digest of it (section 4.2), which is enough to
  check that the two sides belong together and not enough to reach the other side.
- **Invite.** A short-lived, limited-use secret URL that lets its holder start a connection.
- **Visitor.** A person with a browser and no host.
- **One-sided connection.** A connection with a visitor. It has one side and no peer.

Holding a side's URL is the only authentication at this level. Whoever holds the URL of Alice's
side for Bob is Bob, as far as Alice's host can tell.

## 2. The invite

Alice's host makes an invite when Alice asks ([12-owner.md](12-owner.md), `create`). The invite
is a secret URL (00, section 10), for example `https://a.example/i/Zk3vT9qLw2XbN8rYc5Hd1A`.

An invite has:

- a **use count**, default 1, from 1 to 1,000. Each successful `connect` or `leave-card` spends
  one use.
- an **expiry**, default 7 days after it was made, from 60 seconds to 30 days.
- a **view**: what a connection made from it will be shown (12, views).
- **review**, on or off, default off. With review on, Alice approves each connection before it
  shows a card.

### 2.1 GET

| the invite                                  | answer |
|---------------------------------------------|--------|
| has uses left and has not expired           | `200`  |
| is spent, expired or revoked                | `410`  |
| never existed                               | `404`  |

A host MAY forget a dead invite after 30 days and answer `404` from then on.

Headers on `200`, besides those every secret URL sends: `Cache-Control: private, no-cache`, an
`ETag`, and `Access-Control-Allow-Origin: *`, so that a client on another origin can preview an
invite before its owner accepts it. The CORS header is sent on GET only. The action URLs of an
invite do not send it.

### 2.2 JSON form

| member    | type   | required | meaning                                                         |
|-----------|--------|----------|-----------------------------------------------------------------|
| `type`    | string | yes      | `invite`                                                        |
| `name`    | string | yes      | What Alice calls herself on this invite. 1 to 80 characters.    |
| `note`    | string | no       | A line from Alice to whoever opens it. At most 240 characters.  |
| `expires` | time   | no       | When the invite stops working.                                  |
| `card`    | card   | no       | What Alice shows any holder of the invite (2.3).                |

Links: `self` (required); `vcard` (when the host has a vCard form; 11, section 7).
Actions: `connect` and `leave-card`. A host MUST show both on every live invite.

Schema: [schemas/invite.json](schemas/invite.json). Examples:
[examples/invite.json](examples/invite.json), [examples/invite.review.json](examples/invite.review.json),
[examples/invite.html](examples/invite.html).

### 2.3 The card on an invite

Anyone who holds the invite URL can read this card until the invite dies. Reading does not spend
a use.

- With review off, the card is built from the invite's view, exactly as the card of a side made
  from this invite would be (11, section 6). A holder could get it by connecting, so nothing more
  is given away.
- With review on, the card holds only `name`, with the invite's `name` as its value.

A host MAY leave `card` out. A reader then shows `name`.

## 3. The handshake

Bob has Alice's invite URL: he scanned her QR code or she sent it to him.

### Step 1. Bob gives the invite to his host

Bob's client posts `accept` to Bob's host with the invite URL and the view Bob will show Alice
(12, connections). Giving the URL is Bob's approval. Bob's host asks him nothing more.

### Step 2. Bob's host reads the invite and asks to connect

Bob's host:

1. Checks the invite URL by the fetch rules (00, section 11).
2. GETs the invite as JSON. It needs `200`, `type: "invite"` and an `actions.connect`. Anything
   else and the handshake has failed; nothing was made.
3. Creates Bob's side: a new secret URL, state `active`, no peer yet. From this moment a GET of
   it answers `200`.
4. POSTs `connect` to `actions.connect.href`, as JSON, with `Accept: application/json`:

| field  | type | required | max    | meaning                                                   |
|--------|------|----------|--------|-----------------------------------------------------------|
| `side` | url  | yes      | 2,048  | The URL of Bob's side.                                    |
| `name` | text | yes      | 80     | What Bob calls himself to Alice.                          |
| `note` | text | no       | 240    | A line from Bob to Alice.                                 |
| `keys` | json | no       | 16,384 | Level 2: Bob's owner's key set, a JWS as a JSON string (20, section 8.2). A level 1 host ignores it. |

```http
POST /i/Zk3vT9qLw2XbN8rYc5Hd1A/connect HTTP/1.1
Host: a.example
Content-Type: application/json
Accept: application/json

{"side": "https://b.example/c/Xh5cN1tGy8Wq3ZfB7mKa2Q", "name": "Bob", "note": "Bob from the bike swap."}
```

Schema: [schemas/invite_connect.json](schemas/invite_connect.json).

### Step 3. Alice's host answers

Alice's host works through these in order:

1. No such invite: `404`.
2. The body cannot be read: `413`, `415` or `400`.
3. A connection made from this invite with the same `side` already exists: this is a repeat
   (step 6). Answer as the first time. If that connection has ended, `410`.
4. The invite is spent, expired or revoked: `410`.
5. `side` is missing, is not a URL that passes rule 1 of the fetch rules, or `name` is missing or
   too long, or `note` is too long: `422`. A level 2 host checks `keys` first, as 20, section
   8.2 says, and may answer `422` or `401` for it.
6. Otherwise it spends one use and creates Alice's side for Bob:
   - a new secret URL;
   - state `active`, or `pending` when the invite has review on;
   - the `side` it was given stored as the peer, and the `peer` member (the digest of that URL,
     section 4.2) shown from the first moment;
   - `name` from the invite; the card from the invite's view.

   It stores `name` and `note` from the request for Alice to see.

The answer is `201`, with `Location:` the URL of Alice's side, and Alice's side as the body. To an
HTML request it is `303` to Alice's side.

```http
HTTP/1.1 201 Created
Location: https://a.example/c/p7Qm2VxK9sJd4LwT8nRb6g
Content-Type: application/json
Cache-Control: private, max-age=3600
Referrer-Policy: no-referrer
Vary: Accept
ETag: "s1-7f3a"

{"type": "connection", "state": "active", "name": "Alice", ...}
```

The body is [examples/connection.active.json](examples/connection.active.json), or
[examples/connection.pending.json](examples/connection.pending.json) with review on.

Alice's host does not fetch Bob's side before it answers.

### Step 4. Bob's host stores the peer

Bob's host takes the URL from `Location` (or, if the header is missing, from `links.self.href`
of the body), checks it by rule 1 of the fetch rules, and stores it as the peer. Bob's side shows
the `peer` member, the digest of that URL, from then on. It MAY keep the body as its first copy of Alice's side.

If the POST fails:

- No answer, or a `5xx`: Bob's host SHOULD repeat the same POST, with the same `side`, up to 2
  more times, a few seconds apart.
- `410`, `404`, `422`, any other `4xx`, or the repeats run out: the handshake has failed. Bob's
  host MUST end Bob's side (it answers `410`) and tell Bob (12, `accept` answers `502`).

### Step 5. Alice's host checks Bob's side

Alice's host MUST fetch Bob's side, as JSON, soon after it answers: the first try SHOULD come
within 10 seconds. It MAY wait a second or two first: Bob's host cannot show the `peer` until
it has read the answer, so a try made at once can only find no peer yet. It looks for `type: "connection"` and a `peer` member equal to the digest of
the URL of Alice's side (section 4.2).

| what the fetch finds                              | Alice's host                                    |
|---------------------------------------------------|-------------------------------------------------|
| `peer`, equal to the digest of Alice's side URL   | The connection is checked. Store the copy.      |
| `peer`, with a different value                    | The connection is ended, at once.               |
| `410`                                             | The connection is ended.                        |
| no `peer` yet, or a failed fetch                  | Try again later.                                |

It tries again with growing gaps, at least 5 times over at least 10 minutes (for example after
5 s, 30 s, 2 min, 10 min, 1 h). If 24 hours pass without the digest being found, the connection is
ended. "Ended" here is section 6: Alice's side answers `410`. The use of the invite is not given
back. A connection ended by the check posts no `end`: the side it would post to was never shown
to be the other end of this one.

This check ties the two sides together. It also bounds what a liar can do: a `connect` naming
somebody else's URL as `side` costs that URL a handful of GET requests, and gets a connection
that ends.

Alice's side serves its card from the moment it is `active`, before the check is done. The
holder of that URL already held the invite.

### Step 6. Repeats

`connect` is idempotent on `side`. A repeat with the same `side` on the same invite returns the
same `201`, `Location` and side, does not spend a use, and ignores any other fields it carries.
This holds even after the invite has been spent or has expired, so a host whose first answer was
lost can ask again.

### 3.1 After the handshake

Each host now holds its own side and the peer URL, and reads the other side as section 5 says.

With review on, Alice's side is `pending` and shows no card. Bob's host sees `state: "pending"`
and waits. Alice sees Bob's name, note and card and decides:

- She approves (12, `approve`): her side becomes `active`, and her host posts `changed` to Bob's
  side.
- She declines: she ends the connection (section 6).

A host MAY end a side that has been `pending` for 30 days.

## 4. A side

### 4.1 GET

| the side                                   | answer                        |
|--------------------------------------------|-------------------------------|
| is `pending` or `active`                   | `200`                         |
| has ended                                  | `410`, for good               |
| has moved and the old host is forwarding   | `308` to the new URL          |
| never existed                              | `404`                         |

Headers on `200`: `Cache-Control: private, max-age=3600` (the number is the host's choice; 00,
section 12), `ETag`, `Vary: Accept`, `Referrer-Policy: no-referrer`.

A host MUST keep the JSON form of a side under 64 KiB, the most a peer will read.

### 4.2 JSON form

| member  | type   | required      | meaning                                                         |
|---------|--------|---------------|-----------------------------------------------------------------|
| `type`  | string | yes           | `connection`                                                    |
| `state` | string | yes           | `pending` or `active`                                           |
| `name`  | string | yes           | What this side's owner calls themselves to this peer. 1 to 80.  |
| `card`  | card   | when `active` | The card this owner chose for this peer (11). Absent when `pending`. |
| `peer`  | string | once known    | The digest of the peer URL (below). Shown once this host knows the other side's URL. Never on a one-sided connection. |

Links:

| link      | when shown                                                                  |
|-----------|-----------------------------------------------------------------------------|
| `self`    | always                                                                      |
| `vcard`   | when the side is `active` and the host has a vCard form                     |
| `keys`    | level 2: when this side's owner has published a key set (20, section 8.1)   |
| `vouches` | level 2: when this side's view shows a vouch (21, section 5.1)              |
| `inbox`   | level 3: when the side is `active` and its owner lets this peer send messages (30, section 3) |

**The peer digest.** `peer` is `sha256:` followed by the SHA-256 hash of the peer URL, written
in base64url with no padding (RFC 4648, section 5): 43 characters. The hash is taken over the
UTF-8 bytes of the URL exactly as stored, with nothing normalised (00, section 10, rule 6). A
side MUST NOT show the peer URL itself, in any form: no `peer` link, no URL in the page, the
JSON or the vCard. The owner interface does show it (12, section 7).

Test vector. The peer URL `https://b.example/c/Xh5cN1tGy8Wq3ZfB7mKa2Q` has the digest
`sha256:ZYI8sYxqDcggYR1-O6cTO82vAL7acHSRD2rWaG8mpok`.

In HTML, `peer` is `<data data-member="peer" value="sha256:...">`, by the rule for scalar
members (00, section 4).

To check a digest, a host computes the digest of each URL it would accept and compares
strings. It never needs to reverse one, and cannot: the URL holds a secret of at least 128 bits.

Actions:

| action    | when shown                                   |
|-----------|----------------------------------------------|
| `changed` | when the side has a peer                     |
| `moved`   | when the side has a peer                     |
| `end`     | always                                       |

A side that shows no `changed` or `moved` offers no such URL, so a POST where one would be
answers `404` (00, section 9).

At level 2, once both sides of a connection have key sets, `changed`, `end` and `moved` must be
signed by the peer's host key, and a side answers `401` to one that is not (20, section 9.3).
Example of a level 2 side: [connection.keyed.json](examples/connection.keyed.json). At level 3
the same holds for a post to the side's `inbox`. Example of a level 3 side:
[connection.inbox.json](examples/connection.inbox.json) and its HTML twin
[connection.inbox.html](examples/connection.inbox.html).

A reader that meets a `state` it does not know treats it as `pending`: it shows no card.

`name` is set when the side is made. A host MAY change it later; the peer takes what it last
fetched.

Schema: [schemas/connection.json](schemas/connection.json). Examples:
[connection.active.json](examples/connection.active.json),
[connection.pending.json](examples/connection.pending.json),
[connection.labelled.json](examples/connection.labelled.json),
[connection.one-sided.json](examples/connection.one-sided.json), and in HTML
[connection.active.html](examples/connection.active.html) and
[connection.labelled.html](examples/connection.labelled.html).

### 4.3 States

| from                  | event                                                         | to        |
|-----------------------|---------------------------------------------------------------|-----------|
| (none)                | `connect` or `leave-card` on an invite with review off        | `active`  |
| (none)                | `connect` or `leave-card` on an invite with review on         | `pending` |
| (none)                | the owner accepts an invite (this is Bob's side)              | `active`  |
| `pending`             | the owner approves                                            | `active`  |
| `pending` or `active` | either owner ends it; the peer's side answers `410`; the check of step 5 fails | ended |

An ended side has no JSON form. It answers `410` to every method on its URL and on its action
URLs, and never comes back. `active` never returns to `pending`.

## 5. Reading the other side

A host reads its peer by GET, as JSON, with `If-None-Match` once it holds an `ETag`, no more
often than the caching rules allow (00, section 12). `changed` (section 5.1) is the shortcut.

| the fetch finds                                                  | the host                                          |
|------------------------------------------------------------------|---------------------------------------------------|
| `200`, `type: "connection"`, `peer` equal to the digest of its own side URL | Stores `state`, `name` and `card`, and the time. |
| `304`                                                            | Keeps its copy and notes the time.                |
| `410`                                                            | The connection has ended. It ends its own side.   |
| `301` or `308`, and the final resource passes the first row      | As the first row, and stores the final URL as the peer. |
| `302`, `303` or `307`                                            | Follows it; does not change the stored peer.      |
| anything else: `404`, `5xx`, a timeout, a body that is too large or not JSON, another `type`, a missing or different `peer` | The fetch has failed. |

Until the check of step 5 has passed, Alice's host goes by the table in that step, not this one.

A `card` that breaks the rules of 11, section 1, or its limits, is not stored: the host keeps the
rest of what the first row says, and holds no card for the peer until a later fetch brings a good
one. A `state` it does not know is stored as `pending`. A `name` longer than 80 characters is cut
to its first 80; a missing or empty one keeps the name the host held. None of these makes the
fetch fail.

After a failed fetch the host keeps its last copy, does not treat the connection as ended, and
tries again later: SHOULD after 1 minute, doubling to at most 24 hours. The owner can see how
old the copy is (12, `theirs.fetched`).

"The digest of its own side URL" means the digest of the URL the side has now, or of any URL it
had before a move (section 7, and 12, `was`). The host compares the fetched `peer` with each.

When the copy shows `state: "pending"`, the host drops any card it held for that peer.

### 5.1 `changed`

Fields: none. Meaning, posted by a peer to my side: "my side changed; fetch it again when
convenient."

- Answer: `204`. To an HTML request, `303` to the side it was posted to.
- The receiver SHOULD fetch the peer's side within 60 seconds, with `If-None-Match`, whatever
  `max-age` it holds. Several `changed` in that time need one fetch.
- A receiver MAY rate limit: it need not fetch more than once a minute for one side. It answers
  `204` or `429`; either way the sender does nothing more.
- A sender SHOULD post `changed` when its side's `card`, `state`, `name` or `peer` changes. It
  does not retry a failed one. The peer finds out at its next fetch.

`changed` carries no data. A forged or replayed one costs the receiver one conditional GET of a
URL it already trusts, and tells it nothing false.

## 6. `end`

Fields: none. Meaning, posted by a peer to my side: "this connection is over."

The receiver ends its side: from then on it answers `410`. It answers the POST `204`; to an HTML
request, `303` to the side, which now shows the `410` page.

An owner who ends a connection (12, `end`) causes their host to:

1. end its own side, at once;
2. post `end` to the peer's side (SHOULD), trying up to 3 times over an hour if there is no
   answer. `204`, `410` and `404` all mean it is done.

A peer that was never told finds out at its next fetch, which gets `410`. It then ends its own
side and has nothing to post.

Ending is final and cannot be refused. It does not take back what the other host already
fetched; see section 9.

## 7. `moved`

| field  | type | required | max   | meaning                                  |
|--------|------|----------|-------|------------------------------------------|
| `side` | url  | yes      | 2,048 | Where my side for you is from now on.    |

Meaning, posted to my side by my peer's new host: "the side you know as your peer is now at this
URL."

The receiver, before it answers:

1. Checks `side` by rule 1 of the fetch rules. If it fails: `422`.
2. Fetches `side` as JSON, by the fetch rules.
3. Needs `200`, `type: "connection"` and a `peer` member equal to the digest of the URL of the
   side the `moved` was posted to, or to the digest of any URL that side had before a move of
   its own. The receiver computes each of those digests and compares.
4. If so, it replaces the stored peer with `side`, keeps the fetched copy, and answers `204` (to
   an HTML request, `303` to its side). If not, for any reason, it changes nothing and answers
   `409`.

A `moved` naming the peer URL the receiver already holds answers `204` and changes nothing.

The sender:

- MUST have the new side serving, with its `peer` member in place, before it posts `moved`.
- SHOULD repeat a `moved` that got `409`, `429`, `5xx` or no answer, with growing gaps, for up to
  7 days. At level 2, `401` too (20, section 9.3).
- on `410`, treats the connection as ended.

The old host, while it still cooperates:

- SHOULD answer a GET of the old side URL with `308` to the new one (12, `forward`).
- MUST NOT answer `410` for a side that moved. `410` means ended.
- answers `404` on the old action URLs. A host that gets `404` from an action URL fetches the
  peer's side again, which follows the `308`, and posts to the `href` it finds there.

When both owners move at the same time, each new host is posted a `moved` whose target still
shows the digest of its old URL as `peer`. Rule 3 accepts that, because a host that imported a connection knows
the URL its side had before (12, `was`).

Schema: [schemas/connection_moved.json](schemas/connection_moved.json).

## 8. A visitor without a host

The HTML form of a live invite is a page for a person. It MUST show:

- the card (2.3), as an h-card;
- the `vcard` link, when the host has a vCard form, so the visitor can save Alice to their phone;
- the `leave-card` form.

`leave-card` fields:

| field   | type | required | max    | meaning                                                  |
|---------|------|----------|--------|----------------------------------------------------------|
| `name`  | text | yes      | 80     | The visitor's name.                                      |
| `tel`   | text | no       | 32     | A phone number.                                          |
| `email` | text | no       | 254    | An email address. MUST contain `@`.                      |
| `note`  | text | no       | 240    | A line to Alice.                                         |
| `card`  | json | no       | 16,384 | A whole card (11), in place of `tel` and `email`.        |

When `card` is given, `tel` and `email` are ignored. The host stores the card as given, and adds
`name` as its `name` property if the card has none. When `card` is not given, the host builds a
card from `name`, `tel` and `email`.

Alice's host answers in this order: `404`; `410` when the invite is dead; `422` for a bad field;
otherwise it spends one use and creates a side:

- a new secret URL; no peer; no `peer` member; the only action is `end`;
- state `active`, or `pending` when the invite has review on;
- `name` and card as for any side made from this invite.

The answer is `201` with `Location` and the side; to an HTML request, `303` to the side. The
visitor can bookmark that page. It stays current: it shows Alice's card as it is each time it is
opened, until either of them ends the connection.

Alice sees the visitor as a one-sided contact holding what they typed (12, `one-sided`).

`leave-card` is not idempotent. A form sent twice spends two uses and makes two contacts.

Schema: [schemas/invite_leave-card.json](schemas/invite_leave-card.json). Examples:
[invite_leave-card.json](examples/invite_leave-card.json),
[invite_leave-card.card.json](examples/invite_leave-card.card.json).

## 9. Security

**What a side URL is worth.** Whoever holds the URL of Alice's side for Bob can:

- read the card Alice shows Bob, for as long as the connection lasts;
- end the connection;
- post `moved` and put a side of their own in Bob's place. The check in section 7 needs only a
  resource whose `peer` is the digest of Alice's side URL, and the thief knows that URL. Alice's
  host then reads the thief's side as Bob's. Bob's host goes on fetching Alice's side, finds a
  `peer` that is not the digest of Bob's side, and counts each fetch as failed; Bob sees his
  copy of Alice's card grow old (12, `theirs.fetched`) and is not told why.

The thief cannot:

- learn the URL of Bob's side for Alice. Alice's side shows only its digest, and the digest of a
  URL holding a 128-bit secret cannot be turned back into the URL;
- read the card Bob shows Alice, or post anything to Bob's side.

So one leaked side URL exposes one card, and lets the thief end the connection or stand in for
the reader of that side. The remedy is to end the connection and make a new one from a new
invite. Ending kills both URLs.

At level 2, between two sides that both have key sets, `end` and `moved` must be signed by the
peer's host key, so the thief can read the card but no longer end or move the connection (20,
section 14).

At level 3, a side that shows an `inbox` also lets the holder of its URL post messages that look
like the peer's, unless both sides have key sets: then a post must be signed by the peer's host
key and sealed by the peer's device (30, section 11).

**What ending does not do.** A card that was fetched is held by the other host and perhaps by the
other person's address book. Ending stops the next fetch. It cannot take back a phone number.

**What an invite URL is worth.** Until it dies: the card of section 2.3, and one connection per
use left. Invites are short-lived and counted for that reason. With review on, the holder gets a
name and nothing else until the owner approves.

**Keeping URLs secret.** The rules of 00, section 10: `private`, `no-referrer`, no full URLs in
logs. Pages on secret URLs load nothing from third parties, so the URL is not sent elsewhere.

**Fetching.** A host only ever fetches a URL someone else supplied under the rules of 00, section
11: `https`, no private or loopback addresses, short timeouts, 64 KiB, 3 redirects. The places
this happens are: the invite in step 2, the peer's side in step 5 and section 5, and the new side
in `moved`. The handshake check bounds the first two; `moved` can only be posted by a holder of
the side URL.

**Why `changed` carries nothing.** Anything a notice said would have to be believed or checked.
An empty notice can only cause a fetch of the URL the receiver already holds, so forging one
gains nothing.

**Rate limits.** A host SHOULD limit requests and answer `429` with `Retry-After`. Suggested
limits: 30 GETs a minute and 5 action POSTs a minute on one invite; 6 POSTs a minute on each
action of one side; 30 requests a minute from one address to URLs that answer `404`. A host
SHOULD also cap the sides and invites one owner may hold.

**Text from elsewhere.** Names, notes and cards come from other people. A host or client that
shows them MUST escape them, and MUST treat URLs in cards as 11, section 8 says.
