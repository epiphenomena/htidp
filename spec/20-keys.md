# 20 Keys: the key set, recovery, verifying, host keys and signed requests

This document is level 2, part one. It gives each person a root key that their recovery phrase
can make again, a signed list of their devices and hosts (the **key set**), a way for two people
to check that they hold each other's real key, and signatures on the requests that hosts send
each other. Part two builds on it: vouches (21), signed documents and statements (22), and
sealed payloads (23).

Everything here is added to level 1 by members, links, fields and headers that a level 1 reader
ignores (00, section 8). Nothing changes what a level 1 host or peer must do. Section 13 says
exactly what a level 1 peer sees.

## 1. What level 2 proves, and what it does not

Level 2 proves **continuity**: the person who holds this connection today holds the same root
key as the person who made it. Part two adds that **whoever controls a domain vouches for a
key** (21), and that a device listed under a root signed given bytes (22). None of it proves
legal identity. A key says "the same one as before", never "this is Alice Example of Springfield".
Clients MUST NOT show a verified contact as proof of who someone is in law.

A web client gives **no protection against the host that serves its script**. A host that serves
the client can serve script that reads the phrase or signs with the root. A client SHOULD
therefore be served from an origin other than the host that stores the owner's data, and from
part two on, other than the host that stores sealed content (23). The client in this repository is
served from its own origin for this reason.

One root key per person is used across all their connections. That is what lets a contact see
"the same one as before". It has a cost: contacts who compare notes can tell that two connections
belong to one person, since both show the same root. A root per connection would hide that, and
may come later as a separate feature.

## 2. Terms

- **Root.** A person's Ed25519 key pair. The recovery phrase makes it. It signs only key sets and
  vouches (21).
- **Recovery phrase.** 24 words that encode the root (section 4).
- **Device key.** A key pair made on one device and kept there: one Ed25519 key for signing and
  one X25519 key for sealing (23).
- **Host key.** An Ed25519 key pair that a host holds for one account, and that the root names in
  the key set. It signs what the host sends to peers.
- **Key set.** A JWS signed by the root that lists the device keys and host keys (section 7).
- **kid.** The name of a public key: `sha256:` followed by the SHA-256 hash of the raw public key,
  in base64url with no padding: 50 characters in all. It is written the way the peer digest is
  (10, section 4.2).
- **Keyed.** A connection is keyed, on one host, once that host holds a key set from the peer
  for it.

## 3. Primitives and encodings

| use                    | primitive                                                            |
|------------------------|----------------------------------------------------------------------|
| signatures             | Ed25519 (RFC 8032), as JWS `alg: EdDSA` (RFC 8037)                   |
| sealing (23)           | HPKE (RFC 9180): DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-128-GCM |
| hashes                 | SHA-256                                                              |
| derivation of the root | HKDF-SHA256 (RFC 5869)                                               |

These run on every runtime the hosts and client use: Python `cryptography`, Go, Cloudflare
Workers and browser WebCrypto. WebCrypto has no ChaCha20, which is why sealing uses AES-GCM.

Rules:

1. **No canonical JSON.** Whatever is signed travels as the bytes that were signed. Everything
   signed here is either a JWS (RFC 7515, compact serialisation) or an HTTP request or response
   signed by RFC 9421. A verifier checks the bytes it received, and never re-serialises JSON to
   check a signature.
2. **Keys** are their raw bytes, 32 for each kind, in base64url with no padding: 43 characters.
3. **base64url** here (RFC 4648, section 5) has no padding and no other characters, and is
   strict: decoding a text and encoding the bytes again gives the same text. A reader refuses a
   text that fails this.
4. **base64**, standard and padded, is used only where RFC 9421 and RFC 9530 call for it: the
   values of `Signature` and `Content-Digest`.
5. Times are `time` values (00, section 13).

## 4. The root and the recovery phrase

The recovery phrase **is** the root. Whoever has the words has the identity.

**Making a root.** A client makes 32 random bytes of entropy (256 bits) with the platform's secure
random source, shows the phrase made from them, and asks the owner to write it on paper.

**Entropy to phrase.** As BIP39 does for 24 words:

1. The checksum is the first byte of SHA-256 of the entropy.
2. Append it to the entropy: 264 bits.
3. Cut them into 24 groups of 11 bits, high bit first. Each group is an index from 0 to 2047.
4. Each index names a word of the BIP39 English list, which is vendored as
   [vectors/bip39-english.txt](vectors/bip39-english.txt): 2,048 lines, one word on each, in
   order, the first `abandon` and the last `zoo`. Its SHA-256 is
   `2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda`.
5. Join the words with one space.

**Phrase to entropy.** A reader:

1. lowercases the phrase and splits it on white space;
2. needs exactly 24 words, else refuses it (`count`);
3. finds each word in the list, else refuses it (`word`); a reader MAY take a word that matches
   the first 4 letters of exactly one word of the list, since BIP39 words are unique in their
   first 4 letters;
4. rebuilds the 264 bits, takes the first 256 as the entropy and the last 8 as the checksum, and
   refuses the phrase (`checksum`) when the checksum is not the first byte of SHA-256 of the
   entropy.

A 12-word BIP39 phrase is refused: a phrase here is 24 words.

**Entropy to root.** BIP39's PBKDF2 step and its passphrase are not used. The Ed25519 private
seed is:

```
seed = HKDF-SHA256(ikm = entropy, salt = "htidp root key", info = "ed25519", length = 32)
```

with salt and info as their ASCII bytes. The public key is the Ed25519 public key of that seed,
and the root kid is the kid of the public key.

**Importing the seed.** WebCrypto imports an Ed25519 private key as PKCS #8, not as a raw seed.
The PKCS #8 form of a seed is the 16 bytes `302e020100300506032b657004220420` followed by the 32
bytes of the seed. A browser client imports it with `extractable: false`, so that no script can
read the key back out.

**Where the root lives.** Only on the devices the owner chooses, by default the one that made it,
and on the paper. Never on the host. A client that keeps the root keeps it as a key that cannot
be extracted, and asks the owner each time it signs a key set.

Vectors: [vectors/phrase.json](vectors/phrase.json) (all-zero entropy, which gives `abandon` 23
times then `art`, as the BIP39 test vectors do, and two fixed people),
[vectors/phrase-refused.json](vectors/phrase-refused.json).

## 5. Devices

Each device makes its own keys: an Ed25519 signing key and an X25519 sealing key. They stay on
the device; in a browser they are made with `extractable: false`. They never live on the host and
never leave the device.

The root lists each device in the key set (section 7). A device's kid is the kid of its signing
key. Here device keys are only listed. A device signs documents and statements with its signing
key (22), and opens sealed payloads with its sealing key (23).

## 6. Host keys

`changed`, `end`, `moved` and card fetches run on the host, with nobody there to sign. So the host
holds its own Ed25519 key pair for each account: the **host key**. The owner's root lists it in
the key set under `hosts`, which is what makes the host's signature count as the owner's.

- A host makes the host key when the account is made, and shows its public half on the owner's
  `keys` resource (12, section 9).
- A host key holds no power the root did not give it: `may` lists what it is for, and `until`
  when that ends.
- To rotate, a host shows the new key on the owner's `keys` resource and goes on signing with the
  old one until the owner publishes a key set that lists the new one. Then it signs with the new
  one. A host does not sign with a key that the owner's current key set does not list.
- Whoever holds the host key can do what the side URL holder could do at level 1, and no more:
  the host key is the host's, and the host already has every side URL.

## 7. The key set

### 7.1 The payload

The payload of a key set is a JSON object:

| member    | type             | meaning                                                         |
|-----------|------------------|-----------------------------------------------------------------|
| `type`    | string           | `key-set`                                                       |
| `root`    | key              | The root public key.                                            |
| `seq`     | integer          | 1 to 2^53 − 1. Each key set the owner publishes has a higher `seq` than the one before. A writer SHOULD add one. |
| `issued`  | time             | When it was signed.                                             |
| `devices` | list of objects  | 0 to 16 devices, below.                                         |
| `hosts`   | list of objects  | 0 to 4 host keys, below.                                        |
| `revoked` | list of kids     | 0 to 32 kids no longer in use, newest last. When a list is full the oldest is dropped. |

A device:

| member  | type   | meaning                                                         |
|---------|--------|-----------------------------------------------------------------|
| `kid`   | kid    | The kid of `sign`.                                              |
| `name`  | string | What the owner calls the device. 1 to 40 code points.           |
| `sign`  | key    | Its Ed25519 public key.                                         |
| `seal`  | key    | Its X25519 public key.                                          |
| `added` | time   | When it was added.                                              |

A host key:

| member  | type            | meaning                                                         |
|---------|-----------------|-----------------------------------------------------------------|
| `kid`   | kid             | The kid of `key`.                                               |
| `key`   | key             | Its Ed25519 public key.                                         |
| `may`   | list of strings | 1 to 8 of: `peer-requests` (it signs requests to peers), `card` (it signs responses of sides and `keys` resources). A reader ignores a value it does not know. |
| `until` | time            | After this it counts for nothing.                               |

Other members are ignored, as everywhere (00, section 8).

A key, device or host key counts only while it is listed in the key set with the highest `seq`
that a reader holds. Dropping it from the list is enough to end it. `revoked` is for people: it
lets a client say "the phone was revoked" rather than "the phone is gone".

Schema: [schemas/key-set.json](schemas/key-set.json). Example:
[examples/key-set.json](examples/key-set.json).

### 7.2 The JWS

A key set is a JWS in compact form: `header.payload.signature`, each part base64url.

- The header is exactly `{"alg":"EdDSA","kid":"<root kid>"}`, in that order with no spaces.
- The payload is the JSON object of section 7.1, as UTF-8. A writer SHOULD write it compact,
  with no white space between tokens and no `\u` escapes for characters outside ASCII. The
  writer's choice of bytes is final: nobody re-serialises it.
- The signature is the Ed25519 signature by the root over the ASCII bytes of `header.payload`.

### 7.3 Reading a key set

A reader checks in this order and refuses the key set at the first that fails. The reason names
are used in vectors and MAY be shown in a `422` `detail`.

| order | reason      | the key set is refused when                                       |
|-------|-------------|-------------------------------------------------------------------|
| 1     | `too-long`  | It is longer than 16,382 bytes (section 7.4).                     |
| 2     | `form`      | It is not three base64url parts joined by dots; the header or payload is not a JSON object in UTF-8; or either names one member twice. |
| 3     | `header`    | `alg` is not `EdDSA`, `kid` is missing, or the header has `crit`. Other header members are ignored. |
| 4     | `payload`   | A member of section 7.1 is missing, has the wrong type, or breaks its limit: `type` other than `key-set`, `seq` out of range, a key that is not 32 bytes, a kid that is not 50 characters of the form, a list too long, a name out of range. |
| 5     | `kid`       | The header `kid` is not the kid of `root`.                        |
| 6     | `signature` | The signature does not verify with `root` over the bytes as received. |
| 7     | `keys`      | A device or host kid is not the kid of its key; a kid appears twice among devices and hosts; or a kid in `revoked` is also listed. |

Duplicate member names are refused because JSON readers differ on them: one keeps the first, one
the last, and two readers could then see two key sets in one.

Vectors: [vectors/key-set.json](vectors/key-set.json),
[vectors/key-set-refused.json](vectors/key-set-refused.json).

### 7.4 Size

A key set travels in the `keys` field of `connect` (10, section 3), a `json` field of at most
16,384 bytes. A JWS is a JSON string there, which adds two quotation marks, so **a key set is at
most 16,382 bytes**. Since a JWS holds only base64url and dots, its bytes and characters are the
same count.

How many devices fit, with every key and kid at full length, `seq` at its largest, compact JSON,
every name at 40 code points, and no `\u` escapes (from
[vectors/size.json](vectors/size.json), which `make.py` computes and `check.py` recomputes):

```
| host keys | revoked | each device name        | devices that fit |
|-----------|---------|-------------------------|------------------|
| 1         | 0       | 40 ASCII letters        | 47               |
| 1         | 0       | 40 four-byte characters | 32               |
| 4         | 32      | 40 ASCII letters        | 38               |
| 4         | 32      | 40 four-byte characters | 26               |
```

So the cap of 16 devices always fits. With every list at its cap and every name 40 four-byte
characters, a key set is 11,446 bytes. A writer that escapes those names as `\u` pairs makes
each character 12 bytes in place of 4, and the same key set no longer fits. That is why the
writer SHOULD NOT escape. The limit of 16,382 bytes is the rule that binds; the caps keep a
sensible key set well inside it.

## 8. Serving and holding key sets

### 8.1 The `keys` resource on a side

Once the owner has published a key set (12, section 9), each of the owner's sides shows a link
`keys` (10, section 4.2). Its target is a resource on the peer surface:

| member | type   | meaning                                    |
|--------|--------|--------------------------------------------|
| `type` | string | `keys`                                     |
| `jws`  | string | The owner's current key set.               |

Links: `self`. Actions: none.

- Its URL holds the side's secret, like the side's own action URLs, and has the headers of a
  side (10, section 4.1): `private`, `ETag`, `Vary: Accept`, `no-referrer`. It answers as the side
  does when the side is ended (`410`) or moved (`308`).
- It shows the same key set on every side of the owner. The key set is the owner's, not the
  connection's.
- A side's `ETag` changes whenever the owner publishes a key set, even though the side's body may
  not. A peer that fetches the side and gets `200` fetches `keys` again, with `If-None-Match`.
- A peer SHOULD read `keys` after the handshake, after `moved`, and after any `200` of the side.

The host serves the key set but cannot forge one: only the root can sign it. A host can withhold
a new key set, or serve an old one again. The `seq` rule below catches a replay from the second
fetch on.

Schema: [schemas/keys.json](schemas/keys.json). Examples: [examples/keys.json](examples/keys.json)
and [examples/keys.html](examples/keys.html).

### 8.2 In the handshake

Bob's host, when Bob's owner has published a key set, sends it as `keys` in `connect`: the JWS as
a JSON string (in a form, as JSON text: the JWS in quotation marks). It signs the `connect`
request (section 9) with Bob's host key. Example:
[examples/invite_connect.keyed.json](examples/invite_connect.keyed.json).

Alice's level 2 host, in step 3 of 10, section 3, after the check for a dead invite (`410`) and
before the other `422` checks:

1. A `keys` that is not a string, or is absent, is ignored, as at level 1. The connection is not
   keyed on Alice's side.
2. A string that fails section 7.3: `422`, with `errors` naming the field `keys`.
3. A request that is not signed, by section 9.2, with a host key that this key set lists with
   `peer-requests`: `401`. This proves that the sender holds the host key the key set names.
4. Otherwise it goes on with step 3 and, on success, holds the key set for the new connection.

A repeat (step 6) ignores `keys`, as it ignores every other field.

Alice's side, in the `201`, shows a `keys` link when Alice has published a key set. Bob's host
fetches it after step 4 and holds Alice's key set for the connection.

### 8.3 Holding a key set

A host holds, for each connection, the peer key set with the highest `seq` it has seen. It holds
it through a move and through `refresh`. When it reads a key set for a connection (from `keys`,
from `connect`, or from the `keys` of a new side in `moved`), it reads it by section 7.3 and then
compares it with the one it holds:

| the new key set                                 | outcome    | the host                                            |
|-------------------------------------------------|------------|-----------------------------------------------------|
| holds none yet                                  | `accept`   | Holds it.                                           |
| same root, higher `seq`                         | `accept`   | Holds it in place of the old one.                   |
| the same bytes as the one held                  | `same`     | Nothing changes.                                    |
| same root, same `seq`, other bytes              | `conflict` | Keeps the old one and shows the owner both (12, `theirs.keys.conflict`). A later higher `seq` clears it. |
| same root, lower `seq`                          | `lower`    | Refuses it and keeps the old one.                   |
| another root                                    | `new-root` | Keeps the old one in force. Shows the new one to the owner as offered (12, `theirs.keys.offered`). |

A conflict means two key sets with one `seq`, both signed by the root. Either the owner's
software erred, or someone else holds the root. The owner is told.

A new root is a **new identity**, whatever the name and card say. It never takes the old one's
place by itself. The owner adopts it only by `verify` (12, section 7), which resets what was
verified.

**No downgrade.** A host never drops a key set it holds. A peer that stops serving `keys`, or
whose side loses the link, changes nothing: the connection stays keyed and the rules of section
9.3 go on applying.

Vector: [vectors/seq.json](vectors/seq.json).

## 9. Signed requests and responses

### 9.1 Signing a request

A level 2 host signs every request it sends to a peer for an account whose owner has published a
key set: `connect`, GETs of sides and of `keys`, and `changed`, `end` and `moved`. A level 3
host also signs GETs of an `inbox` and posts to one (30, section 3). It signs with HTTP Message
Signatures (RFC 9421):

- one signature, labelled `htidp`;
- covered components `"@method"`, `"@target-uri"` and, when the request has a body,
  `"content-digest"`, in that order;
- parameters `created` (the time of signing, in whole seconds since 1970, UTC) and `keyid` (the
  kid of the host key), in that order;
- a request with a body carries `Content-Digest` (RFC 9530) with `sha-256`: the SHA-256 of the
  body bytes, in standard base64 with padding, written `sha-256=:<base64>:`;
- `@target-uri` is the URL the request is sent to, exactly as the `href` it was given.

The signature base for `moved`, from [vectors/signed-request.json](vectors/signed-request.json):

```
"@method": POST
"@target-uri": https://a.example/c/p7Qm2VxK9sJd4LwT8nRb6g/moved
"content-digest": sha-256=:gwPOnVeakd4mg+uKhp6C0dNy2Vo0YLljkVCIY3w1Nxo=:
"@signature-params": ("@method" "@target-uri" "content-digest");created=1795975200;keyid="sha256:ShFqwiMflzfanrfZrDLy6VJ0gVFsZukSyCXOGFSBq-I"
```

The lines are joined by a single line feed, with none at the end. The host signs those bytes with
Ed25519 and sends:

```http
Content-Digest: sha-256=:gwPOnVeakd4mg+uKhp6C0dNy2Vo0YLljkVCIY3w1Nxo=:
Signature-Input: htidp=("@method" "@target-uri" "content-digest");created=1795975200;keyid="sha256:ShFqwiMflzfanrfZrDLy6VJ0gVFsZukSyCXOGFSBq-I"
Signature: htidp=:xGlGin4/FMJ+EtZvqaFVAoDbDdJkFdfHR/pNwn30KCY1fPMjgVqPQwB1xBEl5sYdR6pycqF/rzW0lIpcPkYzBg==:
```

### 9.2 Checking a request

A receiver checks a request as signed when all of these hold:

1. `Signature-Input` and `Signature` each have a member `htidp`. Other labels are ignored.
2. Its components are exactly those of section 9.1 for this request, in that order, and its
   parameters hold `created` and `keyid`. A receiver ignores other parameters.
3. `created` is within 300 seconds of the receiver's clock, either way.
4. When there is a body: `Content-Digest` has `sha-256`, and it is the hash of the body received.
5. `keyid` names a host key in the key set the receiver holds for this connection (for `connect`,
   the one in `keys`) whose `may` holds `peer-requests` and whose `until` has not passed.
6. The signature verifies with that key over the signature base the receiver builds itself, with
   `@target-uri` the URL at which the receiver serves the resource: its own `href`, not one built
   from the request's `Host` header.

An unknown `keyid` may only mean the peer has a new host key. Before it refuses, a receiver
fetches the peer's `keys` again (section 8.1), at most once a minute for one connection, and
checks once more. For `moved` it reads the key set at the `keys` link of the new side, which it
fetches anyway (10, section 7); that key set must pass section 8.3 with outcome `accept` or
`same`.

A replay within the 300 seconds is not refused. Every request here is safe to repeat:
`changed` causes one fetch, `end` is final, and `moved` names a side the receiver checks. At
level 3, a post to an inbox repeated is the same message by its `id` (30, section 5). The
`@target-uri` binds the signature to one side, so it cannot be sent to another.

### 9.3 When a side refuses: `401`

A side answers `401` to `changed`, `end` or `moved` that is not signed by section 9.2, when both:

- the side's owner has published a key set, and
- the side's host holds a key set from the peer for this connection.

That is, once both sides have key sets. The `401` carries `WWW-Authenticate: Signature` and SHOULD
carry `Accept-Signature: htidp=("@method" "@target-uri" "content-digest");keyid`.

On these three actions the order of checks is: `404`, `410`, `405`, `429`, `413`, `401`, `415`,
`400`, `422`, `409`. The `401` comes after `413` because a receiver must read the body to check
its digest.

A level 3 host answers a post to an `inbox` the same way, in the same order, under the same two
conditions (30, section 5). This is a rule for level 3 hosts only: a level 2 host has no inbox,
and nothing here changes for it.

A sender that gets `401` fetches the receiver's side and `keys` again, and repeats. For `moved`,
`401` joins the answers that the sender repeats for 7 days (10, section 7): the owner may not yet
have published a key set that lists the new host key (section 12).

GETs of a side and of `keys` are not refused for want of a signature at this level. A receiver
MAY log one that fails. A host goes unsigned for a while after a move (section 12), and refusing
its GETs then would cut off the card as well as `moved`.

This is what closes the level 1 hole of 10, section 9: a leaked side URL lets the thief end or
move the connection. Once both sides are keyed, the thief also needs the peer's host key.

### 9.4 Signed responses

A host signs the `200` JSON responses of sides and of `keys` resources, and at level 3 of an
`inbox`, with a host key whose `may` holds `card`:

- covered components `"@status"`, `"content-digest"` and `"@target-uri";req` (the target URI of
  the request this answers), in that order;
- parameters `created` and `keyid`;
- `Content-Digest` of the body.

A reader that holds a key set for the connection listing a host key with `card`:

- treats a `200` that is unsigned, or whose signature fails, as a failed fetch (10, section 5);
- does not check `created` against its clock: the response is read over TLS from a URL it chose,
  and only the key and the bytes matter;
- adopts a key set from a `keys` response only when the response is signed by a host key that
  this very key set lists with `card`.

A `304` carries no body and no signature.

Vector: [vectors/signed-response.json](vectors/signed-response.json). The side it signs is
[examples/connection.keyed.json](examples/connection.keyed.json).

## 10. Verifying a contact

The key set proves that the keys go on. Whether the root belongs to the person one meant is for
the two people to check, once. A connection's `verified` (12, section 7) records how:

| value           | meaning                                                         |
|-----------------|-----------------------------------------------------------------|
| `no`            | Not checked.                                                    |
| `safety-number` | The two people compared safety numbers and they matched.        |
| `in-person`     | The invite came face to face with the inviter's root kid in it, and the key set matched. |

`verified` holds through key sets with the same root. Adopting a new root sets it to what the
owner posts with `verify`.

### 10.1 In person

When Alice shows Bob her invite face to face, her client draws a QR code of the invite URL with
`#k=<Alice's root kid>` added as the fragment:

```
https://a.example/i/Zk3vT9qLw2XbN8rYc5Hd1A#k=sha256:cx7t08OAwTJQQkZMCOr9pBMrh0KWoxuCZg_2hidYpuc
```

- The fragment is never sent to a server. `owner-invite.url` (12, section 6) never holds it; the
  client adds it when it draws the code.
- Bob's client keeps the kid, strips the fragment, and posts `accept` with the plain URL. A level
  2 host also strips a fragment from `invite` before it checks it, in case a client did not.
- Once the connection is made and Bob's host holds Alice's key set, Bob's client checks that
  `theirs.keys.root-kid` is the kid it kept. If so, it posts `verify` with `in-person`. If not, it
  tells Bob, and posts nothing.

This is one way: Bob has checked Alice. Alice checks Bob by safety number, or by scanning his
code the same way.

A link sent by message SHOULD be the plain URL. The fragment proves only what the channel that
carried it proves.

### 10.2 The safety number

Both people see the same 60 digits and compare them aloud or side by side:

1. Take the two raw root public keys, 32 bytes each.
2. Sort them as byte strings, lower first, and join them: 64 bytes.
3. Take SHA-256 of those bytes.
4. Read the 32-byte hash as an unsigned big-endian integer and take it modulo 10^60.
5. Write it in decimal with leading zeros to 60 digits, as 12 groups of 5 joined by single
   spaces.

For Alice and Bob of the vectors:

```
51608 45283 85701 94445 20783 06995 54686 83514 09609 29385 59491 72677
```

Because the keys are sorted, both people get the same number. The host shows it on the
connection (12, `safety-number`), but a client with script SHOULD compute it itself from the two
key sets, since the host is the party the comparison guards against.

Vector: [vectors/safety-number.json](vectors/safety-number.json).

## 11. Recovery and revocation

**A lost device.** On another device that holds the root, or on a new device with the phrase:

1. The client makes the root from the phrase (section 4), if it does not hold it.
2. The new device makes its own keys (section 5).
3. The client reads the owner's current key set (12, section 9) and signs a new one: `seq` one
   higher, the new device added, the lost device dropped from `devices` and its kid put in
   `revoked`.
4. It publishes it. The host posts `changed` to every peer.

Each contact's host fetches the new key set, finds the same root and a higher `seq`, and holds
it. Their client SHOULD say what changed, as "Alice added a device: Alice's new phone. Alice's
phone was revoked." The root is the same, so continuity holds and `verified` stands. Vector:
the case `alice-2` of [vectors/key-set.json](vectors/key-set.json).

**A lost phrase**, with the root still on a device: the client shows a new phrase only by
making a new root. There is no way to show the old phrase again from a non-extractable key. So a
client SHOULD ask the owner to confirm the phrase when it is made.

**A stolen root.** Whoever holds the root can sign key sets. It can reach peers only through the
owner's host, which publishes only for the signed-in owner. If the thief can publish too, the
owner and thief race on `seq`; peers that see two key sets at one `seq` show a conflict. The
remedy is a new root: the owner publishes a key set under a new root (12, `publish` with
`new-root`). Every contact then sees a new identity and must verify it again. That is the price
of a root that was not kept.

**A new root** is a new identity, by design. A host never moves a connection to a new root of its
own accord (section 8.3).

## 12. Moving to another host

A move (12, section 8) keeps the root and changes the host key, since a host key belongs to one
host.

1. The client exports from the old host. The dump holds the owner's key set and, for each
   connection, the peer's key set and `verified`.
2. At the new host, before or after import, the client reads `host-key` from the owner's `keys`
   resource there, signs a key set with a higher `seq` that lists the new host key (and MAY keep
   the old one until the move is done), and publishes it.
3. The new host posts `moved`, signed with the new host key. Each peer finds the key unknown,
   reads the key set at the new side's `keys`, and checks again (section 9.2).

If the client imports before it publishes, the new host serves the dump's key set, which does not
list the new host key. By section 6 the new host does not sign with it yet, so it posts `moved`
unsigned and keyed peers answer `401`. It repeats `moved` as 10, section 7 says, and the first
repeat after the client publishes is signed and succeeds.

## 13. What a level 1 peer sees

A level 1 host or client meets the following from a level 2 host, and each is something level 1
already ignores:

| a level 2 host                                  | a level 1 peer                                             |
|-------------------------------------------------|------------------------------------------------------------|
| shows a `keys` link on its sides                | ignores a link it does not know (00, section 8).           |
| serves a `keys` resource                        | never fetches it.                                          |
| sends `keys` in `connect`                       | ignores it: 10, section 3 reserved the field for this.     |
| sends `Signature-Input`, `Signature` and `Content-Digest` on requests and responses | ignores headers it does not know, as HTTP says. |
| answers `401` to unsigned `changed`, `end`, `moved` | never sees it: a level 1 host sends no key set, so no level 2 host holds one for it, and section 9.3 refuses only then. |
| changes a side's `ETag` when the owner publishes | fetches the side once more, and finds the same card.      |
| shows new members on owner resources            | only the owner's own client reads them.                    |
| shows a `vouches` link and resource (21)        | ignores the link and never fetches it (21, section 7).     |

What a level 3 host adds, the `inbox` link among it, is in 30, section 10.

The level 1 handshake, card fetches, `changed`, `end` and `moved` between a level 1 host and a
level 2 host run as they did, unsigned on the level 1 side, and the level 2 side never keys the
connection. A level 2 host signs what it sends anyway; the signatures are simply not read.

One thing can reach a level 1 client: the in-person QR code of section 10.1. A level 1 client that
scans it posts the URL with its fragment, and a level 1 host answers `422`, since a URL here has
no fragment (00, section 10). Nothing is made and nothing breaks, and the plain link works. A
level 2 client draws the keyed code only for a face-to-face invite.

## 14. Security

**What a leaked side URL is worth now.** Between two keyed sides, the thief can still read the
card that side shows, since GETs are not refused. The thief can no longer end or move the
connection, since `end` and `moved` need the peer's host key. Between a keyed side and a level 1
side, level 1 rules apply (10, section 9).

**What the host can do.** The host holds the host key, so it can sign anything the host key may
sign: the level 1 powers it already had. It cannot sign a key set, so it cannot add a device or a
host key of its own choosing, and peers will notice a key set it withheld as soon as another host
serves a newer one. It can serve an old key set to a peer that never saw a newer one. It serves
the web client, and so can take the root from a browser that uses its script (section 1).

**Linking.** One root across all connections lets contacts link them (section 1).

**Clocks.** Request signatures need clocks within 300 seconds. A host SHOULD keep its clock by
NTP.

**Replays.** Discussed in section 9.2: every signed request is safe to repeat, and bound to one
URL.

**Text in the key set.** Device names come from the owner's client and are read by other people's
clients. They MUST be escaped where they are shown, like every name here (10, section 9).

## 15. Test vectors

The vectors in [vectors/](vectors/) are made by [vectors/make.py](vectors/make.py) from fixed
inputs, and checked by [check.py](check.py), which reads them by its own code. Ed25519
signatures are deterministic, so every value is exact. See [vectors/README.md](vectors/README.md).
The vectors of part two are listed in 21, section 9; 22, section 10; and 23, section 8.
