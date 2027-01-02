"""Sovol M1D: seven heads over Moonraker, its own camera, and found on the network. Made up from what Sovol and owners
publish (Klipper in /home/sovol, heads T0-T6, map_nozzles in save_variables); replace with a real one's answers when there is one."""
import asyncio

import pytest

from app.cameras import CameraUnavailable, MoonrakerWebcam
from app.discovery import klipper_scan
from app.drivers import get_driver
from app.drivers.klipper import looks_like_m1d
from app.models import JobState
from app.store import PrinterConfig
from tests.fakes.cameras import FakeHttpCameras
from tests.fakes.moonraker import FakeMoonraker
from tests.test_klipper import FX, run

HEADS = ["extruder"] + [f"extruder{i}" for i in range(1, 7)]
CAM = {"name": "08", "enabled": True, "service": "mjpegstreamer-adaptive", "stream_url": "/webcam/?action=stream", "snapshot_url": "/webcam/?action=snapshot"}


def m1d(**changes):
    sensors = [*HEADS, "heater_bed", "heater_generic chamber_heater"]
    status = {**{k: FX["status"][k] for k in ("print_stats", "virtual_sdcard", "webhooks")}, "toolhead": {"extruder": "extruder2"},
              **{h: {"temperature": 100 + i, "target": 220 if i == 2 else 0} for i, h in enumerate(HEADS)},
              "heater_bed": {"temperature": 60, "target": 60}, "heater_generic chamber_heater": {"temperature": 35, "target": 0},
              "save_variables": {"variables": {"map_nozzles": "0123456", "map_nozzles_enabled": False}}, **changes}
    return {"objects": [*sensors, "fan", "save_variables", "print_stats"], "available_sensors": sensors, "status": status,
            "server_info": {"klippy_state": "ready", "moonraker_version": "v0.9"}, "webcams": [CAM],
            "printer_info": {"hostname": "SPI-XI", "klipper_path": "/home/sovol/klipper", "software_version": "v0.12"},
            "file_metadata": {"filename": FX["status"]["print_stats"]["filename"], "filament_type": "PETG;PLA;PETG", "filament_colors": "#FF0000;#00FF00;#0000FF"}}


def status_of(fixture):
    fm = FakeMoonraker(fixture, u1=False)
    try:
        _, seen = asyncio.run(run("sovol.m1d", fm.port, 1.0))
        return seen[-1]
    finally:
        fm.close()


def test_seven_heads_numbered_from_t0():
    st = status_of(m1d())
    assert st.state == JobState.PRINTING and st.device_name == "SPI-XI"
    assert [t.label for t in st.temps] == ["Nozzle", "Bed", "Chamber", *(f"T{i} nozzle" for i in range(7))]
    assert st.temps[0].current == 102 and st.temps[2].current == 35
    (unit,) = st.filament
    assert unit.kind == "Toolheads" and [s.material for s in unit.slots] == ["PETG", "PLA", "PETG", None, None, None, None]
    assert [s.active for s in unit.slots].index(True) == 2 and [bool(s.present) for s in unit.slots] == [True] * 3 + [False] * 4


def test_a_color_sent_to_another_head_is_followed():
    st = status_of(m1d(save_variables={"variables": {"map_nozzles": "6123450", "map_nozzles_enabled": True}}))
    assert [s.color_hex for s in st.filament[0].slots] == [None, "#00FF00", "#0000FF", None, None, None, "#FF0000"]


def test_idle_still_has_its_seven_heads():
    st = status_of(m1d(print_stats={"state": "standby", "filename": ""}))
    assert st.state == JobState.IDLE and len(st.filament[0].slots) == 7 and not any(s.present for s in st.filament[0].slots)


def test_found_on_the_network():
    fm = FakeMoonraker(m1d(), u1=False)
    voron = FakeMoonraker({**m1d(), "printer_info": {"hostname": "voron", "klipper_path": "/home/pi/klipper"}}, u1=False)
    try:
        r = klipper_scan.probe_host("127.0.0.1", fm.port)
        assert (r["driver"], r["model"], r["name"]) == ("sovol.m1d", "Sovol M1D", "SPI-XI")
        assert "driver" not in klipper_scan.probe_host("127.0.0.1", voron.port)
    finally:
        fm.close(); voron.close()
    assert not looks_like_m1d("/home/sovol/klipper", ["extruder", "heater_bed"])          # an SV08


@pytest.mark.parametrize("service", ["mjpegstreamer-adaptive", "webrtc-camerastreamer"])
def test_its_own_camera(service):
    http, fm = FakeHttpCameras(), FakeMoonraker({**m1d(), "webcams": [{**CAM, "service": service, "snapshot_url": "/snap.jpg"}]}, u1=False)
    got = []

    class Enough(Exception):
        pass

    def emit(img):
        got.append(img)
        raise Enough
    import threading
    cam = MoonrakerWebcam(PrinterConfig(id="m", name="M1D", driver="sovol.m1d", host="127.0.0.1", settings={"port": fm.port, "camera_port": http.port}))
    try:
        with pytest.raises(Enough):
            for _ in range(6):                     # a snapshot that fails is tried again
                cam.run(emit, threading.Event())
        assert got[0][:3] == b"\xff\xd8\xff"
        assert cam._address("http://10.0.0.9/x") is None and cam._address("rtsp://127.0.0.1/x") is None       # only this printer
    finally:
        fm.close(); http.close()


def test_no_camera_says_so():
    fm = FakeMoonraker({**m1d(), "webcams": []}, u1=False)
    try:
        import threading
        with pytest.raises(CameraUnavailable, match="no camera"):
            MoonrakerWebcam(PrinterConfig(id="m", name="M1D", driver="sovol.m1d", host="127.0.0.1", settings={"port": fm.port})).run(lambda b: None, threading.Event())
    finally:
        fm.close()


def test_a_chamber_isnt_heated_like_a_nozzle():
    fm = FakeMoonraker(m1d(), u1=False)
    try:
        async def go():
            d = get_driver("sovol.m1d")(PrinterConfig(id="m", name="M1D", driver="sovol.m1d", host="127.0.0.1", settings={"port": fm.port}))
            await asyncio.to_thread(d._read)
            assert [h["label"] for h in d.panel_info()["heaters"]][:2] == ["T0 nozzle", "T1 nozzle"]
            await d.panel_do("temp", {"heater": "extruder6", "target": 250})
            with pytest.raises(Exception, match="out of range"):
                await d.panel_do("temp", {"heater": "heater_generic chamber_heater", "target": 200})
        asyncio.run(go())
        assert "HEATER%3Dextruder6" in fm.posts[-1] and len(fm.posts) == 1
    finally:
        fm.close()
