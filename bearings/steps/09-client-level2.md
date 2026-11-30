# step 9: the client at level 2

Bring the PWA in `client/` to level 2 against the owner interface all three hosts now serve.
Read first: `client/README.md` and its code, `spec/20-keys.md`, `21-vouch.md`, `22-sign.md`,
`23-seal.md`, `12-owner.md` §7-§10, `spec/vectors/README.md`. No framework, no build step, no
library loaded from another site; a vendored library only if WebCrypto cannot do the job (it
can do all of this: Ed25519, X25519, HKDF, AES-GCM, SHA-256).

## What the client does

1. **A crypto module** (`js/keys.js`, `js/seal.js` or as reads best): phrase (24 words,
   checksum, the wordlist from `spec/vectors/bip39-english.txt` copied into `client/vendor/`
   with its hash checked), root from phrase, device keys, key set JWS, JWS reading (strict, as
   20 §7), safety number, vouch chains with the organisation file (21 §4.3, all steps),
   document and statement signing and bundles (22), and HPKE seal and open (23) built on
   WebCrypto. Private keys are non-extractable `CryptoKey`s in IndexedDB. The phrase is shown
   once and never stored.
2. **Set up keys** (account screen): make the root, show the 24 words, ask for three of them
   back, make this device's keys, build the key set with the host key from the owner `keys`
   resource, `publish`. The root stays on this device by default.
3. **Recover / add this device:** enter the phrase (word by word, with completion from the
   first four letters, 20 decision 88), make this device's keys, choose devices to revoke,
   publish with a higher `seq`. Show the devices and host keys of the current key set, and
   revoke from a device that holds the root.
4. **A contact's keys** (contact screen): the root kid, the verified state, the safety number
   in 12 groups of 5 computed by the client and compared with the host's (a mismatch is an
   alarm), `verify` with the two choices, and the seq outcomes shown plainly: a new device, a
   revoked device, a conflict, an offered new root (adopted only by `verify`).
5. **In person:** the QR code the connect screen shows carries `#k=<root kid>` when keys are
   published (the copied link does not, decision 70). Scanning one: after the connection is
   active and the contact's key set arrives, if its root matches `k`, call `verify` with
   `in-person`; if not, show the alarm and do not verify.
6. **Sign and verify** (a "Sign" screen or a section of account): pick a file, sign it with
   an optional statement, download the bundle (`.htidp-signed.json`); open a bundle and its
   document, check it against the held key set of the contact whose root it names, and say
   who signed what and when, or why it fails (22's reasons), or "this root only" when no
   contact holds it.
7. **Vouches:** the owner's vouches (add a chain by pasting or opening a file, choose the
   views, remove); on a contact, the badge "acme.example vouches: Support, until 2027-03-01"
   shown only after the client has checked the whole chain against the domain's
   `/.well-known/htidp-org` itself, and a quiet failure line when it does not check.
8. **An organisation, for the demo:** a small screen that makes an organisation root (its
   own phrase), writes the `htidp-org` file to download, and issues a vouch for a subject
   root kid and key (pasted or taken from a contact). Plain and small; it is a tool, not a
   product.
9. Sealing has no screen until level 3; its module and tests are enough here.

Text in the app follows the user's rule: labels name things, buttons say what they do, no
sentences that explain or reassure. The phrase screen may say "Write these words down" and no
more. Match the existing look; the design pass and screenshots are part of the step.

## Tests

- `client/tests/vectors.html` (or a test run by Playwright) runs the crypto module in the
  browser against every vector file in `spec/vectors/`: phrase, key set, seq, signed request
  and response bases where the client needs them, safety number, vouch and refusals, sign and
  refusals, seal (open each case, refuse each refused one) and a seal-then-open round trip.
- `client/tests/flow.py` gains a level 2 flow: Alice and Bob set up keys, connect by the QR
  link with `#k=` (verified in person on the scanning side), compare safety numbers (equal on
  both), Alice signs a file and Bob verifies the bundle, Alice adds a vouch from an
  organisation the test serves at `/.well-known/htidp-org` and Bob sees the badge, Alice
  recovers on a second browser context with the phrase and revokes the first device, Bob sees
  the change. No console errors, no request off 127.0.0.1.
- Run the flow with `--alice python --bob python`, `--alice ts --bob go`, `--alice go --bob ts`.
- `shots.py` covers the new screens; check the screenshots yourself (390x844 and 1280x800,
  light and dark) and fix what looks wrong.

## Done when

- The vectors test passes in Chromium.
- `flow.py` passes for the three host pairs above, the level 1 flow included.
- Screenshots of every new screen checked; list them in the report with their paths.
- The level 2 suite still passes against python (`--hosts python`), if any host changed.
- No servers left running.

House rules: change files with the Edit tool, Write only for new files; never sed -i, awk,
perl -pi, heredocs or inline Python to change or write files. Do not commit or push. Report:
files, decisions (spec changes numbered from 123 in `spec/decisions.md`), test results, the
screenshot paths, what is thin.
