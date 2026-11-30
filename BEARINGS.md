---
project: htidp
status: active
priority: 2
goal: Build a protocol and proof of concept for decentralized identity sharing and messaging
home: wally
zmx: w.htidp
waiting_on: []
blocked: []
next: [step 9 level 2 client (running), step 10 level 3 messages spec, step 11 level 3 hosts and suite]
---
## Upkeep
- README / CLAUDE.md: when how to build, run or test changes.
- [bearings/plan.md](bearings/plan.md): the agreed outline and the numbered steps. Keep it true.
- `bearings/steps/NN-<name>.md`: write each step's plan before starting it; one subagent per
  step, in order; check its "done when" list yourself before committing.
- Answer design questions from the plan's principles and record them under Decisions; do not
  stop to ask. Stop only for pushes, deploys and credentials.

## Tracks
### Level 1 (steps in [bearings/plan.md](bearings/plan.md))
- [x] 1 Spec: principles, connect, card, owner interface, names, schemas, examples; new README
- [x] 2 Python host
- [x] 3 Conformance suite (JSON and HTML), two Python hosts connected
- [x] 4 Client PWA
- [x] 5 TypeScript host on Cloudflare Workers, run locally
- [x] 6 Go host; all nine host pairs connect
- [x] 1b Spec patch: list fields as checkboxes, peer link as a digest, owner HTML examples
- [x] Python host: owner pages took 27-39 s once an account held a suite's worth of connections; find the slow path and fix it
- [x] 4b Owner lists carry summaries, not whole items (the connections list grew as connections x entries: 4.4 MB at 200 x 100)

### Level 2 keys
- [x] 7a Spec: keys, key set, recovery, verifying, host keys, signed requests
- [x] 7b Spec: delegation, document signatures, sealed payloads
- [x] 8a Python host and level 2 suite
- [x] 8b Workers host
- [x] 8c Go host
- [ ] 9 Client

### Level 3 messages
- [ ] 10 Spec  - [ ] 11 Hosts and suite  - [ ] 12 Client

### Level 4 calls and data
- [ ] 13 Spec  - [ ] 14 Hosts and suite  - [ ] 15 Client

### Yours, when you choose
- [ ] Push to GitHub (nothing pushed since 2025-12-29)
- [ ] Deploy the Workers host and client to a public address
- [ ] Relay (TURN) credentials for calls across networks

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
- 2026-11-30 Step 8c: level 2 on the Go host; suite 332 passed, 1 skipped on all three hosts; level 2 tests pass for every pair with go
- 2026-11-30 Step 8b: level 2 on the Workers host; suite 332 passed, 1 skipped (ts); python:ts level 2 pass
- 2026-11-29 Step 8a: level 2 on the Python host; suite 332 passed, 1 skipped (python); level 2 tests skip on ts and go
- 2026-11-29 Step 7b: vouching, signing, sealing spec (21-23); check.py 183 passed incl. 102 vector checks and RFC 9180 A.1
- 2026-11-29 Step 7a: level 2 keys spec (spec/20-keys.md); check.py 111 passed incl. 45 vector checks; level 1 suite unchanged
- 2026-11-29 Step 6: Go host; suite 291 passed, 1 skipped; all nine host pairs connect
- 2026-11-29 Step 5: TypeScript Workers host; suite 291 passed, 1 skipped; both pairs with python pass
- 2026-11-29 Step 4b: owner lists hold summaries; connections list 1/30 the size; suite 291 passed, 1 skipped
- 2026-11-29 Step 4: client app; flow test passes in a headless browser; owner list 4x faster
- 2026-11-29 Step 3: conformance suite, 287 passed and 1 skipped against python:python (JSON and HTML runs)
- 2026-11-29 Step 2: Python host, 63 tests; two live hosts exchange cards (hosts/python/demo.sh)
- 2026-11-29 Step 1: level 1 spec written; spec/check.py passes (47 examples, 30 schemas)
- 2026-11-29 Started; adopted the existing repository; plan agreed.
