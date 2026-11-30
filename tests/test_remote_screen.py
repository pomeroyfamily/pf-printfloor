"""U1 Remote Screen through the dashboard: picture (with 304) and touches, against a stand-in for the printer."""
import http.server
import threading

import pytest
from fastapi.testclient import TestClient

from app import config
from app.cloud import bambu as bc
from app.manager import Manager
from app.models import ConnState, PrinterStatus
from app.web import create_app

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 50


class FakeScreen:
    def __init__(self, mode="ok"):
        self.touches, self.mode = [], mode
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if outer.mode == "off":
                    return self._send(502, b"bad gateway", "text/html")
                if outer.mode == "auth":
                    return self._send(401, b"no", "text/html")
                if self.path == "/screen/snapshot":
                    if self.headers.get("If-None-Match") == '"e1"':
                        self.send_response(304)
                        self.send_header("ETag", '"e1"')
                        return self.end_headers()
                    return self._send(200, PNG, "image/png", etag='"e1"')
                self._send(404, b"", "text/html")

            def do_POST(self):
                outer.touches.append(self.path)
                self._send(200, b'{"status":"ok"}', "application/json")

            def _send(self, code, body, ctype, etag=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                if etag:
                    self.send_header("ETag", etag)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/screen/"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    bc.set_account(None)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        yield c


def u1(client, screen_url):
    pid = client.post("/api/printers", json={"driver": "snapmaker.u1", "host": "127.0.0.1", "name": "U1-1"}).json()["id"]
    client.app.state.mgr.status[pid] = PrinterStatus(printer_id=pid, connection=ConnState.ONLINE, screen_url=screen_url)
    return pid


def test_picture_and_304(client):
    fs = FakeScreen()
    pid = u1(client, fs.url)
    r = client.get(f"/api/printers/{pid}/screen.png")
    assert r.status_code == 200 and r.content == PNG and r.headers["etag"] == '"e1"'
    assert client.get(f"/api/printers/{pid}/screen.png", headers={"If-None-Match": '"e1"'}).status_code == 304


def test_touches_pass_through_and_are_checked(client):
    fs = FakeScreen()
    pid = u1(client, fs.url)
    for a in ("down", "move", "up"):
        assert client.post(f"/api/printers/{pid}/screen/touch", json={"a": a, "x": 120, "y": 45}).status_code == 204
    assert fs.touches == ["/screen/touch?a=down&x=120&y=45", "/screen/touch?a=move&x=120&y=45",
                          "/screen/touch?a=up&x=120&y=45"]
    assert client.post(f"/api/printers/{pid}/screen/touch", json={"a": "reboot", "x": 1, "y": 1}).status_code == 400
    assert client.post(f"/api/printers/{pid}/screen/touch", json={"a": "tap", "x": -1, "y": 1}).status_code == 400
    # another site can't send touches through a signed-in browser
    r = client.post(f"/api/printers/{pid}/screen/touch", json={"a": "tap", "x": 1, "y": 1},
                    headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and len(fs.touches) == 3


def test_no_screen_or_wrong_host_is_404(client):
    pid = u1(client, None)
    assert client.get(f"/api/printers/{pid}/screen.png").status_code == 404
    pid2 = client.post("/api/printers", json={"driver": "snapmaker.u1", "host": "127.0.0.2", "name": "U1-2"}).json()["id"]
    client.app.state.mgr.status[pid2] = PrinterStatus(printer_id=pid2, screen_url="http://evil.example/screen/")
    assert client.post(f"/api/printers/{pid2}/screen/touch", json={"a": "tap", "x": 1, "y": 1}).status_code == 404


@pytest.mark.parametrize("mode,words", [("off", "isn't running"), ("auth", "sign-in is on")])
def test_plain_reasons(client, mode, words):
    fs = FakeScreen(mode)
    pid = u1(client, fs.url)
    r = client.get(f"/api/printers/{pid}/screen.png")
    assert r.status_code == 502 and words in r.json()["detail"]
