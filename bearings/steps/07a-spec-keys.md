# step 7a: level 2 spec, part one: keys

Write the level 2 key layer into `spec/`: who holds which key, the key set and how it is
published and checked, recovery, verifying a contact, and signed requests between hosts.
Spec, schemas, examples and test vectors only; no host or client code. Step 7b adds
organisation delegation, document signatures and sealed payloads on top of this.

Read first: `spec/` (all), `bearings/plan.md`. Level 1 is fixed: nothing here may change what
a level 1 host or peer must do. Everything new is a member, link or field that level 1 ignores
by must-ignore (00 §8). Add a section to the new document saying exactly what a level 1 peer
sees from a level 2 host and why it breaks nothing.

## Decided (2026-11-29; record each in `spec/decisions.md` from 59, with its why)

1. **Primitives, checked on all four runtimes** (Python `cryptography` 50, Go 1.27, Workers,
   Chrome 159 WebCrypto): Ed25519 for signatures, X25519 for sealing (7b), SHA-256. HPKE for
   7b is DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-128-GCM (WebCrypto has no ChaCha20).
   No new cryptography and no canonical JSON anywhere: everything signed is a JWS (RFC 7515,
   compact, `alg: EdDSA`), and verifiers check the bytes as sent.
2. **One root key per person**, used across all their connections. *Why:* "prove I am who I
   was" needs one identity. Cost, stated in the spec: contacts who compare notes can link the
   connections. Per-connection roots can come later as a separate capability.
3. **The recovery phrase is the root.** 24 words from the BIP39 English wordlist (vendor it as
   `spec/vectors/bip39-english.txt` and give its SHA-256), encoding 256 bits of entropy with
   BIP39's 8-bit checksum. No BIP39 PBKDF2 and no passphrase: the Ed25519 private seed is
   HKDF-SHA256(ikm = entropy, salt = "htidp root key", info = "ed25519", 32 bytes). Give the
   pkcs8 wrapping (fixed prefix `302e020100300506032b657004220420` then the seed) so a browser
   imports it as a non-extractable key. The root private key lives only on devices the owner
   chooses (by default the one that made it) and in the phrase written on paper.
4. **Devices.** Each device makes its own Ed25519 signing key and X25519 sealing key, kept on
   the device (non-extractable in a browser). Keys never live on the host.
5. **The key set** is one JWS signed by the root: `type: key-set`, the root public key, `seq`
   (an integer that only grows), `issued`, `devices` (each `kid`, `name`, `sign`, `seal`,
   `added`), `hosts` (below), `revoked` (kids). Keys as base64url raw bytes; `kid` is
   `sha256:` plus base64url of SHA-256 of the raw public key (as the peer digest is). A peer
   keeps the highest `seq` it has seen per connection and refuses a lower one; the same `seq`
   with different bytes is an alarm the owner is shown. The host serves the key set at a `keys`
   link on each side and on the owner resource; it cannot forge one, only withhold or replay,
   which `seq` catches from the second fetch on.
6. **Who signs requests between hosts: a host key.** `changed`, `end`, `moved` and card
   fetches run on the host, unattended, so the host has its own Ed25519 key per account. The
   root lists it in the key set under `hosts`, each with `kid`, `key`, `may` (`peer-requests`,
   `card`) and `until`. The host signs requests it sends to peers with HTTP Message Signatures
   (RFC 9421: `@method`, `@target-uri`, `content-digest` when there is a body, `created`,
   `keyid`) and signs its card responses. Once both sides of a connection have published key
   sets, a side refuses unsigned `changed`, `end`, `moved` and `forward` with 401. *Why:* it
   closes the level 1 hole where a leaked side URL can end or move a connection (BEARINGS
   2026-11-29), with no user key on the host.
7. **The handshake.** `connect` and `accept` carry the sender's key set JWS in the reserved
   `keys` field (a JSON string; level 1 fixed it as a `json` field of at most 16,384 bytes,
   and a blank string counts as left out, decision 58). The JWS must fit; say how many devices
   that allows.
8. **Verifying a contact.** In person: the invite link carries `#k=<root kid>` in the fragment
   (never sent to a server); a client that scanned it checks the arriving key set's root and
   marks the contact verified in person. Otherwise a safety number both people compare: 60
   digits from SHA-256 over the two root keys in byte order, shown as 12 groups of 5. Specify
   it exactly.
9. **Recovery and revocation.** On a new device, the phrase recreates the root; the client
   publishes a key set with a higher `seq`, the new device added and lost ones revoked. A
   contact sees the change and the client says so (same root: continuity holds). A new root
   is a new identity, shown as such.
10. **Owner interface.** The owner's `keys` resource: GET the current key set and this
    account's host key; `publish` with a `jws` field (the host checks the signature, that the
    root is unchanged and `seq` grows, and that its own host key is listed, else 422). Each
    connection gains `theirs.keys` (the last key set seen, its `seq` and root kid) and
    `verified` (`no`, `safety-number`, `in-person`), set by an owner action `verify`.
11. **Two limits the spec states in its text, not only in decisions.** Level 2 proves that
    keys continue and (7b) that a domain vouches; it does not prove legal identity. And a web
    client gives no protection against the host that serves its script: the client SHOULD be
    served from an origin other than the host that stores sealed content.

## Work

1. `spec/20-keys.md` (the new document; number the sections), additions to `12-owner.md`,
   `10-connect.md` where `keys` is defined, `names.md`, schemas and examples (JSON and HTML
   twins for every new owner resource).
2. `spec/vectors/` with a README. Vectors come from code, never typed by hand: write
   `spec/vectors/make.py` (uv script, `cryptography`) that produces them, and extend
   `spec/check.py` to verify every vector with an independent reading. Cover: phrase to
   entropy to root seed to public key and kid; a bad checksum refused; a key set JWS and its
   verification; a lower `seq` refused; a signed request (RFC 9421) with its signature base;
   the safety number for two fixed roots. Ed25519 is deterministic, so signatures are exact.
3. `uv run --script spec/check.py` passes. The level 1 suite still passes against Python:
   `cd suite && uv run pytest --hosts python` (nothing in level 1 may change).

Touch only `spec/`. Do not commit. Report: files, each decision and spec change, the vector
list, check results with counts, how many devices fit in 16,384 bytes, and what is thin.
