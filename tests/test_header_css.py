"""Medium windows (561-899px) stack the header instead of squeezing the title (0.15.1)."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "app" / "static" / "theme.css").read_text()


def test_medium_width_header_stacks():
    m = re.search(r"@media \(min-width: 561px\) and \(max-width: 899px\) \{(.*?)\n\}", CSS, re.S)
    assert m, "medium-width header block missing"
    block = m.group(1)
    assert ".top-title { display: contents; }" in block
    assert "flex-wrap: wrap" in block.split(".top-actions", 1)[1].split("}", 1)[0]   # buttons wrap, never squeeze
