"""Every view, popup and menu fits the window and works, in both looks, at every width, dark and light."""
import os

import pytest

from .conftest import SHORT, WIDTHS

LOOKS = ["b"]                  # the new look is the only look (0.24.0)
VIEWS = {"old": ["full", "compact", "list"], "b": ["full", "compact", "lanes", "list"]}
CASES = [(look, view, w, h) for look in LOOKS for view in VIEWS[look] for (w, h) in WIDTHS]


@pytest.mark.parametrize("dark", [True, False], ids=["dark", "light"])
@pytest.mark.parametrize("look,view,w,h", CASES, ids=[f"{a}-{b}-{c}" for a, b, c, _ in CASES])
def test_view_fits(screen, look, view, w, h, dark):
    s = screen(w, h, look, dark, {"view": view, "groupBy": "none"}).open()
    assert s.check() == [] and s.errors == []


SETTINGS_SIZES = WIDTHS + [SHORT]


@pytest.mark.parametrize("dark", [True, False], ids=["dark", "light"])
@pytest.mark.parametrize("w,h", SETTINGS_SIZES, ids=[f"{w}x{h}" for w, h in SETTINGS_SIZES])
def test_settings_every_topic(screen, w, h, dark):
    s = screen(w, h, "b", dark).open()
    s.press("#settingsBtn")
    s.page.wait_for_timeout(500)
    topics = s.page.eval_on_selector_all("#setNav button", "e => e.map(x => x.dataset.topic)")
    assert topics[:2] == ["general", "printers"] and "people" in topics and "connections" in topics
    for t in topics:
        if s.page.is_visible("#setBack"):
            s.press("#setBack")
        s.press(f'#setNav [data-topic="{t}"]')
        s.page.wait_for_timeout(200)
        assert s.page.evaluate("location.hash") == f"#settings/{t}" and s.page.query_selector("#setParts > *")
        assert not s.page.is_visible("#grid") and s.check() == [], t
    s.page.keyboard.press("Escape")
    s.page.wait_for_timeout(200)
    assert not s.page.is_visible("#settingsPage") and s.page.is_visible("#grid") and s.page.evaluate("location.hash") == "" and s.errors == []


DIALOGS = {"addBtn": "printers", "accountBtn": "printers", "historyBtn": None, "plugsBtn": "printers", "notifyBtn": "people", "connectorBtn": "connections",
           "layoutBtn": "printers", "tagsBtn": "printers", "aboutBtn": "general"}


def _menu_item(s, item_id):
    """Open the setting, the way a person would (Job history is a button on the Floor page)."""
    topic = DIALOGS[item_id]
    if topic is None:
        if not s.page.is_visible(f"#{item_id}"):
            s.press("#foldBtn")
    else:
        s.press("#settingsBtn")
        s.page.wait_for_timeout(400)
        s.press(f'#setNav [data-topic="{topic}"]')
    s.press(f"#{item_id}")


def _dialog_ok(s):
    d = s.page.query_selector("dialog[open]")
    assert d, "no popup opened"
    box = d.bounding_box()
    vw, vh = s.page.viewport_size["width"], s.page.viewport_size["height"]
    assert box["x"] >= -1 and box["x"] + box["width"] <= vw + 1, f"popup wider than the window: {box}"
    assert box["y"] >= -1, f"popup starts above the window: {box}"
    if box["y"] + box["height"] > vh + 1:                    # taller than the window: it must scroll
        assert s.page.evaluate("d => getComputedStyle(d).overflowY", d) in ("auto", "scroll"), "tall popup can't scroll"
    return s.check(d)


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[3]], ids=["desktop", "phone"])
@pytest.mark.parametrize("item", DIALOGS)
def test_every_settings_popup(screen, look, w, h, item):
    s = screen(w, h, look).open()
    if s.page.is_hidden(f"#{item}"):                          # hidden items (e.g. an account not needed)
        s.page.wait_for_timeout(0)
    _menu_item(s, item)
    if not s.page.query_selector("dialog[open]"):
        pytest.skip(f"{item} opens no popup here")
    assert _dialog_ok(s) == [] and s.errors == []


CARD_BUTTONS = ["[data-details]", "[data-camera]", "[data-screen]"]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[3]], ids=["desktop", "phone"])
@pytest.mark.parametrize("button", CARD_BUTTONS)
def test_card_popups(screen, look, w, h, button):
    s = screen(w, h, look).open()
    first = s.page.query_selector(f".card {button}")
    assert first, f"no {button} on the demo cards (demo mode has cameras and a Remote Screen)"
    first.scroll_into_view_if_needed()
    first.click()
    s.page.wait_for_timeout(400)
    assert _dialog_ok(s) == [] and s.errors == []


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[1], WIDTHS[3]], ids=["desktop", "laptop", "phone"])
@pytest.mark.parametrize("button", ["#filtersBtn", "#groupBtn"])
def test_toolbar_menus(screen, look, w, h, button):
    s = screen(w, h, look).open()
    if not s.page.is_visible(button):
        pytest.skip(f"{button} not shown at this width")
    s.press(button)
    pop = s.page.get_attribute(button, "aria-controls")
    assert s.page.is_visible(f"#{pop}"), f"{button} opened nothing"
    box = s.page.query_selector(f"#{pop}").bounding_box()
    vw, vh = s.page.viewport_size["width"], s.page.viewport_size["height"]
    assert box["x"] >= 0 and box["x"] + box["width"] <= vw + 1 and box["y"] >= 0, box
    assert s.check(s.page.query_selector(f"#{pop}")) == [] and s.errors == []


LIST_WIDTHS = list(range(900, 1701, 50))


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("side", ["sidebar-open", "sidebar-folded"])
def test_list_fits_at_every_width(screen, look, side):
    """The List's columns fit (or it turns into two lines) at every width, sidebar open or folded."""
    s = screen(1700, 900, look, True, {"view": "list", "groupBy": "status" if look == "b" else "none",
                                       "sideLock": "1" if side == "sidebar-open" else "0"}).open()
    for w in LIST_WIDTHS:
        s.page.set_viewport_size({"width": w, "height": 900})
        s.page.wait_for_timeout(150)
        assert s.check() == [], w
    assert s.errors == []


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", WIDTHS + [SHORT], ids=[f"{w}x{h}" for w, h in WIDTHS + [SHORT]])
def test_an_app_fills_the_window_without_the_page_scrolling(screen, look, w, h):
    """With another app showing, only the app scrolls: PrintFloor's page around it doesn't, and the app ends at
    the bottom of the window (so its popups, centered in it, are fully on screen)."""
    s = screen(w, h, look).open("/#notes")
    s.page.wait_for_timeout(600)
    r = s.page.evaluate("""() => { const f = [...document.querySelectorAll('.app-frame')].find(x => !x.hidden);
        const q = f.getBoundingClientRect();
        return {pageScrolls: document.documentElement.scrollHeight > innerHeight + 1, frameBottom: Math.round(q.bottom), h: innerHeight}; }""")
    assert not r["pageScrolls"] and abs(r["frameBottom"] - r["h"]) <= 1, r



@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[1], WIDTHS[3]], ids=["desktop", "laptop", "phone"])
def test_camera_wall_and_camera_popup(screen, look, w, h):
    """Cameras: the wall shows pictures that fit; a camera opens big; ‹ › step to the next camera."""
    s = screen(w, h, look).open()
    phone = s.page.is_visible("#foldBtn")                 # there it's behind the one button
    if phone:
        s.press("#foldBtn")
    s.press("#wallBtn")
    if phone:
        s.press(".pf-more .sheet-head button")
    s.page.wait_for_function("() => [...document.querySelectorAll('.wall img')].some(i => i.naturalWidth > 0)",
                             timeout=15000)
    assert s.check() == [] and s.errors == []
    s.press("[data-chip-wall]" if phone else "#wallBtn")  # back to the printers
    s.press(".card [data-camera]")
    s.page.wait_for_selector("dialog[open]")
    s.page.wait_for_function("() => [...document.querySelectorAll('dialog[open] img')].some(i => i.naturalWidth > 0)", timeout=15000)
    assert _dialog_ok(s) == []
    step = s.page.query_selector("dialog[open] .cam-step")
    if step and step.is_visible():
        before = s.page.inner_text("dialog[open] h2")
        s.page.keyboard.press("ArrowRight")
        s.page.wait_for_timeout(400)
        assert s.page.inner_text("dialog[open] h2") != before, "arrow key didn't move to the next camera"
    # Full screen: the picture fills the whole window (browser full screen where allowed, else the window), and back
    s.press("#camFull")
    s.page.wait_for_timeout(500)
    r = s.page.evaluate("""() => { const q = document.querySelector('#camDlg').getBoundingClientRect(),
        d = document.querySelector('#camDlg'), i = document.querySelector('#camImg').getBoundingClientRect();
        return {l: q.left, t: q.top, w: q.width, h: q.height, iw: i.width, ih: i.height, W: innerWidth, H: innerHeight,
                scrolls: d.scrollHeight > d.clientHeight + 1 || d.scrollWidth > d.clientWidth + 1, it: i.top}; }""")
    assert abs(r["l"]) <= 1 and abs(r["t"]) <= 1 and r["w"] >= r["W"] - 1 and r["h"] >= r["H"] - 1, f"full screen doesn't fill the window: {r}"
    assert r["iw"] >= r["W"] - 1 and r["ih"] >= r["H"] - 1 and abs(r["it"]) <= 1, f"picture doesn't fill full screen: {r}"
    assert not r["scrolls"], f"full screen scrolls: {r}"
    s.press("#camFull")
    s.page.wait_for_timeout(400)
    assert s.page.evaluate("() => !document.querySelector('#camDlg').classList.contains('full') && !document.fullscreenElement")
    assert s.errors == []


@pytest.mark.parametrize("look", LOOKS)
def test_camera_full_screen_can_be_left_on_an_ipad(screen, look):
    """On an iPad the status bar sits over the top of the page: nothing to tap may be under it, and there's a second way
    out at the bottom. The page fills the window by itself there, without the browser's own full screen."""
    s = screen(1106, 829, look).open()
    s.page.add_init_script("""Object.defineProperty(navigator, 'standalone', { get: () => true });
        window.asked = 0; Element.prototype.requestFullscreen = function () { window.asked++; return Promise.resolve(); };""")
    s.page.reload()
    s.page.wait_for_selector(".card")
    cdp = s.page.context.new_cdp_session(s.page)          # kept, or the insets go with it
    cdp.send("Emulation.setSafeAreaInsetsOverride", {"insets": {"top": 32, "bottom": 20}})
    s.press(".card [data-camera]")
    s.page.wait_for_selector("#camDlg[open]")
    for out in ("#camFull", "#camFullExit"):
        s.press("#camFull")
        s.page.wait_for_timeout(300)
        tops = s.page.evaluate("[...document.querySelectorAll('#camDlg .sheet-head button, #camTitle')].map(b => b.getBoundingClientRect().top)")
        assert min(tops) >= 40, f"under the status bar: {tops}"
        assert s.page.evaluate("innerHeight - document.querySelector('#camFullExit').getBoundingClientRect().bottom") >= 24
        s.page.screenshot(path="/tmp/ui/cam-ipad.png")
        s.press(out)
        s.page.wait_for_timeout(300)
        assert not s.page.evaluate("document.querySelector('#camDlg').classList.contains('full')")
        assert not s.page.is_visible("#camFullExit")
    assert s.page.evaluate("window.asked") == 0
    assert s.errors == []


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [(1920, 740), WIDTHS[0], WIDTHS[3]], ids=["wide-short", "desktop", "phone"])
def test_top_bar_stays_when_the_page_scrolls(screen, big_url, look, w, h):
    """Scrolling the printers never moves the top bar (Danny: the top bar must stay)."""
    s = screen(w, h, look, url=big_url).open()
    s.page.wait_for_selector(".card")
    before = s.page.evaluate("() => Math.round(document.querySelector('.top').getBoundingClientRect().top)")
    s.page.mouse.move(w // 2, h - 60)
    s.page.mouse.wheel(0, 700)
    s.page.wait_for_timeout(400)
    r = s.page.evaluate("""() => { const t = document.querySelector('.top').getBoundingClientRect();
        return {top: Math.round(t.top), scrolled: Math.round(scrollY), visible: t.bottom > 0 && t.height > 0}; }""")
    assert r["scrolled"] > 0, f"the page didn't scroll, the test proves nothing: {r}"
    assert r["visible"] and abs(r["top"] - before) <= 1, f"top bar moved when the page scrolled (was at {before}): {r}"


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[1], WIDTHS[3]], ids=["desktop", "laptop", "phone"])
def test_offered_update_shows_in_the_top_bar(screen, update_url, look, w, h):
    """PrintFloor for Windows: an offered version shows as "Update to …"; its popup fits and says what happens."""
    s = screen(w, h, look, url=update_url).open()
    s.page.wait_for_selector("#updateBtn:not([hidden])", timeout=20000)
    assert s.page.inner_text("#updateBtn") == "Update to 99.0.0"
    assert s.check() == []
    s.press("#updateBtn")
    s.page.wait_for_selector("#updateDlg[open]")
    text = s.page.inner_text("#updateDlg")
    assert "99.0.0" in text and "kept" in text
    assert s.check(s.page.query_selector("#updateDlg")) == []
    s.press("#updateDlg [data-close].btn")
    assert not s.page.evaluate("() => document.querySelector('#updateDlg').open")
    assert s.errors == []



@pytest.mark.parametrize("look,view", [(lk, v) for lk in LOOKS for v in VIEWS[lk]
                                        if v != "lanes" and (lk, v) != ("b", "list")])   # those show the reason already
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[3]], ids=["desktop", "phone"])
def test_tap_paused_shows_why(screen, look, view, w, h):
    """Danny: on the phone, tap Paused to see why. The pill is a button when the printer gives a reason."""
    s = screen(w, h, look, True, {"view": view, "groupBy": "none"}).open()
    card = s.page.locator(".card", has_text="A1 mini").filter(has=s.page.locator("[data-why]")).first
    pill = card.locator("[data-why]")
    pill.scroll_into_view_if_needed()
    assert pill.inner_text().startswith("Paused")
    s.press(f".card[data-id='{card.get_attribute('data-id')}'] [data-why]")
    s.page.wait_for_selector("#whyDlg[open]")
    assert s.page.inner_text("#whyTitle") == "Why A1 mini is paused"
    assert s.page.inner_text("#whyText") == "Filament ran out (AMS Lite slot 1)"
    assert "Phone stand" in s.page.inner_text("#whyJob")
    assert s.check(s.page.query_selector("#whyDlg")) == []
    s.page.click("#whyDlg [data-details]")
    s.page.wait_for_selector("#whyDlg", state="hidden")
    s.page.wait_for_selector("dialog[open]")                     # Details for that printer
    assert not s.page.query_selector_all(".card:has-text('Voron 2.4') [data-why]")   # no reason: plain pill
    assert s.errors == []


@pytest.mark.parametrize("w,h", [(390, 844), (360, 740)])
def test_lanes_show_the_time_left_on_a_phone(screen, w, h):
    """The time was cut off to "1..." when a printer had a camera, screen, panel and power button (2026-12-29)."""
    s = screen(w, h, "b", True, {"view": "lanes"}).open()
    s.page.wait_for_selector(".card.ln .ln-num small")
    s.page.evaluate("""() => { for (const e of document.querySelectorAll(".card.ln")) { const b = e.querySelector(".ln-btns"); while (b.children.length < 5) b.append(b.firstElementChild.cloneNode(true)); } }""")
    seen = s.page.eval_on_selector_all(".card.ln", """(l) => l.map((e) => { const t = e.querySelector(".ln-num small"), b = e.querySelector(".ln-btns").getBoundingClientRect(), c = e.getBoundingClientRect();
      return [t.textContent, t.scrollWidth <= t.clientWidth + 1, b.right <= c.right && b.bottom <= c.bottom, new Set([...e.querySelectorAll(".ln-btns > *")].map((x) => Math.round(x.getBoundingClientRect().top))).size]; })""")
    assert any(t.endswith("left") for t, *_ in seen) and all(whole and fits and rows == 1 for _, whole, fits, rows in seen), seen
    if os.environ.get("SHOTS"):
        s.page.screenshot(path=f"{os.environ['SHOTS']}/pf-lanes-{w}.png")
    assert s.errors == []
