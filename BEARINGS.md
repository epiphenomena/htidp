---
project: htidp
status: active
priority: 2
goal: Build a protocol and proof of concept for decentralized identity sharing and messaging
home: wally
zmx: w.htidp
waiting_on: [answers to the open questions on the proposed plan]
blocked: []
next: [agree the plan, write the level 1 spec, clear out the December 2025 code]
---
## Upkeep
- README / CLAUDE.md: when how to build, run or test changes.
- [bearings/plan.md](bearings/plan.md): keep it matching what was agreed; mark proposals as proposals.

## Tracks
### Plan
- [ ] Needs you: answer the open questions so the plan in [bearings/plan.md](bearings/plan.md) can be fixed
- [ ] Rewrite README.md from the agreed plan (keep the Alice and Bob story)
- [ ] Remove the December 2025 server, client and prompt files (history keeps them)

### Spec
- [ ] Principles, resource model, link relations
- [ ] Level 1: invite, handshake, card, freshness, end, move
- [ ] Owner interface for level 1

### Hosts
- [ ] Conformance suite for level 1 (JSON and HTML)
- [ ] Python host, level 1
- [ ] TypeScript host on Cloudflare Workers, level 1
- [ ] Go host, level 1

### Client
- [ ] PWA for level 1: show and scan QR, contacts, card editor with per-contact sharing

## Open questions
- Order: messages before calls (signaling rides on the inbox)? Proposed yes.
- Specify the owner interface (client to own host), which the old README ruled out of scope? Proposed yes.
- Level 1 authentication by secret per-connection URL, keys optional in the handshake until level 2? Proposed yes.
- Card model: microformats2 h-card (proposed) or JSContact (RFC 9553)?
- First host: Python (proposed), then Workers, then Go?
- Level 2 key loss and recovery: recovery phrase, or re-verify with each contact?

## Decisions
- 2026-11-29 Adopt the existing ~/gh/htidp repository and its GitHub remote; nothing in it is sacred.
- 2026-11-29 Four levels, each backwards compatible: contact sharing; keys, identity and end-to-end encryption; calls and data over WebRTC; messaging with per-contact control.
- 2026-11-29 Every feature reachable as web pages; the same URLs answer JSON by Accept header.
- 2026-11-29 Proof-of-concept hosts in Python, Go and TypeScript (Cloudflare), plus one HTML/JS PWA client that must look good.

## Notes for later

## Ideas
- Companion mode: a data channel alongside an ordinary phone call, as the first level 4 demo.

## Inbox

## Done
- 2026-11-29 Started; adopted the existing repository.
