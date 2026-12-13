"""Anycubic Kobra (Kobra OS) reports -> PrinterStatus.

Report shapes come from the printer's LAN Mode protocol as documented by the anycubic-lan project
(github.com/Nino6689/anycubic-lan, docs/PROTOCOL.md, MIT; captured on a Kobra S1, firmware 2.7.2.7).
Each field is read on its own: one odd value never throws away the rest of a report.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ...models import (ConnState, FilamentSlot, FilamentUnit, Fan, Job, JobState, PrinterError, PrinterStatus,
                       Temperature)

MODELS = {"20024": "Kobra 3", "20025": "Kobra S1", "20026": "Kobra 3 Max", "20027": "Kobra 3 V2",
          "20029": "Kobra S1 Max", "20030": "Kobra X"}
ACE_MODELS = {"40001": "ACE Pro", "40002": "ACE"}

# project.print_status (0 / unknown = keep what we had: the Kobra X sends 0 mid-print)
PRINT_STATUS = {1: JobState.PRINTING, 2: JobState.FINISHED, 3: JobState.CANCELLED, 4: JobState.PREPARING,
                5: JobState.PREPARING, 6: JobState.PREPARING, 7: JobState.PREPARING, 9: JobState.PREPARING}
SUB_STATE = {4: "downloading", 5: "checking", 6: "preheating", 7: "slicing", 9: "leveling"}
TEXT_STATE = {"printing": JobState.PRINTING, "paused": JobState.PAUSED, "pausing": JobState.PAUSED,
              "finished": JobState.FINISHED, "stoped": JobState.CANCELLED, "stopped": JobState.CANCELLED,
              "canceled": JobState.CANCELLED, "cancelled": JobState.CANCELLED, "failed": JobState.FAILED,
              "auto_leveling": JobState.PREPARING, "preheating": JobState.PREPARING,
              "checking": JobState.PREPARING, "downloading": JobState.PREPARING, "init": JobState.PREPARING}


def model_name(model_id: Any) -> str:
    return MODELS.get(str(model_id), f"Anycubic printer (model {model_id})")


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def _int(v: Any) -> Optional[int]:
    n = _num(v)
    return int(n) if n is not None else None


def job_name(filename: Optional[str]) -> Optional[str]:
    """'.3mf_temp/0622-Wolf_plate(01)_PLA.gcode' -> '0622-Wolf_plate(01)_PLA'."""
    if not isinstance(filename, str) or not filename.strip():
        return None
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    for ext in (".gcode.3mf", ".gcode", ".3mf"):
        if base.lower().endswith(ext):
            return base[: -len(ext)] or base
    return base


class State:
    """Everything the printer has told us, merged from its separate reports."""

    def __init__(self) -> None:
        self.info: dict = {}
        self.temp: dict = {}
        self.fan: dict = {}
        self.project: Optional[dict] = None
        self.status_word: Optional[str] = None       # info.state: free / busy
        self.job_state: JobState = JobState.UNKNOWN
        self.sub_state: Optional[str] = None
        self.boxes: list[dict] = []
        self.lights: dict[int, dict] = {}
        self.peripherals: dict = {}
        self.error: Optional[tuple[str, Optional[str]]] = None
        self.task_id: Optional[str] = None
        self.camera_url: Optional[str] = None

    # ------------------------------------------------------------------ merge one report
    def merge(self, msg: dict, kind: str) -> bool:
        """True when it changed something worth showing."""
        if not kind:
            return False
        data = msg.get("data")
        code = msg.get("code")
        if isinstance(code, int) and code not in (200, 0) and kind in ("print", "info", "multiColorBox"):
            self.error = (str(code), msg.get("msg") if isinstance(msg.get("msg"), str) else None)
        if kind == "info" and isinstance(data, dict):
            self.info.update({k: v for k, v in data.items() if k not in ("project", "last_project", "urls")})
            urls = data.get("urls") if isinstance(data.get("urls"), dict) else {}
            if isinstance(urls.get("rtspUrl"), str):
                self.camera_url = urls["rtspUrl"]           # HTTP-FLV despite the name
            if isinstance(data.get("temp"), dict):
                self.temp.update(data["temp"])
            for k in ("fan_speed_pct", "aux_fan_speed_pct", "box_fan_level"):
                if k in data:
                    self.fan[k] = data[k]
            if isinstance(data.get("state"), str):
                self.status_word = data["state"]
            if "project" in data:
                self._project(data.get("project"))
            return True
        if kind == "tempature" and isinstance(data, dict):
            self.temp.update(data)
            return True
        if kind == "fan" and isinstance(data, dict):
            self.fan.update(data)
            return True
        if kind == "print" and isinstance(data, dict):
            st = msg.get("state")
            if isinstance(st, str) and st in TEXT_STATE and self.project is not None:
                self.project = {**self.project, "state": st}
                self._job_from_project()
            if isinstance(st, str) and st in ("finished", "stoped", "stopped", "failed") and self.project is None:
                self.job_state = TEXT_STATE[st]
            return True
        if kind == "multiColorBox" and isinstance(data, dict) and isinstance(data.get("multi_color_box"), list):
            self.boxes = [b for b in data["multi_color_box"] if isinstance(b, dict)]
            return True
        if kind == "light" and isinstance(data, dict):
            items = data.get("lights") if isinstance(data.get("lights"), list) else [data]
            for it in items:
                if isinstance(it, dict) and _int(it.get("type")) is not None:
                    self.lights[_int(it["type"])] = it
            return True
        if kind == "peripherie" and isinstance(data, dict):
            self.peripherals = data
            return False
        return False

    def _project(self, p: Any) -> None:
        if isinstance(p, dict):
            self.project = p
            tid = p.get("task_id", p.get("taskid"))
            self.task_id = str(tid) if tid is not None and str(tid) != "" else self.task_id
            self._job_from_project()
        else:                                            # idle: clear the job so a finished print isn't "live"
            if self.project is not None and self.job_state in (JobState.PRINTING, JobState.PAUSED,
                                                               JobState.PREPARING):
                self.job_state = JobState.IDLE
            self.project = None
            self.task_id = None
            self.sub_state = None
            if self.job_state not in (JobState.FINISHED, JobState.CANCELLED, JobState.FAILED):
                self.job_state = JobState.IDLE

    def _job_from_project(self) -> None:
        p = self.project or {}
        ps = _int(p.get("print_status"))
        text = p.get("state") if isinstance(p.get("state"), str) else None
        if _int(p.get("pause")) == 1 or text in ("paused", "pausing"):
            self.job_state, self.sub_state = JobState.PAUSED, None
        elif ps in PRINT_STATUS:
            self.job_state, self.sub_state = PRINT_STATUS[ps], SUB_STATE.get(ps)
        elif text in TEXT_STATE:
            self.job_state, self.sub_state = TEXT_STATE[text], (text if TEXT_STATE[text] == JobState.PREPARING
                                                                else None)

    # ------------------------------------------------------------------ to the dashboard's model
    def status(self, printer_id: str) -> PrinterStatus:
        st = PrinterStatus(printer_id=printer_id, connection=ConnState.ONLINE)
        st.firmware = self.info.get("version") if isinstance(self.info.get("version"), str) else None
        st.device_name = self.info.get("printerName") if isinstance(self.info.get("printerName"), str) else None
        state = self.job_state
        if self.project is None and state == JobState.UNKNOWN:
            state = JobState.IDLE if self.status_word == "free" else (
                JobState.PRINTING if self.status_word == "busy" else JobState.UNKNOWN)
        st.state = state
        p = self.project or {}
        if p:
            remain = _int(p.get("remain_time"))
            elapsed = _int(p.get("print_time"))
            st.job = Job(name=job_name(p.get("filename")), file_name=p.get("filename") if isinstance(
                         p.get("filename"), str) else None,
                         progress_pct=_num(p.get("progress")),
                         elapsed_s=elapsed * 60 if elapsed is not None else None,
                         remaining_s=remain * 60 if remain is not None else None,
                         eta=(datetime.now(timezone.utc) + timedelta(minutes=remain)) if remain is not None else None,
                         layer=_int(p.get("curr_layer")), total_layers=_int(p.get("total_layers")),
                         sub_state=self.sub_state, task_id=self.task_id)
        t = self.temp
        st.temps = [Temperature(key="nozzle", label="Nozzle", current=_num(t.get("curr_nozzle_temp")),
                                target=_num(t.get("target_nozzle_temp"))),
                    Temperature(key="bed", label="Bed", current=_num(t.get("curr_hotbed_temp")),
                                target=_num(t.get("target_hotbed_temp")))]
        if _num(t.get("curr_chamber_temp")) or _num(t.get("target_chamber_temp")):    # S1: always 0 = no chamber
            st.temps.append(Temperature(key="chamber", label="Chamber", current=_num(t.get("curr_chamber_temp")),
                                        target=_num(t.get("target_chamber_temp"))))
        f = self.fan
        st.fans = [x for x in (
            Fan(key="part", label="Part", percent=_int(f.get("fan_speed_pct"))) if "fan_speed_pct" in f else None,
            Fan(key="aux", label="Aux", percent=_int(f.get("aux_fan_speed_pct"))) if "aux_fan_speed_pct" in f else None,
        ) if x]
        st.filament = self._filament()
        if self.error:
            st.errors = [PrinterError(code=self.error[0], message=self.error[1])]
        return st

    def _filament(self) -> list[FilamentUnit]:
        out = []
        for b in self.boxes:
            bid = _int(b.get("id")) or 0
            loaded = _int(b.get("loaded_slot"))
            slots = []
            for s in b.get("slots") or []:
                if not isinstance(s, dict):
                    continue
                idx = _int(s.get("index"))
                if idx is None:
                    continue
                col = s.get("color")
                hexc = None
                if isinstance(col, list) and len(col) >= 3 and all(isinstance(c, int) for c in col[:3]):
                    hexc = "#{:02X}{:02X}{:02X}".format(*(max(0, min(255, c)) for c in col[:3]))
                empty = _int(s.get("edit_status")) == 2
                status = _int(s.get("status"))
                slots.append(FilamentSlot(index=idx, source="ams", present=not empty,
                                          active=(loaded == idx) or (loaded in (None, -1) and status == 5),
                                          material=(s.get("type") or None) if not empty else None,
                                          color_hex=hexc if not empty else None,
                                          rfid=_int(s.get("edit_status")) == 0 if not empty else None))
            out.append(FilamentUnit(id=f"ace{bid}", kind=ACE_MODELS.get(str(b.get("model_id")), "ACE"),
                                    temperature=_num(b.get("temp")), slots=slots))
        return out
