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
                page.on("request", lambda r: r.url.startswith(("http://127.0.0.1", "data:", "blob:")) or problems.append(f"third party: {r.url}"))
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
    print("PASS: invite, preview, accept, both listed, installable, offline list, share toggle, refresh, end, seen ended; no console errors, no third-party requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
