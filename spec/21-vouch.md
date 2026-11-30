# 21 Vouches: organisations and the keys they stand behind

This document is level 2, part two, first of three. It lets an organisation say that a person's
root acts for it, in a role, until a date: "acme.example vouches: Support, until 2027-03-01". It
builds on 20 (keys) and uses its encodings, JWS rules and reason names. 22 (signing) and 23
(sealing) come after it.

Everything here is added to level 1 and to 20 by members, links and resources that a reader
which does not know them ignores (00, section 8). Section 7 says what a level 1 peer sees.

## 1. What a vouch proves, and what it does not

A vouch proves that **whoever controls that domain vouches for a key**. Nothing more. It says
the holder of `acme.example`'s organisation file signed, or let someone sign, a statement that
this root acts for it in this role until this date. It does not say that Acme Example Ltd is a
real company, that the domain is the one the reader had in mind, or that the person behind the
root is who their card says. A look-alike domain vouches as well as the real one. A client
MUST show the domain itself, as the organisation's name, and never a name from a card.

A vouch adds to continuity (20, section 1); it does not replace it. The client checks the chain
against the domain, and the root at the end of the chain against the root of the connection. So
a vouch on Bob's side says "the root that holds this connection is one Acme stands behind".

## 2. Terms

- **Organisation.** An identity like a person: a root, a recovery phrase and a key set (20,
  sections 4 to 7). Its key set is public and anchored to a domain.
- **Organisation file.** A static JSON file the organisation serves at
  `https://<domain>/.well-known/htidp-org` (section 3). It holds the organisation's key set and
  its revoked vouch ids.
- **Vouch.** A JWS by which an issuer root says that a subject root acts for the organisation
  (section 4).
- **Chain.** One to three vouches, the first issued by the organisation's root, each after it
  issued by the subject of the one before.
- **Holder.** The person whose root is the subject of the last vouch of a chain.

## 3. The organisation

### 3.1 The domain

`org` in a vouch, and `domain` in the organisation file, is a host name in lowercase ASCII:
labels of 1 to 63 letters, digits and hyphens, not starting or ending with a hyphen, joined by
dots, at least two labels, at most 253 characters. A name with non-ASCII letters is written in
its `xn--` form. No port, no path, no trailing dot.

The organisation is the domain. Two domains are two organisations, even when one company owns
both.

### 3.2 The organisation file

`GET https://<domain>/.well-known/htidp-org` answers `200` with `application/json`:

| member    | type           | meaning                                                          |
|-----------|----------------|------------------------------------------------------------------|
| `type`    | string         | `org`                                                            |
| `domain`  | string         | The domain, as in section 3.1. It MUST be the domain it was fetched from. |
| `keys`    | string         | The organisation's key set: a JWS read by 20, section 7.3.       |
| `revoked` | list of ids    | 0 to 512 vouch ids that no longer count.                         |

A reader refuses the file, with the one reason `org`, when it is not a JSON object, when `type`
is not `org`, when `domain` is not the domain the chain names, when `keys` fails 20, section 7.3,
or when `revoked` is not a list of at most 512 ids. The organisation's root is the `root` of
`keys`.

The file is a static file. The organisation puts it on its own web site; no htidp host need be
involved. It is not signed apart from the key set inside it: the domain is the anchor, and
whoever can change the file can change the key set too. So `revoked` needs no signature of its
own.

Rules for serving it:

- It is at most 65,536 bytes.
- It answers with `Access-Control-Allow-Origin: *`, so that a web client on another origin can
  read it.
- It SHOULD carry `Cache-Control: max-age` of at most 3600.

Rules for reading it:

- A client fetches it itself, with no cookies or credentials, and follows no redirect: a
  redirect counts as a failed fetch, so the file is always the one the domain itself serves.
- A host that fetches it for any reason does so by 00, section 11, with no redirects.
- A reader MAY cache it for at most an hour, and SHOULD fetch it again before it shows a vouch
  that it last checked more than an hour ago.
- A failed fetch means the chain cannot be checked now. The client shows nothing for it, as if
  it were refused, and MAY try again later.

Schema: [schemas/org.json](schemas/org.json). Example: [examples/org.json](examples/org.json).

### 3.3 The organisation's keys

The organisation's root signs its key set, as anyone's does, and signs the vouches it issues
itself. The key set MAY list devices: the organisation's own devices may sign documents and
statements (22) and open payloads sealed to it (23), as a person's do. It MAY list no hosts; an
organisation that also runs an htidp account lists that host as a person does.

A new organisation root is a new organisation, as a new root is a new person (20, section 8.3).
Every vouch under the old root then fails `org`.

## 4. The vouch

### 4.1 The payload

| member        | type    | meaning                                                         |
|---------------|---------|-----------------------------------------------------------------|
| `type`        | string  | `vouch`                                                         |
| `id`          | id      | 1 to 64 of `A-Z a-z 0-9 _ -`. The issuer SHOULD make it from at least 16 random bytes. It is what `revoked` names. |
| `org`         | string  | The domain (section 3.1).                                       |
| `issuer`      | kid     | The root kid of the issuer: the organisation's root, or the subject of the link before. |
| `subject`     | kid     | The root kid of the subject.                                    |
| `subject-key` | key     | The subject's root public key. Its kid MUST be `subject`.       |
| `role`        | string  | 1 to 80 code points: what the subject is to the organisation, as "Support". |
| `may-vouch`   | boolean | `true` lets the subject issue the next link of a chain.         |
| `issued`      | time    | When it was signed.                                             |
| `until`       | time    | After `issued`, and at most 366 days after it. The vouch counts before `until`, not at it. |

`subject-key` is there so that the next link's signature can be checked without fetching the
subject's key set from anywhere: each link carries the key that checks the one after it.

366 days, not 365, so that "a year from today" is always allowed, leap years included.

Other members are ignored (00, section 8).

Schema: [schemas/vouch.json](schemas/vouch.json). Example: [examples/vouch.json](examples/vouch.json).

### 4.2 The JWS

As a key set (20, section 7.2): compact form; the header exactly
`{"alg":"EdDSA","kid":"<issuer>"}`; the payload compact UTF-8 JSON that nobody re-serialises;
the signature by the issuer's root over the ASCII bytes of `header.payload`.

A vouch is at most **2,048 bytes**. With every member at its longest (`id` 64 characters, `org`
253, `role` 80 four-byte characters, every kid and key at full length) one is 1,449 bytes, so
the limit binds only on a vouch padded with members nobody reads. A chain of 3, as a JSON list
of strings, is then at most 6,154 bytes, inside a `json` field of 8,192 bytes (12, section 10).

### 4.3 Checking a chain

A chain is a list of vouch JWSs, the organisation's end first. A verifier is given the chain,
the time now, and the root kid it expects at the end: the root of the connection, or the signer
of a document (22). It checks in this order and refuses the chain at the first that fails.

| order | reason      | the chain is refused when                                         |
|-------|-------------|-------------------------------------------------------------------|
| 1     | `chain`     | It holds no link or more than 3.                                  |
| 2     | `too-long`  | A link is longer than 2,048 bytes.                                |
| 3     | `form`      | A link is not three base64url parts, or its header or payload is not a JSON object, or names one member twice (20, section 7.3). |
| 4     | `header`    | A link's `alg` is not `EdDSA`, its `kid` is not a kid, or it has `crit`. |
| 5     | `payload`   | A member of section 4.1 is missing, has the wrong type or breaks its limit, `until` included. |
| 6     | `kid`       | A link's header `kid` is not its `issuer`, or the kid of its `subject-key` is not its `subject`. |
| 7     | `chain`     | The links name more than one `org`; a link's `issuer` is not the `subject` of the link before; or a kid appears twice among the first issuer and the subjects. |
| 8     | `org`       | The organisation file of `org` fails section 3.2, or cannot be fetched, or the first link's `issuer` is not the kid of its root. |
| 9     | `signature` | A link's signature does not verify: the first with the organisation's root, each after it with the `subject-key` of the link before. |
| 10    | `may-vouch` | A link other than the last has `may-vouch` other than `true`.     |
| 11    | `time`      | For some link, now is earlier than `issued` less 300 seconds, or not earlier than `until`. |
| 12    | `revoked`   | The `id` of any link is in the organisation file's `revoked`.     |
| 13    | `subject`   | The last link's `subject` is not the root kid the verifier expects. |

Steps 2 to 6 are each done for every link, in order, before step 7. They need nothing but the
chain, so a host can run them without fetching anything (section 5.2). Step 8 and those after
it need the organisation file.

Checking every link means one stolen key cannot lengthen a chain: a link counts only when the
link before it, all the way back to the domain, says its issuer may vouch.

The 300 seconds allow for clocks, as in 20, section 9.2. A vouch that is not yet good and one
that has run out both fail `time`; a client MAY tell them apart for the person reading.

**What a chain that passes shows:**

- the organisation: `org`;
- the role: the `role` of the last link, since that is the holder's;
- the date: the earliest `until` of all the links, since the chain counts only while every link
  does.

A client shows it as `{org} vouches: {role}, until {date}`, where `{date}` is the date part,
`YYYY-MM-DD`, of that earliest `until` in UTC. The chain of 3 in the vectors holds untils of
2027-06-01, 2027-03-31 and 2027-04-15, so it shows "acme.example vouches: Support, until
2027-03-31". A client MAY give the date in the reader's own form and zone; it MUST NOT show a
later date than the one this gives. It MUST escape `role` and `org` where it shows them (10,
section 9).

A client MUST NOT show any part of a chain that fails. It shows nothing for it, as if there
were no vouch, and MAY say "a vouch from acme.example could not be checked".

Vectors: [vectors/vouch.json](vectors/vouch.json) (a chain of 1 and a chain of 3),
[vectors/vouch-refused.json](vectors/vouch-refused.json) (one case for each reason that a
chain's content can cause).

### 4.4 Issuing a vouch

How an organisation hands a vouch to a person is outside this spec. The usual way: the person
sends their root kid and root key (from their own `owner-keys` or their client), someone at the
organisation checks them by a safety number or in person (20, section 10), and the
organisation's client signs a vouch with its root and gives back the JWS. A link issued by a
person with `may-vouch` works the same way with that person's client.

The holder then adds the whole chain, the organisation's end first, to their own host (12,
section 10).

### 4.5 Ending a vouch

- It runs out at `until`. An organisation SHOULD issue vouches for months, not years, and issue
  new ones as needed.
- The organisation puts its `id` in `revoked`. Revoking a link ends every chain that passes
  through it: revoking Carol's vouch for Dana ends Dana's vouch for Bob too.
- The organisation publishes a key set under a new root. Every vouch under the old root ends.
- The holder removes it from their host. It stops being shown, but it still counts for anyone
  who kept a copy until it runs out or is revoked.

`revoked` holds at most 512 ids. An organisation that needs more SHOULD issue shorter vouches,
so that old ids can leave the list once their `until` has passed.

## 5. Showing a vouch

### 5.1 The `vouches` resource on a side

The owner chooses which views show each vouch (12, section 10). A side whose connection's view
shows at least one vouch has a link `vouches` (10, section 4.2). Its target is a resource on the
peer surface:

| member    | type           | meaning                                                        |
|-----------|----------------|----------------------------------------------------------------|
| `type`    | string         | `vouches`                                                      |
| `vouches` | list of JWSs   | The links of every chain shown in this view, one flat list.    |

Links: `self`. Actions: none.

The list holds each chain's links in order, the organisation's end first, and the chains one
after another. A reader splits it into chains by the subject: a chain ends at the link whose
`subject` is the side owner's root kid. A link left over at the end belongs to no chain and is
ignored. This needs no grouping in the JSON and no ids the peer would have to understand.

At most 8 vouches are shown, so the list holds at most 24 links.

- Its URL holds the side's secret and has the headers of a side, as the `keys` resource does
  (20, section 8.1): `private`, `ETag`, `Vary: Accept`, `no-referrer`, `410` when ended, `308`
  when moved.
- A side's `ETag` changes whenever what its `vouches` shows changes. The host posts `changed` to
  the peer.
- The link is there only for a keyed connection's peer to use: a vouch names a root, and a peer
  that holds no key set for the side owner has no root to compare it with. A host MAY show it on
  every side whose view shows a vouch; a client that holds no key set for the side owner MUST
  NOT show the vouch.

Schema: [schemas/vouches.json](schemas/vouches.json). Examples:
[examples/vouches.json](examples/vouches.json) (Bob's side, with a chain of 1 and a chain of 3)
and [examples/vouches.html](examples/vouches.html).

### 5.2 What the host checks, and what the client checks

The host that takes a vouch from its owner checks the shape only: steps 1 to 7 of section 4.3,
and that the last subject is the owner's root kid. It need not fetch the domain. It cannot
make a vouch good, and it cannot forge one, since every link is signed by a root it does not
hold.

A side's URL is secret to the owner's host, and a side sends no CORS header, so the client cannot
read the peer's `vouches` itself. The owner's host reads it for the client: once it holds a key
set for the connection, after any `200` of their side it reads the side's `vouches` link as it
reads `keys` (20, section 8.1), with `If-None-Match`, and with the response signature checked
when the held key set lists a `card` host key (20, section 9.4). It keeps the list only when it is
a list of at most 24 compact JWSs (three base64url parts, the last 86 characters) of at most
2,048 bytes each, and keeps nothing for an empty list, and shows it as `theirs.vouches` on the
owner's connection (12, section 7). It drops the list when their side no longer shows the link.

The client that shows a vouch checks all of section 4.3 itself, the organisation file
included, against the root of the key set it holds for the connection (20, section 8.3). Only
then does it show "acme.example vouches: Support, until 2027-03-01". The host's word is never
enough. A client SHOULD show it next to the contact's name, apart from anything the card says,
so that a reader cannot take a card's `org` for a checked one.

## 6. Where vouches go next

22 bundles vouches with a signed document, so that a document signed by Bob's phone can show
"acme.example vouches: Support" to someone who holds no connection with Bob. The chain is
checked in the same way, against the document's signer.

## 7. What a level 1 peer sees

| a level 2 host                             | a level 1 peer                                          |
|--------------------------------------------|---------------------------------------------------------|
| shows a `vouches` link on a side           | ignores a link it does not know (00, section 8).        |
| serves a `vouches` resource                | never fetches it.                                       |
| changes a side's `ETag` when its vouches change | fetches the side again, and finds the same card.   |

A level 1 owner client never sees the vouches link on the owner, and never adds a vouch.

## 8. Security

**A domain is only a domain.** A vouch is worth what the domain is worth to the reader. A client
MUST show the domain as it is, in its ASCII form or as the browser would show it, and SHOULD
warn when a domain mixes scripts. It MUST NOT show the organisation's name from a card, an `org`
property or the key set's device names in place of the domain.

**Whoever controls the domain controls the vouches.** Whoever can change the file at
`/.well-known/htidp-org` can name a new root and issue any vouch. An organisation SHOULD guard
that path as it guards its sign-in pages. Someone who takes the domain for an hour can issue
vouches that last a year; the remedy is to publish a new root, which ends them all.

**A stolen link with `may-vouch`.** Whoever holds Carol's root can vouch for anyone, as Carol,
until Carol's vouch runs out or is revoked. Organisations SHOULD give `may-vouch` sparingly and
for short terms.

**What the host can do.** It can withhold a vouch, show it in the wrong view, or show an old
one. It cannot show a vouch for its owner that the organisation did not issue, and it cannot
show one owner's vouch on another owner's side, since the client checks the subject against the
connection's root.

**Privacy.** A vouch says where someone works. The owner chooses the views that show it. The
organisation file says nothing about who holds vouches; `revoked` lists only ids. A client's
fetch of the organisation file tells the domain that someone is checking one of its vouches, and
from where. A client MAY fetch it through a host to hide that, at the cost of trusting the host
not to change it.

**Text.** `role` comes from the organisation and is read by other people's clients. It MUST be
escaped where it is shown.

## 9. Test vectors

[vectors/vouch.json](vectors/vouch.json) holds the inputs, the roots of Acme, Carol, Dana and
Erin (as well as Alice and Bob from 20), three organisation files (`acme`, `acme-revoked`,
`other`), a chain of 1 (Acme for Bob) and a chain of 3 (Acme for Carol, Carol for Dana, Dana for
Bob), each with the time and expected root and what it shows, and the size of a vouch at the
caps. [vectors/vouch-refused.json](vectors/vouch-refused.json) holds thirteen chains a verifier
refuses, each with the reason of section 4.3. Every signature is exact. See
[vectors/README.md](vectors/README.md).
