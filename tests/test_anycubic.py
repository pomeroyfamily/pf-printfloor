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
                await wait_for(lambda: d.status.connection == ConnState.AUTH_ERROR)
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
