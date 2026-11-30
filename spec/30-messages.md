# 30 Messages: the inbox, policy, sealed messages and delivery status

This document is level 3, first of three. It lets one side of a connection send the other a
message: a short text, a file, or a request for card details. The receiver decides, for each
contact, whether that contact may send at all, what kinds, and how urgently. When both sides have
key sets (20), every message is sealed (23) and the hosts cannot read it. 31 adds a public
contact form for people who are not yet connected. 32 says how the owner's devices learn that a
message came.

Levels 1 and 2 are unchanged. Everything here is a new link, member, field or resource, which a
lower level ignores (00, section 8). Section 10 says exactly what a level 1 or level 2 peer sees.

## 1. What level 3 gives, and what it does not

It gives:

- **Messages only from people the owner lets in.** A contact can send only while the side shows
  them an `inbox` link, and only the kinds and urgencies the inbox offers. Blocking a contact is
  taking the link away.
- **The receiver decides who may interrupt.** The sender chooses an urgency, up to the highest the
  receiver allows that contact.
- **Secrecy between keyed sides.** When both sides have key sets, a message is a signed payload
  sealed to the receiver's devices and the sender's own. A plain message is then refused: there
  is no downgrade.
- **No duplicates.** Each message has an `id` the sender's client makes. A retry is the same
  message, not a second one.

It does not give:

- **Hidden metadata.** Both hosts see who sent a message on which connection, when, its kind,
  its urgency, and its size. They must: the receiver's host decides from kind and urgency whether
  to take the message and when to tell the owner. A sealed message hides only what it says.
- **Edits or deletes.** A message once delivered belongs to the receiver. The sender can send a
  `retract`, which the receiver's client honours by hiding the original (section 4.4). The host
  cannot read a sealed message to delete it, and saying otherwise would mislead.
- **Read receipts.** The sender learns that the peer's host took the message (`delivered`), and
  nothing more.
- **Forward secrecy, deniability, padding.** As 23, section 1 and section 10: a message is
  signed, so it can be shown to anyone; whoever later takes a device's `seal` key can read what
  was sealed to it; the size of the sealed text shows.

## 2. Terms and the path

- **Inbox.** A resource on a side where the peer's host posts messages (section 3).
- **Policy.** What the owner lets one contact send: whether they may send at all, which kinds,
  and the highest urgency (section 2.1).
- **Keyed.** A connection is keyed when the owner has published a key set and the host holds a
  key set from the peer for this connection: the test of 20, section 9.3.
- **Sealed message.** A message on a keyed connection: a signed payload of type `message`
  (section 4), sealed by 23.
- **Plain message.** A message on a connection that is not keyed: its members in clear, with no
  signature.

A message from Bob to Alice takes this path:

1. Bob's client makes the message: an `id`, a kind, an urgency, and either a sealed payload or the
   plain members. It posts that to its own host with the `send` action of the conversation (12,
   section 12).
2. Bob's host stores it as `sent`, and posts the same body to the `inbox` of Alice's side, signed
   by its host key when the connection is keyed (20, section 9.1).
3. Alice's host checks it (section 5), stores it and answers `202`. Bob's host marks it
   `delivered`.
4. Alice's host tells her devices, now or later, by its urgency (32).
5. Alice's client fetches the conversation from her host (12, section 12) and opens the message
   (section 6).

### 2.1 Policy

Each connection has a policy, and each view has one that its connections use by default. So
contacts on a "Work" view can default to `digest` and those on "Friends" to `interrupt`, and the
owner changes one connection where it differs.

| member     | type    | meaning                                                           |
|------------|---------|-------------------------------------------------------------------|
| `may-send` | boolean | Whether this contact may send messages at all.                    |
| `kinds`    | list    | The kinds they may send, from `text`, `file` and `request`. `text` is always in it: a host adds it when an owner leaves it out. |
| `urgency`  | string  | The highest urgency they may use: `interrupt`, `digest` or `hold`. |

`retract` is always allowed to whoever may send, and is never listed: a sender may always take
back what they sent. `signal` is kept for level 4 and cannot be listed at level 3. A level 4 host
adds it as an option, meaning "may call me" (40, section 5), and takes `reply` on keyed
connections without a listing (41, section 5).

The urgencies, from highest to lowest:

| urgency     | what the receiver's host does                                          |
|-------------|------------------------------------------------------------------------|
| `interrupt` | Pushes a notice to the owner's devices at once (32, section 2).         |
| `digest`    | Counts it, and pushes one notice for all of them at the owner's digest times (32, section 3). |
| `hold`      | Stores it. The owner sees it when they next open the app.               |

The sender chooses an urgency up to the policy's. The receiver decides who may interrupt them;
the sender still says how urgent this message is.

A new view starts with `may-send` true, `kinds` `["text"]` and `urgency` `digest`: a contact can
reach the owner, and cannot wake them, until the owner says so. A new connection uses its view's
policy. 12, sections 5 and 7, give the members and the `policy` actions on views and
connections.

A change of policy changes what the peer sees on the side: the `inbox` link comes or goes, or the
inbox's options change. So the host posts `changed` to the peer, as for any change to the side
(12, section 2), and the peer's host fetches the side and the inbox again.

## 3. The inbox

A side shows a link `inbox` when all of these hold:

- the host is level 3;
- the side is `active` and not one-sided;
- the connection's policy has `may-send` true.

The inbox is its own resource, not a member of the side, so that its options can change without
changing the card and a side reads the same to a level 2 peer. Its URL is under the side's
secret URL and is as secret. A level 3 host serves it at the side's URL with `/inbox` added; a
peer does not rely on that, and follows the link.

While the link is not shown, the inbox URL and any POST to it answer `404`, as any URL the side
does not offer (00, section 9). Once the side has ended, `410`.

JSON form:

| member    | type   | meaning                                                         |
|-----------|--------|-----------------------------------------------------------------|
| `type`    | string | `inbox`                                                         |

Links: `self`; `connection`, the side. Action: `send`, whose `href` is the inbox URL itself. Its
fields say what this contact may send:

| field      | type | required | max       | when                 | meaning                          |
|------------|------|----------|-----------|----------------------|----------------------------------|
| `id`       | text | yes      | 64        | always               | Section 4.1.                     |
| `kind`     | text | yes      |           | always               | Options: the policy's `kinds`, and `retract`. |
| `urgency`  | text | yes      |           | always               | Options: the policy's `urgency` and every one below it. |
| `sealed`   | json | yes      | 65,536    | keyed                | The sealed payload (section 4).  |
| `file`     | json | no       | 1,400,000 | keyed, and `file` is a kind | The file box (section 4.3). |
| `text`     | text | no       | 2,000     | not keyed            | The text.                        |
| `fields`   | list | no       |           | not keyed, and `request` is a kind | Options: the card properties of 11, section 2. |
| `retracts` | text | no       | 64        | not keyed            | The id a `retract` takes back.   |

So the fields tell the sender's host whether to seal: an inbox that offers `sealed` takes only
sealed messages, and one that offers `text` takes only plain ones.

The host signs the `200` JSON response of an inbox as it signs a side (20, section 9.4), and a
reader that holds a key set for the connection treats an unsigned one as a failed fetch.

Schema: [schemas/inbox.json](schemas/inbox.json). Examples:
[inbox.json](examples/inbox.json) and its HTML twin [inbox.html](examples/inbox.html), on a keyed
connection that allows text and files at up to `interrupt`;
[inbox.plain.json](examples/inbox.plain.json), on a connection that is not keyed and allows text
at up to `digest`. A level 3 side that shows an inbox:
[connection.inbox.json](examples/connection.inbox.json) and
[connection.inbox.html](examples/connection.inbox.html).

A host fetches the peer's inbox whenever it fetches the peer's side and finds an `inbox` link, by
GET, as JSON, signed when it signs side fetches (20, section 9.1). It holds what it last read.
When the side shows no `inbox` link, it drops the inbox it held: the owner can no longer send.
It reads the inbox again, with `If-None-Match`, even when the side answers `304`, since the
inbox can change while the side does not.

The `send` action's fields follow whether the connection is keyed, and that changes without any
change to the side: when the host first holds the peer's key set, or when the owner first
publishes one. So the host SHOULD post `changed` to the peer whenever its inbox's `send` offer
changes, as it does for a change of policy. The peer's host then reads the side and the inbox,
and its owner sees the sealed form within seconds, not at the next scheduled fetch.

## 4. The message

### 4.1 The id

The sender's client makes the `id`: at least 16 bytes from the platform's secure random source,
in base64url. As a string it is 22 to 64 characters of `A` to `Z`, `a` to `z`, `0` to `9`, `-` and
`_`. The id names the message on both hosts, in both owners' conversations, and in a `retract`.

A client makes the id once, when the person sends, and keeps it with the message until a host has
taken it. Sending again after a lost answer reuses it, so a host that already holds it does not
store a second message (section 5).

### 4.2 The signed payload

On a keyed connection, what the sender says is a JWS made by 22, section 4.3, whose payload has
the members of 22, section 3, with `type` `message`, and these:

| member     | type   | required             | meaning                                                  |
|------------|--------|----------------------|----------------------------------------------------------|
| `to`       | list of kids | yes            | The receiver's root kid. 1 to 16 roots, as 22 says.     |
| `id`       | string | yes                  | Section 4.1.                                             |
| `kind`     | string | yes                  | `text`, `file`, `request` or `retract`; a later level may add more (below). |
| `text`     | string | with `kind` `text`   | 1 to 2,000 code points. Optional on a file (a caption) or a request (why it is asked). |
| `file`     | object | with `kind` `file`   | Section 4.3.                                             |
| `fields`   | list   | with `kind` `request` | 1 to 12 card properties of 11, section 2, none twice.   |
| `retracts` | string | with `kind` `retract` | The id of the message taken back (section 4.4).        |

A message is its own type, not a statement with more members, so that 22's rule holds both ways:
a reader that expects a statement refuses a message, and one that expects a message refuses a
statement. A signed message cannot be passed off as a statement about a document, or the
reverse.

`kind` is `kind` and not `type`, because `type` is already the payload's type. A `kind` that a
reader does not know, of 1 to 32 lower-case letters, digits and hyphens that starts with a letter,
passes the reader; the client shows "a message this app cannot show". `signal` is kept for level
4 call setup and is never sent at level 3. Level 4 adds `signal` (40, section 3) and `reply` (41,
section 5), each with members of its own.

The JWS is sealed by 23, section 5, to every device of the receiver's key set and of the
sender's own: the plaintext of 23 is now a statement or a message. A sealed message has at most 32
wraps (section 7).

Schema: [schemas/message.json](schemas/message.json). Examples:
[message.json](examples/message.json) (a text), [message.file.json](examples/message.file.json)
(a file with a caption).

### 4.3 Files

A file is not inside the seal. Its bytes are sealed apart, in a **file box**, and the signed
message holds the key and the hash:

| member       | type    | meaning                                                         |
|--------------|---------|-----------------------------------------------------------------|
| `name`       | string  | The file's name, 1 to 255 code points. A client shows it escaped and saves under a name of its own making. |
| `media-type` | string  | The media type, 1 to 255 ASCII characters, as the sender's device gave it. |
| `size`       | integer | The number of bytes, 0 to 1,048,576 (1 MiB).                    |
| `sha256`     | string  | The SHA-256 of the bytes, base64url: 43 characters.              |
| `key`        | string  | 16 random bytes, base64url: the file key.                        |

The file box is `{"iv": ..., "ct": ...}`: a 12-byte `iv` from the secure random source, and the
bytes encrypted with AES-128-GCM under the file key, with the ASCII bytes of `htidp file` as
associated data; `ct` holds the 16-byte tag at the end. The box travels beside the seal, as the
member `file` of the inbox post.

The file stays out of the seal because a signed payload is at most 16,382 bytes (22, section 6),
and because a host can then store and count the box without touching the seal. The key is in the
signed message, so only the people the seal opens for can open the box, and the hash in the
signed message makes the box as good as signed.

Files are sealed only. On a connection that is not keyed, `file` is never offered: a host would
otherwise hold and serve a stranger's bytes in clear.

### 4.4 Retract

A `retract` takes back a message the same person sent earlier on the same connection. Its
`retracts` is that message's id. The receiver's client hides the message it names and shows
"Retracted" in its place (183). It ignores a retract that names no message, names one the other person
sent, or names a retract.

A retract is a request. The receiver may already have read the message, and a client that
ignores retracts breaks nothing. The host keeps both, and on a keyed connection cannot tell which
message a retract names. The sender's client SHOULD send a retract at `hold`.

### 4.5 Plain messages

On a connection that is not keyed, the inbox takes the members in clear: `id`, `kind`, `urgency`,
and `text`, `fields` or `retracts` with the same rules as section 4.2. There is no signature and
no `file`. The receiver's client shows a plain message as not encrypted. It proves only that it
came by the side's secret URL, as everything at level 1 does.

## 5. The receiver's host

A post to an inbox is a JSON body:

| member     | type   | meaning                                                          |
|------------|--------|------------------------------------------------------------------|
| `id`       | string | The message's id.                                                |
| `kind`     | string | Its kind: the `kind` inside the seal.                            |
| `urgency`  | string | The urgency the sender chose.                                    |
| `sealed`   | object | Keyed: the sealed payload (23, section 4).                       |
| `file`     | object | Keyed, kind `file`: the file box.                                |
| `text`, `fields`, `retracts` | | Not keyed: as section 4.5.                         |

`kind` is outside the seal as well as inside it, so that the host can apply the policy. The
receiver's client checks that the two agree (section 6).

A body may be up to 1,500,000 bytes, not the 64 KiB of 00, section 5, rule 10. The host checks in
the order of 20, section 9.3: `404`, `410`, `405`, `429`, `413`, `401`, `415`, `400`, `422`,
`409`. `401` applies when the connection is keyed: a post to an inbox must then be signed by the
peer's host key. Within `422`, the order is:

1. `id` is not an id (section 4.1).
2. `kind` is neither in the policy's `kinds` nor `retract`. So `signal` gets `422`. (A level 4
   host changes this step: 40, section 5.)
3. `urgency` is not one of the three, or is above the policy's.
4. Keyed:
   - `text`, `fields` or `retracts` is present beside the seal;
   - `sealed` is not of the form of 23, section 6, row 1, or has more than 32 wraps;
   - no wrap is for a device of the owner's current key set;
   - `kind` is `file` and there is no `file`, or there is a `file` and `kind` is not `file`;
   - `file` is not a box: an `iv` of 12 bytes, a `ct` of 16 to 1,048,592 bytes.
5. Not keyed:
   - `sealed` or `file` is present, or `kind` is `file`;
   - `text` breaks its limit, or is missing on a `text`;
   - `fields` is missing or wrong on a `request`; `retracts` is not an id on a `retract`.

Then the id. The host keeps the ids of the messages it took on this connection, with their
bodies:

- the same id and the same body: `202`, and nothing new is stored. It is a retry.
- the same id and another body: `409`.

Otherwise the host stores the message, gives it the next `seq` of the conversation and the time
it came, answers `202` with no body, and tells the owner's devices by its urgency (32).

`202` means "taken and stored for the owner". The host cannot open a sealed message and checks
only what it can. A message that will not open is the receiver's client's to find (section 6).

A plain message to a keyed connection gets `422`: no downgrade. A sealed message to a connection
that is not keyed also gets `422`: the receiver has no key set the sender could have sealed to.

Schema: [schemas/inbox_send.json](schemas/inbox_send.json). Examples:
[inbox_send.json](examples/inbox_send.json) (sealed),
[inbox_send.plain.json](examples/inbox_send.plain.json) (plain).

## 6. The receiver's client

The client gets a message from its own host (12, section 12). For a sealed one it opens the
`sealed` member by 23, section 6, with these changes:

- rows 7 to 14 read the plaintext by 22, section 6, expecting a `message`, with section 4.2's
  members, and with the key set the client holds for **this connection's** peer. A message
  signed by anyone else fails `device`, even when it opens.
- then: the `id` outside the seal must equal the `id` inside, or it is refused `id`; the `kind`
  outside must equal the `kind` inside, or it is refused `kind`.
- for a `file`: the client opens the file box with the file key and `htidp file`; the bytes must
  open, be `size` long, and hash to `sha256`, or it is refused `file`.

The `id` check stops a host, or anyone who replays a sealed message, from filing it under another
id, where a retract would then hide the wrong thing. The `kind` check stops a sender from
slipping a kind past the receiver's policy: a request sealed inside a post marked `text` would
pass the host's check, and fail here.

On a message its own owner sent (`direction` `out`), the client opens it the same way, with its
own key set: the signer is then its own root, which 22, section 6, row 8, allows.

A refused message shows as "a message that could not be opened", with the reason. The client
SHOULD NOT show anything that came out of it.

## 7. Size

| quantity                                    | cap or size  | why                                     |
|---------------------------------------------|--------------|-----------------------------------------|
| `text`                                      | 2,000 code points | A message, not a document. As a statement's `text` (22, section 5). |
| wraps in a sealed message                   | 32           | Two people's devices with room to spare; 23 allows 64. |
| the signed message                          | 16,382 bytes | 22, section 6.                          |
| a sealed message at the caps                | 27,240 bytes | Below.                                  |
| a file                                      | 1,048,576 bytes | A photo or a receipt. The box and the message fit in one row of the smallest store the hosts use, Cloudflare D1, whose row limit is 2,000,000 bytes. |
| a file box at the caps                      | 1,398,156 bytes | base64url of the file and its tag.   |
| an inbox post at the caps                   | 1,425,523 bytes | A full seal, a full box, a 64-character id. |
| an inbox post, accepted                     | 1,500,000 bytes | The above, with room. More gets `413`. |
| a page of the conversation                  | 50 messages  | 12, section 12.                         |
| a page of 50 sealed messages at the caps    | 1,362,000 bytes | Without files: a file box is fetched on its own, by the message's `file` link (12, section 12). |

The sizes come from code, not by hand: [vectors/message.json](vectors/message.json), member `size`,
counted again by `check.py`.

## 8. Sending and delivery status

The sender's host keeps each message it sends with a `delivery` member:

| `delivery`  | meaning                                                              |
|-------------|----------------------------------------------------------------------|
| `sent`      | This host has it, and has not yet had `202`.                         |
| `delivered` | The peer's host answered `202`.                                      |
| `failed`    | The peer's host refused it, or 7 days of tries went by. `reason` says which. |

Without `failed`, a message that will never arrive would show `sent` for ever.

The sender's host posts each message to the peer's inbox at once, and:

- on `202`: marks it `delivered`;
- on `401`: fetches the peer's side and `keys` again (20, section 9.3), and tries again;
- on `429`: tries again after `Retry-After`;
- on `5xx`, or no answer: tries again;
- on any other status (`400`, `404`, `409`, `410`, `413`, `415`, `422`): marks it `failed`, with
  `reason` the status in decimal, and fetches the peer's side and inbox again so that the owner's
  `send` action shows what the peer now allows.

Tries go on with growing gaps for up to 7 days from the first, as for `moved` (10, section 7);
then `failed` with `reason` `timeout`. When the connection ends, every message still `sent` is
`failed` with reason `410`.

A host SHOULD post a connection's messages in the order of their `seq`. The receiver orders them
by when they came, and shows the sender's `signed` time inside a sealed message for when they were
written.

The owner sees no more than this. There are no read receipts at level 3: whether someone has read
a message is theirs to tell.

## 9. Requests for card details

A `request` asks the receiver for card properties: "send me your address". Its `fields` names
them. At level 3 the receiver's client shows the request, and the receiver answers as they like:
by sharing entries with the sender through `share` (12, section 7), or in a text. Level 4 gives
the request its own answer, a `reply` (41, section 5). The shape is fixed here so that level 4
adds a flow and not a second shape.

## 10. What a level 1 or level 2 peer sees

A level 1 or level 2 host or client meets the following from a level 3 host, and each is
something it already ignores or never meets:

| a level 3 host                                      | a level 1 or 2 peer                                    |
|-----------------------------------------------------|--------------------------------------------------------|
| shows an `inbox` link on its sides                  | ignores a link it does not know (00, section 8), and never fetches or posts to it. |
| serves the inbox                                    | never asks for it.                                     |
| posts `changed` when the owner changes a policy     | fetches the side once more, and finds the same card.   |
| answers `401` to an unsigned post to an inbox       | never posts one.                                       |
| seals messages, and 23's plaintext may be a message | never meets one: level 2 carries sealed payloads nowhere (23, section 9). A level 2 reader given one refuses it `payload`, by 22, section 6, since it expects a statement. |
| shows new members, links and actions to its owner   | only the owner's own client reads them.                |

The other way round: a level 3 host whose peer is level 1 or 2 finds no `inbox` link on the
peer's side. It holds no inbox, the conversation shows no `send` action, and the owner's client
says this contact cannot take messages. The level 3 host never posts to a peer that did not offer
an inbox, so nothing a level 1 or 2 host must do changes. The `401` for an unsigned inbox post is
a rule for level 3 hosts only; 20, section 9.3, is otherwise as it was.

## 11. Security

**What the hosts see.** Section 1. Both hosts see who sent to whom, when, the kind, the urgency,
the size, and the device kids in the seal's `to`. A host is trusted with these because it must
act on them.

**What a leaked side URL is worth now.** On a connection that is not keyed, the thief can post
plain messages that look like the peer's, as they could already post `changed` or `end` (10,
section 9). On a keyed connection they cannot: a post must be signed by the peer's host key, and
what is inside must be signed by a peer's device.

**What the host can do.** The receiver's host can drop a message, delay it, or hold back a
notice; it can answer `202` and throw the message away. It cannot read, change or forge a sealed
message. It cannot file it under another id or another kind without the client noticing (section
6). It can show the owner a plain message it made up, which is why a client marks plain messages.

**No downgrade.** Once a connection is keyed the receiver's host refuses plain messages, and a
sender's client that holds the peer's key set MUST seal, whatever the inbox offers. A client that
holds the peer's key set and finds an inbox offering `text` instead of `sealed` does not send,
and says the contact's host would not take a sealed message.

**Spam.** Only contacts can send, at the kinds and urgencies the owner allows them, and the owner
can stop one at once. A host SHOULD limit posts to one inbox, answering `429` with `Retry-After`;
the sender's host then tries again later, so a limit slows a sender and loses nothing. Strangers
reach the owner only through the contact form (31).

**Files.** A file is the sender's bytes, opened on the receiver's device. A client MUST NOT open or
run one by itself, MUST save it under a name it makes, and SHOULD NOT trust `media-type`.

**Text.** `text`, file names and card properties come from another person and MUST be escaped
where they are shown (10, section 9).

## 12. Test vectors

[vectors/message.json](vectors/message.json) holds:

- the inbox URL and the key sets held;
- three signed messages from Bob to Alice: a text, a file with its box, and a request; and a
  retract of the text;
- each one's inbox post, sealed to Alice's laptop, Alice's new phone and Bob's phone;
- a plain text post, for a connection that is not keyed;
- the signed request of the text's post (20, section 9.1): the signature base, the headers and
  the signature, by Bob's host key;
- what each device opens: `text-alice-laptop`, `text-alice-new-phone`, `text-bob-phone` (the
  sender's own device), `file-alice-laptop`, `file-bob-phone`, `request-alice-laptop`,
  `request-bob-phone`, `retract-alice-laptop` and `retract-bob-phone`;
- the sizes of section 7.

[vectors/message-refused.json](vectors/message-refused.json) holds what is refused, and what is
not:

- the receiver's host, each post with Alice's policy and the status of section 5:
  `text`, `file`, `retract` and `plain` (`202`); `again` (the same post twice, `202`);
  `same-id-other-body` (`409`); `plaintext-to-keyed`, `text-beside-sealed`, `sealed-to-unkeyed`,
  `kind-not-allowed`, `urgency-above`, `signal`, `file-missing`, `file-on-text`, `short-id` and
  `no-device-of-mine` (`422`);
- the receiver's client, each with the reason of section 6: `id-differs` (`id`), `kind-differs`
  (`kind`), `file-changed` (`file`), `not-the-peer` (`device`: Carol's message, posted on Bob's
  connection), and `forwarded` (`to`: Bob's message to Alice, sealed again to Carol).

`make.py` writes them; `check.py` reads them with its own message reader, its own inbox check and
the HPKE it already checks against RFC 9180. Sealing uses fixed randomness in the vectors, as 23,
section 8, says, and a real sender MUST NOT.
