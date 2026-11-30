# step 11c: level 3 on the Go host

Bring `hosts/go` to level 3: the behaviour steps 11a and 11b gave the Python and Workers
hosts. The spec is the authority (`spec/30-messages.md`, `31-contact-form.md`,
`32-delivery.md`, `12-owner.md` §11 and §12, decisions to 181). The Python host
(`hosts/python/src/htidp_host/inbox.py`, `messaging.py`, `webpush.py`) and the Workers host
(`hosts/ts/src/inbox.ts`, `messaging.ts`, `webpush.ts`, `digest.ts`) are two readings of it.
Where a reading disagrees with the spec, fix that host in this step, prove it with the suite,
and record a numbered decision from 182 if the spec text changed.

## Work

1. Schema changes in the Go host's SQLite store for policies, messages (delivery state and
   retry times), file boxes, contact-form state and requests with rate counts, push
   subscriptions, the host's VAPID key and pending digest notices; existing databases migrate.
2. Crypto from the standard library only: `crypto/ecdh` (P-256), `crypto/hkdf` or a few lines
   of HMAC, `crypto/aes` and `crypto/cipher` (GCM), `crypto/ecdsa` for the VAPID ES256 JWT.
   No web-push module. Unit tests run the RFC 8291 encryption against
   `spec/vectors/push.json` byte for byte, and the inbox checks against the host cases of
   `message.json` and `message-refused.json`.
3. Everything in the 11a brief's "What the host does" list
   (`bearings/steps/11a-python-level3.md`), with JSON and HTML twins, through `html/template`.
4. Outgoing inbox posts and push sends inside the existing address-checking dialer, signed
   as level 2 requests are; retries and digests on the existing job loop.
5. The event stream as decision 181 says, with `http.Flusher`, ended at `HTIDP_EVENTS_WAIT`.
6. Two small fixes from 11b apply to every host; check the Go host has neither bug: an empty
   urlencoded body is a form with no fields (all checkboxes off), and the connection policy's
   `use-view` box is not prefilled.

## Done when

- `cd hosts/go && go vet ./... && go test ./...` passes.
- `cd suite && uv run pytest --hosts go`: 364 passed and 3 skipped, as the other two.
- `--hosts python` and `--hosts ts`: still 364 passed, 3 skipped (if either changed).
- `--pair go:python`, `python:go`, `go:ts`, `ts:go`: every level 3 test runs and passes.
- `uv run --script spec/check.py` passes. No servers left running.

Never contact a real push service. House rules: change files with the Edit tool, Write only for
new files; never sed -i, awk, perl -pi, heredocs or inline Python to change or write files.
Long runs go in one background command; wait inside it. Do not commit or push. Report: files,
spec or host changes with decision numbers, test counts, what is thin.
