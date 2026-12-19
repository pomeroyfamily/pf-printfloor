"""Anycubic Kobra: LAN Mode handshake + MQTT status/control against a fake printer, detection, parsing."""
import asyncio

import pytest

from app.drivers import anycubic as ac
from app.drivers import get_driver
from app.drivers.anycubic import parse
from app.errors import ControlRefused
from app.models import ConnState, JobState
from app.store import PrinterConfig
from tests.fakes.kobra import DEVICE, FakeKobra, TOKEN, encrypt
from tests.platform_slack import REFUSED_S


def test_sign_and_decrypt_match_the_protocol():
    keyed = __import__("hashlib").md5(b"0123456789abcdef").hexdigest()
    assert ac.sign("0123456789abcdef", 1700000000000, "Ab12Cd") == \
        __import__("hashlib").md5(f"{keyed}1700000000000Ab12Cd".encode()).hexdigest()
    blob = encrypt({"broker": "mqtts://1.2.3.4", "username": "u", "password": "p", "deviceId": "d"},
                   TOKEN[16:32], "a-longer-iv-source-than-16")
    assert ac.decrypt(blob, TOKEN[16:32], "a-longer-iv-source-than-16")["username"] == "u"
    with pytest.raises(ac.DriverError):
        ac.decrypt(blob, "wrongwrongwrong!", "a-longer-iv-source-than-16")


def test_job_name_and_models():
    assert parse.job_name(".3mf_temp/0622-Wolf_plate(01)_PLA.gcode") == "0622-Wolf_plate(01)_PLA"
    assert parse.job_name("Box.gcode.3mf") == "Box"
    assert parse.model_name("20029") == "Kobra S1 Max" and parse.model_name(99) == "Anycubic printer (model 99)"


def test_state_merge_is_forgiving():
    s = parse.State()
    assert s.merge({"type": "info", "data": {"state": "free", "project": None, "temp": {"curr_nozzle_temp": "oops"}}},
                   "info")
    st = s.status("p")
    assert st.state == JobState.IDLE and st.temps[0].current is None
    s.merge({"data": {"project": {"print_status": 6, "progress": 0, "task_id": 7, "filename": "a.gcode"}}}, "info")
    assert s.status("p").state == JobState.PREPARING and s.status("p").job.sub_state == "preheating"
    s.merge({"data": {"project": {"print_status": 0, "progress": 10, "task_id": 7}}}, "info")    # Kobra X: keep
    assert s.status("p").state == JobState.PREPARING
    s.merge({"data": {"project": None}}, "info")
    assert s.status("p").state == JobState.IDLE and s.task_id is None
    assert not s.merge({"type": "", "data": {}}, "")


def cfg(srv, driver="anycubic.kobra_s1"):
    return PrinterConfig(id="a1", name="Kobra", driver=driver, host="127.0.0.1",
                         settings={"info_port": srv.http_port})


async def wait_for(pred, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not pred():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise AssertionError("timed out")
        await asyncio.sleep(0.02)


def test_lan_session_status_and_control(tmp_path):
    async def go():
        async with FakeKobra(tmp_path) as srv:
            srv.printing = True
            d = get_driver("anycubic.kobra_s1")(cfg(srv))
            d.start()
            try:
                await wait_for(lambda: d.status.connection == ConnState.ONLINE and d.status.filament)
                st = d.status
                assert st.state == JobState.PRINTING and st.job.name == "Wolf_plate(01)_PLA"
                assert st.job.progress_pct == 60 and st.job.remaining_s == 42 * 60 and st.job.layer == 3
                assert st.firmware == "2.7.2.7" and st.temps[0].target == 210
                assert [t.key for t in st.temps] == ["nozzle", "bed"]                # S1: no chamber
                ace = st.filament[0]
                assert ace.kind == "ACE Pro" and ace.slots[1].active and ace.slots[1].color_hex == "#1A1A1A"
                assert ace.slots[2].present is False
                kinds = {r["payload"]["type"] for r in srv.requests}
                assert {"info", "tempature", "multiColorBox", "light"} <= kinds
                assert srv.bad_signatures == 0
                assert await d.control("pause") == "Pausing…"
                pause = [r for r in srv.requests if r["payload"].get("action") == "pause"][0]["payload"]
                assert pause["data"] == {"taskid": "614707220"} and pause["msgid"]
                await wait_for(lambda: d.status.state == JobState.PAUSED)
                with pytest.raises(ControlRefused):
                    await d.control("pause")                                  # already paused
                assert await d.control("resume") == "Resuming…"
                await wait_for(lambda: d.status.state == JobState.PRINTING)
                srv.refuse_commands = True
                with pytest.raises(ControlRefused):
                    await d.control("stop")
                assert await d.set_light(True) == "Light on"
                assert d.camera_url() == "http://127.0.0.1:18088/flv"
                await wait_for(lambda: any(r["payload"]["type"] == "video" for r in srv.requests))
            finally:
                await d.stop()
    asyncio.run(go())


def test_lan_mode_off_says_how_to_fix(tmp_path):
    async def go():
        async with FakeKobra(tmp_path, lan=False) as srv:
            d = get_driver("anycubic.kobra_s1")(cfg(srv))
            d.start()
            try:
                await wait_for(lambda: d.status.connection == ConnState.AUTH_ERROR, 5.0 + 3 * REFUSED_S)
                assert "LAN Mode is off" in d.status.connection_detail
                assert "Settings > Network > LAN Mode" in d.status.connection_detail
            finally:
                await d.stop()
    asyncio.run(go())


def test_detect(tmp_path):
    async def go():
        async with FakeKobra(tmp_path) as srv:
            d = await asyncio.to_thread(ac.detect, "127.0.0.1", 2, srv.http_port, ())
            assert d["lan_mode"] is True and d["driver"] == "anycubic.kobra_s1" and d["model"] == "Kobra S1"
            assert d["rinkhals"] is False and d["serial"] == "SERIAL123"
        async with FakeKobra(tmp_path, lan=False, model_id="20029") as srv:
            d = await asyncio.to_thread(ac.detect, "127.0.0.1", 2, srv.http_port, ())
            assert d["lan_mode"] is False and d["driver"] == "anycubic.kobra_s1_max" and "LAN Mode is off" in d["note"]
        nothing = await asyncio.to_thread(ac.detect, "127.0.0.1", 0.5, 1, ())
        assert nothing["driver"] is None
    asyncio.run(go())


def test_detect_rinkhals(tmp_path):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class M(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = json.dumps({"result": {"moonraker_version": "v0.9", "klippy_state": "ready"}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    mr = ThreadingHTTPServer(("127.0.0.1", 0), M)
    threading.Thread(target=mr.serve_forever, daemon=True).start()
    port = mr.server_address[1]

    async def go():
        async with FakeKobra(tmp_path, lan=False) as srv:
            d = await asyncio.to_thread(ac.detect, "127.0.0.1", 2, srv.http_port, (port,))
            assert d["rinkhals"] is True and d["driver"] == "anycubic.rinkhals" and d["moonraker_port"] == port
            assert d["lan_mode"] is False                                     # stock LAN Mode doesn't matter then
    try:
        asyncio.run(go())
    finally:
        mr.shutdown()


def test_rinkhals_is_the_klipper_driver():
    cls = get_driver("anycubic.rinkhals")
    assert cls.family == "klipper" and cls.maker == "Anycubic" and cls.default_ports == (7125, 80)


def test_catalog_lists_anycubic():
    from app.drivers import catalog
    models = {m["driver"] for c in catalog() if c["maker"] == "Anycubic" for m in c["models"]}
    assert models == {"anycubic.kobra_s1", "anycubic.kobra_s1_max", "anycubic.other_kobra", "anycubic.rinkhals"}


def test_network_search_finds_it(tmp_path):
    from app.discovery import klipper_scan

    async def go():
        async with FakeKobra(tmp_path, lan=False) as srv:
            r = await asyncio.to_thread(klipper_scan.probe_anycubic, "127.0.0.1", 0.5, srv.http_port, ())
            assert r["driver"] == "anycubic.kobra_s1" and r["lan_mode"] is False and "LAN Mode is off" in r["note"]
            assert r["model"] == "Kobra S1" and r["name"] == "Kobra S1"
        assert klipper_scan.probe_anycubic("127.0.0.1", 0.3, 1) is None
    asyncio.run(go())


def test_camera_source_and_detect_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.cameras import AnycubicFlv, source_for
    from app.manager import Manager
    from app.web import create_app
    assert isinstance(source_for(PrinterConfig(id="x", name="x", driver="anycubic.kobra_s1", host="h")), AnycubicFlv)
    monkeypatch.setattr(Manager, "_start", lambda self, c: None)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        assert c.get("/api/anycubic/detect", params={"host": "a/b"}).status_code == 400
        r = c.get("/api/anycubic/detect", params={"host": "127.0.0.1"}).json()
        assert r["host"] == "127.0.0.1" and "lan_mode" in r


# ---------------------------------------------------------------------- cloud (bring your own credentials)
def _pems(tmp_path):
    from tests.fakes.bambu_server import make_cert
    c, k = make_cert(tmp_path, "anycubic-test")
    return c.read_text(), k.read_text()


def _creds(tmp_path, **kw):
    from app.drivers.anycubic import cloud
    cert, key = _pems(tmp_path)
    d = {"email": "me@example.com", "token": "TOKEN123", "app_id": "aid", "app_version": "V3.0.0",
         "app_secret": "sec", "ca_pem": cert, "cert_pem": cert, "key_pem": key, "accepted_risks": True, **kw}
    return cloud.CloudCreds(d)


def test_cloud_creds_validate_and_view(tmp_path):
    from app.drivers.anycubic import cloud
    c = _creds(tmp_path)
    assert c.complete and c.view() == {"configured": True, "email": "me@example.com", "accepted_risks": True,
                                       "set": {k: True for k in cloud.FIELDS}}
    assert "TOKEN123" not in str(c.view()) and "PRIVATE" not in str(c.view())
    body = {**c.values, "accepted_risks": True}
    with pytest.raises(ValueError, match="risks"):
        cloud.validate({**body, "accepted_risks": False}, cloud.CloudCreds(None))
    with pytest.raises(ValueError, match="CA certificate"):
        cloud.validate({**body, "ca_pem": "nope"}, cloud.CloudCreds(None))
    kept = cloud.validate({**body, "token": "", "key_pem": ""}, c)                 # blank secrets keep the old ones
    assert kept["token"] == "TOKEN123" and "PRIVATE KEY" in kept["key_pem"]


def test_cloud_mqtt_login_and_tls(tmp_path):
    import base64
    import hashlib

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    from app.drivers.anycubic import cloud
    c = _creds(tmp_path)
    cid, user, pw = cloud.mqtt_login(c)
    assert cid == hashlib.md5(b"me@example.compcf").hexdigest()
    pre, app, email, sig = user.split("|")
    assert (pre, app, email) == ("user", "pcf", "me@example.com")
    assert sig == hashlib.md5((cid + pw + cid).encode()).hexdigest()
    key = serialization.load_pem_private_key(c.key_pem.encode(), None)            # test cert: same key pair
    assert key.decrypt(base64.b64decode(pw), padding.PKCS1v15()) == b"TOKEN123"
    ctx = cloud.ssl_context(c)
    assert ctx.verify_mode.name == "CERT_NONE"
    other = tmp_path / "other"
    other.mkdir()
    bad = _creds(tmp_path, key_pem=_pems(other)[1])
    with pytest.raises(cloud.AuthFailed):
        cloud.ssl_context(bad)                                                      # key doesn't match the cert


def test_cloud_list_printers(tmp_path):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from app.drivers.anycubic import cloud
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.update(path=self.path, headers=dict(self.headers))
            if self.headers.get("XX-Token") != "TOKEN123":
                self.send_response(401)
                self.end_headers()
                return
            body = json.dumps({"code": 1, "data": [{"id": 9, "name": "Kobra S1", "key": "abc", "machine_type": 20025,
                                                    "model": "Anycubic Kobra S1"}, {"name": "no key"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    api = f"http://127.0.0.1:{srv.server_address[1]}/p/p/workbench/api"
    try:
        out = cloud.list_printers(_creds(tmp_path), api)
        assert out == [{"name": "Kobra S1", "key": "abc", "model_id": "20025", "model": "Anycubic Kobra S1",
                        "cloud_id": "9"}]
        assert seen["path"] == "/p/p/workbench/api/work/printer/getPrinters"
        h = seen["headers"]
        assert h["Xx-Signature"] == __import__("hashlib").md5(
            f"aid{h['Xx-Timestamp']}V3.0.0sec{h['Xx-Nonce']}aid".encode()).hexdigest()
        with pytest.raises(cloud.AuthFailed):
            cloud.list_printers(_creds(tmp_path, token="WRONG"), api)
    finally:
        srv.shutdown()


def test_cloud_printer_reads_reports(tmp_path, monkeypatch):
    from app.drivers.anycubic import cloud

    class StubLink:
        def __init__(self):
            self.listeners = {}

        def add(self, key, model, listener):
            self.listeners[key] = listener
            listener(f"anycubic/anycubicCloud/v1/printer/public/{model}/{key}/info/report",
                     {"type": "info", "data": {"state": "busy", "version": "2.7.2.7", "project": {
                         "print_status": 1, "progress": 30, "task_id": 5, "filename": "Owl.gcode", "remain_time": 10}}})

        def remove(self, key):
            self.listeners.pop(key, None)

    stub = StubLink()
    monkeypatch.setattr(cloud, "link", lambda: stub)
    monkeypatch.setattr(cloud, "creds", lambda: _creds(tmp_path))

    async def go():
        cfg = PrinterConfig(id="c1", name="Kobra", driver="anycubic.kobra_s1", host="cloud",
                            settings={"connection": "cloud", "cloud_key": "abc", "cloud_model": "20025"})
        d = get_driver("anycubic.kobra_s1")(cfg)
        d.start()
        try:
            await wait_for(lambda: d.status.connection == ConnState.ONLINE)
            assert d.status.state == JobState.PRINTING and d.status.job.name == "Owl" and d.status.link == "cloud"
            assert "Read-only" in d.control_blocked()
            with pytest.raises(ControlRefused):
                await d.control("pause")
            assert d.camera_url() is None
            stub.listeners["abc"]("", {"__error__": ac.AuthFailed("refused")})
            await wait_for(lambda: d.status.connection == ConnState.AUTH_ERROR)
        finally:
            await d.stop()
        assert "abc" not in stub.listeners
    asyncio.run(go())


def test_cloud_api_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.drivers.anycubic import cloud
    from app.manager import Manager
    from app.web import create_app
    monkeypatch.setattr(Manager, "_start", lambda self, c: None)
    c0 = _creds(tmp_path)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        assert c.get("/api/anycubic/cloud").json()["configured"] is False
        assert c.get("/api/anycubic/cloud/printers").status_code == 400
        r = c.put("/api/anycubic/cloud", json={**c0.values, "accepted_risks": True})
        assert r.status_code == 200 and r.json()["configured"] and "TOKEN123" not in r.text
        monkeypatch.setattr(cloud, "list_printers", lambda creds: [
            {"name": "S1", "key": "abc", "model_id": "20029", "model": "", "cloud_id": "1"}])
        lst = c.get("/api/anycubic/cloud/printers").json()
        assert lst[0]["driver"] == "anycubic.kobra_s1_max" and lst[0]["model"] == "Kobra S1 Max"
        assert lst[0]["added_id"] is None
        assert c.delete("/api/anycubic/cloud").json()["configured"] is False
