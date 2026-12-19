"""Text files are read and written as UTF-8 everywhere. Without saying so, Windows uses its own code page and the
page's ✕ … › come out garbled (PrintFloor for Windows, 0.22.1)."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

APP = Path(__file__).resolve().parents[1] / "app"


def test_no_text_read_or_write_without_an_encoding():
    bad = []
    for f in APP.rglob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.(read_text|write_text)\((?![^)]*encoding)", line):
                bad.append(f"{f.relative_to(APP.parent)}:{n}: {line.strip()}")
    assert not bad, "say encoding=\"utf-8\":\n" + "\n".join(bad)


def test_the_page_keeps_its_symbols(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTER_DASH_DATA", str(tmp_path))
    from app.web import create_app
    with TestClient(create_app()) as c:
        page = c.get("/").text
    assert "✕" in page and "…" in page and "â€" not in page
