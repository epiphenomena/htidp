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
                            invites, account; level 2: keys, sign, vouches, organisation
    js/jose.js, keys.js     JWS, the phrase and the root, key sets, safety numbers, vouch
                            chains, signing and bundles
    js/seal.js              HPKE sealing (module and tests; no screen yet)
    js/keystore.js          private keys in IndexedDB, as non-extractable CryptoKeys
    js/mykeys.js            this account's key set: make, publish, add and revoke devices
    js/contactkeys.js       a contact's keys: verified state, changes since last seen, vouches
    vendor/bip39-english.txt  the word list for the phrase

The host is the truth. What the app keeps in localStorage (`htidp.accounts`, `htidp.current`,
`htidp.cache.<id>`) is the last answer for each URL, so the app opens offline and shows the
contacts it last fetched. Level 2 adds, per account and connection, the last key set seen
(`htidp.seen.*`) and the `k` from an in-person QR code (`htidp.inperson.*`). Private keys are in
IndexedDB (`htidp-keys`); the phrase is never stored. Choices are in spec/decisions.md, 124-131.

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
Alice and Bob sees the badge, and Alice adds a second device and revokes the first. It fails on
any console error and any request that leaves 127.0.0.1, except the organisation file at
`https://acme.example/.well-known/htidp-org`, which a Playwright route answers. Set
`FLOW_SHOTS=<dir>` to save the last screen.

    uv run --script client/tests/shots.py <dir>

takes every screen at 390x844 and 1280x800, light and dark, against `dev.sh` after `seed.py`,
which must be fresh: the level 2 screens set up keys on the seeded accounts. Each run makes one
more invite in the dev data.
