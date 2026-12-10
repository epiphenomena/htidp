# 40 Calls: setting up a WebRTC call through the inbox

This document is level 4, first of two. It lets two people with key sets call each other, with
audio, video, or only a data channel. The call is set up by a few level 3 messages of a new kind,
`signal`, sealed and signed like any other. Once set up, the media and the data channel go
between the two devices, directly or through a relay, and no host sees them. 41 says what travels
on the data channel, and adds `reply`, the answer to a card request.

Levels 1 to 3 are unchanged. Everything here is a new kind, member, option or owner resource,
which a lower level ignores (00, section 8). Section 12 says exactly what a level 3 peer sees.

## 1. What level 4 gives, and what it does not

It gives:

- **Calls only from people the owner lets in.** A contact may call only when the owner lists
  `signal` in that contact's policy. A call rings only when the policy also allows `interrupt`.
- **Media tied to the caller's key.** The offer carries the browser's DTLS fingerprint inside a
  message signed by the caller's device. The browser refuses media from any device whose
  certificate does not match. So the person you see is on a device in the key set you verified,
  with no second signature over the fingerprint.
- **Every device rings, one answers.** The offer is sealed to all the callee's devices. The first
  to answer takes the call, and the others stop ringing.
- **Few messages.** One offer, one answer, one hangup. No candidate is sent on its own.
- **A data channel in every call.** Companion mode is a call with the data channel and no media:
  a screen to share an address or a photo during an ordinary phone call.

It does not give:

- **Hidden metadata.** Both hosts see who calls whom, when, and how many signal messages pass. A
  relay sees both devices' addresses and how much they send.
- **Hidden addresses.** Unless a relay is forced, each device learns the other's IP addresses
  from the SDP.
- **Group calls.** A call is between two devices.
- **Calls with level 1 to 3 contacts,** or on a connection that is not keyed.

## 2. Terms and the path

**Call**: one attempt to talk, from offer to hangup, named by its `call` id.
**Caller**, **callee**: the person who sends the offer, and the one who gets it.
**Signal**: a message of kind `signal`.
**Step**: what a signal says: `offer`, `answer`, `hangup`, `decline` or `busy`.
**Fresh**: an offer whose `signed` time is within 60 seconds of the reader's clock.

The path of a call from Bob to Alice:

1. Bob's client fetches `ice-servers` from his host (section 9) and makes an
   `RTCPeerConnection` with them. It makes the data channel (41), asks for the camera and
   microphone, and gathers candidates until gathering ends or 3 seconds pass.
2. It sends an `offer` through Bob's host to Alice's inbox (30, section 5), at `interrupt` if her
   policy for him allows it.
3. Alice's host stores it and pushes a notice that says it is a call (32). Each of Alice's
   devices opens the offer and rings.
4. Alice answers on her laptop. It sends an `answer` with its SDP to Bob's inbox, sealed to
   Bob's devices and her own. Her other devices see the answer and stop ringing.
5. Bob's phone, the device that made the offer, hands the answer to its browser. The browsers
   connect, check each other's DTLS fingerprint, and the call is up.
6. Either side hangs up: a `hangup` with how long the call lasted.

## 3. The signal message

A signal is a message of 30, section 4.2, with `kind` `signal` and these members:

| member    | type    | required        | meaning                                                   |
|-----------|---------|-----------------|-----------------------------------------------------------|
| `call`    | string  | yes             | The call's id: 16 or more random bytes, base64url, 22 to 64 characters, as a message id (30, section 4.1). The same in every signal of one call. |
| `step`    | string  | yes             | `offer`, `answer`, `hangup`, `decline` or `busy`.         |
| `sdp`     | string  | offer, answer   | The session description, as the browser gave it (section 4). |
| `media`   | list    | offer           | What the call carries: `data`, with `audio`, `video`, both or neither. `data` is always in it; none twice. |
| `seconds` | integer | hangup          | Whole seconds the call was connected: 0 when it never was. 0 to 2^53 − 1. |

Every signal also has its own `id`, as every message does: a retry of one signal is still the same
message (30, section 5), and the call id ties the signals of one call together. `to` holds exactly
one root: the other person's. `text`, `file`, `fields` and `retracts` are never present, nor
`sdp`, `media` or `seconds` on a step that does not take them.

The steps:

| step      | sent by                                     | means                                     |
|-----------|---------------------------------------------|-------------------------------------------|
| `offer`   | the caller's device                         | "Call me back on this." It starts the call. |
| `answer`  | the callee's device that takes the call     | "Here is my side." The call connects.     |
| `hangup`  | either side, once the call ends or is given up | "It is over." The caller sends it to cancel a call still ringing. |
| `decline` | a callee's device, when the person says no  | "Not now." The call ends.                 |
| `busy`    | a callee's device already in a call         | "I am in another call." The call ends.    |

A signal is always sealed. On a connection that is not keyed, a level 4 inbox does not offer
`signal`, and a plain signal gets `422` (section 5).

Schema: [schemas/message.json](schemas/message.json). Example:
[message.signal.json](examples/message.signal.json), the offer of the vectors.

## 4. The SDP

The client gives the SDP exactly as the browser made it, and the reader gives it to its browser
exactly as it came. A client MUST NOT edit it between the browser and the signature, or between
the signature and the browser: the fingerprint inside is the only thing that ties the media to the
signer.

A reader refuses the signal `signal` (section 10) unless the `sdp`:

- is 1 to 8,192 characters;
- holds only printable ASCII (0x20 to 0x7E), CR and LF, and no `"` or `\`;
- starts with `v=0`, and every line ends in CR LF;
- has at least one line that starts `a=fingerprint:sha-256 `.

And on an offer, the `m=` lines of the SDP must name exactly the kinds in `media`: `m=audio` for
`audio`, `m=video` for `video`, `m=application` for `data`. A reader checks the kinds, not how
many lines there are.

The client gathers ICE candidates before it sends, and does not send any later (no trickle ICE).
It waits until gathering ends or 3 seconds pass, whichever is first, and sends the SDP it has. On
a home network gathering ends in well under a second. A relay that answers slowly may be left
out, and the call may then fail where it would have worked: that is the price of one message
instead of a dozen through two hosts and a push service.

A browser's SDP for audio, video and data with a few candidates is 3 to 6 KB. A signed payload is
at most 16,382 bytes (22, section 6). After the header and signature, 12,146 bytes are left for
the payload; the members of an offer at their caps take 391 of them, which leaves 11,755 for the
SDP as a JSON string. The worst SDP of 8,192 characters, all lines of three characters, takes
11,468 bytes once each CR LF is escaped. It fits. These numbers come from code:
[vectors/call.json](vectors/call.json), member `size`.

## 5. Permission and the receiver's host

`signal` becomes an option of a policy's `kinds` (30, section 2.1) on a level 4 host. It means
"may call me". A new view does not list it.

A level 4 inbox offers `signal` among the `kind` options only when the policy lists it and the
connection is keyed. It offers `reply` on every keyed connection (41, section 5).

The receiver's host checks a post as 30, section 5, says, with one change to step 2 of the `422`
checks. Step 2 refuses the post when:

- `kind` is not in the policy's `kinds`, is not `retract`, and is not `reply` on a keyed
  connection; or
- `kind` is `signal` or `reply` and the connection is not keyed.

A plain `signal` to a keyed connection passes step 2 and fails step 4: there is no seal. So a
call needs keys on both sides, and the owner's leave.

The host cannot read the step. It stores a signal as any message, gives it a `seq`, and tells the
owner's devices by its urgency (32). It adds `kind` to the notice (32, section 2) so that a client
woken by a push knows it is a call before it opens anything.

## 6. Sending signals

The caller's client sends the offer at `interrupt` when the callee's inbox offers it, and else at
the highest urgency offered. Every other step goes at `hold`: the devices that need it have an
open stream, or will see it when they open the app.

The sender's host posts signals as 30, section 8, says, with two changes:

- **Order.** It MUST post a connection's signals one at a time, in the order of their `seq`, and
  not post one until the one before it is `delivered` or `failed`. An answer that overtook its
  own offer, or a hangup that overtook its answer, would make no sense to the reader.
- **Sixty seconds.** It tries a signal for 60 seconds from when it stored it, not 7 days. With the
  gaps of decision 180 that is tries at 0, 5, 15 and 35 seconds; then the signal is `failed` with
  `reason` `timeout`. A call that cannot be set up in a minute is not worth setting up late.
- **Two lanes.** Signals and every other kind do not wait on each other: the host MUST NOT hold
  a signal back for a message of another kind still being tried, nor the reverse. Each lane
  keeps its own `seq` order (decision 221).

## 7. Many devices, and glare

The offer is sealed, as every message is, to every device of the callee's key set and of the
caller's own (30, section 4.2). So:

- **Every device of the callee rings.** The first to answer, decline or say busy takes the call.
  Its signal is sealed to the caller's devices and to the callee's own, so the callee's other
  devices see it and stop ringing. If two answer at once, the first one the caller's host stored
  wins: the caller's device acts on the lower `seq` and the other answering device gets a hangup
  from it.
- **Only the caller's own device acts.** A device acts on an answer only when it made the offer:
  when the `kid` in the offer's JWS header is its own. The caller's other devices saw the offer
  (they hold the same conversation) and ignore the answer. They show the call in the log.
- **A device in a call** SHOULD answer a new offer with `busy` and not ring.

**Glare** is when both call at once: a device has sent an offer to a contact and, before any
answer, gets a fresh offer from the same contact. The offer with the lower `call` id wins,
comparing the two ids as strings of ASCII characters, byte by byte. The device that loses hangs up
its own call (`seconds` 0) and answers the winning offer, without ringing: the person already
asked for this call. The device that wins ignores the other offer, and soon gets its hangup.

The strings are compared, not the bytes they encode, so that no reader has to decode base64url
to choose: `9...` comes before `A...` though the bytes it encodes may sort later. The vectors hold
such a pair.

## 8. Ringing, staleness, and companion mode

A client that opens an offer rings only when all of these hold:

- the post's `urgency` is `interrupt`;
- the offer is fresh: its `signed` time is no more than 60 seconds from the device's clock, either
  way;
- the device is not in a call (else it sends `busy`, section 7).

Otherwise the client shows a missed call and does not ring. Staleness is the client's to judge,
not the host's: the host cannot read `signed`, and a late offer is still a true record that
someone called.

A client stops ringing when it sees the call's `answer`, `decline` or `busy` from another of its
owner's devices, or a `hangup` from the caller. It stops after 60 seconds of ringing in any case,
and shows a missed call.

A push cannot be taken back. A phone whose app is closed and that is woken by the offer's push
may ring after another device answered, until it opens the conversation and sees the answer. The
push for a signal therefore has `TTL` 60 (32, section 2.1): a phone off for longer is not woken
for a call long over.

**Companion mode** is an offer whose `media` is `["data"]`. The SDP has one `m=application`
section and no audio or video. The client asks for no camera and no microphone. It is for two
people already on an ordinary phone call who want to pass an address or a photo. The same
permission, the same steps, the same ringing: the callee sees that it is a data call before
answering.

## 9. Relay servers

Two devices on different networks often need a relay (TURN) to reach each other. The owner's host
says which relays to use and gives credentials for them.

A level 4 owner resource shows a link `ice-servers`. A GET of it, signed in as the owner, answers
`200`:

| member        | type   | meaning                                                       |
|---------------|--------|---------------------------------------------------------------|
| `type`        | string | `owner-ice-servers`                                           |
| `ice-servers` | list   | 0 or more servers, as the browser's `RTCIceServer`: below.    |
| `expires`     | time   | When the credentials stop working. Absent when no server has any. |

Each server:

| member       | type   | meaning                                                         |
|--------------|--------|-----------------------------------------------------------------|
| `urls`       | list   | 1 or more URLs: `stun:`, `turn:` or `turns:`.                   |
| `username`   | string | For a relay: the username (below).                             |
| `credential` | string | For a relay: the password (below).                             |

Links: `self`; `owner`. No actions. The host sends it with `Cache-Control: no-store`. The client
fetches it when a call starts, as the caller or the callee, and passes the list as is to
`RTCPeerConnection`.

**The credential.** A host whose relay shares a secret with it makes credentials by the scheme of
draft-uberti-behave-turn-rest-00, section 2.2, which coturn takes with its `use-auth-secret`
option:

- `username` is the time the credential expires, in Unix seconds, a colon, and an id the host
  chooses for the account: `1796839200:Qm4tX8`. The id is 1 to 64 characters of `A` to `Z`, `a` to
  `z`, `0` to `9`, `-` and `_`, and names nothing the relay could tie to a person.
- `credential` is base64 (standard alphabet, with padding) of HMAC-SHA1 of the username's ASCII
  bytes, keyed with the secret's UTF-8 bytes.
- A credential lives 86,400 seconds (a day), the draft's own suggestion.

The relay checks it with the same secret and no call to the host.

**Cloudflare's relay** gives credentials only through its API: the host POSTs `{"ttl": 86400}` to
`https://rtc.live.cloudflare.com/v1/turn/keys/<key id>/credentials/generate-ice-servers` with its
API token, and passes on the `iceServers` it gets back. It leaves out the URLs on port 53, which
browsers block. Cloudflare's documentation says its usernames are "similar to" the draft's, but
does not say it takes a shared secret, so a host does not rely on that. When the API does not
answer (no response, a status other than 200 or 201, or a body with no `iceServers` object or
list), the host answers with the rest of its list and keeps none of it, so the next read asks
again (decision 238).

**None configured.** A host with no relay and no STUN server answers an empty list and no
`expires`. Calls then work on one network, where the devices can reach each other's host
candidates, and often not across networks. No public STUN server is used unless the operator
configures one: the host makes no request to a third party it was not told to.

How the operator configures a relay is the host's business, not the protocol's.

Sources: draft-uberti-behave-turn-rest-00 (J. Uberti, Google, 15 July 2013; an expired individual
draft, which coturn and others still follow); coturn's README.turnserver, options
`--use-auth-secret` and `--static-auth-secret`; Cloudflare's
[Generate credentials](https://developers.cloudflare.com/realtime/turn/generate-credentials/)
and [FAQ](https://developers.cloudflare.com/realtime/turn/faq/).

Schema: [schemas/owner-ice-servers.json](schemas/owner-ice-servers.json). Examples:
[owner-ice-servers.json](examples/owner-ice-servers.json) and its HTML twin
[owner-ice-servers.html](examples/owner-ice-servers.html), with the credential of the vectors.

## 10. The client: opening a signal

A client opens a signal as 30, section 6, says. Then it refuses the signal `signal` when:

- a member of section 3 is missing, of the wrong type, or present on a step that does not take
  it;
- `call` is not an id, `step` is not one of the five, or `to` holds other than one root;
- `sdp` breaks section 4, or an offer's `m=` lines differ from its `media`;
- `media` is not a list of `audio`, `video` and `data`, with `data`, none twice.

A refused signal shows as a call that could not be opened, with the reason. A signal of a call
the device knows nothing of (an answer or hangup without its offer) is shown in the log and
otherwise ignored.

What a client does with a signal that opens:

| step               | the callee's devices                           | the caller's devices                     |
|--------------------|------------------------------------------------|------------------------------------------|
| `offer`            | ring, or show missed (section 8)               | the one that made it waits; others ignore |
| `answer`           | the one that sent it is in the call; others stop ringing | the one that made the offer connects; others ignore |
| `decline`, `busy`  | stop ringing                                   | the one that made the offer ends the call and says why |
| `hangup`           | stop ringing, or end the call                  | end the call                             |

## 11. The call log

The call log is the conversation (12, section 12). Signals are messages, and stay in it with
their `seq`, as every message does. A client shows a call's signals as one entry: missed,
declined, busy, or answered with its length from the `hangup`'s `seconds`. The host adds no
member: it cannot read the steps, and each client tells the length it saw.

A host keeps signals as long as other messages. A `retract` of a signal is ignored.

## 12. What a level 3 peer sees

A level 4 host and a level 3 one meet only through the inbox and the side. What a level 3 peer
meets from a level 4 host:

| a level 4 host                                       | a level 3 peer                                        |
|------------------------------------------------------|-------------------------------------------------------|
| lists `signal` among the inbox's `kind` options, when the owner allows calls | its host copies the options into the owner's `send` action; its client offers only the kinds it knows. |
| lists `reply` among the inbox's `kind` options, on a keyed connection | the same.                               |
| sends `signal` or `reply` messages                   | never: a level 4 host sends a kind only when the peer's inbox offers it, and a level 3 inbox offers neither. |
| adds `kind` to a notice                              | only its own owner's clients read notices; a level 3 client ignores the member. |
| shows the `ice-servers` link and resource to its owner | only the owner's own client reads them.           |

A level 3 client under a level 4 host, if the owner still uses one, meets `signal` and `reply`
messages in the conversation. They are kinds it does not know, so it shows "a message this app
cannot show" (30, section 4.2), and breaks nothing.

The other way round: a level 4 host whose peer is level 3 finds no `signal` or `reply` among the
peer's inbox options. Its owner's client offers no call and answers a request as level 3 does.
Levels 1 and 2 never see an inbox at all (30, section 10).

## 13. Security

**What ties the call to the person.** The offer and answer are signed by a device of the key set
the reader holds for this connection, and each holds the SDP with the browser's DTLS fingerprint.
The browser completes the DTLS handshake only with a peer whose certificate has that fingerprint.
A host, a relay, or anyone on the network who swaps the SDP breaks the signature; one who forwards
media from another device fails the handshake. This holds only when the clients pass the SDP
unchanged between browser and signature (section 4).

**What the hosts see.** Who calls whom, when, which urgency, how many signals, and their sizes.
The host cannot read the step, but can guess it: a call is an `interrupt` signal, then a few at
`hold`. It does not see the media or the data channel.

**What the relay sees.** Both devices' addresses, the times, and how much they send. Not the
content: DTLS and SRTP are end to end.

**What the other person learns.** Each device's host candidates (mDNS names in browsers) and its
public address from STUN. A callee who wants to hide her address from callers should use a relay
only; browsers allow that with `iceTransportPolicy` `relay`, which a client MAY offer.

**Replay.** A replayed offer is the same message: the host answers `202` and stores nothing new
(30, section 5). An offer replayed to the callee's client later is stale, and shows only as a
missed call.

**Clocks.** A device whose clock is more than a minute out shows real calls as missed. That fails
safe: nothing rings that should not.

**No forward secrecy.** The seal is to device keys (23). Whoever later steals a device key can
read the signals sent to it, and learn the SDPs and addresses of old calls; not the media, whose
keys come from a DTLS handshake.

**Ringing as a nuisance.** Only contacts the owner lists for `signal` can ring at all, and only
the ones allowed `interrupt` can wake a device. Taking either away stops them.

## 14. Test vectors

[vectors/call.json](vectors/call.json) holds two calls, with real SDP written as fixed text:

- Call 1: Bob's phone calls Alice with audio, video and data. The offer is sealed to Alice's
  laptop, her new phone and Bob's phone; her laptop answers, sealed to Bob's phone and her own
  devices; Bob hangs up after 250 seconds. Cases say what each device does on opening each
  signal: ring, stop ringing, connect, ignore, a missed call when stale, busy.
- Call 2: Alice's laptop calls Bob's phone in companion mode, with the data channel only. Her new
  phone ignores the answer.
- `reply`: Alice's reply to the request of 30's vectors (41, section 3).
- `tries`, `size`, `glare`: section 6's schedule, section 4's room, section 7's pair.
- `turn`: a credential made from a fixed secret, time and id, and the list built from it.

[vectors/call-refused.json](vectors/call-refused.json) holds what a level 4 host answers at the
inbox (a call not allowed, a plain signal, a call on a connection that is not keyed, a reply with
and without keys) and what a client refuses once the seal opens (media that differ from the SDP,
no fingerprint, bare LF line ends, no data channel, a reply to a field not asked for or a request
not made).

`check.py` reads them by its own code: it opens each seal, reads each signal and SDP, makes the
TURN credential with its own HMAC-SHA1, and applies the host's checks.
