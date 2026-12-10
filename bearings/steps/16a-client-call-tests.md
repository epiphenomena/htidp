# step 16a: the call cases the client does not yet test

Step 15 built calls in the client but tested only the plain paths: answer, decline, companion
mode, a second device, turning calls off. Its report named what no test touches. This step adds
those tests and fixes what they find. It adds no features.

Read first: `client/README.md`, `client/js/calls.js`, `client/js/signal.js`, `client/sw.js`,
`client/tests/flow.py`, `client/tests/vectors.js`, `spec/40-calls.md` (§6 to §8),
`spec/41-data.md`, and decisions 220 and 225 to 234 in `spec/decisions.md`.

## What to test

In `flow.py`, in the level 4 flow, as real calls between browsers. Where a test needs time to
pass, move the clock instead of waiting: Playwright's `page.clock` in the browser, and the
hosts' dev clock (`POST /dev/clock {"advance": s}`, decision 220) for retries and staleness.
The whole flow may grow by at most about 30 seconds of wall time.

1. **Glare.** Alice and Bob call each other at once. Exactly one call survives, the one with the
   lower call id (40 §8); the other side's outgoing call ends without a missed-call entry; both
   end up connected in the same call.
2. **Busy.** Bob is in a call with Alice; Carol (a third account; add one if the seed has none,
   with calls allowed both ways) calls Bob. Bob does not ring; Carol sees "Busy"; Bob's call goes
   on unharmed; Bob's log shows the busy call from Carol, as the spec has it.
3. **The missed call.** Alice calls; nobody answers. After 60 seconds of clock the ring stops on
   every Bob device, Bob's log shows a missed call, and Alice sees "No answer".
4. **A stale offer.** An offer older than 60 seconds when it arrives (hold it with the dev clock
   or deliver it late) does not ring and is logged as missed.
5. **A refused signal.** A call the peer's host refuses (for one, Alice allowed signal and then
   Bob's host stopped accepting it before the offer went; or a kind not offered) shows in Alice's
   conversation as a call that could not be opened, with the reason.
6. **Mute and camera off.** In a video call, Mute stops Alice's audio track sending and Camera
   off her video (check `track.enabled` or the sender's stats on Bob's side, not only the
   button's look); pressing again turns them back on; the buttons say which state they are in.
7. **Opening a call from its push.** With Bob's app closed (no page open, only the service
   worker), deliver the offer's push; the notification says "Call from Alice"; a click on it
   opens the incoming call screen for that call, which can be answered. Dispatch the push and
   the click to the service worker as the flow already does for pushes, if it does; else find a
   way through Chromium's DevTools protocol (`ServiceWorker.deliverPushMessage`) and say which.

In `vectors.js`, add whatever pure cases the flows above lean on that the level 4 vectors do not
yet cover (glare ordering, the 60-second ring, staleness at the boundary).

Fix the client where a test finds it wrong. If a fix needs a host or spec change, make it in all
three hosts and the spec (decision numbers from 235, `spec/check.py` still passing, the suite
still at 382 passed, 5 skipped on each host), and say so.

## Done when

- `uv run --script client/tests/vectors.py` passes.
- `flow.py` passes with `--alice python --bob python`, `--alice ts --bob go`,
  `--alice go --bob ts`, each run twice in a row (the flows must not be flaky).
- `client/README.md` lists what the level 4 flow covers.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Never contact a real push service, STUN or TURN server. Do not commit
or push. Report: files, decisions, test results with counts and wall times, what is still thin.
