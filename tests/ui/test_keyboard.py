"""Keyboard and accessibility: Tab goes through the page in reading order and reaches every control, focus is always
visible, Esc closes popups and puts focus back, and an automatic check (axe-core) finds no serious problems."""
import os

import pytest

from .conftest import AXE, WIDTHS

LOOKS = ["b"]                  # the new look is the only look (0.24.0)
VIEWS = {"old": ["full", "list"], "b": ["full", "lanes", "list"]}

TABBABLE = """[...document.querySelectorAll('a[href], button, input, select, textarea, [tabindex]')]
  .filter(e => !e.disabled && e.tabIndex >= 0 && !e.closest('[hidden], dialog:not([open]), [inert]')
     && getComputedStyle(e).visibility !== 'hidden' && e.getClientRects().length && e.offsetParent !== null)"""
NAME = "(e) => (e.getAttribute('aria-label') || e.textContent || e.id || e.tagName).trim().replace(/\\s+/g, ' ').slice(0, 40)"
KEY = "(e) => { const n = (" + NAME + ")(e); return n + '#' + TAB.filter(x => (" + NAME + ")(x) === n).indexOf(e) + '@' + TAB.indexOf(e); }"

FOCUS_INFO = """() => {
  const TAB = """ + TABBABLE + """;
  const key = """ + KEY + """;
  const e = document.activeElement;
  if (!e || e === document.body) return null;
  const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
  const region = e.closest('.top, header') ? 0 : e.closest('.floor-tools, .tools, .wall-tools') ? 1 : e.closest('main, #grid') ? 2 : 3;
  const card = e.closest('.card');
  const ring = (cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0) || (cs.boxShadow && cs.boxShadow !== 'none');
  return {name: key(e).split('#')[0], key: key(e).split('@')[0], region,
          card: card ? [...document.querySelectorAll('.card')].indexOf(card) : -1, ring,
          visible: r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth,
          y: r.top, x: r.left, h: r.height};
}"""

REACHABLE = """() => { const TAB = """ + TABBABLE + """; const key = """ + KEY + """;
  return TAB.map(e => key(e).split('@')[0]); }"""


def _walk(s, limit=400):
    seen, order = set(), []
    for _ in range(limit):
        s.page.keyboard.press("Tab")
        f = s.page.evaluate(FOCUS_INFO)
        if f is None:
            continue
        if f["key"] in seen:                       # came round to the start
            break
        seen.add(f["key"])
        order.append(f)
    return order


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("w,h", [WIDTHS[0], WIDTHS[3]], ids=["desktop", "phone"])
def test_tab_order_reading_order_every_control_focus_visible(screen, look, w, h):
    for view in VIEWS[look]:
        s = screen(w, h, look, True, {"view": view}).open()
        order = _walk(s)
        assert order, "Tab focuses nothing"
        problems = []
        # where everything is, measured all at once after the walk (not while the page may still be moving)
        pos = s.page.evaluate("() => { const TAB = " + TABBABLE + "; const key = " + KEY + "; "
                              "return Object.fromEntries(TAB.map(e => { const r = (e.closest('.st-chips') || e).getBoundingClientRect(); "
                              "return [key(e).split('@')[0], [r.top, r.left, r.height]]; })); }")
        for f in order:
            if f["key"] in pos:
                f["y"], f["x"], f["h"] = pos[f["key"]]
        last_region, last_card, prev = -1, -1, None
        for f in order:
            if prev and f["region"] < 2 and prev["region"] < 2:
                same_row = abs((f["y"] + f["h"] / 2) - (prev["y"] + prev["h"] / 2)) < max(f["h"], prev["h"]) / 2
                if (same_row and f["x"] < prev["x"] - 2) or (not same_row and f["y"] < prev["y"] - 2):
                    problems.append(f"top bar out of reading order: {prev['name']} → {f['name']}")
            prev = f
            if not f["visible"]:
                problems.append(f"focused but off screen / hidden: {f['name']}")
            if not f["ring"]:
                problems.append(f"no visible focus ring: {f['name']}")
            if f["region"] < last_region and f["region"] != 3:
                problems.append(f"out of reading order (went back up to the top bar/toolbar): {f['name']}")
            if f["card"] >= 0:
                if f["card"] < last_card:
                    problems.append(f"printers out of order: {f['name']} (card {f['card']} after {last_card})")
                last_card = max(last_card, f["card"])
            last_region = max(last_region, f["region"]) if f["region"] != 3 else last_region
        reached = {f["key"] for f in order}
        missing = [k for k in s.page.evaluate(REACHABLE) if k not in reached]
        problems += [f"can't be reached with Tab: {k}" for k in missing[:10]]
        assert problems == [] and s.errors == [], f"{view}: " + "\n".join(dict.fromkeys(problems))
        s.close()


DIALOGS = ["addBtn", "historyBtn", "aboutBtn", "layoutBtn"]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("item", DIALOGS + ["[data-details]", "[data-camera]"])
def test_popups_keyboard(screen, look, item):
    """Opened from the keyboard: focus goes into the popup, Tab stays inside it, Esc closes it, focus comes back."""
    s = screen(1440, 900, look).open()
    if item.startswith("["):
        opener = s.page.query_selector(f".card {item}")
    else:
        s.page.focus("#settingsBtn")
        s.page.keyboard.press("Enter")
        s.page.wait_for_timeout(200)
        topic = {"aboutBtn": "general"}.get(item, "printers")
        if item == "historyBtn":
            s.page.keyboard.press("Escape")
        else:
            s.page.focus(f'#setNav [data-topic="{topic}"]')
            s.page.keyboard.press("Enter")
        s.page.wait_for_timeout(300)
        opener = s.page.query_selector(f"#{item}")
    opener.focus()
    s.page.keyboard.press("Enter")
    s.page.wait_for_selector("dialog[open]")
    s.page.wait_for_timeout(300)
    inside = s.page.evaluate("() => !!document.activeElement.closest('dialog[open]')")
    assert inside, "focus didn't move into the popup"
    for _ in range(25):
        s.page.keyboard.press("Tab")
        assert s.page.evaluate("() => document.activeElement === document.body || !!document.activeElement.closest('dialog[open]')"), \
            "Tab left the popup"
    sticky = s.page.evaluate("() => document.querySelector('dialog[open]').hasAttribute('data-sticky')")
    s.page.keyboard.press("Escape")
    s.page.wait_for_timeout(300)
    if not sticky:
        assert not s.page.query_selector("dialog[open]"), "Esc didn't close the popup"
        back = s.page.evaluate("() => document.activeElement && document.activeElement !== document.body")
        assert back, "focus was lost after closing (it should go back to the button that opened it)"
    assert s.errors == []


@pytest.mark.skipif(not os.path.exists(AXE) and not os.environ.get("CI"), reason="axe-core not installed (npm i axe-core)")
@pytest.mark.parametrize("dark", [True, False], ids=["dark", "light"])
@pytest.mark.parametrize("look", LOOKS)
def test_accessibility_check(screen, look, dark):
    """axe-core: no serious or critical problems (contrast, names on buttons and fields, ARIA misuse)."""
    problems = []
    for view in VIEWS[look]:
        s = screen(1440, 900, look, dark, {"view": view}, axe=True).open()
        s.page.add_script_tag(path=AXE)
        res = s.page.evaluate("""async () => (await axe.run(document, {resultTypes: ['violations']})).violations
            .filter(v => ['serious', 'critical'].includes(v.impact))
            .map(v => v.id + ': ' + v.help + ' — ' + v.nodes.slice(0, 3).map(n => n.target.join(' ')).join(' | '))""")
        problems += [f"{view}: {r}" for r in res]
        s.close()
    assert problems == [], "\n".join(problems)
