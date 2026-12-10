# /// script
# dependencies = ["playwright"]
# ///
"""Screenshots of every screen, at phone and desktop width, light and dark.

    client/dev.sh &   uv run --script client/seed.py   uv run --script client/tests/shots.py OUT_DIR

Needs the seeded dev hosts. Prints console errors and any request that leaves 127.0.0.1.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = "http://127.0.0.1:8100/"
ALICE, BOB = "http://127.0.0.1:8101", "http://127.0.0.1:8102"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")
SIZES = {"phone": (390, 844), "desktop": (1280, 800)}
problems = []


# Level 2: the organisation's file is answered inside the browser (context.route); nothing leaves.
ORG_URL = "https://acme.example/.well-known/htidp-org"
DOC = {"name": "lease.txt", "mimeType": "text/plain", "buffer": b"Lease, 14 Elm St, version 2.\n"}
# Level 3: a file Alice sends Bob.
ROUTE = {"name": "sunday-ride.gpx", "mimeType": "application/gpx+xml",
         "buffer": b'<?xml version="1.0"?>\n<gpx version="1.1" creator="shots"><trk><name>Sunday</name></trk></gpx>\n' * 40}
# Accounts on Bob's host that set up keys, one for each pass, for the set-up screens.
FRESH = ["c", "d", "e", "g"]


def watch(page):
    page.on("console", lambda m: m.type == "error" and problems.append(f"console: {m.text}"))
    page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    page.on("request", lambda r: r.url.startswith(("http://127.0.0.1", "data:", "blob:")) or r.url == ORG_URL
            or problems.append(f"third party: {r.url}"))


def sign_in(page, base, token, wait=".contact-row"):
    page.goto(APP + "#/signin")
    page.fill("input[name=base]", base)
    page.fill("input[name=token]", token)
    page.click("button[type=submit]")
    page.wait_for_url("**/#/")
    if wait:
        page.wait_for_selector(wait)


def serve_org(ctx, body):
    ctx.route(ORG_URL, lambda route: route.fulfill(status=200, body=body,
              headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}))


def set_up_keys(page, device, tag=None):
    """Sets up keys from the keys page; shoots each step when tag is given. Returns the phrase."""
    page.goto(APP + "#/keys")
    page.wait_for_selector("text=Set up keys")
    if tag:
        shoot(page, "13-keys-none", tag)
    page.click("a:has-text('Set up keys')")
    page.wait_for_selector(".words li span >> nth=23")
    words = page.locator(".words li span").all_text_contents()
    if tag:
        shoot(page, "14-keys-words", tag)
    page.click("button:has-text('Next')")
    page.wait_for_selector(".fields-3 input >> nth=2")
    for inp in page.locator(".fields-3 input").all():
        inp.fill(words[int(inp.get_attribute("name").split("-")[1]) - 1])
    page.fill("input[name=device]", device)
    if tag:
        shoot(page, "15-keys-check", tag)
    page.click("button:has-text('Publish')")
    page.wait_for_selector(f".key-row:has-text('{device}')")
    if tag:
        shoot(page, "16-keys", tag)
    return " ".join(words)


def add_vouch(page, token):
    page.goto(APP + "#/vouches")
    page.wait_for_selector("textarea[name=chain]")
    page.fill("textarea[name=chain]", token)
    for box in page.locator("form .check-row").all():
        box.click()
    page.click("button:has-text('Add')")
    page.wait_for_selector(".vouch-row")


def issue(page, subject, role):
    page.select_option("select[name=subject]", label=subject)
    page.fill("input[name=role]", role)
    page.click("button:has-text('Issue vouch')")
    page.wait_for_selector("[data-vouch]")
    token = page.text_content("[data-vouch]").strip()
    page.evaluate("document.querySelector('[data-vouch]').closest('.issued').remove()")
    return token


def level2_seed(browser):
    """Keys for Alice and Bob, an organisation that vouches for both, and a bundle Bob signed."""
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
    page = ctx.new_page()
    watch(page)
    sign_in(page, BOB, "b")
    bob_phrase = set_up_keys(page, "iPhone 15")
    sign_in(page, ALICE, "a")
    set_up_keys(page, "ThinkPad")
    page.goto(APP + "#/org")
    page.fill("input[name=domain]", "acme.example")
    page.click("button:has-text('Make root')")
    page.click("button:has-text('Done')")
    with page.expect_download() as dl:
        page.click("button:has-text('Download htidp-org')")
    org_file = Path(dl.value.path()).read_bytes()
    serve_org(ctx, org_file)
    mine = issue(page, "Me", "Support")
    # Bob's key set reaches Alice's host by the connection.
    for _ in range(60):
        page.goto(APP + "#/org")
        page.wait_for_selector("select[name=subject]")
        if page.locator("select[name=subject] option", has_text="Bob Okafor").count():
            break
        page.wait_for_timeout(1000)
    bobs = issue(page, "Bob Okafor", "Architect")
    add_vouch(page, mine)
    sign_in(page, BOB, "b")
    add_vouch(page, bobs)
    page.goto(APP + "#/sign")
    page.set_input_files("input[name=file]", DOC)
    page.fill("textarea[name=statement]", "Signed for the lease file.")
    with page.expect_download() as dl:
        page.click("button:has-text('Sign and download')")
    bundle = Path(dl.value.path()).read_bytes()
    # The device keys live in this context's IndexedDB, so level 3 goes on in it.
    return bob_phrase, org_file, bundle, page


def open_thread(page, name, timeout=60000):
    """Opens the conversation with name from the contact's Message button and waits for a composer.
    (The Messages tab lists only conversations that have a message.)"""
    page.goto(APP + "#/")
    page.click(f".contact-row:has-text('{name}')", timeout=timeout)
    page.click("[data-message]", timeout=timeout)
    page.wait_for_selector("[data-composer], .composer-note", timeout=timeout)


def send(page, text, urgency=None):
    if urgency and page.locator("select[name=urgency]").count():
        page.select_option("select[name=urgency]", urgency)
    page.fill("textarea[name=text]", text)
    page.click("button[aria-label=Send]")
    page.wait_for_selector(f".bubble.out:has-text({text!r}) [data-delivery]")


def level3_seed(page):
    """A sealed conversation between Alice and Bob, sent from the browser that holds both keys."""
    sign_in(page, BOB, "b")
    # Bob's composer seals only once Alice's key set has reached his host.
    for _ in range(60):
        open_thread(page, "Alice Moreno")
        if page.locator("button[aria-label='Attach file']").count():
            break
        page.wait_for_timeout(1000)
    send(page, "Are we still on for the ride Sunday?")
    send(page, "I can bring the pump.")
    sign_in(page, ALICE, "a")
    open_thread(page, "Bob Okafor")
    page.wait_for_selector("button[aria-label='Attach file']", timeout=60000)
    send(page, "Yes. Meet at the co-op at 8:30.", "interrupt")
    page.set_input_files("input[name=file]", ROUTE)
    page.click("button[aria-label=Send]")
    page.wait_for_selector(".bubble.out[data-kind=file] [data-delivery]")
    send(page, "Wrong turn on that map, ignore it")
    mine = page.locator(".bubble.out", has_text="Wrong turn")
    mine.locator(".body").click()
    mine.locator("button:has-text('Retract')").click()
    page.wait_for_selector(".bubble.out.is-gone")
    sign_in(page, BOB, "b")
    open_thread(page, "Alice Moreno")
    page.wait_for_selector(".bubble.in[data-kind=file]")
    send(page, "Got the route. See you there.")
    sign_in(page, ALICE, "a")


def level3_shots(page, tag):
    """Alice's level 3 screens. She is signed in."""
    page.goto(APP + "#/m")
    page.wait_for_selector("a.thread")
    shoot(page, "29-messages", tag)
    open_thread(page, "Bob Okafor")
    page.wait_for_selector(".bubble.in[data-kind=text]")
    shoot(page, "30-conversation-sealed", tag)
    page.fill("textarea[name=text]", "Is the forecast still dry?")
    page.set_input_files("input[name=file]", ROUTE)
    shoot(page, "31-composer", tag)
    open_thread(page, "Carol (clinic)")
    page.wait_for_selector(".bubble.in")
    shoot(page, "32-conversation-plain", tag)
    page.goto(APP + "#/")
    page.click(".contact-row:has-text('Bob Okafor')")
    page.wait_for_selector("[data-policy]")
    page.locator("[data-policy]").scroll_into_view_if_needed()
    shoot(page, "33-contact-policy", tag)
    page.goto(APP + "#/requests")
    page.wait_for_selector(".request")
    shoot(page, "34-requests", tag)
    page.locator(".request >> nth=0").locator("button:has-text('Invite')").click()
    page.wait_for_selector("dialog[open]")
    shoot(page, "35-request-invite", tag)
    page.keyboard.press("Escape")
    page.goto(APP + "#/card")
    page.wait_for_selector(".grid-card")
    page.click(".grid-card th button:has-text('Friends')")
    page.wait_for_selector("dialog[open] .sheet-policy")
    shoot(page, "36-view-policy", tag)
    page.keyboard.press("Escape")
    page.goto(APP + "#/account")
    page.wait_for_selector("[data-push]")
    page.locator("[data-digest]").scroll_into_view_if_needed()
    shoot(page, "37-account-notifications", tag)


def bob_page(page):
    """Bob, in a second tab of the browser that holds both device keys. Each tab keeps the account
    it signed in with until it reloads, so Alice's tab stays Alice."""
    bob = page.context.new_page()
    watch(bob)
    sign_in(bob, BOB, "b")
    return bob


def place(alice, bob, kind):
    """Alice calls Bob from his contact screen and Bob answers. Returns when both are connected."""
    # Never reload Alice's tab: it would start again as the account signed in last, Bob.
    for _ in range(60):
        alice.goto(APP + "#/")
        alice.click(".contact-row:has-text('Bob Okafor')")
        alice.wait_for_selector("[data-message]")
        settle(alice)
        if alice.locator(f"button.call-btn[data-call={kind}]").count():
            break
        alice.wait_for_timeout(1000)
    alice.click(f"button.call-btn[data-call={kind}]")
    bob.wait_for_selector(".call-screen[data-call-state=ringing]", timeout=30000)


def answer(alice, bob):
    bob.click(".call-screen button[aria-label=Answer]")
    for page in (alice, bob):
        page.wait_for_selector(".call-screen[data-call-state=connected]", timeout=30000)


def hang_up(alice, bob):
    alice.click(".call-screen button[aria-label='Hang up']")
    for page in (alice, bob):
        page.wait_for_selector(".call-screen", state="detached", timeout=20000)


def level4_shots(alice, bob, tag):
    """The incoming call, a video call, an audio call, companion mode with the strip and the reply
    form, and the call log. Alice calls; Bob answers."""
    place(alice, bob, "video")
    bob.wait_for_timeout(600)
    shoot_screen(bob, "38-incoming-call", tag)
    answer(alice, bob)
    alice.wait_for_function("""() => { const v = document.querySelector('.call-screen video[data-remote]');
        return v && v.videoWidth > 0 && !v.paused; }""", timeout=20000)
    alice.wait_for_timeout(2500)
    shoot_screen(alice, "39-video-call", tag)
    hang_up(alice, bob)
    place(alice, bob, "audio")
    answer(alice, bob)
    alice.wait_for_timeout(1500)
    shoot_screen(alice, "40-audio-call", tag)
    hang_up(alice, bob)
    place(alice, bob, "data")
    answer(alice, bob)
    alice.fill(".call-screen input[name=strip-text]", "Sending the route now")
    alice.press(".call-screen input[name=strip-text]", "Enter")
    alice.set_input_files(".call-screen input[name=strip-file]", ROUTE)
    bob.wait_for_selector(".call-screen a[data-strip-file]", timeout=15000)
    alice.click(".call-screen [data-ask-address]")
    bob.click(".call-screen li.in[data-strip-kind=request] [data-send-details]", timeout=15000)
    bob.wait_for_selector("dialog[open] [data-send-reply]")
    shoot_screen(bob, "42-reply-form", tag)
    bob.click("dialog[open] [data-send-reply]")
    alice.wait_for_selector(".call-screen li.in[data-strip-kind=reply]", timeout=15000)
    shoot_screen(alice, "41-companion", tag)
    hang_up(alice, bob)
    alice.goto(APP + "#/")
    open_thread(alice, "Bob Okafor")
    alice.wait_for_selector(".bubble.call[data-outcome=answered]")
    alice.locator(".bubble.call >> nth=-1").scroll_into_view_if_needed()
    shoot(alice, "43-call-log", tag)


def level2_shots(page, tag, n, bob_phrase, bundle):
    # Set up keys, on an account that has none.
    sign_in(page, BOB, FRESH[n], wait=None)
    set_up_keys(page, "Pixel 8", tag)
    # Bob adds this device from his phrase.
    sign_in(page, BOB, "b")
    page.goto(APP + "#/keys")
    page.wait_for_selector("text=Add this device")
    page.click("a:has-text('Add this device')")
    page.wait_for_selector("input[name=w24]")
    words = bob_phrase.split(" ")
    page.fill("input[name=w1]", " ".join(words[:9]))
    page.locator("input[name=w10]").press_sequentially(words[9][:2])
    page.wait_for_timeout(200)
    shoot(page, "17-keys-phrase", tag)
    page.fill("input[name=w1]", bob_phrase)
    page.click("button:has-text('Next')")
    page.wait_for_selector("input[name=device]")
    device = {"phone-light": "iPad", "desktop-light": "MacBook", "phone-dark": "Pixel 7", "desktop-dark": "Office PC"}[tag]
    page.fill("input[name=device]", device)
    shoot(page, "18-keys-device", tag)
    page.click("button:has-text('Publish')")
    page.wait_for_selector(f".key-row:has-text('{device}')")
    shoot(page, "19-keys-devices", tag)
    # Alice sees Bob's keys: the badge, the changed devices, and (made up here) a QR mismatch.
    sign_in(page, ALICE, "a")
    page.click(".contact-row:has-text('Bob Okafor')")
    page.wait_for_selector(".keys-section")
    page.evaluate("""() => {
      const raw = localStorage.getItem('htidp.current');
      let acct; try { acct = JSON.parse(raw); } catch { acct = raw; }
      const id = location.hash.split('/')[2];
      localStorage.setItem(`htidp.inperson.${acct}.${id}`, JSON.stringify({ kid: 'sha256:' + 'Q'.repeat(43), mismatch: true }));
    }""")
    for _ in range(40):
        page.reload()
        page.wait_for_selector(".keys-section")
        if page.locator("[data-changes]").count():
            break
        page.wait_for_timeout(1000)
    shoot(page, "20-contact-keys", tag)
    page.click(".keys-section button:has-text('Verify')")
    page.wait_for_selector("dialog[open]")
    shoot(page, "21-contact-verify", tag)
    page.keyboard.press("Escape")
    page.goto(APP + "#/sign")
    page.wait_for_selector("input[name=bundle]")
    page.set_input_files("input[name=bundle]", {"name": "lease.txt.htidp.json", "mimeType": "application/json", "buffer": bundle})
    page.set_input_files("input[name=document]", DOC)
    page.click("button:has-text('Check')")
    page.wait_for_selector("[data-result]")
    shoot(page, "22-sign-checked", tag)
    page.set_input_files("input[name=document]", {**DOC, "buffer": b"Lease, 14 Elm St, version 3.\n"})
    page.click("button:has-text('Check')")
    page.wait_for_selector("[data-result=refused]")
    shoot(page, "23-sign-refused", tag)
    page.goto(APP + "#/vouches")
    page.wait_for_selector(".vouch-row")
    shoot(page, "24-vouches", tag)
    page.goto(APP + "#/org")
    page.wait_for_selector("input[name=domain]")
    shoot(page, "25-org-new", tag)
    page.fill("input[name=domain]", "lin.example")
    page.click("button:has-text('Make root')")
    page.wait_for_selector(".words li >> nth=23")
    shoot(page, "26-org-words", tag)
    page.click("button:has-text('Done')")
    page.wait_for_selector("select[name=subject]")
    page.select_option("select[name=subject]", label="Bob Okafor")
    page.fill("input[name=role]", "Partner")
    page.click("button:has-text('Issue vouch')")
    page.wait_for_selector("[data-vouch]")
    shoot(page, "27-org-issued", tag)
    page.goto(APP + "#/keys")
    page.wait_for_selector("text=Add this device")
    shoot(page, "28-keys-not-added", tag)


def settle(page):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(250)


def shoot_screen(page, name, tag):
    """A full-screen overlay (the call screen) at the viewport's own size."""
    settle(page)
    page.screenshot(path=str(OUT / f"{name}-{tag}.png"))


def shoot(page, name, tag):
    settle(page)
    # The whole page, with fixed bars where a phone shows them: grow the viewport, not full_page.
    size = page.viewport_size
    tall = page.evaluate("document.documentElement.scrollHeight")
    if tall > size["height"]:
        page.set_viewport_size({"width": size["width"], "height": tall})
        page.wait_for_timeout(150)
    page.screenshot(path=str(OUT / f"{name}-{tag}.png"))
    page.set_viewport_size(size)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        # Level 4: a fake camera and microphone, and host candidates as addresses, so two tabs
        # connect with no STUN server (decision 233).
        browser = p.chromium.launch(args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            "--disable-features=WebRtcHideLocalIpsWithMdns", "--autoplay-policy=no-user-gesture-required"])
        alice_invite = None
        bob_phrase, org_file, bundle, keyed = level2_seed(browser)
        keyed.context.grant_permissions(["camera", "microphone"])
        level3_seed(keyed)
        # Levels 3 and 4 are shot in the seeding browser, which holds the device keys that open the
        # messages and the calls.
        bob = bob_page(keyed)
        for scheme in ("light", "dark"):
            for page in (keyed, bob):
                page.emulate_media(color_scheme=scheme)
            for size, (w, h) in SIZES.items():
                for page in (keyed, bob):
                    page.set_viewport_size({"width": w, "height": h})
                level3_shots(keyed, f"{size}-{scheme}")
                level4_shots(keyed, bob, f"{size}-{scheme}")
        keyed.context.close()
        n = 0
        for scheme in ("light", "dark"):
            for size, (w, h) in SIZES.items():
                tag = f"{size}-{scheme}"
                ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme,
                                          device_scale_factor=2 if size == "phone" else 1)
                serve_org(ctx, org_file)
                page = ctx.new_page()
                watch(page)
                page.goto(APP)
                page.wait_for_selector("input[name=base]")
                shoot(page, "01-signin", tag)
                sign_in(page, ALICE, "a")
                shoot(page, "02-contacts", tag)
                page.click(".contact-row:has-text('Bob Okafor')")
                page.wait_for_selector(".share-rows")
                page.wait_for_selector("[data-notes] li[data-property=adr]")  # seed.py's notes, from the host
                shoot(page, "03-contact", tag)
                page.goto(APP + "#/")
                page.click(".contact-row:has-text('Dan Reyes')")
                page.wait_for_selector(".share-rows")
                shoot(page, "04-contact-to-approve", tag)
                page.goto(APP + "#/card")
                page.wait_for_selector(".grid-card")
                shoot(page, "05-mycard", tag)
                page.click(".grid-card td.entry button >> nth=7")
                page.wait_for_selector("dialog[open]")
                shoot(page, "06-mycard-edit", tag)
                page.keyboard.press("Escape")
                page.goto(APP + "#/invites")
                page.wait_for_selector(".invite-row")
                shoot(page, "07-invites", tag)
                page.goto(APP + "#/account")
                page.wait_for_selector(".kv")
                shoot(page, "08-account", tag)
                page.goto(APP + "#/connect/show")
                page.wait_for_selector("text=Make invite")
                shoot(page, "09-connect-show", tag)
                page.click("button:has-text('Make invite')")
                page.wait_for_selector("[data-invite-url]")
                alice_invite = alice_invite or page.text_content("[data-invite-url]").strip()
                shoot(page, "10-connect-invite", tag)
                # Bob reads Alice's invite.
                sign_in(page, BOB, "b")
                page.goto(APP + "#/connect/scan")
                page.wait_for_selector("input[aria-label='Invite link']")
                shoot(page, "11-connect-scan", tag)
                page.fill("input[aria-label='Invite link']", alice_invite)
                page.click("button:has-text('Preview')")
                try:
                    page.wait_for_selector("text=Connect with", timeout=10000)
                except Exception:
                    page.screenshot(path=str(OUT / "failed.png"))
                    print("\n".join(problems))
                    raise
                shoot(page, "12-connect-preview", tag)
                level2_shots(page, tag, n, bob_phrase, bundle)
                n += 1
                ctx.close()
        browser.close()
    for line in problems:
        print(line)
    print(f"{len(list(OUT.glob('*.png')))} screenshots in {OUT}; {len(problems)} problems")


if __name__ == "__main__":
    main()
