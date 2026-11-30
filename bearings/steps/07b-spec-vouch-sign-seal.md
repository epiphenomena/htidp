# step 7b: level 2 spec, part two: vouching, signed documents, sealed payloads

Finish the level 2 spec on top of 7a (`spec/20-keys.md`). Spec, schemas, examples and test
vectors only; no host or client code. This is the part the user named: "proving that I am who
I claim to be and that the company rep on the other end is authorized", signing documents,
proving a message was authorized, and end-to-end encryption used by levels 3 and 4.

Read first: `spec/` (all; 20-keys.md closely), `bearings/plan.md`. Same rules as 7a: level 1
is untouched, everything new is ignorable by must-ignore, JWS everywhere, no canonical JSON,
vectors from code. Decisions continue from 93 in `spec/decisions.md`.

## Decided (2026-11-29; record each with its why)

1. **An organisation is an identity like a person**, with its own root and key set, but its
   key set is public and anchored to a domain: served at
   `https://<domain>/.well-known/htidp-org` (a static file the organisation puts on its own
   site; a host need not be involved). What level 2 proves is that whoever controls that
   domain vouches for a key, and the spec says so in those words.
2. **A vouch** (delegation) is a JWS signed by the organisation's root or by a key the root
   vouched for with `may-vouch`: issuer kid, subject root kid (the representative's root),
   `org` (the domain), `role` (text, at most 80 code points), `id`, `issued`, `until` (at most
   one year after `issued`), and `may-vouch` (boolean). A chain is at most 3 vouches from the
   root. The organisation file lists revoked vouch `id`s. A verifier checks every link, every
   `until`, the revocation list, and that the subject root is the root of the connection.
3. **Showing a vouch.** A person's host serves the vouches the owner chooses at a `vouches`
   link on a side, shown per view the way card entries are (so a representative shows their
   employer to customers, not to friends). The owner interface gains adding, removing and
   choosing views for a vouch; the host checks the JWS shape but need not fetch the domain.
   The client shows "acme.example vouches: Support, until 2027-03-01" only after it has
   checked the chain against the domain itself.
4. **A signed document** is a JWS signed by a device key, payload: `type`,
   `sha256` of the document's bytes, `name`, `media-type`, `size`, `signed` (time), and an
   optional `statement` (text such as "I approve"). Bundled for sending as one JSON file,
   `type: signed-document`, with the signature JWS, the signer's key set JWS (which ties the
   device to the root), and any vouches that apply. Verification works offline against a key
   set the verifier already holds for that contact; a bundled key set alone proves only "this
   root", and the spec says to compare against the contact's root or safety number.
5. **An authorised statement** (the message case) is the same JWS with no document: `type:
   statement`, `text`, `signed`, and optionally `about` (a URL or hash). Level 3 messages will
   carry these.
6. **Sealed payloads.** HPKE base mode (RFC 9180): DHKEM(X25519, HKDF-SHA256), HKDF-SHA256,
   AES-128-GCM, `info` = "htidp sealed". One random content key per payload, the content
   encrypted with AES-128-GCM under it, and the content key sealed once per recipient device's
   `seal` key (and once per device of the sender, so their own devices can read it). The
   plaintext inside is a JWS signed by the sender's device key, so the recipient knows who
   sealed it (sign, then seal). Say plainly that this signature can be shown to others: it is
   not deniable. A sealed payload's JSON: `type: sealed`, `to` (list of `kid`, `enc`, `key`),
   `iv`, `ct`, with the fixed header bytes as AES-GCM associated data.
7. **Vectors for HPKE are "open this", not "seal gives exactly this"**: WebCrypto and some
   libraries cannot fix the ephemeral key. make.py seals with a fixed recipient key; check.py
   opens with its own HPKE built from X25519, HKDF and AES-GCM primitives (not the library's
   HPKE), so the two readings are independent. Signature vectors are exact.

## Work

1. `spec/21-vouch.md`, `spec/22-sign.md`, `spec/23-seal.md` (or one document per idea, as
   you judge; number the sections), additions to `12-owner.md`, `names.md`, schemas and
   examples (JSON and HTML twins for every new owner resource; the org file has a JSON
   example only).
2. Vectors: a vouch chain of 1 and of 3, and each refusal (expired, revoked, too long, wrong
   subject, issuer without `may-vouch`, wrong domain); a signed document and a statement,
   with a refused one each; a sealed payload to two devices that each open, and refused ones
   (wrong key, changed header, changed ciphertext). check.py verifies all.
3. `uv run --script spec/check.py` passes; the level 1 suite still passes against Python.
4. Update 20 §1's "what level 2 proves" if 7b sharpens it, and the README's map of documents.

Touch only `spec/`. Do not commit. Report: files, each decision and spec change, the vector
list, check results with counts, and what is thin.
