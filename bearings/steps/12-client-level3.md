# step 12: the client at level 3

Bring the PWA in `client/` to level 3 against the owner interface all three hosts now serve.
Read first: `client/README.md` and its code, `spec/30-messages.md`, `31-contact-form.md`,
`32-delivery.md`, `12-owner.md` §5, §7, §11, §12, decisions 132 to 181, and
`spec/vectors/README.md` (the level 3 table). Same rules as step 9: no framework, no build step,
no library from another site; WebCrypto for everything.

## What the client does

1. **Conversations.** A "Messages" tab: one row per connection with messages, newest first,
   with the last message's time and an unread mark the client keeps locally. A conversation
   screen: messages oldest at top, loading `earlier` pages on scroll up; each message shows
   its delivery state (`sent`, `delivered`, `failed` with its reason) for messages I sent,
   and "Not encrypted" on a plain message. A retracted message is hidden, leaving "Retracted".
2. **Send.** A composer offering only the kinds and urgencies the peer's inbox allows (read
   from the connection's held inbox, as 12 §12 shows it). On a keyed connection the client
   builds the signed message and seals it to the peer's devices and my own (23, 30), and
   never sends plain text there. Files: pick one, seal it apart as 30 says, show its name and
   size; on the receiving side, download and open it. Retract on my own sent messages.
   Idempotent ids: a retry after a network error reuses the id.
3. **Reading sealed messages.** Open with this device's key; check `kind` and `id` match
   outside and in (144), that the sender is this connection's peer (145), and the file's hash
   and size. A message that fails any check shows "Cannot open" and why, never its content.
4. **Policy.** On the contact screen: may send, kinds, highest urgency, with "Use the view's"
   as the default. On each view: the view's policy. Blocking is "may send" off; say nothing
   more.
5. **Requests.** The contact form: on, off, renew, its link and QR code to share. The
   requests list: each note with the sender's name and contact detail, "Invite" (makes the
   invite and shows its link to send them) and "Delete".
6. **Notifications.** Account: turn on push for this device (asks the browser's permission
   only when the user taps the button), list this account's subscriptions with remove, digest
   times and zone. The service worker shows a push notice as a notification ("New message
   from Bob", from the client's own contact names; no content is in the push), and a tap opens
   that conversation. While the app is open, the event stream keeps the open conversation and
   the Messages tab current, reconnecting when it ends.

Text in the app follows the user's rule: labels name things, buttons say what they do, no
sentences that explain or reassure. Match the existing look; the design pass and screenshots
are part of the step. Messages should feel like a good messaging app: bubbles, times grouped,
the composer at the bottom, nothing jumping when a page of older messages loads.

## Tests

- `client/tests/vectors.html` gains the level 3 vectors: open each message case on the right
  device, refuse each client-side refused case, decrypt the RFC 8291 push example, and a
  seal-then-open round trip for a text and a file.
- `client/tests/flow.py` gains a level 3 flow. Alice and Bob are connected and keyed.
  - Bob sets Alice's policy to allow files and interrupt.
  - Alice sends a text and a file; Bob reads both, and the file opens with the same bytes.
  - Alice sees delivered. She retracts the text, and Bob sees "Retracted".
  - Bob turns "may send" off, and Alice's composer goes away.
  - A plain-text pair (one side unkeyed) shows "Not encrypted".
  - Alice turns on the contact form; a stranger posts through the HTML form; Alice invites
    them from requests.
  - Push: the test grants notification permission and subscribes against a push endpoint the
    test serves. It checks a notice arrives for an interrupt message and none for hold, and
    that the service worker's notification names the contact.
  - The event stream updates Bob's open conversation without a reload.
  - No console errors, no request off 127.0.0.1.
- Run the flow with `--alice python --bob python`, `--alice ts --bob go`, `--alice go --bob ts`.
- `shots.py` covers the new screens; check the screenshots yourself (390x844 and 1280x800,
  light and dark) and fix what looks wrong.

## Done when

- The vectors test passes in Chromium.
- `flow.py` passes for the three host pairs above, the level 1 and 2 flows included.
- Screenshots of every new screen checked; list them in the report with their paths.
- If any host changed: the suite still passes on it (364 passed, 3 skipped).
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Never contact a real push service. Do not commit or push. Report:
files, decisions (spec changes numbered from 182 in `spec/decisions.md`), test results, the
screenshot paths, what is thin.
