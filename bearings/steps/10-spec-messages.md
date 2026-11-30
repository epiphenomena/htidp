# step 10: level 3 spec: messages

Write level 3 into `spec/`: an inbox per connection, the receiver's per-contact policy (may
message, which content types, which urgency), a public contact form for strangers, sealed
messages when both sides have keys, and delivery to the owner's devices. Spec, schemas,
examples and test vectors only; no host or client code.

Read first: `spec/` (all; 00, 10, 12, 20, 22, 23 closely), `bearings/plan.md`. Levels 1 and 2
are fixed: nothing here may change what a level 1 or 2 host must do. Everything new is a link,
member or field that lower levels ignore by must-ignore. Add a section saying exactly what a
level 2 peer sees from a level 3 host and why it breaks nothing. Decisions continue from 132
in `spec/decisions.md`; record each below with its why.

## Decided (2026-11-30)

1. **Permission is hypermedia.** A side shows an `inbox` link, with a `send` action, only
   when its owner lets that contact message. The action's fields offer only the content
   types and urgencies the owner allows that contact. A post outside them gets `422`; to an
   inbox not shown, `404` (as decision 56). Blocking a contact is removing the link.
2. **Policy per connection**, with a default per view (so "Work" contacts can default to
   digest and "Friends" to interrupt), set by the owner through owner actions. Members:
   `may` (boolean), `types` (list), `urgency` (the highest allowed: `interrupt`, `digest`,
   `hold`). The sender chooses an urgency up to that. *Why:* the receiver decides who may
   interrupt them; the sender still says how urgent it is.
3. **Urgency means delivery:** `interrupt`, a push to the owner's devices now; `digest`,
   collected and pushed at times the owner sets (at most a few a day); `hold`, stored and
   shown only when the owner opens the app. The host does this, so urgency and type are
   visible to the host. State that plainly.
4. **The message path.** The sender's client posts to its own host (owner action `send` on a
   connection); the sender's host posts to the peer's `inbox`, signed by its host key as 20
   §9 (and `inbox` is added to the actions a keyed side refuses unsigned, for level 3 hosts
   only); the receiving host stores it; the receiver's clients fetch it through the owner
   interface. Retries with backoff for up to 7 days, as `moved`. Each message has an `id`
   the sender's client makes (random, 16 bytes or more), so a retry is not a second message.
5. **Encrypted when both sides have keys.** Then the body is a sealed payload (23) made by
   the sender's client to the recipient's devices and the sender's own, and a plaintext body
   is refused (`422`): no downgrade. Without keys on either side, plain text is allowed and
   the client shows it as not encrypted. What the hosts see either way: sender, recipient
   connection, time, type, urgency, size. Say so.
6. **Content types**, each a `type` in the (sealed) statement's payload, ignorable by
   must-ignore: `text` (the floor, plain UTF-8, a cap you choose with a reason), `file` (name,
   media type, bytes, sealed, a cap that fits all three hosts' stores, D1's row limit
   included), and `request` (a structured "send me your address" form, reserved for level
   4's data-channel requests: define the shape here, the flow in 13). Reserve `signal` for
   level 4 call setup. Types the receiver allows are what the action offers.
7. **No edits or deletes of sent messages.** A message once delivered is the receiver's. A
   sender may send a `retract` message the receiver's client may honour by hiding the
   original. *Why:* the host cannot read sealed content to delete it, and pretending
   otherwise misleads.
8. **Delivery status:** the sender sees `sent` (its host has it) and `delivered` (the peer's
   host answered 202). No read receipts at level 3.
9. **Public contact form:** opt-in per account, a public URL (like an invite, but long-lived)
   that offers a plain-text message and the stranger's contact details (as a leave-card).
   Never sealed (a stranger has no keys we hold), always `hold`, rate limited per address and
   in total, size capped. It lands in a separate "requests" list; the owner can turn one into
   a connection by sending an invite, or delete it. HTML form works with no script.
10. **Delivery to devices:** Web Push (RFC 8030, encrypted per RFC 8291, VAPID RFC 8292) with
    no message content in the push: only "new message on connection X at urgency Y", so the
    push service learns nothing more than the host. Owner actions to add and remove a push
    subscription. While the app is open, a stream: Server-Sent Events of the same notices on
    the owner interface (the Workers host may answer with a long poll instead if a stream
    does not fit; specify one that all three can serve).
11. **Owner interface:** conversations (per connection: messages newest last, `since`
    paging, ETag), `send`, policy actions on the connection and the view, the requests list,
    push subscriptions, the notice stream, and digest times on the account.

## Work

1. `spec/30-messages.md` (inbox, policy, delivery, sealing, retract, status, what a level 2
   peer sees), `spec/31-contact-form.md`, `spec/32-delivery.md` (push and the stream), or
   another split as you judge. Additions to `12-owner.md`, `10-connect.md`, `names.md`,
   schemas and examples (JSON and HTML twins for every new owner and peer resource).
2. Vectors (`make.py` extended; check.py reads them independently): a sealed text message
   to two devices, a sealed file, a signed inbox POST (RFC 9421 base), a refused plaintext to
   a keyed connection, a retract. A Web Push notice encrypted per RFC 8291 with the RFC's own
   appendix vector checked by check.py.
3. `uv run --script spec/check.py` passes; the level 1 and 2 suite still passes against
   Python (`cd suite && uv run pytest --hosts python`).

Touch only `spec/`. Do not commit. Report: files, each decision and spec change, the vector
list, check results with counts, and what is thin.
