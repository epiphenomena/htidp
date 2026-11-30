# 23 Sealing: payloads only their recipients can read

This document is level 2, part two, last of three. It seals a signed statement (22) so that
only the devices of the people it is meant for, and the sender's own devices, can read it. The
host that stores or carries it cannot. Levels 3 and 4 use it for messages and call setup; this
document says how to seal and open one, and nothing about where it travels.

## 1. What sealing gives, and what it does not

A sealed payload gives:

- **Secrecy.** Only a device whose `seal` key it was sealed to can read it. Hosts, and anyone
  else who sees it on the way, see its size, the kids of the devices it was sealed to, and
  nothing more.
- **Integrity.** A change to any byte of the content, or to `head`, makes it fail to open.
- **Who sent it.** The plaintext is a statement, or at level 3 a message (30), signed by the
  sender's device (22), so the recipient knows which root sealed it. Sign, then seal.
- **Who it was for.** The statement's `to` names the recipients' roots, so a recipient cannot
  seal it again to someone else and pass it off as meant for them (section 6, reason `to`).

It does not give:

- **Deniability.** The signature inside can be shown to anyone. A recipient who opens it holds a
  statement that any third person can check came from the sender's device. Sealing hides the
  statement on the way; it does not make it deniable once it arrives.
- **Forward secrecy.** Whoever later takes a recipient device's `seal` private key can open
  every payload sealed to it before. Level 3 does not add it (30, section 1).
- **Hiding who talks to whom.** The kids in `to` are device kids anyone can look up in a key set
  they hold.

## 2. Terms

- **Content key.** 16 random bytes, made for one payload and used once.
- **Wrap.** The content key sealed by HPKE to one device's `seal` key: `enc` and `key` in an
  entry of `to`.
- **Head.** The fixed text `X25519-HKDF-SHA256-AES-128-GCM`, which names the algorithms and is
  the associated data of the content.

## 3. Primitives

| use              | primitive                                                                 |
|------------------|---------------------------------------------------------------------------|
| the wrap         | HPKE (RFC 9180) base mode, single shot: DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-128-GCM. `info` is the ASCII bytes of `htidp sealed`; `aad` is empty. |
| the content      | AES-128-GCM with the content key, a 12-byte `iv`, and the ASCII bytes of `head` as associated data. The tag is 16 bytes, at the end of `ct`. |

The suite of the wrap is RFC 9180's KEM `0x0020`, KDF `0x0001`, AEAD `0x0001`: the suite of its
test vector A.1. Single shot means the wrap uses sequence number 0 and is the only message under
its context.

WebCrypto has X25519, HKDF, HMAC and AES-GCM but no HPKE. A web client builds the wrap from
them by RFC 9180, sections 4, 5.1 and 7.1, as `check.py` does in Python; RFC 9180's vector A.1
checks it.

The content is under its own key, not inside the wrap, so that a payload for many devices holds
the content once and a wrap of 64 bytes for each.

## 4. The sealed payload

A sealed payload is a JSON object:

| member | type            | meaning                                                          |
|--------|-----------------|------------------------------------------------------------------|
| `type` | string          | `sealed`                                                         |
| `head` | string          | `X25519-HKDF-SHA256-AES-128-GCM`, exactly.                       |
| `to`   | list of objects | 1 to 64 wraps, below. No two with one `kid`.                     |
| `iv`   | string          | 12 bytes, base64url: 16 characters.                              |
| `ct`   | string          | The content's ciphertext and its 16-byte tag, base64url.         |

A wrap:

| member | type   | meaning                                                                 |
|--------|--------|-------------------------------------------------------------------------|
| `kid`  | kid    | The device's kid: the kid of its `sign` key, as the key set lists it (20, section 7.1). |
| `enc`  | string | HPKE's encapsulated key: 32 bytes, base64url.                           |
| `key`  | string | The content key sealed by HPKE: 16 bytes and a 16-byte tag, so 32 bytes, base64url. |

The device is named by its signing kid, which every reader of the key set already knows, not by
a kid of its `seal` key, which nothing else uses.

`head` is not a choice of algorithm. It names the one set this spec defines, and a reader
refuses any other (`head`). A later spec that needs other algorithms will name a new head, and
a reader that does not know it refuses it rather than guess. Because `head` is the associated
data of the content, a payload whose `head` was changed fails to open even at a reader that
skipped the check.

Other members are ignored (00, section 8).

Schema: [schemas/sealed.json](schemas/sealed.json). Example:
[examples/sealed.json](examples/sealed.json): Bob's statement to Alice, sealed to her laptop, her
new phone and Bob's own phone.

## 5. Sealing

The sender's client, on one of its devices:

1. Signs a statement (22, section 5) with that device's key. `to` MUST be present and name the
   root kid of every recipient.
2. Makes a content key of 16 bytes and an `iv` of 12 bytes from the platform's secure random
   source.
3. Encrypts the ASCII bytes of the statement's JWS with AES-128-GCM, under the content key and
   `iv`, with the ASCII bytes of `head` as associated data: `ct`.
4. For each device of each recipient, from the key set it holds for that recipient (20, section
   8.3), and for each device of its own current key set: seals the content key with HPKE to that
   device's `seal` key, with `info` `htidp sealed` and empty `aad`, and adds the wrap `{kid, enc,
   key}`. Each wrap has its own ephemeral key, which HPKE makes from fresh randomness.
5. Forgets the content key.

A sender MUST NOT seal to a recipient it holds no key set for: there is no `seal` key to use.
The sender's own devices are in `to` so that they can read what was sent; the sender's root is
the signer, so the check of reason `to` lets them.

The order of wraps in `to` means nothing. A sender MAY shuffle it.

## 6. Opening

A device is given the payload, its own kid and `seal` private key, its owner's root kid, and the
key set it holds for the sender. It checks in this order and refuses at the first that fails:

| order | reason       | refused when                                                      |
|-------|--------------|-------------------------------------------------------------------|
| 1     | `form`       | It is not an object with `type` `sealed` and a string `head`; `to` is not a list of 1 to 64 objects each with a kid, an `enc` and a `key` of 32 bytes; a kid is in `to` twice; `iv` is not 12 bytes or `ct` is shorter than 16; or a value is not strict base64url. |
| 2     | `head`       | `head` is not `X25519-HKDF-SHA256-AES-128-GCM`.                   |
| 3     | `not-for-me` | No wrap has this device's kid.                                    |
| 4     | `open`       | HPKE fails to open the wrap with this device's `seal` key, or what it opens is not 16 bytes. |
| 5     | `content`    | AES-128-GCM fails to open `ct` with the content key, `iv`, and `head` as associated data. |
| 6     | `form`       | The plaintext is not ASCII.                                       |
| 7–14  | as 22, section 6 | The plaintext is read as a statement by 22, section 6, with the sender's key set and with this owner's root as the opener: so `to` is required, and a root neither in `to` nor the signer fails `to`. At level 3 the plaintext may instead be a message, read as one (30, section 6). |

A device whose key set entry was dropped can still open what was sealed to it before, as long as
it keeps its private key. A client SHOULD delete a device's keys when the device is removed.

What opens shows as a signed statement does (22, section 6): the sender, the device, `signed`,
and `text`, escaped. A message shows as 30, section 6 says.

## 7. Size

At this level a sealed payload has no cap of its own. It is the statement inside, at most 16,382
bytes, plus 16 bytes of tag, in base64url, and 165 bytes of compact JSON for each wrap. Level 3
caps a sealed message at 32 wraps, and a sealed message at those caps is 27,240 bytes (30,
section 7).

## 8. Test vectors

HPKE seals with a random ephemeral key, and WebCrypto and most libraries cannot be told which.
So the vectors for sealing are **"open this"**, not "seal gives exactly this".

- [vectors/seal.json](vectors/seal.json) holds the head and `info`; RFC 9180's vector A.1, which
  any implementation of the wrap must reproduce exactly; the inputs, with the content key, `iv`
  and each ephemeral key fixed so that a reader can see every step; the plaintext; the sealed
  payload; and three devices that open it: Alice's laptop, Alice's new phone, and Bob's phone,
  which sealed it. Each gives what it shows.
- [vectors/seal-refused.json](vectors/seal-refused.json) holds six that are refused:
  `wrong-key` (`open`), `changed-head` (`head`; and `content` at a reader that skips the check),
  `changed-ct` (`content`), `not-for-me`, `forwarded` (Alice seals Bob's statement again to Carol:
  it opens and the signature is good, but Carol is not in `to`), and `broken-inside`
  (`signature`).

`make.py` seals with an HPKE of its own, so that it can fix the ephemeral key, checks it against
A.1, and opens every wrap again with the HPKE of the `cryptography` library. `check.py` opens
with another HPKE, built from X25519, HMAC-SHA256 and AES-128-GCM, and checks that against A.1
before it trusts it. The two share no code. The signature inside is Ed25519, so it is
exact. A real sealer MUST use fresh randomness for the content key, the `iv` and every
ephemeral key; the fixed ones in the vectors are public.

## 9. What a level 1 peer sees

Nothing. Sealing happens in clients, and level 2 carries sealed payloads nowhere. Levels 3 and 4
say where they travel: level 3 in an inbox post (30, section 5), which only a level 3 host
sends, and only to a side that shows an inbox (30, section 10).

## 10. Security

**The host.** It stores and carries sealed payloads and cannot open them. It serves the web
client, though, and a web client from the same host could be made to give up the keys (20,
section 1). That is why a client SHOULD be served from another origin than the host that stores
sealed content.

**A recipient's key set.** The sender seals to the devices in the key set it holds. A host that
serves an old key set can keep a new device out; it cannot add a device of its own, since only
the root signs key sets. A sender that has verified the recipient (20, section 10) knows the
root is right.

**Reusing the content key or `iv`.** Each payload has its own content key, so an `iv` repeated
across payloads does no harm. A sender MUST NOT encrypt two contents under one content key.

**Size and timing.** `ct` gives away the length of the statement. Level 3 does not pad either
(30, section 1); a later level may.

**Not deniable.** Section 1. A person who wants to say something they can later deny should not
sign it, and level 2 has no way to seal without signing.
