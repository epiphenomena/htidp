# step 13: level 4 spec: calls and data

Write level 4 into `spec/`: WebRTC calls (audio, video), a data channel with no media
(companion mode, beside an ordinary phone call), card requests answered over it or through the
inbox, and relay (TURN) credentials from the host. Spec, schemas, examples and vectors only; no
host or client code.

Read first: `spec/` (all; 00, 12, 20, 22, 23, 30, 32 closely), `bearings/plan.md` (level 4).
Levels 1 to 3 are fixed: nothing here may change what a lower host must do. Everything new is
a link, member, kind or field that lower levels ignore. Add a section saying what a level 3
peer sees from a level 4 host. Decisions continue from 189 in `spec/decisions.md`; record each
below with its why.

## Decided (2026-11-30)

1. **Calls need keys on both sides.** Call setup travels as level 3 messages of kind `signal`,
   always sealed and signed by a device key. The SDP inside carries the DTLS fingerprint, so
   the signature ties the media to the caller's identity with no separate fingerprint
   signature. The browser refuses media whose DTLS certificate does not match. Say this
   plainly, and say what the hosts see: who calls whom, when, and how many signal messages.
2. **Permission.** `signal` becomes a kind the receiver may list in `kinds` (a level 4 host
   only), meaning "may call me". A call rings only when the policy also allows `interrupt`;
   otherwise the offer is stored and shown as a missed call. The inbox's `send` action offers
   `signal` only when listed.
3. **Few messages, no trickle.** The caller gathers candidates (with a cap of a few seconds)
   and sends one `offer` with the complete SDP; the callee sends one `answer`. Then `hangup`,
   `decline` and `busy`. Each is a `signal` message with a `call` id (random, 16 bytes or
   more) and a `step`. An offer older than 60 seconds is stale: the host does not retry
   signal messages past 60 seconds, and the client shows it as missed. Glare (both call at
   once): the offer with the lower `call` id wins. Define each step's payload.
4. **Many devices.** The offer is sealed to all the callee's devices and the caller's own.
   The first device to answer wins; the answer is sealed to the caller's devices and the
   callee's own, so the callee's other devices see it and stop ringing. The caller's other
   devices ignore an answer to a call they did not make.
5. **Ringing.** A level 4 host sends a push for an `offer` at `interrupt` with a notice that
   says it is a call (the notice of 32 gains a member, ignored by level 3 clients), and the
   event stream carries it too. Still no content in the push.
6. **Relay credentials.** An owner resource `ice-servers` returns the STUN and TURN servers
   the host is configured with and short-lived TURN credentials in the shared-secret scheme
   coturn and Cloudflare's TURN both accept (username `<expiry>:<id>`, credential
   base64(HMAC-SHA1(secret, username))). A host with none configured returns an empty list,
   and calls work on a local network. No public STUN server is assumed by default (no
   third-party requests unless configured).
7. **Companion mode.** An offer may ask for no media, only the data channel: the call screen
   is for sharing during an ordinary phone call. Same setup, same permission.
8. **Card requests answered.** A new kind `reply` answers a level 3 `request`: the `request`'s
   id, and the values the receiver chose to send (h-card properties, as 11 shapes them), signed
   and sealed. The receiver's client shows the request as a form filled from their own card,
   each field editable or left out, and nothing goes until they press Send. During a call the
   same signed payloads (`request`, `reply`) travel over the data channel instead of the
   inbox; define the data channel's framing (one JSON message per signed payload, a label, a
   size cap) so either path carries the same bytes.
9. **Data channel messages.** Over the data channel the same `text` and `file` payloads as
   level 3 may travel, signed by the device key; they are not stored by any host. Say what a
   client keeps afterwards (nothing by default).
10. **Owner interface.** `ice-servers`; the call log is the conversation (signal messages
    appear as call entries: missed, declined, answered, duration as the clients report it in
    `hangup`).

## Work

1. `spec/40-calls.md` (signal kind, steps, permission, devices, glare, staleness, ringing,
   companion mode, security, what a level 3 peer sees), `spec/41-data.md` (data channel framing,
   request and reply, text and file over the channel), additions to `30`, `32`, `12-owner.md`,
   `names.md`, schemas and examples (JSON and HTML twins for each new owner resource).
2. Vectors (`make.py` extended; check.py reads them independently): a sealed and signed offer
   to two devices with a real SDP, its answer, hangup; a refused signal (not allowed kind,
   stale, plain, call to an unkeyed connection); a `reply` to the level 3 request vector; a
   TURN credential from a fixed secret and expiry; a data channel frame.
3. `uv run --script spec/check.py` passes; the suite still passes against Python
   (`cd suite && uv run pytest --hosts python`).

Touch only `spec/`. Do not commit. Report: files, each decision and spec change, the vector
list, check results with counts, and what is thin.
