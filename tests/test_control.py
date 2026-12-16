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


DEV_ON = "3EC18FFF9CFF"          # print.fun with Developer Mode on (ha-bambulab sample)


def x1c(dev_on=True):
    fx = fixture("x1c_fw011200_running_cloud.json")
    if dev_on:
        fx["merged_state"]["fun"] = DEV_ON
    return fx


def run_bambu(tmp_path, setup, action="pause"):
    async def go():
        async with FakeBambu(tmp_path, x1c(), serial="00M099000000008", ftps=False) as srv:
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
    can_panel = False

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
        assert c.get("/api/printers").json()[0]["control"] == {"supported": True, "blocked": None, "panel": False,
                                                               "panel_blocked": None}


def test_cross_site_control_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        pid = c.post("/api/printers", json={"driver": "snapmaker.u1", "name": "U1", "host": "10.0.0.5"}).json()["id"]
        r = c.post(f"/api/printers/{pid}/control", json={"action": "stop"}, headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403


# ---------------------------------------------------------------------- Bambu control panel (Developer Mode)
from app.drivers.bambu import control as bctl  # noqa: E402


def test_dev_mode_flags():
    assert bctl.dev_mode_from_report({"fun": "3EC1AFFF9CFF"}, None) == "off"
    assert bctl.dev_mode_from_report({"fun": "3EC18FFF9CFF"}, None) == "on"
    assert bctl.dev_mode_from_report({"fun": "", "flag3": 0x3629F}, None) == "off"     # A1 mini: bit 16 set
    assert bctl.dev_mode_from_report({"fun": "", "flag3": 0x2629F}, None) == "on"
    assert bctl.dev_mode_from_report({"mc_percent": 5}, "on") == "on"                  # delta: keep the last


def test_payloads_and_mapping():
    assert bctl.p_slot(0, 2, "petg", "#ff8800") == {"print": {
        "command": "ams_filament_setting", "ams_id": 0, "tray_id": 2, "tray_info_idx": "GFG99",
        "tray_color": "FF8800FF", "nozzle_temp_min": 220, "nozzle_temp_max": 260, "tray_type": "PETG"}}
    assert bctl.p_temp("bed", 60)["print"]["param"] == "M140 S60\n"
    with pytest.raises(ValueError):
        bctl.p_temp("nozzle", 400)
    assert bctl.p_fan("aux", 100)["print"]["param"] == "M106 P2 S255\n"
    st = bctl.p_start("cache/box.gcode.3mf", 2, [1, -1, 254])["print"]
    assert st["param"] == "Metadata/plate_2.gcode" and st["url"] == "file:///sdcard/cache/box.gcode.3mf"
    assert st["use_ams"] and st["subtask_name"] == "box" and st["ams_mapping"] == [1, -1, 254]
    fil = [{"id": 1, "type": "PETG", "color": "#FF0000"}, {"id": 3, "type": "PLA", "color": "#FFFFFF"}]
    slots = [{"tray": 0, "material": "PETG", "color": "#00FF00"}, {"tray": 1, "material": "PETG", "color": "#EE1111"},
             {"tray": 2, "material": "PLA", "color": "#FAFAFA"}]
    m = bctl.default_mapping(fil, slots)
    assert m == {1: 1, 3: 2}
    assert bctl.mapping_list(m, fil) == [1, -1, 2]


SLICE_INFO = b"""<?xml version="1.0"?><config>
<plate><metadata key="index" value="1"/><filament id="1" type="PETG" color="#FF0000"/></plate>
<plate><metadata key="index" value="2"/><filament id="2" type="PLA" color="#FFFFFF"/><filament id="1" type="PETG" color="#FF0000"/></plate>
</config>"""


def sliced_3mf(path, plates=(1, 2)):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/slice_info.config", SLICE_INFO)
        for n in plates:
            z.writestr(f"Metadata/plate_{n}.gcode", "G28\n")


def test_bambu_panel_end_to_end(tmp_path, monkeypatch):
    """Developer Mode on: panel info, light/speed/temp/fan/slot commands, files on the SD card, start, upload."""
    import json as _json
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    sliced_3mf(tmp_path / "Lid.gcode.3mf")

    async def go(srv):
        sliced_3mf(srv.ftp_root / "Box.gcode.3mf")
        sliced_3mf(srv.ftp_root / "cache" / "Old.3mf", plates=(1,))
        (srv.ftp_root / "notes.txt").write_text("x")
        d = bambu(srv)
        await online(d)
        for _ in range(40):
            if d.status.dev_mode == "on":
                break
            await asyncio.sleep(0.05)
        assert d.status.dev_mode == "on" and d.panel_blocked() is None
        info = d.panel_info()
        assert info["speeds"][4] == "Ludicrous" and any(s["label"] == "A1" for s in info["slots"])
        assert any(s["tray"] == 254 for s in info["slots"])            # external spool
        notes = [await d.panel_do("light", {"on": True}), await d.panel_do("speed", {"level": 3}),
                 await d.panel_do("temp", {"heater": "nozzle", "target": 215}),
                 await d.panel_do("fan", {"fan": "part", "percent": 50}),
                 await d.panel_do("slot", {"ams_id": 0, "tray_id": 1, "material": "PETG", "color": "#00ff00"})]
        assert notes == ["Done."] * 5
        with pytest.raises(ControlRefused):
            await d.panel_do("temp", {"heater": "bed", "target": 200})
        files = await d.printer_files()
        assert [(f["path"], f["folder"]) for f in files] == [("Box.gcode.3mf", "SD card"), ("cache/Old.3mf", "Cache")]
        plates = await d.file_plates("Box.gcode.3mf")
        assert [p["plate"] for p in plates] == [1, 2] and [f["id"] for f in plates[1]["filaments"]] == [1, 2]
        d.status.state = JobState.IDLE
        assert await d.start_file("Box.gcode.3mf", 2, [0, 254]) == "Started."
        name = await d.upload_file((tmp_path / "Lid.gcode.3mf").read_bytes(), "Lid.gcode.3mf")
        assert name == "Lid.gcode.3mf" and (srv.ftp_root / "Lid.gcode.3mf").read_bytes() == (tmp_path / "Lid.gcode.3mf").read_bytes()
        with pytest.raises(ControlRefused):
            await d.upload_file(b"x", "model.stl")
        await d.stop()

    async def main():
        async with FakeBambu(tmp_path, x1c(), serial="00M099000000008") as srv:
            await go(srv)
            return srv
    srv = asyncio.run(main())
    sent = [r["payload"] for r in srv.requests]
    cmds = [(next(iter(p)), p[next(iter(p))].get("command")) for p in sent]
    assert ("system", "ledctrl") in cmds and ("print", "project_file") in cmds
    start = next(p["print"] for p in sent if p.get("print", {}).get("command") == "project_file")
    assert start["param"] == "Metadata/plate_2.gcode" and start["ams_mapping"] == [0, 254] and start["use_ams"]
    slot = next(p["print"] for p in sent if p.get("print", {}).get("command") == "ams_filament_setting")
    assert slot["tray_color"] == "00FF00FF" and slot["tray_info_idx"] == "GFG99"
    del _json


def test_bambu_dev_mode_off_hides_panel_and_blocks(tmp_path):
    async def go():
        async with FakeBambu(tmp_path, x1c(dev_on=False), serial="00M099000000008", ftps=False) as srv:
            d = bambu(srv)
            await online(d)
            for _ in range(40):
                if d.status.dev_mode:
                    break
                await asyncio.sleep(0.05)
            out = (d.status.dev_mode, d.panel_blocked(), await press(d, "pause"))
            await d.stop()
            return out
    mode, panel_why, (note, err) = asyncio.run(go())
    assert mode == "off" and "reports Developer Mode off" in panel_why and "reports Developer Mode off" in err


def test_bambu_unknown_dev_mode_check(tmp_path):
    """A1 / P1 style: no fun, no flag3 -> unknown; Check Developer Mode learns it from the answer."""
    async def go():
        fx = x1c(dev_on=False)
        fx["merged_state"].pop("fun", None)
        async with FakeBambu(tmp_path, fx, serial="00M099000000008", ftps=False) as srv:
            d = bambu(srv)
            await online(d)
            await asyncio.sleep(0.3)
            before = (d.status.dev_mode, d.panel_blocked())
            msg = await d.check_dev_mode()
            await asyncio.sleep(0.1)
            after = (d.status.dev_mode, d.panel_blocked())
            await d.stop()
            return before, msg, after
    before, msg, after = asyncio.run(go())
    assert before[0] is None and "Check Developer Mode" in before[1]
    assert "Developer Mode is on" in msg and after == ("on", None)


# ---------------------------------------------------------------------- Klipper control panel
def test_klipper_panel_files_start_upload(tmp_path):
    fm = FakeMoonraker(KFX)

    async def go():
        d = klipper(fm)
        await online(d)
        info = d.panel_info()
        assert any(h["key"] == "heater_bed" and h["label"] == "Bed" for h in info["heaters"])
        assert await d.panel_do("temp", {"heater": "heater_bed", "target": 60}) == "Done."
        assert await d.panel_do("speed", {"percent": 120}) == "Done."
        with pytest.raises(ControlRefused):
            await d.panel_do("temp", {"heater": "nope", "target": 60})
        files = await d.printer_files()
        d.status.state = JobState.IDLE
        r = await d.start_file("box.gcode", 1, [])
        name = await d.upload_file(b"G28\n", "lid.gcode")
        await d.stop()
        return files, r, name
    try:
        files, r, name = asyncio.run(go())
    finally:
        fm.close()
    assert r == "Started." and name == "lid.gcode"
    assert any(p.startswith("/printer/gcode/script?script=SET_HEATER_TEMPERATURE") for p in fm.posts)
    assert "/printer/print/start?filename=box.gcode" in fm.posts and "/server/files/upload" in fm.posts
    assert [f["name"] for f in files] == ["cube.gcode"]


class StubPanel(StubDriver):
    can_panel = True
    family = "bambu"

    def __init__(self):
        super().__init__()
        self.status = PrinterStatus(printer_id="x", connection=ConnState.ONLINE, state=JobState.IDLE, dev_mode="on")
        self.uploaded = []

    def panel_blocked(self):
        return None

    def panel_info(self):
        return {"family": "bambu", "slots": [{"tray": 0, "material": "PETG", "color": "#FF0000", "present": True}]}

    async def upload_file(self, data, name):
        self.uploaded.append((name, len(data)))
        return name


def test_api_send_from_mapped_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    models = tmp_path / "models"
    models.mkdir()
    sliced_3mf(models / "Box.gcode.3mf")
    (models / "Raw.3mf").write_bytes(b"PK\x05\x06" + b"\0" * 18)          # empty zip: not sliced
    monkeypatch.setenv("PQ_PATHS", f"Y:\\={models}")
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        pid = c.post("/api/printers", json={"driver": "bambu.x1c", "name": "X1C", "host": "10.0.0.5",
                                            "serial": "00M099000000008", "secrets": {"access_code": "a"}}).json()["id"]
        drv = StubPanel()
        c.app.state.mgr.drivers[pid] = drv
        loc = c.get("/api/files/browse").json()["entries"][0]["loc"]
        r = c.post(f"/api/printers/{pid}/send", json={"loc": loc, "path": "Raw.3mf"})
        assert r.status_code == 400 and "isn't sliced" in r.json()["detail"]
        r = c.post(f"/api/printers/{pid}/send", json={"loc": loc, "path": "Box.gcode.3mf"}).json()
        assert r["path"] == "Box.gcode.3mf" and [p["plate"] for p in r["plates"]] == [1, 2]
        assert r["default"]["1"] == {"1": 0} and drv.uploaded[0][0] == "Box.gcode.3mf"
        assert c.post(f"/api/printers/{pid}/send", json={"loc": loc, "path": "../x"}).status_code == 400
        assert c.get(f"/api/printers/{pid}/panel").json()["dev_mode"] == "on"
        pb = c.get("/api/files/browse", params={"loc": loc, "kinds": "print"}).json()
        assert [e["name"] for e in pb["entries"]] == ["Box.gcode.3mf", "Raw.3mf"]


def test_bambu_report_says_off_but_check_proves_on(tmp_path):
    """The report's flag can be wrong (firmware differences): a command that goes through wins."""
    async def go():
        async with FakeBambu(tmp_path, x1c(dev_on=False), serial="00M099000000008", ftps=False) as srv:
            d = bambu(srv)
            await online(d)
            for _ in range(40):
                if d.status.dev_mode:
                    break
                await asyncio.sleep(0.05)
            before = d.panel_blocked()
            msg = await d.check_dev_mode()
            await asyncio.sleep(0.6)                  # more reports with the "off" flag arrive meanwhile
            out = (before, msg, d.status.dev_mode, d.panel_blocked())
            await d.stop()
            return out
    before, msg, mode, after = asyncio.run(go())
    assert "reports Developer Mode off" in before and "Developer Mode is on" in msg and mode == "on" and after is None


def test_bambu_remembers_developer_mode(tmp_path):
    """A1 / P1 often never report Developer Mode and drop the connection often: once a command shows it's on, keep it
    (saved in the printer's settings) so Details doesn't ask for Check Developer Mode every time."""
    from app.store import PrinterStore
    store = PrinterStore(tmp_path / "pf.db")
    cfg = store.add("b", "bambu.x1c", "127.0.0.1", settings={}, secrets={"access_code": "x"})
    d = get_driver("bambu.x1c")(cfg)
    assert d._dev_mode is None
    d._learn_dev("on")                                    # a command went through
    m = Manager.__new__(Manager)
    m.store = store
    Manager._keep_dev_mode(m, d, cfg.id)
    assert store.get(cfg.id).settings["dev_mode"] == "on" and d.learned_dev_mode is None
    again = get_driver("bambu.x1c")(store.get(cfg.id))   # after a restart
    assert again._dev_mode == "on"
    again._learn_dev("off")                               # refused later: off is saved too
    Manager._keep_dev_mode(m, again, cfg.id)
    assert store.get(cfg.id).settings["dev_mode"] == "off"
    again._learn_dev(None)                                # forgotten (reconnect after "off")
    Manager._keep_dev_mode(m, again, cfg.id)
    assert "dev_mode" not in store.get(cfg.id).settings
