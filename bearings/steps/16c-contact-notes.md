# step 16c: notes on a contact, kept by the owner's host

Decision 229 keeps the details a contact sends in a card reply ("Add to contact") in one
browser's localStorage (`client/js/calls.js`, `notesKey`). A second device, a new browser or an
export loses them. Move them to the owner's own host, where the rest of the account lives.

Read first: `spec/12-owner.md` (connections, export), `spec/41-data.md` §5 (the reply),
decisions 172 and 229, `client/js/calls.js` (the notes code) and `client/js/screens/contact.js`,
and each host's owner code for a connection (Python `hosts/python/src/htidp_host/`, Workers
`hosts/ts/src/`, Go `hosts/go/`), and the suite's owner tests.

## The design, settled

- **Spec.** A connection in the owner interface gains `notes`: an ordered list of
  `{id, property, value, label?, adr parts for adr, from?, at}`, where `from` is the reply's
  message id when it came from one. Owner only: never in anything the peer can read, never in a
  side, never sent anywhere. Add one (a form and JSON, as the other owner forms are), edit one,
  remove one; properties and limits as a card entry's (11), at most 100 notes per connection.
  Export carries them and import restores them (change 172's list of what export leaves out).
  Write it in `spec/12-owner.md`, change 41 §5's "local notes" to point there, supersede 229
  with a numbered decision (from the next free number), and add vectors or check.py cases if
  the owner spec has them.
- **Hosts.** Python, Workers and Go, alike (decision 58): storage, the forms, the HTML page
  (notes shown on the connection page under "Notes" with Edit and Remove), JSON, export and
  import. Suite tests in `suite/tests/`: add, edit, remove, the limit, the owner-only rule (the
  peer's view of the side and the card never show a note), export and import round trip.
- **Client.** "Add to contact" posts to the host. The contact screen reads notes from the
  connection. On start, any notes left in localStorage under the old key are posted to the host
  once and then removed; a failure leaves them for the next start.

## Done when

- `uv run --script spec/check.py` passes.
- Unit tests pass in each host: `cd hosts/python && uv run pytest`, `cd hosts/ts && npm test`,
  `cd hosts/go && go test ./... && go vet ./...`.
- `cd suite && uv run pytest --hosts python`, `--hosts ts`, `--hosts go` all pass; report the
  counts, old (382 passed, 5 skipped each) and new.
- `uv run --script client/tests/vectors.py` passes; `flow.py` passes for python/python, ts/go,
  go/ts, with a check that a note added on one Bob device shows on the second.
- Screenshots of the contact screen with notes, phone and desktop, light and dark, checked.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Long runs go in one background
command; wait inside it. Never contact a real push service, STUN or TURN server. Do not commit
or push. Report: files, decisions, test counts, screenshot paths, what is thin.
