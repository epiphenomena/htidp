# 22 Signing: documents and statements

This document is level 2, part two, second of three. It lets a person's device sign a document
("I confirm this order") or a short statement ("I approve service order 4471"), and lets anyone
who holds that person's key set check it, offline. It builds on 20 (keys) and 21 (vouches). 23
seals a signed statement for the people it is meant for. Level 3 signs and seals messages the
same way (30).

Nothing here changes what any host does. Signing and checking happen in clients; a signature
travels as a file or, from level 3, inside a message.

## 1. What a signature proves, and what it does not

A signature that checks proves that **a device listed in a key set of this root signed these
exact bytes**, and when that device's clock said it did. With a key set the reader already holds
for a contact, that means "the same one as before signed this" (20, section 1). With a bundled
key set alone, it means only "some root signed this": the reader compares the root with the
contact's, or a safety number with the signer (section 7.2).

It does not prove legal identity, intent or consent in law. It does not prove when, beyond the
signer's clock. A client MUST NOT call it a legal signature.

**A signature is not deniable.** Anyone who has the signed bytes and the key set can show a third
person that the signer's device signed them. That is the point for a document. It is also true
of a statement inside a sealed payload (23): the person it was sealed to can unseal it and show
it to anyone. A client SHOULD make this plain where a person signs.

## 2. Terms

- **Signer.** The person or organisation whose root's key set lists the signing device.
- **Signed document.** A document (any bytes) and a JWS whose payload names its hash (section 4).
- **Statement.** A JWS whose payload is a short text, with no document (section 5).
- **Bundle.** One JSON file that carries a document's signature, the signer's key set, and any
  vouches (section 7).

## 3. What every signed payload holds

Both payloads are JSON objects with these members:

| member   | type        | meaning                                                            |
|----------|-------------|--------------------------------------------------------------------|
| `type`   | string      | `document` or `statement`; at level 3 also `message` (30, section 4.2). A reader that expects one refuses the others. |
| `signer` | kid         | The signer's root kid. The device that signs MUST be listed in a key set of this root. |
| `signed` | time        | When the device signed it, by its own clock.                       |
| `to`     | list of kids | Optional: 1 to 16 root kids it is meant for. Required inside a sealed payload (23). |

`signer` is in the payload, not only implied by the device, so that the bytes signed say whose
they are. A device that two roots both listed could not then sign for one and be read as the
other.

`to` says who the signer meant to read it. It stops one recipient from passing it on as if it
had been meant for someone else (23, section 6). A reader that checks it treats the signer as
always allowed: the signer's own devices read what they sent.

Other members are ignored (00, section 8).

## 4. Documents

### 4.1 What is signed

The document is a sequence of bytes: a PDF, a text file, a photo. Nothing in it is changed or
read. The payload names it by its SHA-256 hash and its size, so the signature covers the exact
bytes, and changing one byte fails `document`.

### 4.2 The payload

The members of section 3, with `type` `document`, and:

| member       | type    | meaning                                                         |
|--------------|---------|-----------------------------------------------------------------|
| `name`       | string  | 1 to 255 code points: the file name the signer gave it.         |
| `media-type` | string  | 1 to 255 ASCII characters, as `text/plain; charset=utf-8`.       |
| `size`       | integer | Its length in bytes, 0 to 2^53 − 1.                             |
| `sha256`     | string  | The SHA-256 of its bytes, base64url: 43 characters.             |
| `statement`  | string  | Optional: 1 to 1,000 code points the signer says about it, as "I confirm this order for Acme Example." |

`name` and `media-type` are what the signer said. A reader shows them, escaped, but trusts only
`sha256` and `size`: a document saved under another name still checks.

Schema: [schemas/document.json](schemas/document.json). Example:
[examples/document.json](examples/document.json).

### 4.3 The JWS

As a key set (20, section 7.2), except for who signs: the header is exactly
`{"alg":"EdDSA","kid":"<device kid>"}`, and the signature is by that device's signing key, over
the ASCII bytes of `header.payload`. The root never signs a document; only devices do.

### 4.4 Size

A signed document or statement is at most 16,382 bytes, the size of a key set, so that either
fits a `json` field of 16,384 bytes as a JSON string. With every member at its cap, every text
in four-byte characters and 16 roots in `to`:

```
| payload   | at the caps  |
|-----------|--------------|
| document  | 8,671 bytes  |
| statement | 14,905 bytes |
```

So the caps always fit, and the limit of 16,382 bytes is the one that binds on anything padded
with members nobody reads. Vector: `size` in [vectors/sign.json](vectors/sign.json), which
`make.py` computes and `check.py` counts again.

## 5. Statements

The members of section 3, with `type` `statement`, and:

| member  | type   | meaning                                                            |
|---------|--------|--------------------------------------------------------------------|
| `text`  | string | 1 to 2,000 code points.                                            |
| `about` | string | Optional: what the statement is about, at most 2,048 characters: an `https://` URL, or `sha256:` and the base64url SHA-256 of a document (43 characters). |

The JWS is made as in section 4.3. A statement with `about` naming a document's hash is how a
second person approves a document someone else signed: Alice's statement "I approve service
order 4471." names the hash of Bob's order.

A statement is what a person signs to be shown later. Level 3 messages are signed the same way
but have a type of their own, `message` (30, section 4.2), so that neither can be passed off as
the other.

Schema: [schemas/statement.json](schemas/statement.json). Example:
[examples/statement.json](examples/statement.json).

## 6. Reading a signed payload

A reader is given the JWS, the kind it expects (`document` or `statement`, or at level 3
`message`), a key set it holds
for the signer, and, for a document, the document's bytes. It checks in this order and refuses
at the first that fails:

| order | reason      | refused when                                                      |
|-------|-------------|-------------------------------------------------------------------|
| 1     | `too-long`  | It is longer than 16,382 bytes.                                   |
| 2     | `form`      | As 20, section 7.3: not three base64url parts, not JSON objects, a member named twice. |
| 3     | `header`    | `alg` is not `EdDSA`, `kid` is not a kid, or there is `crit`.     |
| 4     | `payload`   | `type` is not the kind expected; a member of section 3, 4.2 or 5 (or of 30, section 4.2, for a message) is missing, has the wrong type or breaks its limit; or `to` is absent where it is required (23). |
| 5     | `device`    | The root of the key set held is not `signer`, or the header `kid` is not the kid of a device the key set lists. |
| 6     | `signature` | The signature does not verify with that device's `sign` key.     |
| 7     | `document`  | A document's bytes are not `size` long, or their SHA-256 is not `sha256`. |
| 8     | `to`        | The payload came out of a sealed payload (23) and the reader's root is neither in `to` nor the `signer`. |

The key set held is the one with the highest `seq` the reader has (20, section 8.3). A device
counts only while that key set lists it, so a signature from a device the signer has since
dropped or revoked fails `device`, even when it was made before. A client SHOULD say so: "signed
by Alice's phone, which Alice has since revoked".

A payload that passes shows: the signer, by the name the reader has for that contact; the
device's `name` from the key set; `signed`; and the payload's text, `name` or `statement`,
escaped.

Vectors: [vectors/sign.json](vectors/sign.json) (a document by Bob's phone, a statement by
Alice's new phone), [vectors/sign-refused.json](vectors/sign-refused.json).

## 7. Sending a signed document

### 7.1 The bundle

A signed document travels as two files: the document as it is, and a bundle in JSON. A client
SHOULD name the bundle after the document with `.htidp.json` added, as
`order-4471.txt.htidp.json`.

| member      | type         | meaning                                                         |
|-------------|--------------|-----------------------------------------------------------------|
| `type`      | string       | `signed-document`                                               |
| `signature` | string       | The document JWS of section 4.                                  |
| `keys`      | string       | The signer's key set, a JWS (20, section 7), that lists the signing device. |
| `vouches`   | list of JWSs | Optional: vouches for the signer, as the flat list of 21, section 5.1. At most 24. |

The key set ties the device to the root, so a reader who holds an older key set, or none, can
still find the device. The vouches let the reader see that an organisation stands behind the
signer (21).

Schema: [schemas/signed-document.json](schemas/signed-document.json). Example:
[examples/signed-document.json](examples/signed-document.json): Bob's phone signs Acme's order,
with Acme's vouch for Bob.

### 7.2 Checking a bundle

A reader is given the bundle, the document's bytes, and the key set it holds for the person it
believes sent it, if any:

1. A bundle that is not an object with `type` `signed-document`, a string `signature`, a string
   `keys`, and `vouches` (if present) a list of strings, is refused: `form`.
2. The reader reads `keys` by 20, section 7.3, and refuses the bundle with its reason if it fails.
3. If the reader holds a key set for the expected sender: when its root is not the root of
   `keys`, the bundle is refused, `root`. This bundle is from someone else. Otherwise the reader
   uses whichever of the two has the higher `seq`, and the result is `verified`.
4. If the reader holds none, it uses `keys`, and the result is `root-only`.
5. It reads `signature` by section 6, as a document, with that key set and the bytes.
6. It splits `vouches` into chains by the signer's root kid (21, section 5.1) and checks each by
   21, section 4.3, against the signer. A chain that fails is dropped, and shown as nothing.

A `verified` result says "signed by Bob's phone", under the name the reader already has for Bob.

A `root-only` result proves only "this root". The reader has no connection that says whose
root it is. A client MUST NOT show a name for it from the bundle or the document, and MUST
show the root: its kid, or better a safety number (20, section 10.2) between the reader's root
and the signer's, so the reader can compare it with the signer by phone or in person. A vouch
that passes may still be shown: "acme.example vouches: Support, until 2027-03-01". That is a
claim by the domain, not by the bundle.

Using the higher `seq` lets a bundle carry a key set newer than the one the reader holds, for a
device added since. A client that holds an older key set SHOULD hold the newer one too, as 20,
section 8.3 says for a key set read from a side.

Vectors: the cases `bundle` and `bundle-root-only` of [vectors/sign.json](vectors/sign.json),
and `bundle-other-root` of [vectors/sign-refused.json](vectors/sign-refused.json).

## 8. What a level 1 peer sees

Nothing. Signing and checking happen in clients, and bundles travel as files. No host, link or
field changes.

## 9. Security

**Not deniable.** Said in section 1, and again here because it matters: a signed statement is
evidence against its signer, wherever it goes.

**The device's clock.** `signed` is what the device said. A device with a wrong clock, or a thief
with the device, can sign any date.

**A stolen device.** Until the owner drops it from the key set, a stolen device can sign as the
owner. After, its signatures fail `device` for every reader who holds the newer key set; a
reader who holds only an older one, and gets a bundle with the same older one, will still take
them.

**A revoked device fails old signatures too.** A key set lists devices now; it does not say
when a device stopped being trusted. So a document signed last year by a phone revoked today
fails today. This is the safe reading. A record of what was valid when would need a time source
nobody here has.

**The hash.** SHA-256 of the whole document. Two documents with one hash would let one signature
serve both; none are known.

**Text.** `name`, `media-type`, `statement`, `text` and `about` come from the signer. They MUST
be escaped where they are shown. A client MUST NOT open `about` as a link without showing it
first.

## 10. Test vectors

[vectors/sign.json](vectors/sign.json) holds the inputs, the document's bytes (Acme's service
order), the document signed by Bob's phone and the statement signed by Alice's new phone, each
with its header, payload, signing input, signature, JWS and outcome; the bundle checked with
Bob's key set held (`verified`, with Acme's vouch shown) and with none (`root-only`); and the
size at the caps. [vectors/sign-refused.json](vectors/sign-refused.json) holds six it refuses:
`changed-document`, `revoked-device`, `statement-as-document`, `bad-signature`, `other-signer`
and `bundle-other-root`. Ed25519 is deterministic, so every signature is exact.
