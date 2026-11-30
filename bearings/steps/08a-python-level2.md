# step 8a: level 2 on the Python host, and the level 2 suite

Step 8 is split by host, as the plan says ("each level is finished on one host and the suite
before the next host starts it"): 8a Python and the suite, 8b Workers, 8c Go.

Read first: `spec/20-keys.md`, `21-vouch.md`, `12-owner.md` (§7 to §10), `10-connect.md`,
`names.md`, `spec/vectors/README.md`; then `hosts/python/` and `suite/` as they are. The spec
is the authority. Where it is wrong or silent, fix it in `spec/` (with a numbered decision
from 122, and check.py still passing) and say so; do not let the host drift from it.

## What the host does

The host never holds a person's private key. It holds, per account, its own Ed25519 host key
(made when the account is made, or on first need for accounts that exist), the owner's
published key set, the peers' key sets, and the owner's vouches.

1. **Owner `keys`** (12 §9): GET shows the current key set (or none) and the host key's kid and
   public key; `publish` with the checks and 422 reasons of 20 and decision 84, then posts
   `changed` to every peer. JSON and HTML twins, as every owner resource.
2. **Peer side**: a `keys` link under the side's secret (decision 79) once the owner has
   published; the side's ETag changes on publish; `vouches` link per view (21).
3. **Handshake**: send the key set in `connect`'s `keys` field; read the inviter's from the
   201 side's `keys` link (decision 71); strip `#k=` in `accept` (decision 70); 422 on a bad
   `keys` in `connect` in the order of decision 76.
4. **Holding peer key sets**: the seq outcomes of 20 §8.3 (accept, same, conflict, lower,
   new-root), no downgrade (74), refetch on unknown keyid at most once a minute (73), and
   `theirs.keys` in the owner's connection and summary.
5. **Signed requests and responses** (20 §9): sign every outgoing peer request and every 200
   JSON side and `keys` response once the owner has published; check incoming ones; 401 on
   unsigned `changed`, `end`, `moved` in the order of decision 75, only when both sides are
   keyed; treat an unsigned or failing 200 as a failed fetch when the held set lists a `card`
   host key; repeat `moved` on 401 for 7 days.
6. **`verify`** and `verified`, and the safety number shown on the connection (20 §10).
7. **Move, export, import** carry keys and vouches (decision 87, 21).
8. **Vouches** (12 §10): add, update, remove, views; shape checks of decision 108; no domain
   fetch.

Use `cryptography` for Ed25519 and SHA-256, and write the RFC 9421 signature base by hand from
20 §9 (it is a few lines; the vectors in `signed-request.json` and `signed-response.json`
are the test). Unit tests in `hosts/python/tests` run the key-set reader against every case
of `key-set.json`, `key-set-refused.json` and `seq.json`, and the signer against the two
signature vectors, byte for byte.

## The suite

The suite plays the owner's client, so it needs a small client-side key library of its own
in `suite/harness/` (root from phrase, device keys, key set JWS, vouch JWS), written from the
spec and checked against the vectors in a suite test that needs no host. New tests in
`suite/tests/test_keys.py` (and `test_vouch.py` if it reads better), run through JSON and
through HTML as the rest are. They skip, with a reason that says so, when the owner resource
has no `keys` link, so Workers and Go keep passing unchanged until 8b and 8c.

Cover at least:
- `publish`: accepted; each 422 reason; host key must be listed; `seq` must grow; root must
  not change.
- A keyed connection between two hosts: each side's `theirs.keys` shows the other's root kid
  and seq; the safety number on both sides is equal and equals the suite's own computation.
- A new key set published on one side reaches the other (via `changed`), and each seq outcome
  is visible to the owner (lower and conflict and new-root kept apart from the held set).
- With both sides keyed: an unsigned `end`, `changed` and `moved` sent by the suite to a side
  get 401 with `WWW-Authenticate: Signature`; the same request signed by a host key the
  suite holds is accepted (the suite can sign as a host only if it acts as one; if that is not
  practical, test the 401 alone and say so). A level 1 connection (one side unkeyed) still
  takes unsigned `end`.
- Signed responses: the side's 200 JSON carries a signature that verifies with the host key in
  the side's key set.
- `verify` with the right and a wrong `root-kid`.
- A keyed connection survives `move` (the existing move test, extended) and export/import.
- Vouches: add a chain made by the suite (an organisation root it made), refused shapes,
  shown at a side's `vouches` only in the views chosen, removing a view removes it from
  vouches.
- Must-ignore: a level 1 peer (a keyed Python host paired with the Workers host while the
  Workers host is still level 1) connects and exchanges cards as before. Run `--pair
  python:ts` and `--pair ts:python` for this.

## Done when

- `cd hosts/python && uv run pytest` passes.
- `cd suite && uv run pytest --hosts python`: all pass; report the counts, old and new.
- `cd suite && uv run pytest --hosts ts` and `--hosts go`: the same counts as before
  (291 passed, 1 skipped), with the new tests skipped.
- `--pair python:python`, `python:ts` and `ts:python` pass.
- `uv run --script spec/check.py` passes.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Do not commit or push. Report:
files, spec changes with decision numbers, test counts, and what is thin.
