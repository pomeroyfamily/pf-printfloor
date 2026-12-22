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


def _client(monkeypatch, tmp_path, fetched, launched, man=None, versions=None):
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
    app.state.updater = updates.Updater(fetch=fetch, launcher=launched.append,
                                        versions=lambda key: (versions or {}).get(key))
    return TestClient(app), files


def test_offered_update_downloads_checks_and_runs_the_installer(monkeypatch, tmp_path):
    fetched, launched = [], []
    c, _ = _client(monkeypatch, tmp_path, fetched, launched)
    with c:
        st = c.post("/api/update/check").json()
        assert st["available"] and st["version"] == "99.0.0" and st["current"] == __version__
        st = c.post("/api/update/install").json()
        assert st["installing"]
    assert launched == [[tmp_path / "updates" / "PrintFloor-Setup-99.0.0.exe"]]
    assert launched[0][0].read_bytes() == INSTALLER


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


APP_INSTALLER = b"MZ pretend app installer"


def manifest_with_app(version="99.0.0", app_version="9.0.0", app_sha=None):
    m = json.loads(manifest(version))
    m["apps"] = {"queue": {"name": "PrintQueue", "version": app_version,
                           "url": f"{updates.INSTALLER_PREFIX}v{version}/PrintQueue-Setup-{app_version}.exe",
                           "sha256": app_sha or hashlib.sha256(APP_INSTALLER).hexdigest()}}
    return json.dumps(m).encode()


def _client_app(monkeypatch, tmp_path, launched, man, versions):
    c, files = _client(monkeypatch, tmp_path, [], launched, man=man, versions=versions)
    real = c.app.state.updater.fetch
    c.app.state.updater.fetch = lambda url: APP_INSTALLER if "PrintQueue-Setup" in url else real(url)
    return c


def test_an_app_installed_here_updates_with_printfloor(monkeypatch, tmp_path):
    launched = []
    c = _client_app(monkeypatch, tmp_path, launched, manifest_with_app(), {"queue": "1.0.0"})
    with c:
        st = c.post("/api/update/check").json()
        assert [(p["name"], p["from"], p["to"]) for p in st["parts"]] == [("PrintFloor", __version__, "99.0.0"),
                                                                           ("PrintQueue", "1.0.0", "9.0.0")]
        c.post("/api/update/install")
    folder = tmp_path / "updates"
    assert launched == [[folder / "PrintFloor-Setup-99.0.0.exe", folder / "PrintQueue-Setup-9.0.0.exe"]]   # PrintFloor first
    assert launched[0][1].read_bytes() == APP_INSTALLER


def test_only_the_app_when_printfloor_is_current(monkeypatch, tmp_path):
    launched = []
    c = _client_app(monkeypatch, tmp_path, launched, manifest_with_app(version=__version__), {"queue": "1.0.0"})
    with c:
        st = c.post("/api/update/check").json()
        assert st["available"] and st["version"] is None and [p["name"] for p in st["parts"]] == ["PrintQueue"]
        c.post("/api/update/install")
    assert launched == [[tmp_path / "updates" / "PrintQueue-Setup-9.0.0.exe"]]


def test_app_not_installed_or_already_current_is_left_alone(monkeypatch, tmp_path):
    for have in (None, "9.0.0", "10.0.0"):
        launched = []
        c = _client_app(monkeypatch, tmp_path, launched, manifest_with_app(version=__version__), {"queue": have} if have else {})
        with c:
            assert c.post("/api/update/check").json()["available"] is False
            assert c.post("/api/update/install").status_code == 409
        assert launched == []


def test_a_bad_app_installer_stops_everything(monkeypatch, tmp_path):
    launched = []
    c = _client_app(monkeypatch, tmp_path, launched, manifest_with_app(app_sha="0" * 64), {"queue": "1.0.0"})
    with c:
        r = c.post("/api/update/install")
    assert r.status_code == 409 and "PrintQueue installer doesn't match" in r.json()["detail"] and launched == []


def test_launcher_runs_the_installers_in_order(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(updates.subprocess, "run", lambda args, **k: calls.append(args) or type("R", (), {"returncode": 0})())
    a, b = tmp_path / "PrintFloor-Setup-1.exe", tmp_path / "PrintQueue-Setup-2.exe"
    updates.run_installer_as_system([a, b])
    script = tmp_path / "run-update.cmd"
    assert script.read_text(encoding="utf-8").splitlines() == ["@echo off", f'"{a}" /S', f'"{b}" /S']
    assert calls[0][calls[0].index("/TR") + 1] == f'"{script}"' and calls[1][-1] == updates.TASK
