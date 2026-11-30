# step 15: the client at level 4

Bring the PWA in `client/` to level 4 against the owner interface all three hosts now serve.
Read first: `client/README.md` and its code (step 12 added messages, policy, push and events),
`spec/40-calls.md`, `spec/41-data.md`, decisions 189 to 224, and `spec/vectors/README.md` (the
level 4 table). Same rules as steps 9 and 12: no framework, no build step, no library from
another site; WebCrypto and the browser's own `RTCPeerConnection`.

## What the client does

1. **Permission.** On the contact screen and each view's policy, a "Calls" kind (it is
   `signal` in the spec), shown only when the host offers it.
2. **Calling.** On a contact whose inbox offers `signal`: "Call", "Video call" and "Share" (the
   last is companion mode: data only, no camera or microphone). The client fetches
   `ice-servers`, makes the offer, waits for the gathering to finish with a cap of a few seconds
   (no trickle, 40 §3), seals and signs it as a `signal` message and sends it at `interrupt` if
   offered. On an unkeyed or not-allowed contact the buttons are absent, not disabled.
3. **Ringing.** An offer opens to a full-screen incoming call: who, which kind of call,
   "Answer" and "Decline". It rings only by the rules of 40 §8 (interrupt, fresh, not in a
   call; else "busy" is sent). Every device of the callee rings; the first to answer, decline
   or say busy takes it, and the others stop when they see that signal (40 §7). Glare by the
   lower call id. A ring stops after 60 seconds and becomes a missed call. The service worker's
   notification for a notice of kind `signal` says "Call from Bob" and opens the incoming
   call screen.
4. **In the call.** Video: the peer large, myself small, mute, camera off, hang up, and the
   time. Audio: the peer's name and the time. Hangup sends `hangup` with `seconds`.
5. **The data channel** (41), in every call, and the whole of a companion-mode call: a strip
   of messages and files that are not stored by any host and are gone when the call ends
   (41 §6); send a text, send a file (chunked as 41 §4 says, with progress), and "Ask for
   address" / "Send my details", which is the card request and reply.
6. **Card requests answered.** A level 3 `request` in a conversation, or one over the data
   channel, opens as a form filled from my own card: each property asked for, editable or left
   out, and nothing goes until "Send". It goes as a `reply` (41 §5), through the inbox or the
   channel by where the request came from. A received reply shows the values with "Add to
   contact" (updates the local notes for that contact; it does not change their card).
7. **The call log.** In the conversation, a call's signals are one entry: missed, declined,
   busy, or answered with its length. A refused signal shows as a call that could not be
   opened, with the reason.

Text in the app follows the user's rule: labels name things, buttons say what they do, no
sentences that explain or reassure. The call screens should look like a good phone app: large
targets, the controls at the bottom, readable at arm's length, light and dark.

## Tests

- `client/tests/vectors.html` gains the level 4 vectors: open each `call.json` signal on the
  right device and act as its decision table says; refuse each client case of
  `call-refused.json`; read each `data.json` frame, chunking and refusal; the `reply`.
- `client/tests/flow.py` gains a level 4 flow. Chromium with fake media
  (`--use-fake-ui-for-media-stream`, `--use-fake-device-for-media-stream`); the hosts set no
  relay, so the calls run on 127.0.0.1 with host candidates.
  - Bob allows calls from Alice at interrupt.
  - Alice video-calls Bob; Bob's screen rings; he answers; both see connected and a playing
    remote video; Alice sends a text and a small file over the channel and Bob gets the same
    bytes; Alice hangs up; both conversations show an answered call with a length.
  - Alice calls again; Bob declines; Alice sees declined.
  - Companion mode: Alice shares; Bob answers; Alice asks for his address; Bob's form is
    filled from his card, he leaves one field out and sends; Alice sees the rest.
  - A level 3 request through the inbox, answered with a reply, outside a call.
  - Bob turns calls off; Alice's call buttons go.
  - A second Bob device (another browser context, same account, its own device key) rings
    too, and stops ringing when the first answers.
  - The push for an offer names a call.
  - No console errors, no request off 127.0.0.1.
- Run the flow with `--alice python --bob python`, `--alice ts --bob go`, `--alice go --bob ts`.
- `shots.py` covers the new screens (incoming call, in a video call, in an audio call,
  companion mode with the strip, the reply form, the call log); check them yourself at 390x844
  and 1280x800, light and dark, and fix what looks wrong.

## Done when

- The vectors test passes in Chromium.
- `flow.py` passes for the three host pairs above, the level 1 to 3 flows included.
- Screenshots of every new screen checked; list them in the report with their paths.
- If any host changed: the suite still passes on it (382 passed, 5 skipped).
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Never contact a real push service, STUN or TURN server. Do not commit
or push. Report: files, decisions (spec changes numbered from 225 in `spec/decisions.md`), test
results, the screenshot paths, what is thin.
