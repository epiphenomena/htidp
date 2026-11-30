# HTIDP specification

HTIDP is a protocol for sharing contact information between people whose accounts are on
different hosts. This directory specifies it.

## Reading order

| file                                   | what it holds                                                   |
|----------------------------------------|-----------------------------------------------------------------|
| [00-principles.md](00-principles.md)   | How every resource is represented: JSON and HTML at one URL, links, actions, errors, secret URLs, fetch rules, caching. |
| [10-connect.md](10-connect.md)         | Invites, the handshake, sides, `changed`, `end`, `moved`, and the visitor with no host. |
| [11-card.md](11-card.md)               | The card: h-card as JSON, as HTML and as vCard.                 |
| [12-owner.md](12-owner.md)             | The owner interface: what a client says to its own host.        |
| [20-keys.md](20-keys.md)               | Level 2: the root and its recovery phrase, the key set, host keys, signed requests, verifying a contact. |
| [21-vouch.md](21-vouch.md)             | Level 2: an organisation's file on its domain, vouches and their chains, showing them on a side. |
| [22-sign.md](22-sign.md)               | Level 2: documents and statements signed by a device, and the bundle that carries a signed document. |
| [23-seal.md](23-seal.md)               | Level 2: sealing a signed statement for its recipients' devices with HPKE. |
| [30-messages.md](30-messages.md)       | Level 3: the inbox on a side, the policy that governs it, sealed messages, files, retracts and delivery status. |
| [31-contact-form.md](31-contact-form.md) | Level 3: the public form where people not yet connected leave a note, and the owner's requests. |
| [32-delivery.md](32-delivery.md)       | Level 3: Web Push subscriptions, notices, digest times and the event stream. |
| [40-calls.md](40-calls.md)             | Level 4: WebRTC calls set up by sealed `signal` messages, ringing, many devices, glare, companion mode, relay servers and their credentials. |
| [41-data.md](41-data.md)               | Level 4: the data channel of a call, texts and files on it, and `reply`, the answer to a card request. |
| [names.md](names.md)                   | Every link, action, `type`, member and field, one line each.    |
| [decisions.md](decisions.md)           | What was decided while writing this, and why.                   |
| [schemas/](schemas/)                   | A JSON Schema (2020-12) for every resource and every request.   |
| [examples/](examples/)                 | A JSON example of each; HTML examples of the invite, the side, the owner's card, a view, a connection, the connections list, the keys, the vouches and a vouch, and of every level 3 resource but the notice, and of the relay servers (level 4); vCard examples of the side. |
| [vectors/](vectors/README.md)          | Test vectors for 20 to 23, 30, 32, 40 and 41: phrases, key sets, signed requests, safety numbers, sizes, vouch chains, signatures, sealed payloads, sealed messages, inbox answers, Web Push, call signals, replies, relay credentials, data channel frames. |
| [check.py](check.py)                   | Checks every example against its schema, each HTML and vCard example against its JSON twin, and every vector. |

Read 00 first. To build a host, read 10, 11 and 12, then 20 and 21 for level 2, then 30 to 32
for level 3, then 40 for level 4. To build a client, read 12 and 11, then 20 to 23, then 30 to
32, then 40 and 41.

Level 1 is 00 to 12: connect, and show a card. Level 2 is 20 to 23: keys, vouches, signatures
and sealing. Level 3 is 30 to 32: messages, the contact form, push. Level 4 is 40 and 41: calls,
the data channel, replies to card requests. Each level adds resources,
links and actions and changes none of what came before, so a host or client built from the
level 1 files keeps working beside newer ones (20, section 13).

## Conventions

- MUST, MUST NOT, SHOULD, SHOULD NOT and MAY mean what RFC 2119 says, when in capitals.
- A reference such as "10, section 3" or "10 §3" is to a section of the numbered file.
- Alice is on `a.example`. Bob is on `b.example`. Alice invites; Bob accepts.
- Times are UTC and end in `Z`. Sizes are in bytes: 1 KiB is 1,024.
- The text of the numbered files is the specification. The schemas and examples are there to
  help and to be checked; where they disagree with the text, the text is right and the
  disagreement is a bug.
- A schema never forbids unknown members. A reader ignores what it does not know (00, section 8).

## How schemas and examples are named

- A resource's schema is `schemas/<type>.json`: `schemas/invite.json` for `type: "invite"`.
- The body of an action's request is `schemas/<type>_<action>.json`:
  `schemas/invite_connect.json` is what is posted to the `connect` action of an invite. An action
  with no fields has no schema.
- Three schemas are not resources: `links.json` and `actions.json` are the `links` and `actions`
  members of every resource, and `card.json` is the card. `problem.json` is the error body.
- Schemas refer to each other by file name.
- **An example is checked against the schema whose name is the example's file name up to the
  first dot.** `examples/connection.active.json` and `examples/connection.pending.json` are both
  checked against `schemas/connection.json`. What comes between the first dot and the extension
  says which case the example shows.
- An `.html` example has a `.json` example of the same name beside it. The checker reads the page
  by the rules of 00, section 4, checks the result against the same schema, and checks that the
  two say the same thing. Nested resources are compared the same way. A field with options must
  show the resource's current value ticked or selected, and nothing else.
- A `.vcf` example has a `.json` example of the same name beside it. The checker reads the vCard
  strictly (line ends, 75-byte folding, escaping) and compares it, property by property, with
  the vCard that 11, section 7 makes of the JSON example's card. It must not hold any URL from
  the JSON example's links or actions. The files here end lines in LF, not CRLF, because the
  tools that wrote them do; the checker accepts either, not a mix. A host sends CRLF.

## Checking

```sh
uv run --script spec/check.py
```

It fails if an example does not fit its schema, if an example has no schema, if a schema has no
example, if an HTML or vCard example and its JSON twin differ, or if a vector does not hold when
read again from the text of 20 to 23, 30, 32, 40 and 41. It needs only `uv`; its dependencies are named in the script.
The vectors are made by `uv run --script spec/vectors/make.py` (vectors/README.md).
