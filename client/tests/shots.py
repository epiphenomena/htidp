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


def watch(page):
    page.on("console", lambda m: m.type == "error" and problems.append(f"console: {m.text}"))
    page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    page.on("request", lambda r: r.url.startswith(("http://127.0.0.1", "data:", "blob:")) or problems.append(f"third party: {r.url}"))


def sign_in(page, base, token):
    page.goto(APP + "#/signin")
    page.fill("input[name=base]", base)
    page.fill("input[name=token]", token)
    page.click("button[type=submit]")
    page.wait_for_selector(".contact-row")


def settle(page):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(250)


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
        browser = p.chromium.launch()
        alice_invite = None
        for scheme in ("light", "dark"):
            for size, (w, h) in SIZES.items():
                tag = f"{size}-{scheme}"
                ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme,
                                          device_scale_factor=2 if size == "phone" else 1)
                page = ctx.new_page()
                watch(page)
                page.goto(APP)
                page.wait_for_selector("input[name=base]")
                shoot(page, "01-signin", tag)
                sign_in(page, ALICE, "a")
                shoot(page, "02-contacts", tag)
                page.click(".contact-row:has-text('Bob Okafor')")
                page.wait_for_selector(".share-rows")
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
                ctx.close()
        browser.close()
    for line in problems:
        print(line)
    print(f"{len(list(OUT.glob('*.png')))} screenshots in {OUT}; {len(problems)} problems")


if __name__ == "__main__":
    main()
