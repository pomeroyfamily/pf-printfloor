"""File locations (PF_PATHS) for Browse in the control panel, and PrintQueue's one-time move out."""
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import config, files
from app.manager import Manager
from app.web import create_app

PNG = b"\x89PNG\r\n\x1a\nfake"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    models = tmp_path / "models"
    (models / "Sub").mkdir(parents=True)
    with zipfile.ZipFile(models / "Box.gcode.3mf", "w") as z:
        z.writestr("Metadata/plate_1.png", PNG)
    (models / "Sub" / "a.gcode").write_text("G28")
    (models / "b.stl").write_bytes(b"solid")
    (tmp_path / "secret.3mf").write_bytes(b"x")
    monkeypatch.setenv("PF_PATHS", f"Y:\\={models}")
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        c.tmp = tmp_path
        yield c


def test_browse_and_pictures(client):
    drives = client.get("/api/files/browse").json()["entries"]
    assert [d["name"] for d in drives] == ["Y:\\"]
    loc = drives[0]["loc"]
    d = client.get("/api/files/browse", params={"loc": loc}).json()
    assert [(e["name"], e["kind"]) for e in d["entries"]] == [("Sub", "folder"), ("Box.gcode.3mf", "3mf")]
    assert d["entries"][1]["shown"] == "Y:\\Box.gcode.3mf"
    assert client.get("/api/files/browse", params={"loc": loc, "path": "../"}).status_code == 400
    r = client.get("/api/files/image", params={"loc": loc, "path": "Box.gcode.3mf", "v": "1"})
    assert r.status_code == 200 and r.content == PNG and "immutable" in r.headers["cache-control"]
    assert client.get("/api/files/image", params={"loc": loc, "path": "b.stl"}).status_code == 404
    assert client.get("/api/files/browse", params={"loc": "nope"}).status_code == 400


def test_old_name_still_works(monkeypatch, tmp_path):
    monkeypatch.delenv("PF_PATHS", raising=False)
    monkeypatch.setenv("PQ_PATHS", f"Y:\\={tmp_path}")
    assert files.env_locations()[0]["show_as"] == "Y:\\"


def test_printqueue_export(client):
    assert client.get("/api/pq/export").status_code == 404          # nothing to hand over
    db = client.app.state.mgr.store
    with db._lock:
        db._db.execute("CREATE TABLE pq_tickets (id INTEGER PRIMARY KEY, name TEXT)")
        db._db.execute("CREATE TABLE pq_customers (id INTEGER PRIMARY KEY, name TEXT)")
        db._db.execute("INSERT INTO pq_tickets (name) VALUES ('Grinch')")
        db._db.commit()
    db.set_app_setting("print_queue", {"done_days": 4})
    out = client.get("/api/pq/export").json()
    assert out["tables"]["pq_tickets"] == {"columns": ["id", "name"], "rows": [[1, "Grinch"]]}
    assert out["tables"]["pq_customers"]["rows"] == []
    assert "printers" not in out["tables"] and out["settings"] == {"print_queue": {"done_days": 4}}


def test_no_queue_in_the_page(client):
    page = client.get("/").text
    assert "pq.js" not in page and "PrintQueue" not in page and 'id="modeSeg"' in page
    assert client.get("/api/pq/board").status_code == 404


def test_windows_install_offers_its_own_drives(monkeypatch, tmp_path):
    """PrintFloor installed on Windows (no PF_PATHS): the computer's own drives, shown as they are."""
    monkeypatch.delenv("PF_PATHS", raising=False)
    monkeypatch.delenv("PQ_PATHS", raising=False)
    monkeypatch.setattr(files.sys, "platform", "win32")
    monkeypatch.setattr(files, "_windows_drives", lambda: [str(tmp_path)])
    locs = files.env_locations()
    assert [(x["name"], x["path"]) for x in locs] == [(str(tmp_path), str(tmp_path))]
    monkeypatch.setenv("PF_PATHS", f"Y:\\={tmp_path}")                      # PF_PATHS still wins
    assert [x["name"] for x in files.env_locations()] == ["Y:\\"]
