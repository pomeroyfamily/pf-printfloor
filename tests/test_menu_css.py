"""The Settings menu in the sidebar must not be clipped by the sidebar's scrolling (0.14.5).

The sidebar is a scroll box; the menu is wider than it and its app flyouts open sideways, so the menu has to be
taken out with position: fixed, and must not scroll itself (that would clip the flyouts again)."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "app" / "static" / "theme.css").read_text(encoding="utf-8")


def test_sidebar_settings_menu_escapes_the_sidebar():
    rules = re.findall(r"\.top-actions > \.menu-wrap \.menu \{([^}]*)\}", CSS)
    assert rules, "no rule for the sidebar's Settings menu"
    last = rules[-1]
    assert "position: fixed" in last and "overflow: visible" in last
    assert re.search(r"\.top-actions > \.menu-wrap \.menu \.submenu \{[^}]*left: calc\(100% \+ 10px\)", CSS)
