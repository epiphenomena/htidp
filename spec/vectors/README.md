# Test vectors for level 2

The vectors of [20-keys.md](../20-keys.md). They come from code, never from typing:
`make.py` writes every `.json` file here, and `../check.py` reads each one again by other code.

```sh
uv run --script spec/vectors/make.py   # writes the .json files; the same bytes every run
uv run --script spec/check.py          # checks them, with the examples
```

`make.py` uses `cryptography`. `check.py` uses PyNaCl (libsodium) and its own HKDF, BIP39,
base64url, JWS reader, seq rule, RFC 9421 signature base, safety number and size count, written
from the text of 20 and not from `make.py`. Ed25519 is deterministic, so every signature is exact.

## Where the inputs come from

Nothing here is random. Every seed and entropy is SHA-256 of `htidp vector: ` and a label, so
`make.py` reads as the recipe: Alice's entropy is SHA-256 of `htidp vector: alice entropy`. The
seeds are given in hex in each file's `inputs`, so a reader need not rebuild them. Times are
fixed, starting at `2026-11-29T18:00:00Z` (1795975200).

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

Carol appears once, in `seq.json`, as another root. Alice's key set 2 drops her phone, adds a
new one, and lists the phone in `revoked`, as recovery after a lost phone does (20 §11).

The examples use the same values: `examples/key-set.json` is the payload of Alice's key set 1,
the key sets in `examples/` are those of `key-set.json`, and `examples/connection.keyed.json`
is the body that `signed-response.json` signs. `check.py` checks all three.
