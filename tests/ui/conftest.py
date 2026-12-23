"""Screen tests: PrintFloor in a real browser (Chromium via Playwright), in demo mode.

Run:  PF_UI_TESTS=1 python -m pytest tests/ui -q      (needs: pip install playwright && playwright install chromium)
CI runs them in their own job (.github/workflows/tests.yml → ui). Without PF_UI_TESTS they are skipped.
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

if not os.environ.get("PF_UI_TESTS"):
    pytest.skip("screen tests: set PF_UI_TESTS=1", allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
AXE = os.environ.get("PF_UI_AXE") or str(ROOT / "node_modules" / "axe-core" / "axe.min.js")   # npm i axe-core
CHECKS = (Path(__file__).parent / "checks.js").read_text()
WIDTHS = [(1440, 900), (1024, 768), (768, 1024), (390, 844)]
SHORT = (1900, 620)          # wide but short window: menus must still fit


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(tmp_path_factory, extra=None, apps="notes|Notes|http://127.0.0.1:9;floor;tools|Tools|http://127.0.0.1:9"):
    port = _free_port()
    env = {**os.environ, **(extra or {}), "PF_DEMO": "1", "PRINTER_DASH_PORT": str(port),
           "PRINTER_DASH_DATA": str(tmp_path_factory.mktemp("pfdata")),
           # two of "your own apps" so the app switch and app flyouts show (nothing answers there; that's fine)
           "PF_APPS": apps}
    proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/api/printers", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    else:
        proc.kill()
        pytest.fail("PrintFloor didn't start")
    return proc, url


@pytest.fixture(scope="session")
def pf_url(tmp_path_factory):
    proc, url = _start(tmp_path_factory)
    yield url
    proc.terminate()
    proc.wait(10)


@pytest.fixture(scope="session")
def big_url(tmp_path_factory):
    """A big farm: 60 demo printers, one with a very long name."""
    proc, url = _start(tmp_path_factory, {"PF_DEMO_PRINTERS": "60"})
    yield url
    proc.terminate()
    proc.wait(10)


@pytest.fixture(scope="session")
def update_url(tmp_path_factory):
    """PrintFloor that has been offered 99.0.0 (as PrintFloor for Windows would see it)."""
    import functools
    import hashlib
    import http.server
    import json
    import threading
    d = tmp_path_factory.mktemp("offer")
    (d / "setup.exe").write_bytes(b"pretend installer")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(d)))
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    (d / "windows.json").write_text(json.dumps({
        "version": "99.0.0", "url": f"{base}/setup.exe", "sha256": hashlib.sha256(b"pretend installer").hexdigest(),
        "notes_url": "https://github.com/pomeroyfamily/pf-printfloor/releases"}), encoding="utf-8")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    proc, url = _start(tmp_path_factory, {"PF_UPDATES": "1", "PF_UPDATE_URL": f"{base}/windows.json",
                                          "PF_UPDATE_EVERY": "3600"})
    yield url
    proc.terminate()
    proc.wait(10)
    srv.shutdown()


@pytest.fixture(scope="session")
def browser():
    with sync_api.sync_playwright() as pw:
        b = pw.chromium.launch()
        yield b
        b.close()


class Screen:
    """One browser window at a size, look and theme, with the page's errors collected."""

    def __init__(self, browser, url, w, h, look="b", dark=True, store=None, axe=False):
        phone = w < 560
        # axe=True: the accessibility checker is added to the page, which the page's security policy would block
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme="dark" if dark else "light",
                                       is_mobile=phone, has_touch=phone, bypass_csp=axe)
        init = {"look": "b"} if look == "b" else {}
        init.update({"sideLock": "1", **(store or {})})            # old look: keep the sidebar open
        js = "".join(f"localStorage.setItem({k!r},{v!r});" for k, v in init.items())
        if look != "b":
            js += "localStorage.removeItem('look');"
        self.ctx.add_init_script(js)
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text
                     and self.errors.append(m.text))
        self.phone, self.url = phone, url

    def open(self, path="/"):
        self.page.goto(self.url + path)
        self.page.wait_for_selector(".card", state="attached", timeout=15000)
        self.page.wait_for_timeout(400)
        return self

    def check(self, root=None):
        return self.page.evaluate(CHECKS, root)

    def press(self, selector):
        """Click like a person: tap on a phone; point, then click, with a mouse."""
        if self.phone:
            self.page.tap(selector)
        else:
            self.page.hover(selector)
            self.page.click(selector)
        self.page.wait_for_timeout(250)

    def close(self):
        self.ctx.close()


@pytest.fixture
def screen(browser, pf_url):
    made = []

    def make(*a, url=None, **k):
        s = Screen(browser, url or pf_url, *a, **k)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()
