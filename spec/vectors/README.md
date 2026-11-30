# Test vectors for levels 2 to 4

The vectors of [20-keys.md](../20-keys.md), [21-vouch.md](../21-vouch.md),
[22-sign.md](../22-sign.md), [23-seal.md](../23-seal.md), [30-messages.md](../30-messages.md),
[32-delivery.md](../32-delivery.md), [40-calls.md](../40-calls.md) and
[41-data.md](../41-data.md). They come from code, never from typing:
`make.py` writes every `.json` file here, and `../check.py` reads each one again by other code.

```sh
uv run --script spec/vectors/make.py   # writes the .json files; the same bytes every run
uv run --script spec/check.py          # checks them, with the examples
```

`make.py` uses `cryptography`. `check.py` uses PyNaCl (libsodium) and its own HKDF, BIP39,
base64url, JWS reader, seq rule, RFC 9421 signature base, safety number and size count, written
from the text of 20 and not from `make.py`. For 21 to 23 it adds its own chain reader, signed
payload reader, bundle reader and HPKE, built from X25519, HMAC-SHA256 and AES-128-GCM and
checked against RFC 9180's vector A.1. For 40 and 41 it adds its own SDP check, signal and
reply readers, data channel frame reader, and relay credential (HMAC-SHA1). Ed25519 is
deterministic, so every signature is exact. The SDP in `call.json` is fixed text in the form a
browser writes; no browser made it.

## Where the inputs come from

Nothing here is random. Every seed and entropy is SHA-256 of `htidp vector: ` and a label, so
`make.py` reads as the recipe: Alice's entropy is SHA-256 of `htidp vector: alice entropy`. The
seeds are given in hex in each file's `inputs`, so a reader need not rebuild them. Times are
fixed, starting at `2026-11-29T18:00:00Z` (1795975200).

Sealing is the same. A real sealer draws a fresh ephemeral key, content key and `iv` each
time; here each is SHA-256 of a label too, so that `make.py` writes the same bytes every run and
a reader can follow every step. `make.py` seals by its own HPKE so that it can fix the ephemeral
key, checks that HPKE against RFC 9180's vector A.1, and opens every wrap again with the
library's HPKE. The vectors are still "open this", since a sealer cannot be told which ephemeral
key to use (23 §8).

These keys are public. Never use them for anything.

## Files

| file                    | what it holds                                                       | 20 §  |
|-------------------------|---------------------------------------------------------------------|-------|
| `bip39-english.txt`     | The BIP39 English word list, 2,048 lines, LF, a final LF.           | 4     |
| `phrase.json`           | Entropy, checksum, phrase, root seed, PKCS #8, root key and kid for all-zero entropy (`abandon` 23 times, then `art`), Alice and Bob. | 4 |
| `phrase-refused.json`   | Phrases a reader refuses, with the reason: `checksum`, `word`, `count` (23 words, and a good 12-word BIP39 phrase). | 4 |
| `key-set.json`          | Alice's key sets 1 and 2 and Bob's 1: header, payload, signing input, signature and JWS. | 7 |
| `key-set-refused.json`  | Twelve key sets a reader refuses, one for each way, with the reason of 7.3. | 7.3 |
| `seq.json`              | A held key set, a new one, and the outcome: `lower`, `same`, `conflict`, `accept`, `new-root`. | 8.3 |
| `signed-request.json`   | `moved` (with a body), `end` and a GET, signed by Bob's host key: signature base and headers. | 9.1 |
| `signed-response.json`  | Alice's side, a `200` signed by her host key.                       | 9.4 |
| `safety-number.json`    | The safety number of Alice and Bob, with the bytes hashed.          | 10.2 |
| `size.json`             | How many devices fit in a key set of 16,382 bytes.                  | 7.4 |

| file                    | what it holds                                                       | §       |
|-------------------------|---------------------------------------------------------------------|---------|
| `vouch.json`            | Acme's org files, a chain of 1 and a chain of 3 with what each shows, and the size of a vouch at the caps. | 21 §4 |
| `vouch-refused.json`    | Chains a reader refuses, one for each way, with the reason of 21 §4.3. | 21 §4.3 |
| `sign.json`             | A document signed by Bob's phone, a statement signed by Alice's new phone, the bundle read with and without Bob's key set held, and the sizes at the caps. | 22 |
| `sign-refused.json`     | Six signed payloads and bundles a reader refuses, with the reason of 22 §6 or §7.2. | 22 §6, §7.2 |
| `seal.json`             | The head, `info`, RFC 9180 A.1, the inputs, a statement sealed to three devices, and what each device opens. | 23 |
| `seal-refused.json`     | Six sealed payloads refused, with the reason of 23 §6.              | 23 §6   |

Level 3:

| file                    | what it holds                                                       | §       |
|-------------------------|---------------------------------------------------------------------|---------|
| `message.json`          | Alice's inbox for Bob; a text, a file (with its box), a request for card details and a retract, signed by Bob's phone and sealed to three devices; the inbox posts and a signed post; a plain message; what each device opens; the sizes at the caps. | 30 |
| `message-refused.json`  | Sixteen inbox posts a host takes or refuses, with the status of 30 §5, and five messages a client refuses after the seal opens, with the reason of 30 §6. | 30 §5, §6 |
| `push.json`             | RFC 8291's appendix example, every value; the notice of `examples/notice.json` pushed at `interrupt` with its headers; the VAPID public key. | 32 §2.1 |

Level 4:

| file                    | what it holds                                                       | §       |
|-------------------------|---------------------------------------------------------------------|---------|
| `call.json`             | Two calls with fixed browser SDP: Bob's phone calls Alice (audio, video, data; offer sealed to three devices, answer, hangup) and Alice's laptop calls Bob in companion mode; what each device does on opening each signal; Alice's `reply` to the request of `message.json`; the retry times, the SDP room, a glare pair, and a relay credential from a fixed secret. | 40, 41 §5 |
| `call-refused.json`     | Eight inbox posts a level 4 host takes or refuses (calls not allowed, plain, unkeyed; replies with and without keys), and six signals and replies a client refuses after the seal opens. | 40 §5, §10; 41 §5 |
| `data.json`             | Frames on the data channel of call 1: a text, a file in two chunks, a reply, a repeat, a signal, Carol's text, a text at the cap and one a byte over it, a changed chunk, a file header with a key; what the receiver does with each. `check.py` also checks every text frame's payload against `schemas/channel-message.json`. | 41 |

## The word list

`bip39-english.txt` is the English list of BIP39
(`bitcoin/bips`, `bip-0039/english.txt`). Its SHA-256 is

```
2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda
```

`check.py` checks that hash, that the list holds 2,048 sorted words with no repeats, that no two
share their first 4 letters, and that all-zero entropy gives `abandon` 23 times then `art`, as
the BIP39 test vectors do.

## The people

| who   | root kid                                              | host key kid                                          |
|-------|-------------------------------------------------------|-------------------------------------------------------|
| Alice | `sha256:cx7t08OAwTJQQkZMCOr9pBMrh0KWoxuCZg_2hidYpuc` | `sha256:VwjJahKma2nciHn-Rb9uha_l8-lXZnOwrnWYmpnLWBs` |
| Bob   | `sha256:4WKkeQMZpjJltEtGaMUQSQXeNJC4JCTq1CPfHTNfi3s` | `sha256:ShFqwiMflzfanrfZrDLy6VJ0gVFsZukSyCXOGFSBq-I` |

Carol appears in `seq.json` as another root. Alice's key set 2 drops her phone, adds a
new one, and lists the phone in `revoked`, as recovery after a lost phone does (20 §11).

21 to 23 add an organisation and three more people. Their roots are in `vouch.json`, under
`roots`:

| who   | root kid                                              | part                                         |
|-------|-------------------------------------------------------|----------------------------------------------|
| Acme  | `sha256:l9U9m-ByjmPJEbtx1ubckHFs1f0bhBuedUVvi9-Lupk` | The organisation at `acme.example`, with one device, its front desk. |
| other | `sha256:KZNO3FjQgRRiSFqBYG74336cWK-uHwmiUS982F7X6CI` | The organisation at `other.example`, for `wrong-domain`. |
| Carol | `sha256:G1JfpwwW66IgUnk0meGfOX8HZ00U08Q9eXYMVgzcTyo` | Acme's regional office, with `may-vouch`; in `seal-refused.json`, the one a statement is forwarded to. |
| Dana  | `sha256:nWfqyj1qROeEHEt3oMN-o5noLopuuVs3W_AsBp2A3wc` | Vouched for by Carol, and vouches for Bob: the chain of 3. |
| Erin  | `sha256:1VRljfjwuVp1Zw5eYh8ZxXzeWUJi_jABim71cNktYW4` | Only in `four-links`.                        |

Bob is Acme's support representative. Acme vouches for him directly in the chain of 1, and
through Carol and Dana in the chain of 3.

The examples use the same values: `examples/key-set.json` is the payload of Alice's key set 1,
the key sets in `examples/` are those of `key-set.json`, and `examples/connection.keyed.json`
is the body that `signed-response.json` signs. `check.py` checks all three.
