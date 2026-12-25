"""Live updates (pf-live.js): one connection for all the tabs of a browser. Over plain http a browser opens at most 6
connections to an address, all tabs together; a live connection per tab used them up and everything stopped loading."""
import os
import subprocess
import sys
import time
import urllib.request

import pytest

from .conftest import ROOT, _free_port

QUICK = """async () => { const c = new AbortController(); setTimeout(() => c.abort(), 4000);
  try { return (await fetch('/api/about', { signal: c.signal, cache: 'no-store' })).ok; } catch (_) { return false; } }"""
RENAME = """async (name) => (await fetch('/api/dashboard', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ name }) })).status"""


@pytest.fixture
def ctx(browser):
    c = browser.new_context(viewport={"width": 1200, "height": 800})
    yield c
    c.close()


def tab(ctx, url):
    p = ctx.new_page()
    p.goto(url)
    p.wait_for_selector(".card", timeout=8000)
    p.wait_for_function("() => document.querySelector('#liveText').textContent === 'Live'", timeout=8000)
    return p


def renamed(pages, name):
    assert pages[0].evaluate(RENAME, name) == 200
    for p in pages:
        p.wait_for_function("(n) => document.title.includes(n)", arg=name, timeout=5000)


def test_nine_tabs_stay_live(ctx, pf_url):
    pages = [tab(ctx, pf_url) for _ in range(9)]
    assert pages[-1].evaluate(QUICK), "nothing answers any more with nine tabs open"
    renamed(pages, "Nine tabs")
    for p in pages[:5]:                    # the first ones, which started it, go away
        p.close()
    renamed(pages[5:], "Four left")
    renamed([tab(ctx, pf_url), *pages[5:]], "One more")


def test_without_a_shared_worker(ctx, pf_url):
    ctx.add_init_script("delete window.SharedWorker")
    renamed([tab(ctx, pf_url), tab(ctx, pf_url)], "Each its own")


def test_a_worker_that_never_answers(ctx, pf_url):
    ctx.add_init_script("window.SharedWorker = class { constructor() { this.port = { postMessage() {}, close() {} }; } }")
    p = ctx.new_page()
    p.goto(pf_url)
    p.wait_for_function("() => document.querySelector('#liveText').textContent === 'Live'", timeout=12000)


def test_back_after_a_restart(ctx, tmp_path):
    port = _free_port()
    env = {**os.environ, "PF_DEMO": "1", "PRINTER_DASH_PORT": str(port), "PRINTER_DASH_DATA": str(tmp_path), "PF_APPS": ""}
    run = lambda: subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: E731
    proc = run()
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/about", timeout=1)
                break
            except OSError:
                time.sleep(0.2)
        pages = [tab(ctx, f"http://127.0.0.1:{port}") for _ in range(2)]
        proc.terminate()
        proc.wait(15)
        for p in pages:
            p.wait_for_selector("#liveBanner:not([hidden])", timeout=10000)
        proc = run()
        for p in pages:
            p.wait_for_selector("#liveBanner", state="hidden", timeout=30000)
        renamed(pages, "Back again")
    finally:
        proc.terminate()
        proc.wait(15)


def test_opened_again_as_an_app_goes_where_asked(ctx, pf_url):
    """The browser hands a second start of the installed app to the open window (launchQueue)."""
    p = ctx.new_page()
    p.add_init_script("""Object.defineProperty(window, 'launchQueue', { value: { setConsumer(f) { window.launched = f; } } })""")
    p.goto(pf_url)
    p.wait_for_selector(".card", timeout=8000)
    p.evaluate("u => launched({ targetURL: u })", pf_url + "/#notes")
    p.wait_for_selector('iframe[data-app="notes"]', timeout=4000)
    p.evaluate("u => launched({ targetURL: u })", pf_url + "/")                      # the plain icon: stay where you were
    p.wait_for_timeout(300)
    assert p.evaluate("location.hash").startswith("#notes")
    p.evaluate("launched({ targetURL: null })")
