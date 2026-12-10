# /// script
# dependencies = ["playwright", "httpx", "cryptography"]
# ///
"""The connect flow, end to end, through the client in a headless browser.

    uv run --script client/tests/flow.py [--alice python] [--bob python]

Starts its own two hosts (alice on 8111, bob on 8112, data in memory) and serves the client on
8110. --alice and --bob pick each host by its directory under hosts/ (default python), so
`--alice ts` puts Alice on the Workers host. The ports do not touch client/dev.sh's. Fails on any console error, any page error, or
any request that leaves 127.0.0.1.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from playwright.sync_api import expect, sync_playwright

CLIENT = Path(__file__).resolve().parent.parent
HOSTS = CLIENT.parent / "hosts"


def host_arg(flag: str) -> str:
    """The host kind after --alice or --bob on the command line, or python."""
    args = sys.argv[1:]
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else "python"


KINDS = {"alice": host_arg("--alice"), "bob": host_arg("--bob")}
APP_PORT, ALICE_PORT, BOB_PORT = 8110, 8111, 8112
APP = f"http://127.0.0.1:{APP_PORT}/"
ALICE, BOB = f"http://127.0.0.1:{ALICE_PORT}", f"http://127.0.0.1:{BOB_PORT}"
SHOTS = Path(os.environ["FLOW_SHOTS"]) if os.environ.get("FLOW_SHOTS") else None
# The organisation's file. The test answers it from inside the browser (context.route), so no
# request leaves the machine; the off-box check lets this one URL through.
ORG_URL = "https://acme.example/.well-known/htidp-org"

# Draws the invite QR on a canvas and reads it back with the vendored jsQR.
READ_QR = """async () => {
  const svg = document.querySelector('.qr[data-keyed] svg');
  const img = new Image();
  img.src = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml' }));
  await img.decode();
  const c = document.createElement('canvas');
  c.width = c.height = 600;
  const g = c.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, 600, 600); g.drawImage(img, 50, 50, 500, 500);
  if (!self.jsQR) await new Promise((ok, no) => {
    const s = document.createElement('script'); s.src = 'vendor/jsQR.js'; s.onload = ok; s.onerror = no; document.head.append(s);
  });
  return self.jsQR(g.getImageData(0, 0, 600, 600).data, 600, 600)?.data;
}"""

# -- push, without a push service. The browser's subscribe is stubbed to answer an endpoint served
# here, with a key pair made here; the host's RFC 8291 push lands on that endpoint, is opened
# below, and handed to the service worker by DevTools (ServiceWorker.deliverPushMessage).
PUSH_PORT = 8113
PUSH_URL = f"http://127.0.0.1:{PUSH_PORT}/push/bob"
PUSHED: list[bytes] = []


class PushSink(BaseHTTPRequestHandler):
    def do_POST(self):
        PUSHED.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        self.send_response(201)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _hmac(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


class PushDevice:
    """The browser's half of Web Push: a P-256 key pair and a 16-byte secret."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.auth = os.urandom(16)

    def open(self, body: bytes) -> bytes:
        """RFC 8291 with RFC 8188 aes128gcm, one record."""
        salt, idlen = body[:16], body[20]
        as_public, ct = body[21:21 + idlen], body[21 + idlen:]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
        ikm = _hmac(_hmac(self.auth, shared), b"WebPush: info\x00" + self.public + as_public + b"\x01")[:32]
        prk = _hmac(salt, ikm)
        cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
        nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
        plain = AESGCM(cek).decrypt(nonce, ct, None).rstrip(b"\x00")
        assert plain.endswith(b"\x02"), "last record delimiter"
        return plain[:-1]

    def stub(self) -> str:
        """An init script: PushManager answers this device, kept per tab in sessionStorage."""
        return """(() => {
  const un = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
  const make = () => ({ endpoint: %s, getKey: (n) => un(n === 'auth' ? %s : %s).buffer,
    unsubscribe: async () => { sessionStorage.removeItem('stub-push'); return true; } });
  PushManager.prototype.subscribe = async function () { sessionStorage.setItem('stub-push', '1'); return make(); };
  PushManager.prototype.getSubscription = async function () { return sessionStorage.getItem('stub-push') ? make() : null; };
})();""" % (json.dumps(PUSH_URL), json.dumps(b64u(self.auth)), json.dumps(b64u(self.public)))


def until(page, check, timeout=20.0, what="a condition"):
    """Waits in the page's own clock until check() is true."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = check()
        if got:
            return got
        page.wait_for_timeout(200)
    raise AssertionError(f"timed out waiting for {what}")


def start():
    procs = []
    # Carol, on Bob's host, never sets up keys: the plain pair of level 3.
    for port, acct, kind in ((ALICE_PORT, "alice:a", KINDS["alice"]), (BOB_PORT, "bob:b,carol:c", KINDS["bob"])):
        env = dict(os.environ, PORT=str(port), HTIDP_BASE_URL=f"http://127.0.0.1:{port}", HTIDP_DEV="1",
                   HTIDP_ACCOUNTS=acct, HTIDP_DATA="", HTIDP_CLIENT_ORIGIN=APP.rstrip("/"))
        procs.append(subprocess.Popen([str(HOSTS / kind / "run")], env=env, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
    procs.append(subprocess.Popen([sys.executable, "-m", "http.server", str(APP_PORT), "--bind", "127.0.0.1",
                                   "--directory", str(CLIENT)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for url in (ALICE + "/healthz", BOB + "/healthz", APP):
        for _ in range(600):  # 120 s: the Workers host may install its node modules first
            try:
                if httpx.get(url, timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        else:
            raise SystemExit(f"{url} did not start")
    return procs


def setup():
    """Names and a few entries, by the owner interface; a view "Basic" holding only the email."""
    for base, token, name, extra in ((ALICE, "a", "Alice Flow", [("tel", "+15125550100", "mobile"), ("email", "alice@flow.example", "")]),
                                     (BOB, "b", "Bob Flow", [("email", "bob@flow.example", "")])):
        c = httpx.Client(headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, follow_redirects=True)
        owner = c.get(base + "/").json()
        c.post(owner["actions"]["update"]["href"], json={"name": name}).raise_for_status()
        card = c.get(owner["links"]["card"]["href"]).json()
        for e in card["entries"]:
            if e["property"] == "name":
                c.post(e["actions"]["update"]["href"], json={"value": name}).raise_for_status()
        for prop, value, label in extra:
            c.post(card["actions"]["add-entry"]["href"], json={"property": prop, "value": value, "label": label}).raise_for_status()
        card = c.get(owner["links"]["card"]["href"]).json()
        email = [e["id"] for e in card["entries"] if e["property"] == "email"]
        views = c.get(owner["links"]["views"]["href"]).json()
        c.post(views["actions"]["create"]["href"], json={"name": "Basic", "entries": email}).raise_for_status()


def main():
    procs = start()
    sink = ThreadingHTTPServer(("127.0.0.1", PUSH_PORT), PushSink)
    threading.Thread(target=sink.serve_forever, daemon=True).start()
    problems = []
    step = "start"
    try:
        setup()
        with sync_playwright() as p:
            # The full Chromium in headless mode: the headless shell has no notifications.
            # Level 4: a fake camera and microphone, granted without asking; host candidates as
            # addresses, not mDNS names, so two contexts on one machine connect with no STUN server;
            # and video that plays without a tap.
            browser = p.chromium.launch(channel="chromium", args=[
                "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                "--disable-features=WebRtcHideLocalIpsWithMdns", "--autoplay-policy=no-user-gesture-required"])

            def person(base, token):
                ctx = browser.new_context(viewport={"width": 390, "height": 844}, permissions=["camera", "microphone"])
                page = watch(ctx.new_page())
                page.goto(APP + "#/signin")
                page.fill("input[name=base]", base)
                page.fill("input[name=token]", token)
                page.click("button[type=submit]")
                page.wait_for_url("**/#/")
                return page

            def watch(page):
                # A redraw fetches the requests list, then each request in it; when Invite or Delete
                # removes one between the two, its fetch is 404 and the row is dropped. The browser
                # logs that 404 though the screen handles it, so it alone is not a problem.
                page.on("console", lambda m: m.type == "error"
                        and not ("404" in m.text and re.search(r"/requests/[^/]+$", m.location.get("url", "")))
                        and problems.append(f"console: {m.text} at {m.location.get('url', '?')} on {page.url}"))
                page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
                page.on("request", lambda r: r.url.startswith(("http://127.0.0.1", "data:", "blob:")) or r.url == ORG_URL
                        or problems.append(f"third party: {r.url}"))
                return page

            step = "sign in"
            alice, bob = person(ALICE, "a"), person(BOB, "b")

            step = "Alice makes an invite"
            alice.goto(APP + "#/connect/show")
            alice.click(".segmented label:has-text('Basic')")
            alice.click("button:has-text('Make invite')")
            link = alice.text_content("[data-invite-url]").strip()
            assert link.startswith(ALICE + "/i/"), link

            step = "Bob previews and accepts"
            bob.goto(APP + "#/connect/scan")
            bob.fill("input[aria-label='Invite link']", link)
            bob.click("button:has-text('Preview')")
            expect(bob.locator(".preview-head")).to_contain_text("Alice Flow")
            expect(bob.locator(".panel").first).to_contain_text("alice@flow.example")
            bob.click("button:has-text('Connect with Alice Flow')")
            bob.wait_for_url("**/#/c/*")
            expect(bob.locator(".hero h1")).to_have_text("Alice Flow")

            step = "both see each other"
            alice.goto(APP + "#/")
            expect(alice.locator(".contact-row", has_text="Bob Flow")).to_be_visible(timeout=20000)
            bob.goto(APP + "#/")
            expect(bob.locator(".contact-row", has_text="Alice Flow")).to_be_visible()

            step = "installable"
            cdp = alice.context.new_cdp_session(alice)
            # A test context is incognito to the full Chromium; that one error is the test's, not the app's.
            errors = [e for e in cdp.send("Page.getInstallabilityErrors")["installabilityErrors"] if e["errorId"] != "in-incognito"]
            assert not errors, errors
            manifest = cdp.send("Page.getAppManifest")
            assert not manifest.get("errors"), manifest["errors"]

            step = "Alice opens offline and sees the last-fetched contacts"
            alice.evaluate("navigator.serviceWorker.ready.then(() => true)")
            alice.reload()
            expect(alice.locator(".contact-row", has_text="Bob Flow")).to_be_visible()
            alice.context.set_offline(True)
            alice.reload()
            expect(alice.locator(".contact-row", has_text="Bob Flow")).to_be_visible()
            expect(alice.locator("p.offline")).to_be_visible()
            alice.context.set_offline(False)
            alice.goto(APP + "#/")
            if any("ERR_INTERNET_DISCONNECTED" in p for p in problems):
                problems[:] = [p for p in problems if "ERR_INTERNET_DISCONNECTED" not in p]

            step = "Alice shares her phone with Bob"
            alice.click(".contact-row:has-text('Bob Flow')")
            row = alice.locator(".share-rows li", has_text="512-555-0100")
            expect(row.locator("input")).not_to_be_checked()
            row.locator(".switch").click()
            expect(alice.locator(".share-rows li", has_text="512-555-0100").locator("input")).to_be_checked()
            expect(alice.locator(".share-rows li", has_text="512-555-0100")).to_contain_text("Added")
            expect(alice.locator(".they-see")).to_contain_text("512-555-0100")

            step = "Bob's host fetches it on Alice's changed"
            bob.click(".contact-row:has-text('Alice Flow')")
            expect(bob.locator(".hero h1")).to_have_text("Alice Flow")
            # Whether the card shows the phone before Refresh is a race: Alice's host posts
            # `changed` (10 section 5.1), and Bob's host fetches on it. So wait for that fetch,
            # and test Refresh by the time of the fetch it makes (decision 248).
            def phone_shown():
                bob.reload()
                bob.locator(".hero h1").wait_for()
                return "512-555-0100" in bob.locator(".panel").first.inner_text()
            until(bob, phone_shown, 60, "the phone at Bob's after Alice's changed")

            step = "Bob refreshes: his host fetches Alice's side again"
            fetched = bob.locator(".meta:has(button:has-text('Refresh')) time")
            before = fetched.get_attribute("datetime")
            # Hosts give times to the second: start the Refresh in a later second than the last fetch.
            time.sleep(1.1)
            pressed = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            bob.click("button:has-text('Refresh')")
            until(bob, lambda: (fetched.get_attribute("datetime") or "") >= pressed, 20,
                  f"a fetch at or after {pressed} on Refresh (it was {before})")
            expect(bob.locator(".panel").first).to_contain_text("512-555-0100")

            step = "Bob ends it"
            bob.click("button:has-text('End')")
            bob.click("dialog[open] button:has-text('End')")
            expect(bob.locator(".hero .badge")).to_have_text("Ended")

            step = "Alice sees it ended"
            alice.goto(APP + "#/")
            expect(alice.locator(".contact-row", has_text="Bob Flow")).to_contain_text("Ended", timeout=40000)
            if SHOTS:
                alice.screenshot(path=str(SHOTS / "flow-alice-end.png"))

            # -- level 2
            def set_up_keys(page, device):
                page.goto(APP + "#/keys")
                page.click("a:has-text('Set up keys')")
                expect(page.locator(".words li span")).to_have_count(24)
                words = page.locator(".words li span").all_text_contents()
                assert len(words) == 24, words
                page.click("button:has-text('Next')")
                expect(page.locator(".fields-3 input")).to_have_count(3)
                for inp in page.locator(".fields-3 input").all():
                    inp.fill(words[int(inp.get_attribute("name").split("-")[1]) - 1])
                page.fill("input[name=device]", device)
                page.click("button:has-text('Publish')")
                published(page, device)
                return " ".join(words)

            def published(page, device):
                """Waits for the device on the keys page, or fails with the form's error."""
                row, err = page.locator(".key-row", has_text=device), page.locator(".error-text:visible")
                expect(row.or_(err)).to_be_visible()
                assert not err.count(), err.text_content()
                assert page.url.endswith("#/keys"), page.url

            step = "L2: Alice and Bob set up keys"
            phrase = set_up_keys(alice, "Phone")
            bob_phrase = set_up_keys(bob, "Desk")

            step = "L2: Alice's QR carries her root kid; the link does not"
            alice.goto(APP + "#/connect/show")
            alice.click(".segmented label:has-text('Basic')")
            alice.click("button:has-text('Make invite')")
            expect(alice.locator(".qr[data-keyed]")).to_be_visible()
            plain = alice.text_content("[data-invite-url]").strip()
            assert "#" not in plain, plain
            scanned = alice.evaluate(READ_QR)
            assert scanned and scanned.startswith(plain + "#k=sha256:"), (scanned, plain)

            step = "L2: Bob scans it and accepts"
            bob.goto(APP + "#/connect/scan")
            bob.fill("input[aria-label='Invite link']", scanned)
            bob.click("button:has-text('Preview')")
            expect(bob.locator("[data-k]")).to_be_visible()
            bob.click("button:has-text('Connect with Alice Flow')")
            bob.wait_for_url("**/#/c/*")
            bob_conn = bob.url

            step = "L2: Bob's side verifies in person when Alice's key set arrives"
            expect(bob.locator("[data-verified]")).to_contain_text("Met in person", timeout=40000)
            expect(bob.locator(".alarm")).to_have_count(0)

            step = "L2: safety numbers match"
            alice.goto(APP + "#/")
            alice.click(".contact-row:not(.is-ended):has-text('Bob Flow')")
            alice.wait_for_url("**/#/c/*")
            alice_conn = alice.url
            expect(alice.locator("[data-safety-number]")).to_be_visible(timeout=40000)
            expect(alice.locator("[data-verified]")).to_contain_text("Not verified")
            a_sn = alice.get_attribute("[data-safety-number]", "data-safety-number")
            b_sn = bob.get_attribute("[data-safety-number]", "data-safety-number")
            assert a_sn == b_sn and len(a_sn.split(" ")) == 12, (a_sn, b_sn)

            step = "L2: Alice signs a file"
            doc = {"name": "terms.txt", "mimeType": "text/plain", "buffer": b"Terms, version 3.\n"}
            alice.goto(APP + "#/sign")
            alice.set_input_files("input[name=file]", doc)
            alice.fill("textarea[name=statement]", "I agree to these terms.")
            with alice.expect_download() as dl:
                alice.click("button:has-text('Sign and download')")
            assert dl.value.suggested_filename == "terms.txt.htidp.json", dl.value.suggested_filename
            bundle = Path(dl.value.path()).read_bytes()

            step = "L2: Bob checks it"
            bob.goto(APP + "#/sign")
            bob.set_input_files("input[name=bundle]", {"name": "terms.txt.htidp.json", "mimeType": "application/json", "buffer": bundle})
            bob.set_input_files("input[name=document]", doc)
            bob.click("button:has-text('Check')")
            result = bob.locator("[data-result]")
            expect(result).to_have_attribute("data-result", "verified")
            expect(result).to_contain_text("Signed by Alice Flow")
            expect(result).to_contain_text("I agree to these terms.")
            bob.set_input_files("input[name=document]", {**doc, "buffer": b"Terms, version 4.\n"})
            bob.click("button:has-text('Check')")
            expect(result).to_have_attribute("data-result", "refused")
            expect(result).to_contain_text("Not this document")

            step = "L2: Alice makes an organisation and writes its file"
            alice.goto(APP + "#/org")
            alice.fill("input[name=domain]", "acme.example")
            alice.click("button:has-text('Make root')")
            expect(alice.locator(".words li")).to_have_count(24)
            alice.click("button:has-text('Done')")
            with alice.expect_download() as dl:
                alice.click("button:has-text('Download htidp-org')")
            org_file = Path(dl.value.path()).read_bytes()
            for page in (alice, bob):
                page.context.route(ORG_URL, lambda route: route.fulfill(status=200, body=org_file,
                                   headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}))

            step = "L2: the organisation vouches for Alice, and she shows it in Basic"
            alice.select_option("select[name=subject]", label="Me")
            alice.fill("input[name=role]", "Support")
            alice.click("button:has-text('Issue vouch')")
            token = alice.text_content("[data-vouch]").strip()
            alice.goto(APP + "#/vouches")
            alice.fill("textarea[name=chain]", token)
            alice.click("form label.check-row:has-text('Basic')")
            alice.click("button:has-text('Add')")
            expect(alice.locator(".vouch-row", has_text="acme.example")).to_contain_text("Basic")

            step = "L2: Bob sees the badge"
            bob.goto(bob_conn)
            expect(bob.locator(".hero .badge.vouch")).to_contain_text("acme.example vouches: Support, until", timeout=40000)

            step = "L2: Alice recovers on a second device and revokes the first"
            alice2 = person(ALICE, "a")
            alice2.goto(APP + "#/keys")
            expect(alice2.locator(".kv:has(.k:text-is('This device'))")).to_contain_text("Not added")
            alice2.click("a:has-text('Add this device')")
            alice2.fill("input[name=w1]", phrase)
            alice2.click("button:has-text('Next')")
            alice2.fill("input[name=device]", "Laptop")
            alice2.locator(".share-rows li", has_text="Phone").locator(".switch").click()
            alice2.click("button:has-text('Publish')")
            published(alice2, "Laptop")
            expect(alice2.locator(".key-row", has_text="Phone")).to_have_count(0)
            alice.goto(APP + "#/keys")
            expect(alice.locator(".kv:has(.k:text-is('This device'))")).to_contain_text("Revoked")

            step = "L2: Bob sees the device revoked"
            bob.goto(bob_conn)
            expect(bob.locator("[data-changes]")).to_contain_text("Revoked Phone", timeout=40000)
            expect(bob.locator("[data-verified]")).to_contain_text("Met in person")
            if SHOTS:
                bob.screenshot(path=str(SHOTS / "flow-bob-keys.png"), full_page=True)

            # -- level 3. Alice is on her Laptop now (alice2); her Phone was revoked.
            alice = alice2
            a_id, b_id = alice_conn.rsplit("/", 1)[1], bob_conn.rsplit("/", 1)[1]
            a_talk = APP + "#/m/" + a_id
            origin = APP.rstrip("/")

            step = "L3: Bob lets Alice send files and interrupt"
            bob.goto(bob_conn)
            expect(bob.locator("[data-policy]")).to_have_attribute("data-policy", "view")
            bob.locator("[data-policy] li", has_text="Use the view's").locator(".switch").click()
            expect(bob.locator("[data-policy]")).to_have_attribute("data-policy", "own")
            bob.locator("[data-policy] input[value=file]").check()
            expect(bob.locator("[data-policy] input[value=file]")).to_be_checked()
            expect(bob.locator("[data-policy] input[value=file]")).to_be_enabled()
            bob.locator("[data-policy] select[name=urgency]").select_option("interrupt")
            expect(bob.locator("[data-policy] select[name=urgency]")).to_have_value("interrupt")
            expect(bob.locator("[data-policy] select[name=urgency]")).to_be_enabled()

            step = "L3: Bob turns on push, permission asked on the tap"
            device = PushDevice()
            bob.context.grant_permissions(["notifications"], origin=origin)
            bob.context.add_init_script(device.stub())
            bob.goto(APP + "#/account")
            bob.reload()
            bob.evaluate("navigator.serviceWorker.ready.then(() => true)")
            bob.click("button:has-text('Turn on push')")
            expect(bob.locator(".push-row")).to_contain_text("This device")

            step = "L3: Alice sends a text and a file"
            alice.goto(a_talk)
            expect(alice.locator("button[aria-label='Attach file']")).to_be_visible(timeout=40000)
            expect(alice.locator("select[name=urgency] option[value=interrupt]")).to_have_count(1, timeout=40000)
            alice.locator("select[name=urgency]").select_option("interrupt")
            alice.fill("textarea[name=text]", "Hello Bob")
            alice.click("button[aria-label=Send]")
            text = alice.locator(".bubble.out[data-kind=text]", has_text="Hello Bob")
            expect(text).to_be_visible()
            text_id = text.get_attribute("data-id")
            payload = bytes(range(256)) * 5 + b"end"
            alice.set_input_files("input[name=file]", {"name": "notes.bin", "mimeType": "application/octet-stream", "buffer": payload})
            expect(alice.locator(".attached")).to_contain_text("notes.bin")
            alice.click("button[aria-label=Send]")
            expect(alice.locator(".bubble.out[data-kind=file]")).to_contain_text("notes.bin")

            step = "L3: the interrupt pushes reach Bob's browser, which names Alice"
            until(bob, lambda: len(PUSHED) >= 2, 30, "two pushes")
            notice = device.open(PUSHED[0])
            n = json.loads(notice)
            assert n.get("urgency") == "interrupt" and n.get("connection") == b_id, n
            cdp = bob.context.new_cdp_session(bob)
            regs = []
            cdp.on("ServiceWorker.workerRegistrationUpdated", lambda e: regs.extend(e["registrations"]))
            cdp.send("ServiceWorker.enable")
            until(bob, lambda: [r for r in regs if not r.get("isDeleted")], 10, "the worker's registration")
            rid = [r for r in regs if not r.get("isDeleted")][0]["registrationId"]
            cdp.send("ServiceWorker.deliverPushMessage", {"origin": origin, "registrationId": rid, "data": notice.decode()})
            titles = until(bob, lambda: bob.evaluate("navigator.serviceWorker.ready.then((r) => r.getNotifications()).then((ns) => ns.map((x) => x.title))"),
                           10, "a notification")
            assert titles == ["New message from Alice Flow"], titles

            step = "L3: a message at hold sends no push"
            alice.locator("select[name=urgency]").select_option("hold")
            alice.fill("textarea[name=text]", "No hurry")
            alice.click("button[aria-label=Send]")
            held = alice.locator(".bubble.out[data-kind=text]", has_text="No hurry")
            expect(held.locator("[data-delivery]")).to_have_attribute("data-delivery", "delivered", timeout=40000)
            bob.wait_for_timeout(2000)
            assert len(PUSHED) == 2, f"{len(PUSHED)} pushes"

            step = "L3: Bob reads both, and the file has the same bytes"
            bob.goto(APP + "#/m")
            row = bob.locator("a.thread", has_text="Alice Flow")
            expect(row).to_have_class(re.compile(r"\bunread\b"))
            row.click()
            bob.wait_for_url("**/#/m/*")
            expect(bob.locator(".bubble.in[data-kind=text]", has_text="Hello Bob")).to_be_visible()
            expect(bob.locator(".bubble.in[data-kind=file]")).to_contain_text("notes.bin")
            expect(bob.locator(".bubble[data-refused]")).to_have_count(0)
            with bob.expect_download() as dl:
                bob.click(".bubble.in .file-card")
            assert Path(dl.value.path()).read_bytes() == payload, "the file's bytes differ"

            step = "L3: Alice sees delivered and retracts; Bob's open conversation shows it without a reload"
            bob.evaluate("window.__kept = 1; window.__notices = 0; addEventListener('htidp:notice', () => window.__notices++)")
            mine = alice.locator(f".bubble[data-id='{text_id}']")
            expect(mine.locator("[data-delivery]")).to_have_attribute("data-delivery", "delivered", timeout=40000)
            mine.locator(".body").click()
            mine.locator("button:has-text('Retract')").click()
            expect(mine).to_contain_text("Retracted")
            expect(bob.locator(f".bubble[data-id='{text_id}']")).to_contain_text("Retracted", timeout=14000)
            assert bob.evaluate("window.__kept") == 1, "Bob's page reloaded"
            assert bob.evaluate("window.__notices") > 0, "no notice came by the event stream"
            if SHOTS:
                bob.screenshot(path=str(SHOTS / "flow-bob-conversation.png"))

            step = "L3: Bob turns may send off, and Alice's composer goes away"
            bob.goto(bob_conn)
            bob.locator("[data-policy] li", has_text="May send").locator(".switch").click()
            expect(bob.locator("[data-policy] input[name=may-send]")).not_to_be_checked()
            expect(alice.locator("[data-composer]")).to_have_count(0, timeout=40000)

            step = "L3: Carol, with no keys, connects with Alice"
            ac = httpx.Client(headers={"Authorization": "Bearer a", "Accept": "application/json"}, follow_redirects=True)
            a_owner = ac.get(ALICE + "/").json()
            invs = ac.get(a_owner["links"]["invites"]["href"]).json()
            view = invs["actions"]["create"]["fields"]["view"]["options"][0]["value"]
            inv = ac.post(invs["actions"]["create"]["href"], json={"view": view}).json()
            cc = httpx.Client(headers={"Authorization": "Bearer c", "Accept": "application/json"}, follow_redirects=True)
            c_owner = cc.get(BOB + "/").json()
            cc.post(c_owner["actions"]["update"]["href"], json={"name": "Carol Flow"}).raise_for_status()
            accept = cc.get(c_owner["links"]["connections"]["href"]).json()["actions"]["accept"]
            body = {"invite": inv["url"], "name": "Carol Flow"}
            if accept["fields"].get("view", {}).get("options"):
                body["view"] = accept["fields"]["view"]["options"][0]["value"]
            cc.post(accept["href"], json=body).raise_for_status()

            step = "L3: a plain pair shows Not encrypted"
            carol = person(BOB, "c")
            carol.click(".contact-row:has-text('Alice Flow')")
            carol.wait_for_url("**/#/c/*")
            carol.click("[data-message]")
            expect(carol.locator("[data-composer]")).to_be_visible(timeout=40000)
            expect(carol.locator("button[aria-label='Attach file']")).to_have_count(0)
            carol.fill("textarea[name=text]", "Hi from Carol")
            carol.click("button[aria-label=Send]")
            expect(carol.locator(".bubble.out", has_text="Hi from Carol")).to_contain_text("Not encrypted")
            alice.goto(APP + "#/m")
            alice.click("a.thread:has-text('Carol Flow')", timeout=40000)
            expect(alice.locator(".bubble.in", has_text="Hi from Carol")).to_contain_text("Not encrypted")

            step = "L3: Alice turns on the contact form; a stranger posts; Alice invites them"
            alice.goto(APP + "#/m")
            alice.click("a:has-text('Requests')")
            alice.wait_for_url("**/#/requests")
            alice.locator("[data-contact-form] .switch").click()
            expect(alice.locator("[data-contact-form]")).to_have_attribute("data-contact-form", "on")
            form_url = alice.text_content("[data-form-url]").strip()
            assert form_url.startswith(ALICE + "/"), form_url
            stranger = browser.new_context().new_page()
            # The host's own page has no icon; the browser's guess at one is not the app's error.
            stranger.route("**/favicon.ico", lambda route: route.fulfill(status=204))
            stranger.on("console", lambda m: m.type == "error" and problems.append(f"console (stranger): {m.text}"))
            stranger.on("request", lambda r: r.url.startswith("http://127.0.0.1") or problems.append(f"third party: {r.url}"))
            stranger.goto(form_url)
            stranger.fill("input[name=name]", "Dana Stranger")
            stranger.fill("input[name=email]", "dana@flow.example")
            stranger.fill("[name=message]", "We met at the bike swap.")
            stranger.click("button:has-text('Send')")
            stranger.wait_for_load_state()
            req = alice.locator(".request", has_text="Dana Stranger")
            expect(req).to_contain_text("We met at the bike swap.", timeout=40000)
            expect(req).to_contain_text("dana@flow.example")
            req.locator("button:has-text('Invite')").click()
            pick = alice.locator("dialog[open] button:has-text('Basic')")
            link_box = alice.locator("dialog[open] [data-invite-url]")
            expect(pick.or_(link_box)).to_be_visible()
            if pick.count():
                pick.click()
            expect(link_box).to_contain_text(ALICE + "/i/")
            if SHOTS:
                alice.screenshot(path=str(SHOTS / "flow-alice-request-invite.png"))
            alice.click("dialog[open] button:has-text('Done')")
            expect(alice.locator(".request", has_text="Dana Stranger")).to_have_count(0)

            # -- level 4. Alice on her Laptop calls Bob, who has his Desk and, from here, a Tablet.
            b_talk = APP + "#/m/" + b_id
            bc = httpx.Client(headers={"Authorization": "Bearer b", "Accept": "application/json"}, follow_redirects=True)
            b_owner = bc.get(BOB + "/").json()
            b_card = bc.get(b_owner["links"]["card"]["href"]).json()
            bc.post(b_card["actions"]["add-entry"]["href"], json={
                "property": "adr", "label": "home", "street-address": "4 Elm Street", "locality": "Austin",
                "region": "TX", "postal-code": "78701", "country-name": "USA"}).raise_for_status()

            def bobs_devices():
                """How many devices Alice's host holds in Bob's key set."""
                lst = ac.get(a_owner["links"]["connections"]["href"]).json()
                item = next(c for c in lst["connections"] if c["id"] == a_id)
                jws = ((ac.get(item["links"]["self"]["href"]).json().get("theirs") or {}).get("keys") or {}).get("jws")
                if not jws:
                    return 0
                part = jws.split(".")[1]
                return len(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("devices", []))

            def reload_until(page, url, check, what, timeout=60.0):
                end = time.monotonic() + timeout
                while True:
                    page.goto(url)
                    page.reload()  # goto to the same URL changes nothing in a hash-routed app
                    page.wait_for_timeout(1500)
                    if check():
                        return
                    if time.monotonic() > end:
                        raise AssertionError(f"timed out waiting for {what}")

            def call_id(page):
                screen = page.locator(".call-screen")
                expect(screen).to_be_visible()
                return screen.get_attribute("data-call")

            def logged(page, url, cid, outcome):
                page.goto(url)
                entry = page.locator(f".bubble[data-kind=signal][data-call='{cid}']")
                expect(entry).to_have_attribute("data-outcome", outcome, timeout=40000)
                return entry

            step = "L4: Bob allows calls and card requests from Alice, at interrupt"
            bob.goto(bob_conn)
            bob.locator("[data-policy] li", has_text="May send").locator(".switch").click()
            expect(bob.locator("[data-policy] input[name=may-send]")).to_be_checked()
            for kind in ("signal", "request"):
                expect(bob.locator(f"[data-policy] input[value={kind}]")).to_be_enabled()
                bob.locator(f"[data-policy] input[value={kind}]").check()
                expect(bob.locator(f"[data-policy] input[value={kind}]")).to_be_checked()
            expect(bob.locator("[data-policy] label.pick", has_text="Calls")).to_be_visible()
            expect(bob.locator("[data-policy] select[name=urgency]")).to_have_value("interrupt")

            step = "L4: Alice allows calls from Bob, so that his answer is taken, and card requests"
            alice.goto(alice_conn)
            alice.locator("[data-policy] li", has_text="Use the view's").locator(".switch").click()
            expect(alice.locator("[data-policy]")).to_have_attribute("data-policy", "own")
            for kind in ("signal", "request"):
                expect(alice.locator(f"[data-policy] input[value={kind}]")).to_be_enabled()
                alice.locator(f"[data-policy] input[value={kind}]").check()
                expect(alice.locator(f"[data-policy] input[value={kind}]")).to_be_checked()

            def offers_signal(client, owner, cid):
                """Whether this side's host may send the other a signal now."""
                lst = client.get(owner["links"]["connections"]["href"]).json()
                item = next(c for c in lst["connections"] if c["id"] == cid)
                conn = client.get(item["links"]["self"]["href"]).json()
                msgs = client.get(conn["links"]["messages"]["href"]).json()
                send = msgs.get("actions", {}).get("send") or {}
                return "signal" in [o["value"] for o in send.get("fields", {}).get("kind", {}).get("options", [])]

            until(bob, lambda: offers_signal(bc, b_owner, b_id), 60, "Bob's host to offer signals to Alice")
            until(alice, lambda: offers_signal(ac, a_owner, a_id), 60, "Alice's host to offer signals to Bob")

            step = "L4: Bob adds a Tablet; Alice's host learns his two devices"
            bob2 = person(BOB, "b")
            bob2.context.route(ORG_URL, lambda route: route.fulfill(status=200, body=org_file,
                               headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}))
            bob2.goto(APP + "#/keys")
            bob2.click("a:has-text('Add this device')")
            bob2.fill("input[name=w1]", bob_phrase)
            bob2.click("button:has-text('Next')")
            bob2.fill("input[name=device]", "Tablet")
            bob2.click("button:has-text('Publish')")
            published(bob2, "Tablet")
            expect(bob2.locator(".key-row", has_text="Desk")).to_have_count(1)
            until(alice, lambda: bobs_devices() >= 2, 60, "Bob's two devices at Alice's host")
            reload_until(alice, alice_conn, lambda: alice.locator("button.call-btn").count() == 3, "Alice's call buttons")
            step = "L4: Carol sets up keys and connects with Bob; each allows the other's calls"
            set_up_keys(carol, "Phone")
            b_invs = bc.get(b_owner["links"]["invites"]["href"]).json()
            b_inv = bc.post(b_invs["actions"]["create"]["href"], json={
                "view": b_invs["actions"]["create"]["fields"]["view"]["options"][0]["value"]}).json()
            accept = cc.get(c_owner["links"]["connections"]["href"]).json()["actions"]["accept"]
            body = {"invite": b_inv["url"], "name": "Carol Flow"}
            if accept["fields"].get("view", {}).get("options"):
                body["view"] = accept["fields"]["view"]["options"][0]["value"]
            cc.post(accept["href"], json=body).raise_for_status()

            def conn_named(client, owner, name):
                lst = client.get(owner["links"]["connections"]["href"]).json()
                return next((c["id"] for c in lst["connections"]
                             if (c.get("theirs") or {}).get("name") == name and c["state"] != "ended"), None)

            calls_on = {"may-send": True, "kinds": ["text", "signal"], "urgency": "interrupt"}
            c_bob = until(carol, lambda: conn_named(cc, c_owner, "Bob Flow"), 30, "Carol's connection with Bob")
            b_carol = until(bob, lambda: conn_named(bc, b_owner, "Carol Flow"), 30, "Bob's connection with Carol")
            for client, owner, cid_ in ((cc, c_owner, c_bob), (bc, b_owner, b_carol)):
                lst = client.get(owner["links"]["connections"]["href"]).json()
                item = next(c for c in lst["connections"] if c["id"] == cid_)
                conn = client.get(item["links"]["self"]["href"]).json()
                client.post(conn["actions"]["policy"]["href"], json=calls_on).raise_for_status()
            until(carol, lambda: offers_signal(cc, c_owner, c_bob), 60, "Carol's host to offer signals to Bob")
            until(bob, lambda: offers_signal(bc, b_owner, b_carol), 60, "Bob's host to offer signals to Carol")
            reload_until(carol, APP + "#/c/" + c_bob, lambda: carol.locator("button.call-btn").count() == 3, "Carol's call buttons")
            bob.goto(b_talk)
            bob2.goto(APP + "#/")

            step = "L4: Alice makes a video call; both of Bob's devices ring"
            pushes = len(PUSHED)
            alice.click("button.call-btn[data-call=video]")
            cid = call_id(alice)
            expect(alice.locator(".call-screen")).to_have_attribute("data-call-state", "outgoing")
            for page in (bob, bob2):
                ring = page.locator(".call-screen[data-call-state=ringing]")
                expect(ring).to_be_visible(timeout=20000)
                expect(ring).to_have_attribute("data-call", cid)
                expect(ring).to_contain_text("Alice Flow")
                expect(ring).to_contain_text("Video call")
            if SHOTS:
                bob.screenshot(path=str(SHOTS / "flow-bob-ringing.png"))

            step = "L4: the push for the offer names a call"
            until(bob, lambda: len(PUSHED) > pushes, 30, "the offer's push")
            call_notice = device.open(PUSHED[-1])
            n = json.loads(call_notice)
            assert n.get("kind") == "signal" and n.get("urgency") == "interrupt" and n.get("connection") == b_id, n
            cdp.send("ServiceWorker.deliverPushMessage", {"origin": origin, "registrationId": rid, "data": call_notice.decode()})
            titles = until(bob, lambda: [t for t in bob.evaluate("navigator.serviceWorker.ready.then((r) => r.getNotifications()).then((ns) => ns.map((x) => x.title))")
                                         if t.startswith("Call")], 10, "the call's notification")
            assert titles == ["Call from Alice Flow"], titles

            step = "L4: Bob answers on his Desk; the Tablet stops ringing"
            bob.click(".call-screen button[aria-label=Answer]")
            expect(bob2.locator(".call-screen")).to_have_count(0, timeout=20000)
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_attribute("data-call-state", "connected", timeout=30000)
            playing = """() => { const v = document.querySelector('.call-screen video[data-remote]');
              return !!v && v.readyState >= 2 && v.videoWidth > 0 && !v.paused; }"""
            for page in (alice, bob):
                until(page, lambda: page.evaluate(playing), 20, "the peer's video playing")
            expect(alice.locator(".call-screen .call-sub")).to_contain_text(re.compile(r"Video call · \d+:\d\d"))

            step = "L4: Mute and Camera off stop Alice's tracks, and Bob sees black; pressed again, they come back"
            tracks = """() => { const s = document.querySelector('.call-screen video[data-local]').srcObject;
              return { audio: s.getAudioTracks().map((t) => t.enabled), video: s.getVideoTracks().map((t) => t.enabled) }; }"""
            # The mean brightness of Bob's picture of Alice, 0 to 255, from 32 by 24 pixels.
            light = """() => { const v = document.querySelector('.call-screen video[data-remote]');
              const c = document.createElement('canvas'); c.width = 32; c.height = 24;
              const g = c.getContext('2d'); g.drawImage(v, 0, 0, 32, 24);
              const d = g.getImageData(0, 0, 32, 24).data; let s = 0;
              for (let i = 0; i < d.length; i += 4) s += d[i] + d[i + 1] + d[i + 2];
              return s / (d.length / 4) / 3; }"""
            assert alice.evaluate(tracks) == {"audio": [True], "video": [True]}, alice.evaluate(tracks)
            until(bob, lambda: bob.evaluate(light) > 20, 10, "Alice's picture at Bob's")
            alice.click(".call-screen button[aria-label=Mute]")
            alice.click(".call-screen button[aria-label='Camera off']")
            expect(alice.locator(".call-screen button[aria-label=Unmute]")).to_have_attribute("aria-pressed", "true")
            expect(alice.locator(".call-screen button[aria-label='Camera on']")).to_have_attribute("aria-pressed", "true")
            assert alice.evaluate(tracks) == {"audio": [False], "video": [False]}, alice.evaluate(tracks)
            until(bob, lambda: bob.evaluate(light) < 8, 10, "black at Bob's with Alice's camera off")
            alice.click(".call-screen button[aria-label=Unmute]")
            alice.click(".call-screen button[aria-label='Camera on']")
            expect(alice.locator(".call-screen button[aria-label=Mute]")).to_have_attribute("aria-pressed", "false")
            expect(alice.locator(".call-screen button[aria-label='Camera off']")).to_have_attribute("aria-pressed", "false")
            assert alice.evaluate(tracks) == {"audio": [True], "video": [True]}, alice.evaluate(tracks)
            until(bob, lambda: bob.evaluate(light) > 20, 10, "Alice's picture back at Bob's")

            step = "L4: Carol calls Bob during the call; his Desk does not ring, Carol hears Busy"
            # Every 50 ms, what Bob's Desk shows: only the call with Alice, connected, may appear.
            bob.evaluate("""() => { window.__shown = new Set(); setInterval(() => { const s = document.querySelector('.call-screen');
              window.__shown.add(s ? `${s.dataset.call} ${s.dataset.callState}` : 'none'); }, 50); }""")
            carol.click("button.call-btn[data-call=audio]")
            busy_cid = call_id(carol)
            expect(carol.locator(".call-screen")).to_have_attribute("data-outcome", "busy", timeout=20000)
            expect(carol.locator(".call-screen .call-sub")).to_have_text("Busy")
            expect(bob2.locator(".call-screen")).to_have_count(0, timeout=20000)
            shown = bob.evaluate("[...window.__shown]")
            assert shown == [f"{cid} connected"], shown
            until(bob, lambda: bob.evaluate(playing), 10, "Alice's video still playing at Bob's")

            step = "L4: a text and a file go over the channel with the same bytes"
            alice.click(".call-screen button[aria-label=Chat]")
            expect(alice.locator(".call-screen input[name=strip-text]")).to_be_enabled()
            alice.fill(".call-screen input[name=strip-text]", "Can you see me?")
            alice.press(".call-screen input[name=strip-text]", "Enter")
            expect(bob.locator(".call-screen li.in[data-strip-kind=text]")).to_have_text("Can you see me?", timeout=10000)
            blob = os.urandom(40000)
            alice.set_input_files(".call-screen input[name=strip-file]", {"name": "plan.bin", "mimeType": "application/octet-stream", "buffer": blob})
            got = bob.locator(".call-screen a[data-strip-file]")
            expect(got).to_have_attribute("data-strip-file", "plan.bin", timeout=15000)
            with bob.expect_download() as dl:
                got.click()
            assert dl.value.suggested_filename == "plan.bin", dl.value.suggested_filename
            digest = hashlib.sha256(Path(dl.value.path()).read_bytes()).hexdigest()
            assert digest == hashlib.sha256(blob).hexdigest(), "the channel file's bytes differ"
            expect(alice.locator(".call-screen li.out[data-strip-kind=file]")).to_contain_text("Sent")
            if SHOTS:
                alice.screenshot(path=str(SHOTS / "flow-alice-video.png"))

            step = "L4: Alice hangs up; both logs show it answered, with its length"
            alice.wait_for_timeout(1500)
            alice.click(".call-screen button[aria-label='Hang up']")
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_count(0, timeout=20000)
            for page, url in ((alice, a_talk), (bob, b_talk)):
                entry = logged(page, url, cid, "answered")
                expect(entry).to_contain_text(re.compile(r"Video call\s*\d+:\d\d"))
                assert not re.search(r"\b0:00\b", entry.text_content()), entry.text_content()
            expect(logged(bob, APP + "#/m/" + b_carol, busy_cid, "busy")).to_contain_text("Busy")
            expect(logged(carol, APP + "#/m/" + c_bob, busy_cid, "busy")).to_contain_text("Busy")

            step = "L4: Alice calls again and Bob declines"
            alice.goto(alice_conn)
            alice.click("button.call-btn[data-call=audio]")
            cid2 = call_id(alice)
            for page in (bob, bob2):
                expect(page.locator(".call-screen[data-call-state=ringing]")).to_contain_text("Call", timeout=20000)
            bob.click(".call-screen button[aria-label=Decline]")
            expect(alice.locator(".call-screen")).to_have_attribute("data-outcome", "declined", timeout=20000)
            expect(bob2.locator(".call-screen")).to_have_count(0, timeout=20000)
            logged(alice, a_talk, cid2, "declined")

            step = "L4: companion mode; Alice asks for an address; Bob leaves out the postal code"
            alice.goto(alice_conn)
            bob.goto(b_talk)
            alice.click("button.call-btn[data-call=data]")
            cid3 = call_id(alice)
            expect(bob.locator(".call-screen[data-call-state=ringing]")).to_contain_text("Share", timeout=20000)
            expect(bob2.locator(".call-screen[data-call-state=ringing]")).to_be_visible(timeout=20000)
            bob.click(".call-screen button[aria-label=Answer]")
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_attribute("data-call-state", "connected", timeout=30000)
            expect(bob2.locator(".call-screen")).to_have_count(0, timeout=20000)
            expect(alice.locator(".call-screen [data-ask-address]")).to_be_enabled()
            alice.click(".call-screen [data-ask-address]")
            asked = bob.locator(".call-screen li.in[data-strip-kind=request]")
            expect(asked).to_contain_text("Address", timeout=10000)
            asked.locator("[data-send-details]").click()
            form = bob.locator("dialog[open]")
            expect(form.locator("input[name='adr-0-street-address']")).to_have_value("4 Elm Street")
            expect(form.locator("input[name='adr-0-postal-code']")).to_have_value("78701")
            if SHOTS:
                bob.screenshot(path=str(SHOTS / "flow-bob-reply-form.png"))
            form.locator("input[name='adr-0-postal-code']").fill("")
            form.locator("[data-send-reply]").click()
            reply = alice.locator(".call-screen li.in[data-strip-kind=reply]")
            expect(reply).to_contain_text("4 Elm Street, Austin, TX, USA", timeout=10000)
            assert "78701" not in reply.text_content(), reply.text_content()
            reply.locator("[data-add-to-contact]").click()
            expect(reply).to_contain_text("Added")
            if SHOTS:
                alice.screenshot(path=str(SHOTS / "flow-alice-companion.png"))
            bob.click(".call-screen button[aria-label='Hang up']")
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_count(0, timeout=20000)
            logged(alice, a_talk, cid3, "answered")

            step = "L4: a card request through the inbox, answered with a reply"
            alice.click("button[aria-label='Ask for card details']")
            alice.locator("dialog[open] label.check-row", has_text="Email").locator("input").check()
            alice.click("dialog[open] button:has-text('Ask')")
            expect(alice.locator(".bubble.out[data-kind=request]").last).to_contain_text("Email", timeout=20000)
            bob.goto(b_talk)
            ask = bob.locator(".bubble.in[data-kind=request]").last
            expect(ask).to_contain_text("Asks for Email", timeout=40000)
            ask.locator("[data-reply-to]").click()
            expect(bob.locator("dialog[open] input[name='email-0']")).to_have_value("bob@flow.example")
            bob.click("dialog[open] [data-send-reply]")
            got = alice.locator(".bubble.in[data-kind=reply]")
            expect(got).to_contain_text("bob@flow.example", timeout=40000)
            expect(alice.locator(".bubble[data-refused]")).to_have_count(0)
            got.locator("[data-add-to-contact]").click()
            alice.goto(alice_conn)
            expect(alice.locator("[data-notes]")).to_contain_text("bob@flow.example")
            expect(alice.locator("[data-notes]")).to_contain_text("4 Elm Street")

            step = "L4: notes live at the host: one kept on Bob's Desk shows on his Tablet; an old local note moves"
            bob.goto(b_talk)
            bob.click("button[aria-label='Ask for card details']")
            bob.locator("dialog[open] label.check-row", has_text="Phone").locator("input").check()
            bob.click("dialog[open] button:has-text('Ask')")
            expect(bob.locator(".bubble.out[data-kind=request]").last).to_contain_text("Phone", timeout=20000)
            alice.goto(a_talk)
            ask = alice.locator(".bubble.in[data-kind=request]").last
            expect(ask).to_contain_text("Asks for Phone", timeout=40000)
            ask.locator("[data-reply-to]").click()
            alice.click("dialog[open] [data-send-reply]")
            got = bob.locator(".bubble.in[data-kind=reply]").last
            expect(got).to_contain_text("+15125550100", timeout=40000)
            got.locator("[data-add-to-contact]").click()
            expect(got).to_contain_text("Added")
            bob2.goto(bob_conn)
            expect(bob2.locator("[data-notes]")).to_contain_text("+15125550100", timeout=10000)
            expect(bob2.locator("[data-notes] li[data-property=tel]")).to_contain_text("mobile")
            # A note an older client kept in this browser (decision 246) goes to the host on start.
            old_key = bob2.evaluate("""(conn) => {
              const cur = localStorage.getItem('htidp.current');
              const acct = cur ? JSON.parse(cur) : JSON.parse(localStorage.getItem('htidp.accounts'))[0].id;
              const key = `htidp.notes.${acct}.${conn}`;
              localStorage.setItem(key, JSON.stringify([{ property: 'note', text: 'Met at the flow fair', label: '', at: '2026-01-02T03:04:05Z' }]));
              return key; }""", b_id)
            bob2.reload()
            expect(bob2.locator("[data-notes]")).to_contain_text("Met at the flow fair", timeout=10000)
            assert bob2.evaluate("(k) => localStorage.getItem(k)", old_key) is None, "the old notes key stayed"
            bob.goto(bob_conn)
            expect(bob.locator("[data-notes]")).to_contain_text("Met at the flow fair")
            if SHOTS:
                bob.screenshot(path=str(SHOTS / "flow-bob-notes.png"))
            # Remove on one device; the other sees it gone.
            bob.locator("[data-notes] li[data-property=note] button[aria-label=Remove]").click()
            expect(bob.locator("[data-notes] li[data-property=note]")).to_have_count(0)
            bob2.reload()  # the Tablet is on this screen already; a goto to the same URL draws nothing
            expect(bob2.locator("[data-notes] li[data-property=tel]")).to_have_count(1, timeout=10000)
            expect(bob2.locator("[data-notes] li[data-property=note]")).to_have_count(0)

            step = "L4: glare: Alice and Bob call each other at once; the lower call id goes on"
            alice.goto(alice_conn)
            bob.goto(bob_conn)
            for page in (alice, bob):
                expect(page.locator("button.call-btn[data-call=data]")).to_be_visible(timeout=20000)
            press = "document.querySelector('button.call-btn[data-call=data]').click()"
            alice.evaluate(press)
            bob.evaluate(press)
            a_cid, b_cid = call_id(alice), call_id(bob)
            assert a_cid != b_cid, a_cid
            won, lost = min(a_cid, b_cid), max(a_cid, b_cid)  # Python compares code points: ASCII order
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_attribute("data-call", won, timeout=30000)
                expect(page.locator(".call-screen")).to_have_attribute("data-call-state", "connected", timeout=30000)
            expect(bob2.locator(".call-screen")).to_have_count(0, timeout=20000)
            alice.click(".call-screen button[aria-label='Hang up']")
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_count(0, timeout=20000)
            for page, url in ((alice, a_talk), (bob, b_talk)):
                logged(page, url, won, "answered")
                expect(page.locator(f".bubble[data-kind=signal][data-call='{lost}']")).to_have_count(0)
                expect(page.locator(".bubble.call.is-missed")).to_have_count(0)

            # From here the clock moves. The browsers' clocks are Playwright's; the hosts' are their
            # dev clocks (decision 220). Both move by the same seconds, so they agree afterwards.
            def advance(s, *pages):
                for base in (ALICE, BOB):
                    httpx.post(base + "/dev/clock", json={"advance": s}).raise_for_status()
                for page in pages:
                    page.context.clock.fast_forward(s * 1000)

            step = "L4: the missed call: nobody answers; 60 seconds on, every Bob device stops ringing"
            for page in (alice, bob, bob2):
                page.context.clock.install()
            bob2.goto(APP + "#/")
            alice.goto(alice_conn)
            alice.click("button.call-btn[data-call=audio]")
            miss_cid = call_id(alice)
            for page in (bob, bob2):
                expect(page.locator(".call-screen[data-call-state=ringing]")).to_have_attribute("data-call", miss_cid, timeout=20000)
            advance(61, alice, bob, bob2)
            expect(alice.locator(".call-screen")).to_have_attribute("data-outcome", "no-answer", timeout=10000)
            expect(alice.locator(".call-screen .call-sub")).to_have_text("No answer")
            for page in (bob, bob2):
                expect(page.locator(".call-screen")).to_have_count(0, timeout=10000)
            expect(logged(bob, b_talk, miss_cid, "missed")).to_contain_text("Missed")
            expect(logged(alice, a_talk, miss_cid, "no-answer")).to_contain_text("No answer")

            step = "L4: a stale offer: Bob's devices read it 90 seconds old; none rings, and it is logged missed"
            for page in (bob, bob2):
                page.context.clock.fast_forward(90_000)
                page.evaluate("""() => { window.__rang = false; setInterval(() => {
                  if (document.querySelector('.call-screen')) window.__rang = true; }, 50); }""")
            alice.goto(alice_conn)
            alice.click("button.call-btn[data-call=audio]")
            stale_cid = call_id(alice)
            entry = bob.locator(f".bubble[data-kind=signal][data-call='{stale_cid}']")
            expect(entry).to_have_attribute("data-outcome", "missed", timeout=20000)
            bob2.wait_for_timeout(1000)
            for page in (bob, bob2):
                assert not page.evaluate("window.__rang"), "a stale offer rang"
            alice.click(".call-screen button[aria-label='Hang up']")
            expect(alice.locator(".call-screen")).to_have_count(0, timeout=10000)
            advance(90, alice)

            step = "L4: Bob's app is closed; the offer's push opens the incoming call, and he answers"
            # An empty tab holds Bob's context open and carries the DevTools session; the app is not in it.
            blank = bob.context.new_page()
            sw_cdp = bob.context.new_cdp_session(blank)
            regs = []
            sw_cdp.on("ServiceWorker.workerRegistrationUpdated", lambda e: regs.extend(e["registrations"]))
            sw_cdp.send("ServiceWorker.enable")
            until(blank, lambda: [r for r in regs if not r.get("isDeleted")], 10, "the worker's registration")
            rid = [r for r in regs if not r.get("isDeleted")][0]["registrationId"]
            bob.close()
            bob2.close()
            sw = blank.context.service_workers[0]
            sw.evaluate("self.registration.getNotifications().then((ns) => ns.forEach((n) => n.close()))")
            pushes = len(PUSHED)
            alice.goto(alice_conn)
            alice.click("button.call-btn[data-call=audio]")
            push_cid = call_id(alice)
            until(alice, lambda: len(PUSHED) > pushes, 30, "the offer's push")
            call_notice = device.open(PUSHED[-1])
            assert json.loads(call_notice).get("kind") == "signal", call_notice
            sw_cdp.send("ServiceWorker.deliverPushMessage", {"origin": origin, "registrationId": rid, "data": call_notice.decode()})
            titles = until(blank, lambda: sw.evaluate("self.registration.getNotifications().then((ns) => ns.map((x) => x.title))"),
                           10, "the call's notification")
            assert titles == ["Call from Alice Flow"], titles
            # DevTools has no command to click a notification, and a click made in script may not
            # open a window. So the worker's own handler runs on a synthetic click, and the window
            # it asks for is opened here, as Chromium would.
            sw.evaluate("""() => { self.__opened = []; self.clients.openWindow = (u) => { self.__opened.push(u); return Promise.resolve(null); };
              return self.registration.getNotifications().then((ns) => {
                self.dispatchEvent(new NotificationEvent('notificationclick', { notification: ns[0] })); }); }""")
            opened = until(blank, lambda: sw.evaluate("self.__opened"), 10, "the click to ask for a window")
            assert opened == [APP + "#/call/" + b_id], opened
            bob = watch(blank.context.new_page())
            bob.goto(opened[0])
            ring = bob.locator(".call-screen[data-call-state=ringing]")
            expect(ring).to_have_attribute("data-call", push_cid, timeout=20000)
            expect(ring).to_contain_text("Alice Flow")
            blank.close()
            bob.click(".call-screen button[aria-label=Answer]")
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_attribute("data-call-state", "connected", timeout=30000)
            bob.click(".call-screen button[aria-label='Hang up']")
            for page in (alice, bob):
                expect(page.locator(".call-screen")).to_have_count(0, timeout=20000)

            step = "L4: a refused signal: Bob turns calls off, and Alice's host has not heard when she calls"
            # Bob's host runs 310 seconds ahead, so Alice's host refuses its `changed` as outside the
            # 300 seconds of a signed request (20 section 9.4); `changed` is not tried again.
            httpx.post(BOB + "/dev/clock", json={"advance": 310}).raise_for_status()
            bob.goto(bob_conn)
            expect(bob.locator("[data-policy] input[value=signal]")).to_be_enabled()
            bob.locator("[data-policy] input[value=signal]").uncheck()
            expect(bob.locator("[data-policy] input[value=signal]")).not_to_be_checked()
            bob.wait_for_timeout(4000)
            assert offers_signal(ac, a_owner, a_id), "Alice's host heard of the change"
            httpx.post(ALICE + "/dev/clock", json={"advance": 310}).raise_for_status()
            for page in (alice, bob):
                page.context.clock.fast_forward(310_000)
            alice.goto(alice_conn)
            alice.click("button.call-btn[data-call=audio]")
            refused_cid = call_id(alice)
            expect(alice.locator(".call-screen")).to_have_attribute("data-outcome", "not-opened", timeout=30000)
            expect(alice.locator(".call-screen .call-sub")).to_have_text("Not opened · 422 refused")
            entry = logged(alice, a_talk, refused_cid, "not-opened")
            expect(entry).to_have_attribute("data-reason", "422")
            expect(entry).to_contain_text("422 refused")

            step = "L4: Alice's host reads Bob's side again; her call buttons go"
            reload_until(alice, alice_conn, lambda: alice.locator("button.call-btn").count() == 0, "Alice's call buttons to go")
            expect(alice.locator("[data-message]")).to_be_visible()
            browser.close()
    except Exception as e:
        print(f"FAIL at {step}: {e}")
        for line in problems:
            print(line)
        return 1
    finally:
        sink.shutdown()
        sink.server_close()
        for proc in procs:
            proc.terminate()
        for proc in procs:
            proc.wait(10)
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    print("PASS: invite, preview, accept, both listed, installable, offline list, share toggle, refresh, end, seen ended; "
          "level 2: keys set up, QR with root kid, verified in person, safety numbers equal, sign and check, "
          "org vouch badge, recover and revoke seen; "
          "level 3: policy set, text and file sealed and read with the same bytes, interrupt pushed and named, "
          "hold not pushed, delivered, retracted, stream update without reload, blocked composer gone, "
          "plain pair Not encrypted, contact form note and invite; "
          "level 4: calls allowed, two devices ring and one stops on answer, call push named, video both ways, "
          "mute and camera off on the tracks and back, busy without a ring, "
          "channel text and file with the same bytes, answered with length in both logs, declined, companion "
          "address with a part left out, inbox request answered, notes kept at the host and seen on a second device, an old local note moved, glare to the lower id, "
          "missed after 60 s, stale offer missed, push opens the call and it is answered, "
          "refused signal not opened with 422, calls off and buttons gone; "
          "no console errors, no third-party requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
