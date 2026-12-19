"""Offered updates for PrintFloor on Windows: only what the maintainer offers, only newer, checked before it runs."""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import __version__, updates

INSTALLER = b"MZ pretend installer"
SHA = hashlib.sha256(INSTALLER).hexdigest()


def manifest(version="99.0.0", sha=SHA, url=None):
    url = url or f"{updates.INSTALLER_PREFIX}v{version}/PrintFloor-Setup-{version}.exe"
    return json.dumps({"version": version, "url": url, "sha256": sha,
                       "notes_url": f"https://github.com/pomeroyfamily/pf-printfloor/releases/tag/v{version}"}).encode()


def test_versions_compare_as_numbers():
    assert updates.newer("0.22.10", "0.22.9") and updates.newer("1.0.0", "0.99.99")
    assert not updates.newer("0.22.1", "0.22.1") and not updates.newer("0.21.9", "0.22.0")


@pytest.mark.parametrize("raw,msg", [
    (b"not json", "unreadable"),
    (json.dumps({"version": "x", "url": "u", "sha256": SHA}).encode(), "no version"),
    (manifest(sha="abc"), "SHA-256"),
    (manifest(url="https://evil.example/PrintFloor-Setup.exe"), "unexpected"),
])
def test_bad_update_info_is_refused(raw, msg):
    with pytest.raises(updates.UpdateError, match=msg):
        updates.parse_manifest(raw)


def _client(monkeypatch, tmp_path, fetched, launched, man=None):
    from app import config
    monkeypatch.setenv("PF_UPDATES", "1")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    files = {updates.MANIFEST_URL: man or manifest()}

    def fetch(url):
        fetched.append(url)
        if url in files:
            return files[url]
        return INSTALLER
    from app.web import create_app
    app = create_app(db_path=tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())
    app.state.updater = updates.Updater(fetch=fetch, launcher=launched.append)
    return TestClient(app), files


def test_offered_update_downloads_checks_and_runs_the_installer(monkeypatch, tmp_path):
    fetched, launched = [], []
    c, _ = _client(monkeypatch, tmp_path, fetched, launched)
    with c:
        st = c.post("/api/update/check").json()
        assert st["available"] and st["version"] == "99.0.0" and st["current"] == __version__
        st = c.post("/api/update/install").json()
        assert st["installing"]
    assert launched == [tmp_path / "updates" / "PrintFloor-Setup-99.0.0.exe"]
    assert launched[0].read_bytes() == INSTALLER


def test_installer_that_doesnt_match_is_never_run(monkeypatch, tmp_path):
    fetched, launched = [], []
    c, _ = _client(monkeypatch, tmp_path, fetched, launched, man=manifest(sha="0" * 64))
    with c:
        r = c.post("/api/update/install")
    assert r.status_code == 409 and "doesn't match" in r.json()["detail"] and launched == []


def test_same_or_older_version_is_not_offered(monkeypatch, tmp_path):
    fetched, launched = [], []
    c, _ = _client(monkeypatch, tmp_path, fetched, launched, man=manifest(version=__version__))
    with c:
        assert c.post("/api/update/check").json()["available"] is False
        assert c.post("/api/update/install").status_code == 409
    assert launched == []


def test_off_outside_the_windows_install(monkeypatch, tmp_path):
    monkeypatch.delenv("PF_UPDATES", raising=False)
    assert updates.enabled() is False                      # the test machine isn't a frozen Windows build
    from app.web import create_app
    with TestClient(create_app(db_path=tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        st = c.get("/api/update").json()
        assert st["enabled"] is False and st["available"] is False
        assert c.post("/api/update/install").status_code == 409
