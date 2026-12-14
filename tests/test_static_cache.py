"""Static files must be revalidated, so an update never mixes a new page with old cached CSS/JS."""
import pytest
from fastapi.testclient import TestClient

from app import config
from app.cloud import bambu as bc
from app.manager import Manager
from app.web import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    bc.set_account(None)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        yield c


@pytest.mark.parametrize("name", ["theme.css", "app.css", "app.js"])
def test_static_files_are_revalidated(client, name):
    r = client.get(f"/static/{name}")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    again = client.get(f"/static/{name}", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
