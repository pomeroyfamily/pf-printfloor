"""Pause / resume / stop from the dashboard: each driver family against its fake printer, and the API's checks."""
import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app.drivers import get_driver
from app.errors import ControlRefused
from app.manager import Manager
from app.models import ConnState, JobState, PrinterStatus
from app.store import PrinterConfig
from app.web import create_app
from tests.fakes.bambu_server import FakeBambu
from tests.fakes.moonraker import FakeMoonraker
from tests.fakes.sdcp_printer import FakeCC
from tests.test_bambu_session import fixture

KFX = json.loads((Path(__file__).parent / "fixtures/klipper/u1_fw200_printing.json").read_text())
CCDUMP = json.loads((Path(__file__).parent / "fixtures/sdcp/cc1_fw1449_printing.json").read_text())


@pytest.fixture(autouse=True)
def thumb_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "THUMB_DIR", tmp_path / "thumbs")


async def online(d, timeout=6.0):
    d.start()
    for _ in range(int(timeout / 0.05)):
        if d.status.connection == ConnState.ONLINE:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"never online: {d.status.connection} {d.status.connection_detail}")


async def press(d, action):
    """Run one control, returning (note, refusal message)."""
    try:
        return await d.control(action), None
    except ControlRefused as e:
        return None, str(e)


# ---------------------------------------------------------------------- Klipper / Moonraker
def klipper(fm):
    cfg = PrinterConfig(id="k1", name="k", driver="snapmaker.u1", host="127.0.0.1",
                        settings={"port": fm.port, "poll_interval": 0.3})
    return get_driver("snapmaker.u1")(cfg)


def test_klipper_pause_resume_stop_post_to_moonraker():
    fm = FakeMoonraker(KFX)

    async def go():
        d = klipper(fm)
        await online(d)
        out = [await press(d, a) for a in ("pause", "resume", "stop")]
        await d.stop()
        return out
    try:
        out = asyncio.run(go())
    finally:
        fm.close()
    assert fm.posts == ["/printer/print/pause", "/printer/print/resume", "/printer/print/cancel"]
    assert all(note and not err for note, err in out)


def test_klipper_refusal_is_shown():
    fm = FakeMoonraker(KFX)
    fm.post_error = "Print is not paused, cannot resume"

    async def go():
        d = klipper(fm)
        await online(d)
        r = await press(d, "resume")
        await d.stop()
        return r
    try:
        _, err = asyncio.run(go())
    finally:
        fm.close()
    assert "Print is not paused" in err


def test_klipper_offline_is_blocked_without_sending():
    cfg = PrinterConfig(id="k2", name="k", driver="snapmaker.u1", host="127.0.0.1", settings={"port": 1})
    d = get_driver("snapmaker.u1")(cfg)
    _, err = asyncio.run(press(d, "pause"))
    assert "Not connected" in err


# ---------------------------------------------------------------------- Bambu (MQTT, LAN)
def bambu(srv):
    cfg = PrinterConfig(id="b1", name="b", driver="bambu.x1c", host="127.0.0.1",
                        settings={"mqtt_port": srv.mqtt_port, "ftps_port": srv.ftps_port, "thumbnails": False},
                        secrets={"access_code": srv.code})
    return get_driver("bambu.x1c")(cfg)


def run_bambu(tmp_path, setup, action="pause"):
    async def go():
        async with FakeBambu(tmp_path, fixture("x1c_fw011200_running_cloud.json"), serial="00M099000000008",
                             ftps=False) as srv:
            setup(srv)
            d = bambu(srv)
            await online(d)
            seq_before = d.status.report_seq
            r = await press(d, action)
            await asyncio.sleep(0.2)
            seq_after = d.status.report_seq
            await d.stop()
            return srv, r, (seq_before, seq_after)
    return asyncio.run(go())


def test_bambu_pause_confirmed(tmp_path):
    srv, (note, err), (before, after) = run_bambu(tmp_path, lambda s: None)
    assert not err and "confirmed" in note
    sent = [r["payload"]["print"] for r in srv.requests if "print" in r["payload"]]
    assert [p["command"] for p in sent] == ["pause"] and sent[0]["param"] == ""
    assert after == before                          # the answer didn't count as a status report


def test_bambu_refusal_explains_developer_mode(tmp_path):
    def refuse(s):
        s.control_result, s.control_reason = "failed", "mqtt message verify failed"
    _, (note, err), _ = run_bambu(tmp_path, refuse, "stop")
    assert note is None and "verify failed" in err and "Developer Mode" in err


def test_bambu_no_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(get_driver("bambu.x1c"), "CONTROL_WAIT_S", 0.5)

    def silent(s):
        s.control_result = None
    _, (note, err), _ = run_bambu(tmp_path, silent, "resume")
    assert not err and "didn't answer" in note and "Developer Mode" in note


def test_bambu_via_cloud_is_blocked():
    cfg = PrinterConfig(id="b2", name="b", driver="bambu.x1c", host="127.0.0.1", secrets={"access_code": "x"})
    d = get_driver("bambu.x1c")(cfg)
    d.status.connection, d._link, d._conn = ConnState.ONLINE, "cloud", object()
    _, err = asyncio.run(press(d, "pause"))
    assert "Bambu cloud" in err


# ---------------------------------------------------------------------- Centauri Carbon (SDCP)
def run_cc(setup, action):
    cc = FakeCC(CCDUMP)
    setup(cc)

    async def go():
        cfg = PrinterConfig(id="cc1", name="cc", driver="elegoo.cc1", host="127.0.0.1",
                            settings={**cc.settings(), "poll_interval": 0.3, "canvas": False, "history": False})
        d = get_driver("elegoo.cc1")(cfg)
        await online(d)
        r = await press(d, action)
        await d.stop()
        return r
    try:
        return cc, asyncio.run(go())
    finally:
        cc.close()


def test_cc_stop_sends_130():
    cc, (note, err) = run_cc(lambda c: None, "stop")
    assert not err and "confirmed" in note and 130 in cc.cmds


def test_cc_pause_and_resume_codes():
    cc, _ = run_cc(lambda c: None, "pause")
    assert 129 in cc.cmds
    cc, _ = run_cc(lambda c: None, "resume")
    assert 131 in cc.cmds


def test_cc_refusal():
    cc, (note, err) = run_cc(lambda c: setattr(c, "control_ack", 1), "pause")
    assert note is None and "code 1" in err


# ---------------------------------------------------------------------- API: state checks
class StubDriver:
    can_control = True

    def __init__(self):
        self.sent = []

    def control_blocked(self):
        return None

    async def control(self, action):
        self.sent.append(action)
        return "Sent."

    async def stop(self):
        pass


def test_api_checks_state_before_sending(tmp_path, monkeypatch):
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        pid = c.post("/api/printers", json={"driver": "snapmaker.u1", "name": "U1", "host": "10.0.0.5"}).json()["id"]
        m = c.app.state.mgr
        drv = StubDriver()
        m.drivers[pid] = drv
        m.status[pid] = PrinterStatus(printer_id=pid, connection=ConnState.ONLINE, state=JobState.IDLE)
        r = c.post(f"/api/printers/{pid}/control", json={"action": "pause"})
        assert r.status_code == 409 and "while the printer is printing" in r.json()["detail"]
        m.status[pid].state = JobState.PRINTING
        assert c.post(f"/api/printers/{pid}/control", json={"action": "resume"}).status_code == 409
        r = c.post(f"/api/printers/{pid}/control", json={"action": "pause"})
        assert r.status_code == 200 and r.json() == {"ok": True, "message": "Sent."}
        assert c.post(f"/api/printers/{pid}/control", json={"action": "explode"}).status_code == 409
        assert c.post("/api/printers/nope/control", json={"action": "pause"}).status_code == 404
        assert drv.sent == ["pause"]
        assert c.get("/api/printers").json()[0]["control"] == {"supported": True, "blocked": None}


def test_cross_site_control_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        pid = c.post("/api/printers", json={"driver": "snapmaker.u1", "name": "U1", "host": "10.0.0.5"}).json()["id"]
        r = c.post(f"/api/printers/{pid}/control", json={"action": "stop"}, headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403
