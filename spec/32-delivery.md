# 32 Delivery: push and the event stream

This document is level 3, last of three. 30 puts a message in the owner's host. This document
says how the owner's devices learn that it is there: by **Web Push** when the app is closed, and
by an **event stream** while it is open. Both carry a **notice**: that something came, never what
it says. The device then fetches the message from its own host (12, section 12).

## 1. Push subscriptions

Web Push is three RFCs, and a host uses all three:

- RFC 8030: the host posts a push message to the subscription's `endpoint`, a URL at the
  browser's push service.
- RFC 8291: the body is encrypted to the browser's P-256 key and 16-byte secret, with
  `Content-Encoding: aes128gcm`.
- RFC 8292 (VAPID): the host signs each request with its own P-256 key, so the push service knows
  the pushes come from the server the browser subscribed with.

The owner resource of a level 3 host shows a link `pushes` to the account's subscriptions:

| member   | type   | meaning                                                             |
|----------|--------|---------------------------------------------------------------------|
| `type`   | string | `owner-pushes`                                                      |
| `vapid`  | string | The host's VAPID public key: P-256, uncompressed, 65 bytes, base64url. The client gives it to the browser as `applicationServerKey`. |
| `pushes` | list   | The subscriptions, whole, oldest first. At most 20.                 |

Links: `self`, `owner`. Action `add`:

| field      | type | required | max   | meaning                                                  |
|------------|------|----------|-------|----------------------------------------------------------|
| `endpoint` | url  | yes      | 2,048 | The subscription's endpoint. An `https` URL.             |
| `p256dh`   | text | yes      | 87    | The browser's P-256 key, uncompressed, base64url.        |
| `auth`     | text | yes      | 22    | The browser's 16-byte secret, base64url.                 |
| `name`     | text | no       | 40    | What the owner calls this device: "Laptop".              |

These are what the browser's `PushSubscription` gives. The host answers `422` when the endpoint
is not `https`, the key is not a point on P-256, or the secret is not 16 bytes; `409` when 20 are
already held. An `endpoint` already held replaces that subscription. Result: the new
subscription, `201`. To an HTML request, `303` to the list.

A subscription:

| member     | type   | meaning                                   |
|------------|--------|-------------------------------------------|
| `type`     | string | `owner-push`                              |
| `id`       | id     |                                           |
| `name`     | string | As given, when given.                     |
| `endpoint` | URL    | As given.                                 |
| `added`    | time   |                                           |

Links: `self`. Action `remove`, no fields: answer `204`; to an HTML request, `303` to the list.
The keys are not shown again; the host needs them and the client does not.

The list holds the subscriptions whole, not summaries (12, section 2): there are at most 20, and
each has one action with no fields, so the list's size is bounded by its length.

A host has one VAPID key, for all its accounts. It never changes it lightly: a browser subscribed
with the old key stops getting pushes until the client subscribes it again.

The endpoint is a URL the owner's browser gave, and the host fetches it. It is fetched under the
rules of 00, section 11, like any URL someone else supplied.

Schema: [schemas/owner-pushes.json](schemas/owner-pushes.json),
[schemas/owner-push.json](schemas/owner-push.json),
[schemas/owner-pushes_add.json](schemas/owner-pushes_add.json). Examples:
[owner-pushes.json](examples/owner-pushes.json) and its HTML twin
[owner-pushes.html](examples/owner-pushes.html),
[owner-push.json](examples/owner-push.json) and its HTML twin
[owner-push.html](examples/owner-push.html),
[owner-pushes_add.json](examples/owner-pushes_add.json).

## 2. Notices

A notice is a small JSON object. It is not a resource: it has no links and no actions.

| member       | type    | when                      | meaning                                          |
|--------------|---------|---------------------------|--------------------------------------------------|
| `type`       | string  | always                    | `notice`                                         |
| `urgency`    | string  | always                    | The urgency of the message, or as below.         |
| `at`         | time    | always                    | When the host made the notice.                   |
| `connection` | id      | one message               | The id of the connection in this owner's interface (12, section 7). |
| `seq`        | integer | one message               | The message's `seq` in that conversation.        |
| `count`      | integer | a digest                  | How many `digest` messages came since the last digest. `urgency` is `digest`. |
| `requests`   | integer | the requests list grew    | How many requests are held (31, section 5). `urgency` is `hold`. |
| `kind`       | string  | one message, level 4      | The message's `kind`, as the inbox post gave it (30, section 5). |

A level 4 host adds `kind` so that a device woken by a push knows a call is coming (`signal`)
before it opens anything (40, section 8). The kind is outside the seal already: the push service
could learn it only by reading the notice, which it cannot. A level 3 client ignores the member.

`connection` is the owner's own id for the connection, never the peer's side URL or its digest:
the push service sees no secret, and the client goes straight to the conversation.

What each urgency sends:

| event                                  | push                         | stream |
|----------------------------------------|------------------------------|--------|
| a message at `interrupt`               | at once, one notice          | at once |
| a message at `digest`                  | counted for the next digest  | at once |
| a message at `hold`                    | none                         | at once |
| a message the owner sent from another device, or a change in its `delivery` | none | at once, at `hold` |
| a digest time with a count above 0     | one digest notice            | the same notice |
| a note on the contact form (31)        | none                         | at once |

A notice says nothing a host does not already know, and nothing the push service could not guess
from the push itself: one message came, on some connection, at some urgency.

Schema: [schemas/notice.json](schemas/notice.json). Examples:
[notice.json](examples/notice.json), [notice.digest.json](examples/notice.digest.json),
[notice.call.json](examples/notice.call.json) (level 4: the offer of 40's vectors).

### 2.1 Pushing a notice

For each subscription, the host:

1. Encrypts the notice's UTF-8 bytes by RFC 8291: a fresh P-256 key pair and a 16-byte salt for
   each push, one record, record size 4,096, no padding beyond the delimiter.
2. POSTs the body to the `endpoint` with `Content-Encoding: aes128gcm`, `TTL: 86400`, `Urgency:
   high` for `interrupt` and `normal` for `digest` (RFC 8030, section 5.3), and the VAPID header
   of RFC 8292: `Authorization: vapid t=<JWT>, k=<the VAPID public key>`. The JWT is ES256, its
   `aud` is the origin of the endpoint, its `exp` at most 24 hours ahead, and its `sub` a
   `mailto:` or `https:` URL for the host's operator.
3. On `404` or `410` from the push service, removes the subscription: the browser has dropped it.
   On `429` or `5xx`, MAY try once more after a short wait. Pushes are not retried for long; a
   late notice is worth little, and the device fetches what it missed when it opens.

`TTL` is a day so that a phone that is off overnight still learns in the morning that something
came. A level 4 host sends a push for a `signal` with `TTL: 60`: a call is over by the time a
phone that was off longer could ring (40, section 8).

## 3. Digest times

A level 3 owner resource shows two members:

| member         | type   | meaning                                                         |
|----------------|--------|-----------------------------------------------------------------|
| `digest-times` | list   | 1 to 4 hours of the day, `HH:00`, at which digest notices are pushed. |
| `zone`         | string | An IANA time zone name, such as `America/Chicago`, in which those hours are read. |

A new owner has `["18:00"]` in `UTC`. A client SHOULD offer to set `zone` from the device.

Action `digest` on the owner:

| field          | type | required | max | meaning                                            |
|----------------|------|----------|-----|----------------------------------------------------|
| `digest-times` | list | no       |     | Options: the 24 hours, `00:00` to `23:00`.         |
| `zone`         | text | no       | 64  | An IANA zone name the host knows.                  |

A field left out is left as it was. `422` for an empty list, more than 4 times, or a zone the
host does not know. Result: the owner, `200`. To an HTML request, `303` to the owner.

At each digest time, by the clock of `zone`, the host pushes one digest notice when any `digest`
message came since the last digest time, and none when nothing did. Hours that a change of
clocks skips are skipped; an hour that comes twice sends once. An owner who wants no digest
pushes at all sets the urgency of their policies to `hold`, rather than giving no times.

Whole hours are enough to choose from and keep the work light: a host wakes at most once an hour
for every account.

Schema: [schemas/owner_digest.json](schemas/owner_digest.json). Examples:
[owner.messages.json](examples/owner.messages.json) (the owner, with digest times and the level 3
links), [owner_digest.json](examples/owner_digest.json).

## 4. The event stream

The owner resource of a level 3 host shows a link `events`. A GET of it, signed in as the owner
(12, section 1), with `Accept: text/event-stream`, answers `200` with a stream of Server-Sent
Events (the HTML Living Standard's `text/event-stream`):

- each notice is one event, `event: notice`, with `data:` the notice's JSON on one line;
- a comment line (`:`) at least every 30 seconds while the stream is open, so that proxies keep
  it;
- the host MAY end the stream at any time. A client opens it again, after a second at least, and
  after `retry:` milliseconds when the host gave one.

The host may end the stream early so that every host can serve it. A host that can hold a
response open sends notices as they come. A host that cannot, such as one that runs as short-lived
functions, sends what it has, waits up to 25 seconds for more, and ends the response: a long poll
in the same format. The client reads both the same way.

The stream carries no history. A notice missed while no stream was open is not sent later. When a
client opens the stream it fetches what it shows (the connections list, the conversation on
screen, the requests) with `If-None-Match`, and the stream then tells it what changes. A notice
is a hint to fetch, never the data.

A browser's `EventSource` cannot send an `Authorization` header. A client that signs in by token
reads the stream with `fetch` and parses the events itself. A client signed in by cookie may use
`EventSource`.

A GET of `events` that does not ask for `text/event-stream` is answered by the host as it likes:
a page that says what the URL is for will do. A client does not rely on it.

## 5. What a level 1 or level 2 peer sees

Nothing. Push and the stream run between a host and its own owner's devices. The owner resource
gains the members `digest-times` and `zone`, the links `pushes` and `events`, and the action
`digest`, which only the owner's own client reads. The same holds for the notice member `kind`
that level 4 adds.

## 6. Security

**The push service.** It learns when a push came, its size, and its urgency header, as RFC 8030
lets it. It cannot read the notice (RFC 8291). Even if it could, a notice names only the owner's
own id for a connection and a sequence number: no person, no text, no URL.

**The host.** It knows everything a notice says already.

**A stolen subscription.** The endpoint and keys let whoever holds them push to the browser. A
host shows the keys only when they are added, never after, and the endpoint alone lets no one
push past VAPID at a push service that enforces it.

**Timing.** An `interrupt` push follows the message by seconds, so the push service could tie a
push to traffic it sees elsewhere. Digest and hold leak less.

## 7. Test vectors

[vectors/push.json](vectors/push.json) holds:

- RFC 8291's own example from its appendix A: every intermediate value, and the body of 144 bytes.
  `check.py` derives each one again, with a P-256 written in Python from the curve's equations,
  and must reproduce the body exactly.
- `interrupt`: the notice of [examples/notice.json](examples/notice.json), encrypted to a browser
  key with fixed salt and fixed server key: the body of 197 bytes (86 of header, 94 of notice,
  1 of delimiter, 16 of tag) and the headers. `check.py` decrypts it with the browser's key and
  gets the notice back.
- `vapid-public`: the VAPID key of [examples/owner-pushes.json](examples/owner-pushes.json).

A real host MUST make a fresh key pair and salt for every push. The ones here are public.
