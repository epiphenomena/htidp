# step 6: the Go host, level 1

Build `hosts/go`: the third host, written from `spec/` alone, that passes the conformance
suite and connects with both other hosts in every direction.

Read first: `spec/` (all, including decisions 39-53), `hosts/README.md`, `suite/README.md`,
`bearings/plan.md`. Do **not** read `hosts/python/src` or `hosts/ts/src`: a third reading of
the spec is the point. When the spec is unclear, decide from its principles, fix the spec, and
record it in `spec/decisions.md` (next number 54). Reading another host's templates for markup
shape is allowed only after your own reading fails; say so when you do.

## Shape

- Go 1.27 (installed), one module at `hosts/go`, standard library first: `net/http` with its
  pattern routing, `html/template`, `crypto/sha256`, `crypto/rand`. Storage SQLite through a
  pure-Go driver (`modernc.org/sqlite`) so no C compiler is needed. Few other dependencies;
  name each one and why in the README.
- Work after a response (the peer check, `changed`, `end`, `moved` retries): a goroutine for
  the first try, and a jobs table with due times read by one background loop, so retries
  survive a restart.
- HTML: `html/template`, one stylesheet, no script, the markup rules of 00 section 4 exactly;
  owner pages follow `spec/examples/owner-*.html`. Owner lists hold summaries (12 §2).
- Fetch rules (00 §11) in full: Go can see the connected address, so check it in a
  `net.Dialer` `Control` hook, refusing private and loopback ranges unless `HTIDP_DEV=1`.
  Separate connect and overall timeouts.
- vCard with CRLF.

## The host profile

`hosts/go/run` builds (`go build` into a gitignored binary) and runs in the foreground on
`$PORT`, with the profile's environment, `HTIDP_DATA` as the SQLite directory (unset: a
fresh temporary one deleted on exit), accounts from `HTIDP_ACCOUNTS`, `/healthz`. Stops
cleanly on SIGTERM.

## Done when

- `cd hosts/go && go vet ./... && go test ./...` clean; tests cover at least card, vCard,
  negotiation, form reading and the address check.
- `cd suite && uv run pytest --hosts go` passes, with the same one skip and no other.
- Cross-host: `--pair` go:python, python:go, go:ts and ts:go each pass
  `-k "connect or share or end or move"`. With the pairs from steps 3 and 5 that is all nine.
- `client/tests/flow.py --alice go --bob ts` passes (add `go` as a host choice).
- `hosts/README.md` lists the go host; `hosts/go/README.md` says how to build, run and test.
- Every spec change has a line in `spec/decisions.md`.

Touch only `hosts/go/`, `hosts/README.md`, `spec/`, the root `.gitignore` (for the binary),
and the host choice in `suite/`/`client/tests/` if needed. Do not commit. Report: files,
every check's result with counts, each spec change and why, each look at another host and why,
and what is thin.
