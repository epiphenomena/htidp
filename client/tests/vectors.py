# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright"]
# ///
"""Run client/tests/vectors.html in headless Chromium against spec/vectors/.

Serves the repository root on 127.0.0.1, opens the page, prints each result and exits 1 on any
failure. Usage: uv run --script client/tests/vectors.py
"""

import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
PORT = 8130


def main() -> int:
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1", "--directory", str(ROOT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.8)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            errors = []
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{PORT}/client/tests/vectors.html")
            page.wait_for_function("document.title === 'pass' || document.title === 'fail'", timeout=120_000)
            results = page.evaluate("window.RESULTS")
            browser.close()
    finally:
        server.terminate()
        server.wait()
    failed = [r for r in results if not r["ok"]]
    for r in results:
        print(("ok   " if r["ok"] else "FAIL ") + r["name"] + (f" - {r['detail']}" if r["detail"] else ""))
    for e in errors:
        print("console:", e)
    print(f"{len(results) - len(failed)} passed, {len(failed)} failed, {len(errors)} console errors")
    return 1 if failed or errors else 0


if __name__ == "__main__":
    sys.exit(main())
