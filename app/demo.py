"""Demo mode (PF_DEMO=1): pretend printers, so you can try PrintFloor before adding a real one.

Only active with PF_DEMO=1. The demo printers are added only when the dashboard has no printers yet, so a real
setup is never touched; they never appear in Add printer, take no commands and talk to nothing on the network.
Remove them like any printer (Details → Remove), or start without PF_DEMO and a fresh data folder.
"""
from __future__ import annotations

import logging
import math
import os
import struct
import time
import zlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import ClassVar, Optional

from . import config
from .drivers.base import PrinterBase
from .drivers.registry import register
from .models import (ConnState, FilamentSlot, FilamentUnit, Fan, Job, JobState, PrinterStatus, Temperature)

log = logging.getLogger(__name__)

ENABLED = (os.environ.get("PF_DEMO") or "").strip().lower() in ("1", "true", "yes", "on")
FAMILY = "demo"

MODELS_DIR = Path(__file__).resolve().parent / "demo_models"   # plate pictures, drawn by tools/make_demo_models.py

# name, driver, scenario. Scenario: state, job, model picture, progress start (0-1), length (minutes), colors, reason
PRINTERS = [
    ("X1C", "demo.x1c", dict(state="printing", job="Planetary gears", model="gears", start=0.53, minutes=310,
                             colors=["#1F1F1F", "#E8E8E8", "#C0392B", "#2E86DE"], active=2, chamber=True)),
    ("P1S", "demo.p1s", dict(state="printing", job="Planter, plate 2", model="planter", start=0.27, minutes=420,
                             colors=["#3E8E41", "#F4F1EA", "#8E6E53", "#FFFFFF"], active=0, chamber=True)),
    ("A1", "demo.a1", dict(state="printing", job="Keychains x24", model="keychains", start=0.76, minutes=160,
                           colors=["#F1C40F", "#8E44AD", "#16A085", "#FFFFFF"], active=1)),
    ("A1 mini", "demo.a1mini", dict(state="paused", job="Phone stand", model="stand", start=0.41, minutes=95,
                                    colors=["#E67E22", "#FFFFFF", "#000000", "#BDC3C7"], active=0,
                                    reason="Filament ran out (AMS Lite slot 1)")),
    ("U1-1", "demo.u1", dict(state="printing", job="Multicolor sign", model="sign", start=0.12, minutes=540,
                             colors=["#FFFFFF", "#D35400", "#2C3E50", "#27AE60"], active=3)),
    ("U1-2", "demo.u1", dict(state="finished", job="Cable clips", model="clips", colors=["#7F8C8D", "#FFFFFF", "#000000", "#E74C3C"])),
    ("Centauri Carbon", "demo.cc", dict(state="failed", job="Vase, spiral mode", model="vase", start=0.08, minutes=200,
                                        colors=["#9B59B6", "#ECF0F1", "#34495E", "#F39C12"],
                                        reason="First layer didn't stick")),
    ("Voron 2.4", "demo.voron", dict(state="idle", colors=["#C0392B"])),
    ("Garage A1", "demo.a1", dict(state="offline", colors=["#FFFFFF"])),
]


class DemoPrinter(PrinterBase):
    """A printer that makes up its own status from a scenario. Nothing on the network."""
    family = FAMILY
    mode = "live"
    abstract = True
    unit_kind: ClassVar[str] = "AMS"
    unit_id: ClassVar[str] = "ams0"
    source: ClassVar[str] = "ams"
    nozzle_target: ClassVar[float] = 220
    bed_target: ClassVar[float] = 65

    def __init__(self, cfg, on_update=None):
        super().__init__(cfg, on_update)
        self.sc = dict(cfg.settings.get("demo") or {})
        self.t0 = time.time()
        self.thumb = f"/api/printers/{cfg.id}/thumbnail?k=demo"
        try:
            config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
            (config.THUMB_DIR / f"{cfg.id}.png").write_bytes(plate_png(self.sc))
        except OSError as e:                      # a read-only data folder just means no picture
            log.info("demo %s: no picture (%s)", cfg.id, e)
            self.thumb = None

    def _status(self) -> PrinterStatus:
        sc, now = self.sc, time.time()
        st = PrinterStatus(printer_id=self.config.id, connection=ConnState.ONLINE)
        state = sc.get("state", "idle")
        if state == "offline":
            st.connection, st.connection_detail = ConnState.OFFLINE, "demo printer: switched off"
            st.last_seen_at = datetime.now(timezone.utc) - timedelta(hours=3)
            return st
        st.state = JobState(state)
        st.firmware = "demo"
        wob = math.sin(now / 7 + hash(self.config.id) % 10)          # temperatures drift a little
        hot = state in ("printing", "paused")
        st.temps = [Temperature(key="nozzle", label="Nozzle", current=round((self.nozzle_target if hot else 27) + wob, 1),
                                target=self.nozzle_target if hot else 0),
                    Temperature(key="bed", label="Bed", current=round((self.bed_target if hot else 24) + wob / 2, 1),
                                target=self.bed_target if hot else 0)]
        if sc.get("chamber"):
            st.temps.append(Temperature(key="chamber", label="Chamber", current=round(34 + wob, 1) if hot else 24))
        st.fans = [Fan(key="part", label="Part", percent=100 if state == "printing" else 0)]
        colors = sc.get("colors") or []
        st.filament = [FilamentUnit(id=self.unit_id, kind=self.unit_kind, slots=[
            FilamentSlot(index=i, source=self.source, present=True, active=(state in ("printing", "paused") and i == sc.get("active", 0)),
                         material="PETG", color_hex=c) for i, c in enumerate(colors)])]
        if sc.get("job"):
            minutes = float(sc.get("minutes") or 60)
            frac = float(sc.get("start") or 0)
            if state == "printing":                                    # moves on, and starts over at the end
                frac = (frac + (now - self.t0) / (minutes * 60)) % 1.0
            if state == "finished":
                frac = 1.0
            total_layers = max(int(minutes * 1.6), 40)
            st.job = Job(name=sc["job"], file_name=sc["job"] + ".3mf", progress_pct=round(frac * 100, 1),
                         elapsed_s=int(frac * minutes * 60), layer=max(int(frac * total_layers), 1),
                         total_layers=total_layers, thumbnail_url=self.thumb, thumbnail_source="printer")
            if state in ("printing", "paused"):
                st.job.remaining_s = int((1 - frac) * minutes * 60)
                if state == "printing":
                    st.job.eta = datetime.now(timezone.utc) + timedelta(seconds=st.job.remaining_s)
        st.reason = sc.get("reason")
        if self.config.driver == "demo.u1":                # the U1 extended firmware's Remote Screen, pretend
            st.screen_url = f"/api/printers/{self.config.id}/screen.png"   # "open on its own" shows the picture
        st.booted_at = datetime.now(timezone.utc) - timedelta(hours=26)
        return st

    async def _session(self) -> None:
        while True:
            await self._publish(self._status())
            if not await self._sleep(3.0):
                return


def camera_jpg(sc: dict) -> Optional[bytes]:
    """The demo camera's picture: the printer's model on the bed. Printers that are off or have no job: no camera."""
    if sc.get("state") in (None, "offline") or not sc.get("model"):
        return None
    try:
        return (MODELS_DIR / f"cam-{sc['model']}.jpg").read_bytes()
    except OSError:
        return None


def screen_png() -> Optional[bytes]:
    """The demo Remote Screen (U1 extended firmware) picture."""
    try:
        return (MODELS_DIR / "screen-u1.png").read_bytes()
    except OSError:
        return None


def _demo(key: str, maker: str, model: str, **kw) -> None:
    cls = type("Demo_" + key.replace(".", "_"), (DemoPrinter,),
               dict(driver_key=key, maker=maker, model_name=model, abstract=False, **kw))
    register(cls)


if ENABLED:
    _demo("demo.x1c", "Bambu Lab", "X1 Carbon")
    _demo("demo.p1s", "Bambu Lab", "P1S")
    _demo("demo.a1", "Bambu Lab", "A1")
    _demo("demo.a1mini", "Bambu Lab", "A1 Mini", unit_kind="AMS Lite")
    _demo("demo.u1", "Snapmaker", "U1", unit_kind="U1 toolheads", unit_id="toolheads", source="toolhead")
    _demo("demo.cc", "Elegoo", "Centauri Carbon", unit_kind="Canvas", unit_id="canvas0", source="canvas")
    _demo("demo.voron", "Klipper (generic)", "Voron 2.4", unit_kind="Toolhead", unit_id="toolheads", source="toolhead",
          nozzle_target=245, bed_target=100)


def seed(store) -> int:
    """Add the demo printers to an empty dashboard. Returns how many were added.
    PF_DEMO_PRINTERS=<n> adds n (the nine, repeated with numbers; one with a very long name): a big farm, for trying
    out, and for the screen tests."""
    if not ENABLED or store.list():
        return 0
    try:
        want = max(1, min(int(os.environ.get("PF_DEMO_PRINTERS") or len(PRINTERS)), 500))
    except ValueError:
        want = len(PRINTERS)
    for i in range(want):
        name, driver, sc = PRINTERS[i % len(PRINTERS)]
        if i >= len(PRINTERS):
            name = f"{name} {i // len(PRINTERS) + 1}"
        if i == len(PRINTERS):
            name = "Big shared printer in the back room by the window " + name
        store.add(name, driver, f"demo-{len(store.list()) + 1}", settings={"demo": sc})
    log.warning("PF_DEMO: added %d demo printers. They are pretend; nothing is sent to real printers.", want)
    return want


# ---------------------------------------------------------------------- a picture of the "print", no imaging library
def plate_png(sc: dict) -> bytes:
    """The scenario's model picture, or a plain block in the first filament color if it has none."""
    name = sc.get("model")
    if name and name.isidentifier():
        f = MODELS_DIR / f"{name}.png"
        if f.is_file():
            return f.read_bytes()
    return model_png((sc.get("colors") or ["#999999"])[0])



def model_png(hex_color: str, size: int = 240) -> bytes:
    """A shaded rounded block in the filament's color on a transparent background (the plate preview).
    Edges are smoothed by sampling each pixel 4 times."""
    r0, g0, b0 = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    c, half, corner = size / 2, size * 0.30, size * 0.12

    def inside(x: float, y: float) -> bool:                           # rounded square
        dx, dy = max(abs(x - c) - (half - corner), 0), max(abs(y - c) - (half - corner), 0)
        return dx * dx + dy * dy <= corner * corner
    rows = []
    for y in range(size):
        row = bytearray(b"\x00")                                      # filter: none
        for x in range(size):
            cover = sum(inside(x + ox, y + oy) for ox in (0.25, 0.75) for oy in (0.25, 0.75)) / 4
            light = 1.18 - 0.5 * (y / size) - 0.15 * (x / size)        # lit from the top left
            row += bytes((min(int(r0 * light + 16), 255), min(int(g0 * light + 16), 255),
                          min(int(b0 * light + 16), 255), int(255 * cover)))
        rows.append(bytes(row))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))
