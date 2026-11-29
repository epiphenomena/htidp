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
                            invites, account

The host is the truth. What the app keeps in localStorage (`htidp.accounts`, `htidp.current`,
`htidp.cache.<id>`) is the last answer for each URL, so the app opens offline and shows the
contacts it last fetched.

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
    uv run --script client/tests/flow.py

`flow.py` starts its own hosts on 8111 and 8112 and the client on 8110, then runs the connect
flow in a headless browser: invite, preview, accept, both listed, installable, offline list,
share toggle, refresh, end, and the other side sees it ended. It fails on any console error and
any request that leaves 127.0.0.1. Set `FLOW_SHOTS=<dir>` to save the last screen.

    uv run --script client/tests/shots.py <dir>

takes every screen at 390x844 and 1280x800, light and dark, against `dev.sh` after `seed.py`.
Each run makes one more invite in the dev data.
