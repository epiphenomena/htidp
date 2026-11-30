# /// script
# dependencies = ["playwright", "httpx"]
# ///
"""The connect flow, end to end, through the client in a headless browser.

    uv run --script client/tests/flow.py [--alice python] [--bob python]

Starts its own two hosts (alice on 8111, bob on 8112, data in memory) and serves the client on
8110. --alice and --bob pick each host by its directory under hosts/ (default python), so
`--alice ts` puts Alice on the Workers host. The ports do not touch client/dev.sh's. Fails on any console error, any page error, or
any request that leaves 127.0.0.1.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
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


def start():
    procs = []
    for port, acct, kind in ((ALICE_PORT, "alice:a", KINDS["alice"]), (BOB_PORT, "bob:b", KINDS["bob"])):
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
    problems = []
    step = "start"
    try:
        setup()
        with sync_playwright() as p:
            browser = p.chromium.launch()

            def person(base, token):
                ctx = browser.new_context(viewport={"width": 390, "height": 844})
                page = ctx.new_page()
                page.on("console", lambda m: m.type == "error" and problems.append(f"console: {m.text}"))
                page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
                page.on("request", lambda r: r.url.startswith(("http://127.0.0.1", "data:", "blob:")) or r.url == ORG_URL
                        or problems.append(f"third party: {r.url}"))
                page.goto(APP + "#/signin")
                page.fill("input[name=base]", base)
                page.fill("input[name=token]", token)
                page.click("button[type=submit]")
                page.wait_for_url("**/#/")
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
            errors = cdp.send("Page.getInstallabilityErrors")["installabilityErrors"]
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

            step = "Bob refreshes and sees it"
            bob.click(".contact-row:has-text('Alice Flow')")
            expect(bob.locator(".hero h1")).to_have_text("Alice Flow")
            expect(bob.locator(".panel").first).not_to_contain_text("512-555-0100")
            bob.click("button:has-text('Refresh')")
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
            set_up_keys(bob, "Desk")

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
            browser.close()
    except Exception as e:
        print(f"FAIL at {step}: {e}")
        for line in problems:
            print(line)
        return 1
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            proc.wait(10)
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    print("PASS: invite, preview, accept, both listed, installable, offline list, share toggle, refresh, end, seen ended; "
          "level 2: keys set up, QR with root kid, verified in person, safety numbers equal, sign and check, "
          "org vouch badge, recover and revoke seen; no console errors, no third-party requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
