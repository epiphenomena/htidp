---
project: htidp
status: active
priority: 2
goal: Build a protocol and proof of concept for decentralized identity sharing and messaging
home: wally
zmx: w.htidp
waiting_on: []
blocked: []
next: [step 1 level 1 spec, step 2 Python host, step 3 conformance suite]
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
- [ ] 1 Spec: principles, connect, card, owner interface, names, schemas, examples; new README
- [ ] 2 Python host
- [ ] 3 Conformance suite (JSON and HTML), two Python hosts connected
- [ ] 4 Client PWA
- [ ] 5 TypeScript host on Cloudflare Workers, run locally
- [ ] 6 Go host; all nine host pairs connect

### Level 2 keys
- [ ] 7 Spec  - [ ] 8 Hosts and suite  - [ ] 9 Client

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

## Notes for later

## Ideas
- Companion mode: a data channel alongside an ordinary phone call, as the first level 4 demo.

## Inbox

## Done
- 2026-11-29 Started; adopted the existing repository; plan agreed.
