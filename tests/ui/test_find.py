"""Search everything (find.js), the short app names, and the tools folded behind one button on phones."""
import http.server
import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from app import __version__

from .conftest import Screen, _start

SIZES = [(1440, 900), (390, 844)]


class _App(http.server.BaseHTTPRequestHandler):
    """A made-up app: a page, and api/find that knows two notes. Its answer to "locked" is 401."""

    version = "1.2.3"

    def do_GET(self):
        u = urlsplit(self.path)
        q = parse_qs(u.query).get("q", [""])[0]
        code, kind, body = 200, "text/html", b"<!doctype html><title>Notes</title><h1>Notes</h1>"
        if u.path == "/api/find":
            kind = "application/json"
            code = 401 if q == "locked" else 200
            notes = [{"kind": "Note", "title": "Owl <b>colors</b>", "sub": "Garage", "to": "#/note/7"},
                     {"kind": "Note", "title": "Owl sizes", "sub": "", "to": "javascript:alert(1)"}]
            body = json.dumps({"items": notes if q == "owl" else []}).encode()
        if u.path == "/" and "set=ink" in u.query:
            body = b"<!doctype html><title>Ink</title><div style='height:220px'>Ink</div>"
        if u.path == "/api/settings-pages":
            kind = "application/json"
            body = json.dumps({"pages": [{"id": "ink", "topic": "ink", "name": "Ink", "about": "Colors", "order": 15, "title": "Ink colors",
                                          "words": "pen"}, {"id": "../bad", "title": "No"}]}).encode()
        if u.path == "/api/shell-pages":
            kind = "application/json"
            body = json.dumps({"pages": [{"key": "ideas", "name": "Print Ideas", "path": "ideas"}, {"key": "notes", "name": "Taken", "path": "x"},
                                         {"key": "bad", "name": "Bad", "path": "//example.com"}, {"key": "worse", "name": "Worse", "path": "../down"}]}).encode()
        if u.path == "/ideas":
            body = b"<!doctype html><title>Ideas</title><h1>Ideas</h1>"
        if u.path == "/api/status":
            kind, body = "application/json", json.dumps({"version": _App.version}).encode()
        self.send_response(code)
        self.send_header("content-type", kind)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _App)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    addr = f"http://127.0.0.1:{srv.server_address[1]}"
    proc, base = _start(tmp_path_factory, apps=f"notes|PrintNotes|{addr};floor;down|Print Shop|http://127.0.0.1:9")
    yield base
    proc.terminate()
    proc.wait(10)
    srv.shutdown()


@pytest.fixture(params=SIZES, ids=["desktop", "phone"])
def s(browser, url, request):
    scr = Screen(browser, url, *request.param).open()
    yield scr
    assert scr.errors == []
    scr.ctx.close()


def _look(s, q):
    s.page.fill("#findQ", q)
    s.page.wait_for_timeout(900)


def test_short_names_in_the_switch_and_the_menu(s):
    assert s.page.locator("#modeSeg button").all_inner_texts() == ["Notes", "Ideas", "Floor", "Shop"]
    assert s.page.get_attribute('#modeSeg [data-mode="app:notes"]', "title") == "PrintNotes"


def test_a_page_with_its_own_button(s, url):
    """Right after its app, in the switch and in the phones' list; the address leads back to it; no version line of its own."""
    p = s.page
    assert p.locator("#modePick option").all_inner_texts() == ["Notes", "Ideas", "Floor", "Shop"]
    p.goto(url + "/api/about")
    p.goto(url + "/#ideas/one")
    p.locator('iframe[data-app="ideas"]').wait_for()
    assert p.get_attribute('iframe[data-app="ideas"]', "src") == "/notes/ideas?shell=1#/one"
    assert p.frame_locator('iframe[data-app="ideas"]').locator("h1").inner_text() == "Ideas"
    assert p.get_attribute('#modeSeg [data-mode="app:ideas"]', "aria-pressed") == "true" and p.url.endswith("#ideas/one")
    assert [a["key"] for a in p.evaluate("pfShell.apps()")] == ["notes", "down"] and p.evaluate("pfShell.current()") == "notes"


def test_settings_of_an_app_that_has_them(s):
    """Versions with a Reload; an app's own part of the page; an app that doesn't answer adds nothing."""
    s.press("#settingsBtn")
    s.page.wait_for_timeout(900)
    names = s.page.locator("#setNav button b").all_inner_texts()
    assert names == ["General", "Ink", "Printers", "Alerts", "Connections"], names
    s.press('#setNav [data-topic="general"]')
    s.page.wait_for_timeout(900)
    ver = {k: s.page.inner_text(f'[data-ver="{k}"] .app-ver') for k in ("floor", "notes", "down")}
    assert ver == {"floor": __version__, "notes": "1.2.3", "down": "not answering"}
    assert s.page.locator("#setParts iframe").count() == 0
    if s.page.is_visible("#setBack"):
        s.press("#setBack")
    s.page.fill("#setQ", "pen color")
    assert s.page.locator("#setNav button").all_inner_texts() == ["Ink\nInk colors"]
    s.press('#setNav [data-topic="ink"]')
    s.page.wait_for_timeout(900)
    f = s.page.query_selector("#setParts iframe")
    assert "/notes/?shell=1&set=ink" in f.get_attribute("src") and 200 <= f.bounding_box()["height"] <= 330 and s.check() == []
    s.page.reload()                                                    # the address opens it again
    s.page.wait_for_selector("#setParts iframe")
    _go(s, "app:notes")                   # an app's tab leaves Settings
    s.page.wait_for_timeout(500)
    assert not s.page.is_visible("#settingsPage") and s.page.evaluate("location.hash").startswith("#notes")


def _go(s, app):
    """To another app: its tab, or on a phone the list on the app's name."""
    if s.page.is_visible("#modePick"):
        s.page.select_option("#modePick", app)
    else:
        s.page.click(f'#modeSeg [data-mode="{app}"]')


def test_find_a_note_and_a_printer(s):
    s.press("#findBtn")
    _look(s, "owl")
    assert s.page.locator(".find-row b").all_inner_texts() == ["Owl <b>colors</b>", "Owl sizes"]     # words, never markup
    assert "Shop didn't answer" in s.page.inner_text("#findOut")
    assert s.check() == []
    s.page.keyboard.press("ArrowDown")
    s.page.keyboard.press("Enter")                       # an address that isn't a page of the app: just the app
    s.page.wait_for_timeout(500)
    assert s.page.evaluate("location.hash") == "#notes" and not s.page.evaluate("findDlg.open")
    s.press("#findBtn")
    _look(s, "owl")
    s.page.keyboard.press("Enter")
    s.page.wait_for_timeout(500)
    assert s.page.evaluate("location.hash") == "#notes/note/7"
    s.press("#findBtn")
    _look(s, "p1s")
    s.page.locator(".find-row", has_text="Printer").first.click()
    s.page.wait_for_selector("#detailsDlg[open]")
    assert s.page.evaluate("document.body.dataset.app") == ""


def test_find_says_when_there_is_nothing_or_a_login_is_needed(s):
    s.press("#findBtn")
    _look(s, "zzzz")
    assert 'Nothing matches "zzzz"' in s.page.inner_text("#findSay")
    _look(s, "locked")
    assert "Log in to Notes to search it" in s.page.inner_text("#findOut")
    s.page.keyboard.press("Escape")
    s.page.keyboard.press("Control+k")
    assert s.page.evaluate("findDlg.open")


def test_an_updated_app_offers_a_reload(s):
    """The tabs keep their page, so an app updated meanwhile says so, and reloads only when asked."""
    _go(s, "app:notes")
    s.page.wait_for_timeout(900)
    frame = s.page.frame(url=lambda u: "/notes/" in u)
    frame.evaluate("window.typed = 'half a note'")
    again = lambda: (s.page.evaluate("window.dispatchEvent(new Event('focus')); document.querySelector('#modeSeg [data-mode=\"app:notes\"]').click()"), s.page.wait_for_timeout(900))   # noqa: E731
    again()
    assert not s.page.is_visible("#renew")
    _App.version = "1.3.0"
    try:
        again()
        assert "PrintNotes was updated" in s.page.inner_text("#renew") and frame.evaluate("window.typed") == "half a note" and s.check() == []
        _go(s, "floor")
        assert not s.page.is_visible("#renew")                       # not about the page on screen
        again()
        s.page.click("#renew button")
        s.page.wait_for_timeout(1200)
        assert not s.page.is_visible("#renew") and s.page.frame(url=lambda u: "/notes/" in u).evaluate("window.typed") is None
        again()
        assert not s.page.is_visible("#renew")
    finally:
        _App.version = "1.2.3"


def test_no_search_without_apps(browser, tmp_path_factory):
    proc, base = _start(tmp_path_factory, apps="")
    try:
        scr = Screen(browser, base, 1440, 900).open()
        assert not scr.page.is_visible("#findBtn")
        scr.page.keyboard.press("Control+k")
        assert not scr.page.evaluate("findDlg.open")
        scr.press("#settingsBtn")                             # PrintFloor on its own: only its own settings
        scr.page.wait_for_timeout(500)
        assert scr.page.locator("#setNav button b").all_inner_texts() == ["General", "Printers", "Alerts", "Connections"]
        assert not scr.page.is_visible("#opensPart") and scr.page.is_visible("#themeSeg")
        scr.ctx.close()
    finally:
        proc.terminate()
        proc.wait(10)


def test_phone_header_is_two_lines_with_everything_else_behind_one_button(browser, url):
    """Danny, 2026-12-24: "the top is just so noisy". The app and search, then the statuses and Filter; nothing more."""
    s = Screen(browser, url, 390, 844).open()
    assert s.page.locator(".card").first.bounding_box()["y"] < 130
    assert not s.page.is_visible("#modeSeg") and not s.page.is_visible(".size-seg") and not s.page.is_visible("#foldDot")
    assert s.page.locator("#modePick option").all_inner_texts() == ["Notes", "Ideas", "Floor", "Shop"] and s.page.input_value("#modePick") == "floor"
    # one tap on a status shows just those; again, all of them
    n = lambda: s.page.locator("#grid .card:visible").count()   # noqa: E731
    everything = n()
    s.press('[data-chip="printing"]')
    assert 0 < n() < everything and s.page.is_visible("#foldDot") and "1 filter on" in s.page.get_attribute("#foldBtn", "aria-label")
    s.press('[data-chip="printing"]')
    assert n() == everything
    # the rest is in one sheet, with the filters open
    s.press("#foldBtn")
    for x in (".size-seg", "#sortSeg", "#groupBtn", "#filtersPop", "#wallBtn"):
        assert s.page.locator(f".pf-more {x}").is_visible(), x
    assert s.check(s.page.query_selector(".pf-more")) == []
    s.press(".pf-more #groupBtn")
    assert s.page.is_visible("#groupPop") and not s.page.is_visible("#filtersPop")
    s.press('.pf-more [data-view="lanes"]')
    s.press(".pf-more #historyBtn")
    s.page.wait_for_timeout(300)
    assert not s.page.is_visible(".pf-more") and s.page.query_selector("dialog[open]")      # it makes way for the history
    s.page.keyboard.press("Escape")
    # the camera wall can be left from the first line
    s.press("#foldBtn")
    s.press("#wallBtn")
    s.press(".pf-more .sheet-head button")
    s.press("[data-chip-wall]")
    assert s.page.is_visible("#grid")
    s.page.select_option("#modePick", "app:notes")
    s.page.wait_for_timeout(300)
    assert s.page.evaluate("document.body.dataset.app") == "notes" and not s.page.is_visible("#statusChips")
    s.page.select_option("#modePick", "floor")
    assert s.page.is_visible("#statusChips") and s.check() == [] and s.errors == []
    # a wider window has its tools back in place
    s.page.set_viewport_size({"width": 1440, "height": 900})
    s.page.wait_for_timeout(300)
    assert s.page.locator(".top #filtersBtn").is_visible() and s.page.locator(".top .size-seg").is_visible() and not s.page.is_visible("#foldBtn")
    s.ctx.close()


def test_an_apps_own_address_opens_with_the_bar(screen):
    s = screen(1440, 900).open("/notes/#/note/7")
    s.page.wait_for_selector('iframe[data-app="notes"]')
    assert s.page.evaluate("location.pathname + location.search + location.hash") == "/#notes/note/7"
    assert s.page.get_attribute('iframe[data-app="notes"]', "src") == "/notes/?shell=1#/note/7"
    s.page.reload()
    s.page.wait_for_selector('iframe[data-app="notes"]')
    assert s.page.evaluate("location.hash") == "#notes/note/7"


def test_the_address_opens_on_the_app_you_chose(browser, url):
    s = Screen(browser, url, 1440, 900).open()
    p = s.page
    at = lambda: p.evaluate("[location.hash, document.body.dataset.app || '', document.documentElement.classList.contains('opening')]")      # noqa: E731
    try:
        p.evaluate("location.hash = '#settings/general'")
        p.wait_for_selector("#opensOn:visible")
        assert p.locator("#opensOn option").all_inner_texts() == ["Notes", "Ideas", "Floor", "Shop"] and p.input_value("#opensOn") == "floor"
        assert p.inner_text("#opensAt") == "127.0.0.1"
        p.select_option("#opensOn", "notes")
        p.wait_for_timeout(400)
        p.goto(url + "/")
        p.wait_for_selector('iframe[data-app="notes"]:visible')
        assert at() == ["#notes", "notes", False] and not p.is_visible("#grid")
        p.click('#modeSeg [data-mode="floor"]')                       # Floor has its own address now, and a reload stays there
        assert at() == ["#floor", "", False] and p.is_visible("#grid")
        p.reload()
        p.wait_for_selector("#modeSeg [data-mode='app:notes']:visible")
        p.wait_for_timeout(500)
        assert at() == ["#floor", "", False] and p.is_visible("#grid")
        p.go_back()
        p.wait_for_selector('iframe[data-app="notes"]:visible')
        p.goto(url + "/#down")                                        # a link to another app still goes there
        p.wait_for_selector('iframe[data-app="down"]:visible')
        p.evaluate("fetch('/api/shell/switch', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ opens: 'ideas' }) })")
        p.wait_for_timeout(300)
        p.goto("about:blank")
        p.goto(url + "/")                                             # a page of an app, with its own button
        p.wait_for_selector('iframe[data-app="ideas"]:visible')
        p.evaluate("fetch('/api/shell/switch', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ opens: 'gone' }) })")
        p.wait_for_timeout(300)
        p.goto("about:blank")
        p.goto(url + "/")                                             # an app that isn't there any more: the printers
        p.wait_for_timeout(1200)
        assert at() == ["", "", False] and p.is_visible("#grid")
    finally:
        p.evaluate("fetch('/api/shell/switch', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ opens: 'floor' }) })")
        p.wait_for_timeout(300)
        s.ctx.close()


def test_the_apps_in_your_own_order(browser, tmp_path_factory):
    """A page of another app, with its own button, goes anywhere too."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _App)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    proc, base = _start(tmp_path_factory, apps=f"floor;notes|PrintNotes|http://127.0.0.1:{srv.server_address[1]};down|Print Shop|http://127.0.0.1:9")
    try:
        for w, h in SIZES:
            s = Screen(browser, base, w, h, axe=True).open("/#settings/general")
            p = s.page
            # as they're seen, left to right: a style can move a button too
            names = lambda: p.evaluate("""() => [...document.querySelectorAll('#modeSeg button')].map((b) => [b.getBoundingClientRect().left, b.textContent])
              .sort((a, b) => a[0] - b[0]).map((x) => x[1])""") if w > 1000 else p.locator("#modeSeg button").all_inner_texts()      # noqa: E731
            p.wait_for_selector("#appOrder li:nth-child(4)")
            if w > 1000:
                assert names() == ["Floor", "Notes", "Ideas", "Shop"]
                p.click("[aria-label='Move right: Ideas']")
                assert p.evaluate("document.activeElement.ariaLabel") == "Move left: Ideas"      # it's last now: the other one
                p.click("[aria-label='Move right: Floor']")
                p.wait_for_timeout(300)
            assert names() == ["Notes", "Floor", "Shop", "Ideas"] == p.locator("#appOrder span").all_inner_texts() == p.locator("#modePick option").all_inner_texts()
            assert s.check() == [] and s.errors == []
            s.ctx.close()
    finally:
        proc.terminate()
        proc.wait(10)
        srv.shutdown()
