"""The new look (design B): the only look since 0.24.0 (data-look="b" always on); its CSS stays scoped under it."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_look_b_css_is_scoped():
    css = (STATIC / "look-b.css").read_text(encoding="utf-8")
    body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = [r.strip() for r in re.findall(r"([^{}@]+)\{", body)]
    for sel in rules:
        if sel == "font-face" or sel.startswith(("media ", "from", "to")):
            continue
        if sel.startswith(".menu .labs-btn"):          # the switch itself lives in the default look too
            continue
        assert '[data-look="b"]' in sel, f"unscoped rule in look-b.css: {sel}"


def test_page_loads_look_b_last_and_it_is_always_on():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert html.index("/static/theme.css") < html.index("/static/look-b.css")
    assert '<html lang="en" data-look="b">' in html
    assert 'id="lookB"' not in html and "Labs" not in html                   # no switch any more (Danny 2026-12-21)
    assert "applyLook(true);" in (STATIC / "app.js").read_text(encoding="utf-8")


def test_fonts_ship_with_their_license():
    for f in ("inter-latin-wght-normal.woff2", "inter-tight-latin-wght-normal.woff2", "Inter-OFL.txt", "InterTight-OFL.txt"):
        assert (STATIC / "fonts" / f).exists(), f


def test_lanes_view_is_new_look_only():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "look-b.css").read_text(encoding="utf-8")
    assert '"lanes"' in js and "function laneHTML" in js
    assert 'state.view === "lanes" && document.documentElement.dataset.look !== "b"' in js   # saved Lanes, look off -> Full
    assert ':root:not([data-look="b"]) .size-seg [data-view="lanes"] { display: none; }' in css


def test_new_look_uses_a_top_bar_on_wide_screens():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "look-b.css").read_text(encoding="utf-8")
    assert "active: () => !newTop()" in js                       # the sidebar doesn't auto-fold under the new look
    assert ':root[data-look="b"] main, :root[data-look="b"] .banner { margin-left: 0; }' in css


def test_details_sections_are_tagged_for_the_new_layout():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for key in ("problem", "job", "control", "usage", "temps", "filament", "remove"):
        assert f'data-sec="{key}"' in js, key
    assert "function camStep(dir)" in js and 'data-cam-step' in (STATIC / "index.html").read_text(encoding="utf-8")


def test_settings_menu_fits_the_screen():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "theme.css").read_text(encoding="utf-8")
    assert "function fitMenu()" in js and "if (open) fitMenu();" in js
    assert "#settingsMenu { overflow-y: auto;" in css


def test_lanes_scroll_sideways_only_and_scale():
    css = (STATIC / "look-b.css").read_text(encoding="utf-8")
    assert "overflow-x: auto; overflow-y: hidden;" in css and "calc(400px * var(--ln))" in css
    assert 'id="lnSize"' in (STATIC / "index.html").read_text(encoding="utf-8")


def test_settings_flyouts_are_not_clipped_or_off_screen():
    theme = (STATIC / "theme.css").read_text()
    # the scrolling Settings menu clipped the app flyouts on wide screens: scrolling is for phones only
    assert "@media (max-width: 560px) {\n  #settingsMenu { overflow-y: auto;" in theme
    # new look: the menu hangs at the right edge, so flyouts open to its left
    assert 'menu .submenu { left: auto; right: calc(100% + 10px)' in (STATIC / "look-b.css").read_text()
