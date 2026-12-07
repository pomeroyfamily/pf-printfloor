"""Bambu Lab control beyond pause/resume/stop: Developer Mode detection, MQTT payloads, files on the printer.

Everything here only works in LAN Only Mode + Developer Mode on Bambu's authorization firmware. Payload shapes
come from the community protocol notes (OpenBambuAPI, ha-bambulab) - not from Bambu.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Optional

# ---------------------------------------------------------------------------------------- Developer Mode
FUN_SIGNATURE_REQUIRED = 0x20000000    # print.fun bit 29: set = commands must be signed (Developer Mode off)
FLAG3_SECURED = 0x10000                # print.flag3 bit 16: same meaning, on firmware that sends an empty fun


def dev_mode_from_report(report: dict, prev: Optional[str]) -> Optional[str]:
    """'on' / 'off' / None (not reported). ha-bambulab: fun 3EC1AFFF9CFF = off, 3EC18FFF9CFF = on;
    some A1 mini firmware leaves fun empty and reports it in flag3 bit 16 instead (only in full reports, so the
    last value is kept)."""
    fun = report.get("fun")
    if isinstance(fun, str) and fun.strip():
        try:
            return "off" if int(fun, 16) & FUN_SIGNATURE_REQUIRED else "on"
        except ValueError:
            pass
    f3 = report.get("flag3")
    if isinstance(f3, int):
        return "off" if f3 & FLAG3_SECURED else "on"
    return prev


# ---------------------------------------------------------------------------------------- payloads
SPEEDS = {1: "Silent", 2: "Standard", 3: "Sport", 4: "Ludicrous"}
# Generic Bambu filament profile ids (what the printer screen picks for "Generic <type>") and safe temp ranges.
MATERIALS: dict[str, tuple[str, int, int]] = {
    "PLA": ("GFL99", 190, 230), "PETG": ("GFG99", 220, 260), "ABS": ("GFB99", 240, 270),
    "ASA": ("GFB98", 240, 270), "TPU": ("GFU99", 200, 250), "PA": ("GFN99", 260, 290),
    "PC": ("GFC99", 260, 290), "PVA": ("GFS99", 190, 210), "PLA-CF": ("GFL98", 210, 240),
    "PETG-CF": ("GFG98", 240, 270),
}
EXTERNAL_AMS, EXTERNAL_TRAY = 255, 254
FANS = {"part": 1, "aux": 2, "chamber": 3}     # M106 P<n>


def p_light(on: bool) -> dict:
    return {"system": {"command": "ledctrl", "led_node": "chamber_light", "led_mode": "on" if on else "off",
                       "led_on_time": 500, "led_off_time": 500, "loop_times": 0, "interval_time": 0}}


def p_speed(level: int) -> dict:
    if level not in SPEEDS:
        raise ValueError("speed must be 1-4")
    return {"print": {"command": "print_speed", "param": str(level)}}


def p_temp(heater: str, target: int) -> dict:
    limits = {"nozzle": ("M104", 300), "bed": ("M140", 120)}
    if heater not in limits:
        raise ValueError("heater must be nozzle or bed")
    code, top = limits[heater]
    if not 0 <= target <= top:
        raise ValueError(f"{heater} target must be 0-{top} °C")
    return {"print": {"command": "gcode_line", "param": f"{code} S{target}\n"}}


def p_fan(fan: str, percent: int) -> dict:
    if fan not in FANS:
        raise ValueError("unknown fan")
    if not 0 <= percent <= 100:
        raise ValueError("fan must be 0-100 %")
    return {"print": {"command": "gcode_line", "param": f"M106 P{FANS[fan]} S{round(percent * 2.55)}\n"}}


def p_slot(ams_id: int, tray_id: int, material: str, color_hex: str,
           temp_min: Optional[int] = None, temp_max: Optional[int] = None) -> dict:
    """Set what's loaded in one AMS slot (or the external spool: ams 255 / tray 254)."""
    m = MATERIALS.get(material.upper())
    if not m:
        raise ValueError(f"unknown material {material!r}")
    c = (color_hex or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", c):
        raise ValueError("color must be like #RRGGBB")
    idx, lo, hi = m
    return {"print": {"command": "ams_filament_setting", "ams_id": int(ams_id), "tray_id": int(tray_id),
                      "tray_info_idx": idx, "tray_color": c.upper() + "FF",
                      "nozzle_temp_min": int(temp_min or lo), "nozzle_temp_max": int(temp_max or hi),
                      "tray_type": material.upper()}}


def global_tray(unit: int, slot: int) -> int:
    """ams_mapping value for a slot: AMS unit * 4 + slot (0-based); 254 = external spool."""
    return EXTERNAL_TRAY if unit == EXTERNAL_AMS else unit * 4 + slot


def p_start(path: str, plate: int, mapping: list[int], *, bed_leveling: bool = True,
            timelapse: bool = False) -> dict:
    """Start a sliced 3MF on the printer's SD card. mapping[i] = tray for the file's filament i+1 (-1 = unused)."""
    name = path.rsplit("/", 1)[-1]
    use_ams = any(0 <= t < 254 for t in mapping)
    return {"print": {"command": "project_file", "param": f"Metadata/plate_{int(plate)}.gcode",
                      "url": "file:///sdcard/" + path.lstrip("/"), "file": name,
                      "subtask_name": re.sub(r"(\.gcode)?\.3mf$", "", name, flags=re.I),
                      "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0", "md5": "",
                      "bed_type": "auto", "bed_leveling": bed_leveling, "flow_cali": False,
                      "vibration_cali": False, "layer_inspect": False, "timelapse": timelapse,
                      "use_ams": use_ams, "ams_mapping": mapping}}


# ---------------------------------------------------------------------------------------- sliced 3MF contents
PRINTABLE = re.compile(r"\.(gcode\.)?3mf$", re.I)


def read_plates(names: list[str], slice_info: Optional[bytes]) -> list[dict]:
    """Plates that can be printed (have Metadata/plate_N.gcode) with the filaments each one uses."""
    sliced = sorted({int(m.group(1)) for n in names if (m := re.match(r"Metadata/plate_(\d+)\.gcode$", n))})
    info: dict[int, list[dict]] = {}
    if slice_info:
        try:
            root = ET.fromstring(slice_info)
        except ET.ParseError:
            root = None
        for pl in (root.iter("plate") if root is not None else []):
            idx = next((int(m.get("value")) for m in pl.iter("metadata") if m.get("key") == "index"
                        and (m.get("value") or "").isdigit()), None)
            if idx is None:
                continue
            fil = []
            for f in pl.iter("filament"):
                try:
                    fid = int(f.get("id") or 0)
                except ValueError:
                    continue
                if fid > 0:
                    fil.append({"id": fid, "type": f.get("type") or "", "color": (f.get("color") or "")[:7].upper()})
            info[idx] = sorted(fil, key=lambda x: x["id"])
    return [{"plate": n, "filaments": info.get(n, []), "image": f"Metadata/plate_{n}.png" in names} for n in sliced]


def plates_from_local(data: bytes) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        si = z.read("Metadata/slice_info.config") if "Metadata/slice_info.config" in names else None
    return read_plates(names, si)


def default_mapping(filaments: list[dict], slots: list[dict]) -> dict[int, int]:
    """Filament id -> tray: same material and closest color, else the first free slot; -1 when there are none."""
    out: dict[int, int] = {}
    taken: set[int] = set()

    def dist(a: str, b: str) -> int:
        try:
            x, y = int(a.lstrip("#")[:6], 16), int(b.lstrip("#")[:6], 16)
        except ValueError:
            return 10 ** 9
        return sum(abs(((x >> s) & 255) - ((y >> s) & 255)) for s in (16, 8, 0))

    for f in filaments:
        cands = [s for s in slots if s.get("tray") is not None and s["tray"] not in taken]
        same = [s for s in cands if (s.get("material") or "").upper() == (f.get("type") or "").upper()] or cands
        best = min(same, key=lambda s: dist(s.get("color") or "#000000", f.get("color") or "#000000"), default=None)
        out[f["id"]] = best["tray"] if best else -1
        if best:
            taken.add(best["tray"])
    return out


def mapping_list(choice: dict[Any, Any], filaments: list[dict]) -> list[int]:
    """The ams_mapping array: one entry per filament id 1..max, -1 for filaments the plate doesn't use."""
    top = max((f["id"] for f in filaments), default=0)
    out = [-1] * top
    for f in filaments:
        v = choice.get(f["id"], choice.get(str(f["id"])))
        try:
            out[f["id"] - 1] = int(v)
        except (TypeError, ValueError):
            out[f["id"] - 1] = -1
    return out
