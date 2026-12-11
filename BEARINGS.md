---
project: htidp
status: active
priority: 2
goal: Build a protocol and proof of concept for decentralized identity sharing and messaging
home: wally
zmx: w.htidp
waiting_on: []
blocked: []
next: [relay credentials (which relay, then a TURN key), a forced-relay call test, deploy the Workers host and client]
---
## Upkeep
- README / CLAUDE.md: when how to build, run or test changes.
- [bearings/plan.md](bearings/plan.md): the agreed outline and the numbered steps. Keep it true.
- `bearings/steps/NN-<name>.md`: write each step's plan before starting it; one subagent per
  step, in order; check its "done when" list yourself before committing.
- Answer design questions from the plan's principles and record them under Decisions; do not
  stop to ask. Stop only for pushes, deploys and credentials.

## Tracks
### Levels 1 to 3: done (steps 1 to 12, in [bearings/done.md](bearings/done.md); plan in [bearings/plan.md](bearings/plan.md))

### Level 4 calls and data
- [x] 13 Spec: signal kind, devices, relay credentials, data channel, card replies
- [x] 14a Python host and level 4 suite
- [x] 14b Workers host
- [x] 14c Go host
- [x] 15 Client: calls, video, companion mode, the "send your address" form

### Gaps left by levels 3 and 4
- [x] 16a Client tests for glare, busy, the 60-second missed call, a refused signal, mute and camera off, and opening a call from its push
- [x] 16b Unit tests for the Workers host's relay credentials (hosts/ts/src/relay.ts): reuse until half-life, config change, Cloudflare failure
- [x] 16c Notes from card replies kept by the owner's host, not one browser's localStorage (supersedes decision 229)
- [ ] Calls tested only on one machine with no relay; try two networks once a TURN server exists (waits on relay credentials)
- [x] Flow lost its check that Bob does not see a new phone number before Refresh (16a removed it: the peer's changed can arrive first); make Refresh's effect testable again
- [x] Notes on Workers and Go HTML pages: no Notes heading, Edit or Address group (Python has them); a bad field on a forwarded connection is 409 on Python, 422 on the others

### Yours, when you choose
- [ ] Deploy the Workers host and client to a public address
- [ ] Needs you: Relay (TURN) credentials for calls across networks; recommended a Cloudflare TURN key, its id and token put by you in hosts/ts/.dev.vars

## Open questions

## Decisions
- 2026-11-29 Adopt the existing ~/gh/htidp repository and its GitHub remote; nothing in it is sacred. Old code removed (history: 843d700).
- 2026-11-29 Four levels, each backwards compatible: 1 connect and card; 2 keys; 3 messages; 4 calls and data. Messages before calls because call setup rides on the inbox.
- 2026-11-29 Every feature reachable as web pages; the same URLs answer JSON by Accept header. Levels 2 and up need script in the client.
- 2026-11-29 Hosts in Python, TypeScript (Cloudflare Workers) and Go, built in that order; one PWA client that must look good.
- 2026-11-29 The owner interface (client to own host) is part of the spec.
- 2026-11-29 Level 1 authentication is the secret per-connection URL; keys are an optional handshake field until level 2.
- 2026-11-29 Card model is microformats2 h-card; JSON form is parsed mf2.
- 2026-11-29 Level 2 key loss: recovery phrase.
- 2026-11-29 Work runs one subagent per step, in order, without stopping to ask design questions.
- 2026-11-29 Smaller spec choices live in [spec/decisions.md](../spec/decisions.md). Two change what was agreed: a visitor's left card is `pending` while the invite has review on (else `leave-card` skips review); a leaked side URL can end or move the connection, not only read the card.
- 2026-11-29 A side shows a digest of its peer's URL, not the URL, so one leaked secret does not give away the other (step 1b).
- 2026-11-29 Choosing entries for a view or a contact is checkboxes in the plain page, not typed ids (step 1b).
- 2026-11-29 Owner lists hold summaries with a self link and no actions; the full item carries the actions (step 4b).
- 2026-11-29 A spec change from a later host that alters what an earlier host does is fixed in that host and tested in the suite in the same commit (step 6, decision 58).
- 2026-11-29 Level 2 settled before writing: one root key per person (linkable, stated); recovery phrase is the root; a host key named by the root signs host-to-host requests; JWS everywhere, no canonical JSON; HPKE X25519/AES-128-GCM. Brief: bearings/steps/07a-spec-keys.md.

## Notes for later
### at public deploy of the Workers host
- Add rate limits (10 §9) and session expiry; neither exists in hosts/ts yet.
- Check that Cloudflare refuses fetches to private addresses (decision 52 rests on its docs, untested).

## Ideas
- Companion mode: a data channel alongside an ordinary phone call, as the first level 4 demo.

## Inbox

## Done
- 2026-12-10 2026-12-10 Pushed steps 16a-16d to GitHub
- 2026-12-10 Step 16d: Refresh check restored (248); notes pages alike and 422 before 409 on all hosts (247)
- 2026-12-10 Step 16c: notes on a contact kept by the owner's host in all three hosts (239-246); suite 388 passed, 5 skipped each
- 2026-12-09 Step 16b: relay credential tests on the Workers host (61 tests); Cloudflare empty-answer bug fixed in all three hosts (238)
- 2026-12-09 Step 16a: call tests for glare, busy, missed, stale, refused, mute, push open; two client bugs fixed (235, 236); vectors 172
- 2026-12-08 Pushed to GitHub (843d700..491e6d3), after stripping the 22 MB Go binary from the 71 unpushed commits
- 2026-11-30 Step 9: level 2 client; vectors 88 passed; flow passes on three host pairs; suite 334 passed, 1 skipped
- 2026-11-30 Step 8c: level 2 on the Go host; suite 332 passed, 1 skipped on all three hosts; level 2 tests pass for every pair with go
- 2026-11-30 Step 8b: level 2 on the Workers host; suite 332 passed, 1 skipped (ts); python:ts level 2 pass
- 21 earlier items in [bearings/done.md](bearings/done.md).
