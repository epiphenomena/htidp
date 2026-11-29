# step 4: the client, level 1

Build `client/`: an installable web app (PWA) that is how people will first see HTIDP. It
talks JSON to the owner interface (`spec/12-owner.md`) of any host that follows
`hosts/README.md`, and uses the host-served pages for nothing. It must be clean, calm and
obviously useful in the first ten seconds; judge every screen by whether a stranger would
want it on their phone.

Read first: `spec/` (12-owner closely; 10 and 11 for what the data means),
`hosts/README.md`, `bearings/plan.md`, and the app text rule below.

## First: the slow owner pages

The suite found that the Python host's owner pages took 27 to 39 seconds once one account held
a suite's worth of connections (perhaps a hundred). Find the slow path (time it; look for a
query per row, a peer fetch or digest inside a list render, a template doing work), fix it,
and show the before and after numbers for an account with 200 connections. Host tests
(`cd hosts/python && uv run pytest`) and the suite (`cd suite && uv run pytest`) still pass.

## Constraints

- No framework, no build step: HTML, CSS and ES modules served as static files. Small
  vendored libraries are allowed in `client/vendor/` with their licence (a QR encoder; a QR
  decoder for browsers without `BarcodeDetector`). Nothing loaded from third parties.
- Works at phone width first, and well on a desktop. Light and dark by
  `prefers-color-scheme`. Accessible: real buttons and labels, focus states, contrast,
  keyboard use, `prefers-reduced-motion`.
- Service worker caches the app shell so it opens offline and shows the last-fetched
  contacts; manifest with icons (draw them as SVG, export PNG sizes).
- Navigation follows links and actions from the host's JSON, never hard-coded paths, except
  the base URL the user signs in to. Must-ignore: unknown members are ignored.
- State kept in the page is a cache; the host is the truth. Poll lists using `ETag` while
  visible (every 15 s) and on focus.
- App text rule (the user's): labels name things, buttons say what they do. No sentences
  that explain or reassure. If a fact matters, show it.

## Screens

1. **Sign in**: host URL and token (the proof-of-concept sign-in). Remembers several
   accounts; switch between them.
2. **Contacts**: the home screen. Each contact: photo or initials, name (petname over their
   name), one line of what they share, state (pending, one-sided, ended) shown plainly.
   Search. A large "Connect" button.
3. **Connect**: two halves. *Show*: pick a view, make an invite, show its QR code big, with
   copy-link and share-sheet (Web Share) and uses/expiry. *Scan*: camera scanner, or paste a
   link; preview the inviter's name, note and card from the invite (it allows CORS); pick
   the view to show them; accept. Then land on the new contact.
4. **Contact**: their card laid out well (tap a phone number to call, an email to write, an
   address to open in maps), when it was last fetched, refresh. What I share with them:
   their view and the per-entry `also`/`except` as toggles beside each of my entries, with
   the result shown ("they see: ..."). Rename, approve (when pending), end, download their
   vCard.
5. **My card**: entries grouped by property with labels; add, edit, remove; addresses as
   proper fields. Views as columns of toggles (entry by view), so sharing is one tap.
6. **Invites**: live invites, uses left, expiry, revoke.
7. **Account**: name, export, import, the host's URL.

## Demo data and screenshots

- `client/dev.sh` starts two Python hosts (8101 alice, 8102 bob) with
  `HTIDP_CLIENT_ORIGIN` set, serves `client/` on 8100, and seeds each account with a
  believable card and two or three views (a seed script over the owner JSON, kept in
  `client/seed.py` as a uv script).
- Check the result in a real browser, headless: `uv run --with playwright` (install the
  browser into the uv cache if needed). Take screenshots at 390x844 and 1280x800, light and
  dark, of every screen, into the scratchpad. Look at them and fix what looks wrong:
  spacing, alignment, truncation, contrast, empty states. Do this at least twice.
- A playwright script `client/tests/flow.py` runs the whole story: Alice makes an invite,
  Bob pastes the link, previews, accepts; both see each other; Alice shares one more entry
  with Bob through the toggles; Bob sees it after refresh; Bob ends it; Alice sees it ended.
  It must pass.

## Done when

- `client/tests/flow.py` passes against two Python hosts.
- Screenshots of every screen at both sizes in both themes exist in the scratchpad, and
  the report lists their paths.
- Lighthouse-style basics hold: installable (manifest and service worker), no console
  errors during the flow, no request to any third party.
- `client/README.md` says how to run it.

Touch only `client/` (and `hosts/python/` only if the host breaks the spec; then say so). Do
not commit. Report: files, flow result, screenshot paths, design choices made, and what is
left thin.
