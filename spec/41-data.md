# 41 Data: the data channel, and answering a card request

This document is level 4, second of two. Every call of 40 has a data channel between the two
devices. On it the same signed payloads that the inbox carries travel directly: texts, files, card
requests, and their answers. It also adds `reply`, the answer to a card request, which travels
either way: on the channel during a call, or through the inbox at any time.

Levels 1 to 3 are unchanged. 40, section 12, says what a level 3 peer sees.

## 1. What the channel gives, and what it does not

It gives:

- **Messages no host stores.** What goes on the channel passes between two devices and nowhere
  else, except through a relay that cannot read it.
- **The same bytes either way.** A message on the channel is the same signed payload it would be
  in the inbox, without the seal. A client reads both with the same code.
- **Bigger files.** Up to 64 MiB, where the inbox takes 1 MiB.

It does not give:

- **Anything once the call ends.** A message sent on the channel reaches only the device in the
  call, and only while the call is up. There is no retry and no store.
- **Delivery status.** The channel is reliable while it lasts. If the call drops, the sender's
  client cannot tell what arrived, and may send again through the inbox.

## 2. The channel

The caller's client makes one data channel before it makes the offer, so that the offer's SDP has
its `m=application` section:

- label `htidp`;
- ordered and reliable: `ordered` true, no `maxRetransmits` or `maxPacketLifeTime`;
- not pre-negotiated: the callee's browser announces it with a `datachannel` event.

A device ignores a channel with any other label, and closes it. One channel carries everything,
in order, so that a file's chunks follow its header with nothing between them but other texts.

The channel carries two kinds of frame:

- **A text frame** (a string message) is one compact JWS made by 22, section 4.3, of a message
  payload (30, section 4.2). At most 16,382 bytes, the cap of every signed payload (22, section
  6). Nothing wraps it: no envelope, no type tag. The payload's `kind` says what it is.
- **A binary frame** is one chunk of the file whose header came last. At most 16,384 bytes, the
  size every browser sends and receives in one message without splitting.

There is no version number. A client knows its peer is level 4 because the peer's inbox offers
`signal`; a client that later adds a kind adds it as a kind, which an older one ignores.

The SDP says `a=max-message-size:262144`, and the channel could carry bigger frames. The caps
here are smaller so that a frame never needs more than one message on any browser, and so that a
text frame is exactly what the inbox would seal.

## 3. Reading a text frame

The receiving device reads each text frame in order:

1. It is at most 16,382 bytes and a compact JWS, or the frame is refused `form`.
2. It is read by 22, section 6, expecting a `message` with the members of 30, section 4.2, with
   the key set the client holds for the peer in this call, and with the device's own root among
   `to`. Any failure there is that row's reason: `device` for a signer that is not the peer's
   device, `signature`, and so on.
3. `kind` is `text`, `file`, `request` or `reply`, or the frame is ignored. A `signal` on the
   channel is ignored: call setup goes through the inbox, where the host sees it and the other
   devices learn of it. A `retract` is ignored too: what was shown in a call cannot be taken back
   from the screen.
4. An `id` the device has already shown in this call is ignored.
5. The kind's own checks: section 4 for a file, section 5 for a reply.

A refused frame is dropped; the call goes on. The client SHOULD NOT show anything from it, and
MAY say that something could not be read. A device that gets many refused frames MAY hang up.

The channel's DTLS keys come from the handshake that the signed SDPs tie to each device (40,
section 13). So the channel is already private and already from the peer's device. The signature
is still checked, because it is what makes a reply or a request the same object it would be in
the inbox, and lets the client keep it as said by that person.

## 4. Files on the channel

A `file` message on the channel has the members of 30, section 4.3, without `key`, since nothing
is sealed apart: `name`, `media-type`, `size` and `sha256`. `size` may be up to 67,108,864 (64
MiB). A file message with a `key` on the channel, or without one in the inbox, is refused `file`.

After the header come the file's bytes, in ceil(size / 16,384) binary frames, each 16,384 bytes
but the last. Text frames may come between them; another file header may not. The receiver:

- refuses the file `file` when a binary frame comes with no file expected, when another file's
  header comes before this one is complete, or when the bytes are not `size` long or do not hash
  to `sha256`;
- shows the file only when all of it has come and the hash is right.

So one file goes at a time. A file of 0 bytes has no binary frames.

A channel payload has its own schema, because the inbox's must still refuse a file without a key.
Schema: [schemas/channel-message.json](schemas/channel-message.json); it is
[schemas/message.json](schemas/message.json) with the channel's `file`. Example:
[channel-message.file.json](examples/channel-message.file.json).

## 5. Answering a card request

A `request` (30, section 9) asks for card properties. Level 4 gives it an answer: a message of
kind `reply`, with these members:

| member       | type   | required | meaning                                                     |
|--------------|--------|----------|-------------------------------------------------------------|
| `replies`    | string | yes      | The id of the request it answers.                           |
| `properties` | object | yes      | The values the person chose to send: 1 to 12 card properties, each a list of 1 to 10 values. |
| `text`       | string | no       | 1 to 2,000 code points, as on any message.                  |

`properties` has the shape of a card's `properties` (11, section 1): each name is a property the
request asked for, and each value is a string of at most 1,024 characters, a labelled value
(11, section 3), or, for `adr`, an address (11, section 4). A reply cannot send what was not asked:
a client that wants to share more uses `share` (12, section 7). There is no empty reply: a person
who sends nothing sends nothing, or a text.

The client of the person asked shows the request as a form filled from their own card, one field
per property asked, each one editable or left out. Nothing goes until they press Send.

**Where it goes.** During a call with the person who asked, on the channel. Otherwise through
the inbox, sealed, at the urgency the person chooses. A level 4 inbox takes `reply` on every
keyed connection with no entry in the policy, as it takes `retract`: whoever may send may answer
what they were asked. On a connection that is not keyed there is no reply: the person answers as
level 3 does, with `share` or a text.

**Reading it.** The requester's client, after 30, section 6 (inbox) or section 3 (channel),
refuses a reply `reply` when:

- `replies` names no `request` that this device's owner sent on this connection;
- a property in `properties` is not one that request asked for.

A reply with the wrong shape (no `replies`, more than 12 properties, a value of the wrong form) is
refused `form`.

A reply that opens shows beside the request it answers. The client MAY offer to keep the values
with the contact, as notes on the connection at the owner's own host (12, section 7), with the
reply's `id` as each note's `from`. A second reply to the same request shows too: the person may
have changed their mind.

Schema: [schemas/message.json](schemas/message.json). Example:
[message.reply.json](examples/message.reply.json).

## 6. What a client keeps

The host keeps nothing from the channel; it never sees it. The client keeps nothing either, by
default: when the call ends, the texts and files shown in it are gone from the screen, and the
call's entry in the log (40, section 11) is all that is left. A person may save a file or copy a
text while the call is up, as they would from any screen. A client MAY offer to keep a call's
messages on the device; it says so where the person can see it.

The reason is the purpose: companion mode is for "here is the address" during a phone call, not
for a second message history. A message that should last goes through the inbox.

A reply is the exception the person chooses: a client MAY keep its values with the contact
(section 5).

## 7. Security

**Who is on the channel.** The peer's device, by the DTLS handshake that its signed SDP ties to
its key (40, section 13). Each text frame is also signed by a device of the peer's key set.

**What a relay sees.** The sizes and times of frames, not their content.

**A forwarded frame.** A frame signed by the peer for someone else fails the `to` check. A text
the peer sent in an earlier call, sent again, is a message with the same id; the client shows it
again if it has forgotten it, which harms no one.

**Big files.** 64 MiB is held in memory or on disk while it comes. A client MAY refuse a file
that is too big for the device; it says so to the person.

## 8. Test vectors

[vectors/data.json](vectors/data.json) holds frames on the channel of call 1 of 40's vectors,
from Bob's phone to Alice's laptop, and what the laptop does with each: a text; a file of 20,000
bytes in a header and two binary frames; Alice's reply going the other way, to Bob's phone, the
same bytes the inbox vector seals;
the same text twice; a signal on the channel (ignored); Carol's signed text on Bob's channel
(refused `device`); a good text of exactly 16,382 bytes (shown) and its twin one byte longer
(refused `form`); the file with one bit changed (refused `file`); and a file header with a `key`
(refused `file`, and its two chunks after it). Every text frame's payload is also checked against
the channel schema, which refuses only the keyed header; `message.json` refuses the keyless one.

`check.py` reads the frames by its own code, with the key sets the vectors give, and must reach
the same outcome for each.
