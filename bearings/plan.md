# plan: htidp

Agreed 2026-11-29. The spec in `spec/` is the detail; this is the outline.

## Principles

- An identity is an HTTPS URL on a host. A connection is a pair of URLs: mine for you, yours for me.
- One resource, two representations. `Accept: text/html` gives a page with links and forms;
  `Accept: application/json` gives the same data, links and actions. The test suite checks they agree.
- Nothing is versioned. A level is a named bundle of capabilities. A host shows a capability
  by showing its link or form; a peer that sees no link cannot use it. Unknown fields, links
  and message types are ignored.
- Permission is hypermedia. What I let you do is what my resource for you offers you.
- Hosts are trusted with what they serve (the card). From level 2 they are not trusted with
  message or call content.
- No new cryptography: Ed25519, X25519, HPKE (RFC 9180), JWS, HTTP Message Signatures (RFC 9421).

## Levels

### 1 Connect and card
- Invite: a short-lived, limited-use URL, shown as a QR code or link.
- Handshake: scan, request, each side approves, each side gets a secret URL for the other.
- Card: h-card in HTML, microformats2 JSON as its JSON form. Each connection gets a view of it.
- Freshness: ETag and Cache-Control; optional "changed" ping with no data in it.
- End: either side ends it; the other gets 410 Gone.
- Move: a host can tell peers the identity has a new URL.
- No-host visitor: the invite page shows the shared card, offers a vCard download, and a form
  to leave their own details (a one-sided connection).

### 2 Keys
- Handshake carries public keys in an optional field (level 1 hosts ignore it).
- User root key signs device keys. Keys live on devices, never on the host.
- Lost devices: a recovery phrase, written down when the root key is made.
- Requests between hosts signed (RFC 9421) once a connection has keys.
- Verified at birth when connected in person; safety number to compare otherwise.
- Organization delegation: org key signs "this key acts as <role> until <time>"; chains checked.
- Sign and verify documents (detached JWS over a hash).
- Sealed payloads: encrypt to a contact's device keys (HPKE). Used by levels 3 and 4.

### 3 Messages
- Inbox per connection: POST a message. Plain text is the floor.
- Per-contact policy: may message, which content types, and urgency (interrupt, digest, hold).
- Public contact form: opt-in inbox for strangers, plain text only, rate limited.
- Encrypted when both sides have keys.
- Delivery to the owner's devices: Web Push, and a stream while the app is open.

### 4 Calls and data
- Signaling is a message type: offer, answer, candidates, hang-up through the inbox at "interrupt".
- DTLS fingerprints signed with level 2 keys, so the call is tied to the identity.
- Audio, video, data channel. Host supplies TURN credentials.
- Data channel requests: "send me your shipping address" as a form the other side approves,
  filled from their card.
- Companion mode: data channel alone, alongside an ordinary phone call.

## How it is defined

- `spec/`: one Markdown document per capability, MUST/SHOULD wording, with JSON Schema for
  every body and a list of link relations.
- `spec/vectors/`: test vectors for signatures and sealed payloads.
- `suite/`: one black-box conformance suite (Python, pytest, httpx) pointed at any host's URL.
  Runs each test through JSON and through the HTML forms. Includes an interop run of every
  pair of hosts.
- Two surfaces, both specified: the peer protocol (host to host, visitor to host) and the
  owner interface (my client to my host). The owner interface is what lets one client and one
  suite work with three hosts.

## How it is built

- `hosts/python`, `hosts/ts` (Cloudflare Workers), `hosts/go`. Python first, then TypeScript,
  then Go. Each level is finished on one host and the suite before the next host starts it.
- `client/`: the PWA. No framework, no build step. Talks JSON to the owner interface of any host.

## Steps

One subagent per step, in order (the user, 2026-11-29). Each step has its own plan in
`bearings/steps/NN-<name>.md`, written just before it starts, and ends with a commit. Design
questions that come up are answered from the principles above and recorded in BEARINGS.md
under Decisions, not asked. A step is done when its "done when" list holds, checked by me,
not by the subagent's word.

Level 1
1. Spec: principles, connect, card, owner interface, names, schemas, examples. New README.
2. Python host: peer and owner surfaces, HTML and JSON, SQLite, its own unit tests.
3. Conformance suite: black-box, every test through JSON and through HTML forms; two Python
   hosts connected to each other. Fix the host and the spec where they disagree.
4. Client: the PWA for level 1 against the Python host. Design pass, then screenshots checked.
5. TypeScript host on Cloudflare Workers (run locally with wrangler); passes the suite;
   connects with the Python host both ways.
6. Go host; passes the suite; all nine host pairs connect.

Level 2
7. Spec, in two parts (split 2026-11-29 so each is checked on its own):
   7a. keys, device keys, the key set, recovery phrase, verifying a contact, host keys and
       signed requests; test vectors.
   7b. organisation delegation, document signatures, sealed payloads; test vectors.
8. Hosts (all three) and suite: key fields, signed requests, delegation chains. Split by host
   (2026-11-29): 8a Python and the level 2 suite, 8b Workers, 8c Go.
9. Client: key creation and recovery, verification screen, sign and verify, organization
   badge.

Level 3
10. Spec: inbox, policy, public contact form, delivery to devices.
11. Hosts and suite. 12. Client: conversations, per-contact controls, notifications.

Level 4
13. Spec: call setup messages, signed fingerprints, relay credentials, data-channel requests.
14. Hosts and suite. 15. Client: calls, video, companion mode, the "send your address" form.

Needs the user, whenever they choose: push to GitHub; deploy the Workers host and client to
a public address; relay (TURN) credentials for calls across networks.
