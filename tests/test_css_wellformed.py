"""Every stylesheet closes what it opens. A missing } once left everything after it (Browse, Add printer, readable
text fixes) applying on phones only, since 0.10.0."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_braces_balance_in_every_stylesheet():
    for css in STATIC.glob("*.css"):
        text = re.sub(r"/\*.*?\*/", "", css.read_text(), flags=re.S)
        depth = 0
        for n, line in enumerate(text.split("\n"), 1):
            depth += line.count("{") - line.count("}")
            assert depth >= 0, f"{css.name}: a }} too many at line {n}"
        assert depth == 0, f"{css.name}: {depth} block(s) never closed"
