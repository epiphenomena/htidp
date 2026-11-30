# step 8b: level 2 on the Workers host

Bring `hosts/ts` (Cloudflare Workers, D1, run locally with `wrangler dev`) to level 2: the
same behaviour step 8a gave the Python host. The spec is the authority (`spec/20-keys.md`,
`21-vouch.md`, `12-owner.md` §7-§10, decisions to 122); the Python host
(`hosts/python/src/htidp_host/keys.py`, `keyed.py`) is a reading of it, not the source. Where
they disagree, the spec wins: fix the Python host too, in this step, with the suite proving it,
and record a numbered decision from 123 if the spec text needed changing.

## Work

1. A D1 migration (`migrations/0002_keys.sql`) for host keys, the owner's key set, peers' key
   sets (held and offered: conflict, new-root), verified state and vouches. Existing accounts
   get a host key on first need.
2. Crypto with WebCrypto only (`crypto.subtle`: Ed25519 sign and verify, SHA-256); no npm
   crypto library. The host key's private part is stored as PKCS #8 in D1 and imported per
   request. JWS reading must be strict as 20 §7 says (duplicate member names refused: check
   how `JSON.parse` loses duplicates and read the raw text accordingly).
3. Everything in the 8a brief's "What the host does" list
   (`bearings/steps/08a-python-level2.md`), with JSON and HTML twins.
4. Outgoing signed requests from the fetch path and the cron (`/__scheduled`) path alike.
5. `test/` gains pure tests that run the key-set reader against `spec/vectors/key-set.json`,
   `key-set-refused.json`, `seq.json`, and the signer against `signed-request.json` and
   `signed-response.json` byte for byte (read the vector files from the repository).

## Done when

- `cd hosts/ts && npm test` (or the project's test command) passes.
- `cd suite && uv run pytest --hosts ts`: 332 passed and 1 skipped, as Python, the level 2
  tests no longer skipped.
- `--hosts python` still 332 passed and 1 skipped (if the Python host changed).
- `--pair python:ts` and `--pair ts:python`: all level 2 tests run and pass.
- `--hosts go`: 298 passed, 35 skipped, unchanged.
- `uv run --script spec/check.py` passes. No servers left running.

Never run `wrangler deploy` or `wrangler login`. House rules: change files with the Edit
tool, Write only for new files; never sed -i, awk, perl -pi, heredocs or inline Python to
change or write files, and no shell renames across files. Do not commit or push. Report:
files, spec or Python changes with decision numbers, test counts, what is thin.
