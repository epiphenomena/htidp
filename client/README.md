# HTIDP client

An installable web app for the owner of an HTIDP account. It talks to the owner's own host
through the owner interface (spec/12-owner.md), in JSON, and follows the links and actions the
host sends. No framework and no build step: the files here are served as they are.

Vendored libraries are in `vendor/`, each with its licence (QR drawing and QR reading). The app
loads nothing from any other site.

## Files

    index.html, app.css     the shell and the styles (light and dark by prefers-color-scheme)
    manifest.webmanifest    install details; icons in icons/ (SVG, with PNGs made from them)
    sw.js                   caches the app shell; host answers are never cached here
    js/api.js               the host: bearer token, ETags, the cache kept in localStorage
    js/main.js              routes, polling (15 s while visible, and on focus), offline line
    js/screens/*.js         sign in, contacts, connect (show and scan), contact, my card,
                            invites, account; level 2: keys, sign, vouches, organisation;
                            level 3: messages, conversation, requests
    js/calls.js             level 4: placing, ringing and holding calls, the call screen, the
                            data channel strip, the reply form and notes kept from replies
    js/signal.js            level 4: what a signal means for this device, glare, channel
                            frames and file chunks, reading a card reply
    js/jose.js, keys.js     JWS, the phrase and the root, key sets, safety numbers, vouch
                            chains, signing and bundles
    js/seal.js              HPKE sealing of messages and file boxes
    js/messages.js          level 3: open and check a message, build a send body, read state
    js/policy.js            the message policy panel, for a contact and for a view
    js/push.js              push on this device, subscriptions, digest times
    js/events.js            the event stream, read with fetch and parsed by hand
    js/webpush.js           opening a Web Push body (RFC 8291), for the vectors only
    js/keystore.js          private keys in IndexedDB, as non-extractable CryptoKeys
    js/mykeys.js            this account's key set: make, publish, add and revoke devices
    js/contactkeys.js       a contact's keys: verified state, changes since last seen, vouches
    vendor/bip39-english.txt  the word list for the phrase

The host is the truth. What the app keeps in localStorage (`htidp.accounts`, `htidp.current`,
`htidp.cache.<id>`) is the last answer for each URL, so the app opens offline and shows the
contacts it last fetched. Level 2 adds, per account and connection, the last key set seen
(`htidp.seen.*`) and the `k` from an in-person QR code (`htidp.inperson.*`). Private keys are in
IndexedDB (`htidp-keys`); the phrase is never stored. Level 3 adds the highest message read per
connection (`htidp.read.*`), the account that turned push on (`htidp.push`), and a copy of that
account's contact names in IndexedDB (`htidp-push`) for the service worker to name senders.
Nothing sent over a call's data channel is stored. Notes kept from card replies are on the host,
with the connection (12 §7); an older version kept them here under `htidp.notes.<account>.<connection>`,
and on start the app posts any it finds to the host and removes the key (decision 246). Choices
are in spec/decisions.md, 124-131, 182-188, 225-234 and 239-246.

## Run it

    client/dev.sh

starts, with data in memory:

    alice   http://127.0.0.1:8101   token a
    bob     http://127.0.0.1:8102   tokens b, c, d, e, g (bob, carol, dan, erin, grace)
    client  http://127.0.0.1:8100

Both hosts allow the client's origin through `HTIDP_CLIENT_ORIGIN`. Set `HTIDP_DATA` to keep
the data in a directory between runs.

To fill the cards, views and contacts (Alice ends up with a contact in every state):

    uv run --script client/seed.py

Open http://127.0.0.1:8100, sign in with `http://127.0.0.1:8101` and token `a`.

## Test

    uv run --with playwright playwright install chromium    # once
    uv run --script client/tests/vectors.py

opens `tests/vectors.html` in headless Chromium and checks the crypto modules against
spec/vectors/. The page also runs by hand from any static server at the repository root.

    uv run --script client/tests/flow.py [--alice python|ts|go] [--bob python|ts|go]

`flow.py` starts its own hosts on 8111 and 8112 and the client on 8110, then runs the connect
flow in a headless browser: invite, preview, accept, both listed, installable, offline list,
share toggle, refresh, end, and the other side sees it ended. Then level 2: both set up keys,
the in-person QR code (Bob scans, and the contact shows "Met in person"), equal safety numbers,
Alice signs a file and Bob checks it (and refuses a changed one), an organisation vouches for
Alice and Bob sees the badge, and Alice adds a second device and revokes the first. Then level 3:
Bob lets Alice send files at interrupt and turns on push; Alice sends a text and a file, sealed;
the push lands on an endpoint the test serves on 8113, is opened there (RFC 8291) and handed to
Bob's service worker through DevTools, and the notification names Alice; a message at hold
pushes nothing; Bob reads both and the file's bytes match; Alice sees delivered and retracts,
and Bob's open conversation shows "Retracted" without a reload; Bob turns "May send" off and
Alice's composer goes; Carol, with no keys, writes to Alice and both see "Not encrypted";
Alice turns on her contact form, a stranger posts the HTML form, and Alice invites them. Then
level 4: Bob allows calls and card requests at interrupt and adds a second device; Carol sets up
keys and connects with Bob, and each allows the other's calls; Alice makes a video call, both of
Bob's devices ring, the push names the call, Bob answers and the other stops; both see the
other's video; Mute and Camera off turn Alice's tracks off (`track.enabled`, and Bob's picture
goes black), the buttons say so, and pressed again they come back; Carol calls Bob during the
call, his Desk never shows her call, Carol sees "Busy", and both logs show it; a text and a file
cross the data channel with the same bytes; both logs show the call answered with its length; a
second call is declined; in companion mode Alice asks for an address and Bob sends it with the
postal code left out; a request through the inbox is answered with a reply and kept as notes;
Bob keeps Alice's phone number from a reply on his Desk and his Tablet shows it, a note left
under the old local key moves to his host on start, and one removed on the Desk is gone on the
Tablet;
Alice and Bob call each other at once and only the lower call id connects, with no entry for the
other. Then the clock moves (Playwright's in the browsers, the dev clock on the hosts): 61
seconds on, an unanswered call stops ringing on both of Bob's devices, Alice sees "No answer" and
Bob's log shows it missed; with Bob's devices 90 seconds ahead, an offer arrives stale, rings
nowhere and is logged missed; with Bob's app closed, the offer's push reaches his service worker,
the notification reads "Call from Alice Flow", and its click handler opens the incoming call,
which Bob answers (a synthetic click, decision 237); Bob turns calls off while his host's clock
is 310 seconds ahead, so Alice's host refuses the `changed`, and Alice's call ends at once as
"Not opened · 422 refused"; once her host reads Bob's side again her call buttons go.
Chromium runs with a fake camera and microphone and without mDNS host candidates, so the two
contexts connect with no STUN or TURN server. It
fails on any console error and any request that leaves 127.0.0.1, except the organisation file
at `https://acme.example/.well-known/htidp-org`, which a Playwright route answers. It needs the
full Chromium (`channel="chromium"`), since the headless shell has no notifications. Set
`FLOW_SHOTS=<dir>` to save some screens.

One console error is allowed: a 404 for a single request (`.../requests/<id>`). The requests
screen fetches the list and then each request; a redraw (the event stream reconnects every 25
seconds) that overlaps Invite or Delete can ask for a request just removed. The screen drops
that row, but the browser still logs the 404. It failed 2 runs in 6 before this rule.

    uv run --script client/tests/shots.py <dir>

takes every screen at 390x844 and 1280x800, light and dark, against `dev.sh` after `seed.py`,
which must be fresh: the level 2 screens set up keys on the seeded accounts. Each run makes one
more invite in the dev data. The level 3 screens are shot in the browser that set up Alice's
and Bob's keys, since only it can open their sealed messages. The level 4 screens (38 to 43:
incoming call, video call, audio call, companion mode, reply form, call log) are shot there too,
with Bob in a second tab and the same fake camera and microphone as `flow.py`.
