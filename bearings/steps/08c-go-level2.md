# step 8c: level 2 on the Go host

Bring `hosts/go` to level 2: the behaviour steps 8a and 8b gave the Python and Workers hosts.
The spec is the authority (`spec/20-keys.md`, `21-vouch.md`, `12-owner.md` §7-§10, decisions
to 122). The Python host (`hosts/python/src/htidp_host/keys.py`, `keyed.py`) and the Workers
host (`hosts/ts/src/keys.ts`, `keyed.ts`) are two readings of it. Where a reading disagrees
with the spec, fix that host in this step, prove it with the suite, and record a numbered
decision from 123 if the spec text changed.

## Work

1. Schema changes in the Go host's SQLite store for host keys, the owner's key set, peers'
   key sets (held and offered), verified state and vouches; existing databases migrate.
2. Crypto from the standard library only: `crypto/ed25519`, `crypto/sha256`. Strict JWS
   reading as 20 §7 says (duplicate member names refused: `encoding/json` keeps the last
   duplicate silently, so check with a token-level reader).
3. Everything in the 8a brief's "What the host does" list
   (`bearings/steps/08a-python-level2.md`), with JSON and HTML twins, through `html/template`.
4. Outgoing requests signed on every hop, inside the existing address-checking dialer.
5. `host_test.go` (or a new `keys_test.go`) runs the key-set reader against
   `spec/vectors/key-set.json`, `key-set-refused.json`, `seq.json`, and the signer against
   `signed-request.json` and `signed-response.json` byte for byte.

## Done when

- `cd hosts/go && go vet ./... && go test ./...` pass.
- `cd suite && uv run pytest --hosts go`: 332 passed, 1 skipped.
- `--hosts python` and `--hosts ts` still 332 passed, 1 skipped (re-run any host changed).
- The level 2 tests (`tests/test_keys.py tests/test_vouch.py`) pass for each pair with Go:
  `go:python`, `python:go`, `go:ts`, `ts:go`.
- `uv run --script spec/check.py` passes. No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Do not commit or push. Report:
files, spec or host changes with decision numbers, test counts, what is thin.
