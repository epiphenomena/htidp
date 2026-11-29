# HTIDP: HyperText ID Protocol

A protocol for sharing contact information between people on different hosts, and keeping it up
to date.

## Goals

The goal of HTIDP is to make it easy for Alice, Bob and Org to give each other access to
up-to-date contact information, such that each party controls what contact information they
share with whom, and can keep it updated. Alice, Bob and Org are the example parties: people,
companies, organizations or groups.

Bob should not need to type Alice's phone number into his phone and then text her to make sure
that he has her number correct. She should not need to remember to open that text and associate
Bob's name with the nameless number that just texted her. Alice should never have to repeatedly
spell her email address to someone claiming to represent Org over the phone. Bob should not need
to send every person he has a record of contacting an email saying that he has a new email
address.

It is assumed that there are many hosts, run by different people, and that a person may have
accounts on more than one.

The basic story:

- Alice and Bob decide to share contact information.
- Alice asks her host for an invite, through the client on her phone or computer.
- Alice gives the invite to Bob: a QR code he scans, or a link she sends him.
- Bob gives the invite to his own host, through his client, and picks what Alice may see.
- The two hosts connect. Each now holds a URL at which it can read the other person's current
  card.
- When Alice changes her phone number, Bob's host reads the new one. Bob does nothing.
- If Bob has no host, the invite is still a web page: he sees Alice's card, can save it to his
  phone, and can leave his own details for her.

The protocol is always backwards compatible. Nothing is versioned: neither the URLs nor the
data. A host's responses say what it can do and where to GET or POST to do it, and a client
ignores what it does not understand.

## Levels

A level is a named bundle of capabilities. Each builds on the one before and changes none of it.

1. **Connect and card.** Invites, the handshake between two hosts, a card (h-card) that each
   person shows each connection, freshness, ending a connection, moving to another host, and the
   visitor who has no host. Every part works as plain web pages and as JSON at the same URLs.
2. **Keys.** Each person has keys that live on their devices, not on the host. Connections can
   be verified, requests between hosts signed, documents signed, payloads sealed.
3. **Messages.** An inbox per connection, with the owner deciding who may send what and how
   loudly it arrives. Encrypted when both sides have keys.
4. **Calls and data.** Audio, video and data channels, set up through the inbox and tied to the
   keys. "Send me your shipping address" becomes a form the other person approves.

## What level 1 does not do

- **A shared phone number cannot be taken back.** Ending a connection stops the other person
  reading your card from then on. What they already read, they have.
- **The URL is the only lock.** Each side of a connection is a long random URL. Whoever holds
  it can read the card behind it. There are no keys until level 2.
- **Your host sees your card.** So does the host of everyone you share it with.
- **Nothing is pushed to your devices.** A client asks its host what is new.

## Repository layout

| path          | what                                                                    | state        |
|---------------|-------------------------------------------------------------------------|--------------|
| `spec/`       | The specification: prose, JSON Schemas, examples, and a checker.        | level 1 written |
| `suite/`      | A black-box conformance suite to point at any host.                     | to come      |
| `hosts/`      | Hosts in Python, TypeScript (Cloudflare Workers) and Go.                | to come      |
| `client/`     | One web client that works with any host.                                | to come      |

Start with [spec/README.md](spec/README.md).

To check that every example in the specification fits its schema:

```sh
uv run --script spec/check.py
```

## Status

The level 1 specification is written. Nothing runs yet. The earlier Go server and JavaScript
client were removed; they are in the history at `843d700`.
