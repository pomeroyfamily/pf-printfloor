"""Dark picked in Settings must get the Violet Studio colours.

app.css still carries the old :root[data-theme="dark"] block; theme.css must override it with a
selector at least as specific (it loads later), or the old grey dark theme comes back.
"""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_theme_css_overrides_explicit_dark():
    css = (STATIC / "theme.css").read_text(encoding="utf-8")
    m = re.search(r':root\[data-theme="dark"\]\s*\{([^}]*)\}', css)
    assert m, 'theme.css needs a :root[data-theme="dark"] block'
    assert "--surface: #19152A" in m.group(1) and "--bg: #100D1C" in m.group(1)
