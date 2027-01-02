"""Klipper / Moonraker family.

Polls Moonraker's HTTP API (GET). The only things ever sent are the dashboard's control buttons:
POST /printer/print/pause | resume | cancel. KlipperPrinter holds the
Moonraker plumbing; children add printer-specific extras (SnapmakerU1: filament slots, cavity
chamber sensor, device name/serial from /machine/system_info).
Real-hardware findings: docs/SPEC.md section 5.2.
"""
from __future__ import annotations

import asyncio
import logging
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar, Optional

from ... import config
from ...errors import AuthFailed, ControlRefused, DriverError, PrinterUnreachable
from ...transports.http import HttpJson, quote
from ...models import ConnState, JobState, PrinterError
from ..base import FieldSpec, PrinterBase
from ..registry import register
from . import parse

log = logging.getLogger(__name__)

_KLIPPER_FIELDS = [
    FieldSpec(key="host", label="IP address"),
    FieldSpec(key="port", label="Port", kind="int", required=False,
              help="Leave blank to try 80, then 7125"),
    FieldSpec(key="api_key", label="Moonraker API key", kind="secret", required=False,
              help="Only if the printer refuses connections without one"),
]
AUTH_HELP = ("the printer refused this computer ({}). Enter its Moonraker API key, or add your network "
             "to trusted_clients in moonraker.conf")



UPTIME_EVERY_S = 300
SCREEN_EVERY_S = 300            # U1 Remote Screen: look every 5 min (and after every reconnect)


def boot_time(uptime_s) -> Optional[datetime]:
    """system_uptime (seconds) -> boot time, rounded to the minute so it doesn't wobble between reads."""
    if not isinstance(uptime_s, (int, float)) or uptime_s <= 0:
        return None
    t = datetime.now(timezone.utc) - timedelta(seconds=float(uptime_s))
    return t.replace(second=0, microsecond=0)

class KlipperPrinter(PrinterBase):
    family = "klipper"
    mode = "poll"
    default_poll_interval = 3.0
    abstract = True
    fields = _KLIPPER_FIELDS
    default_ports: ClassVar[tuple[int, ...]] = (80, 7125)
    chamber_sensor: ClassVar[Optional[str]] = None
    u1_filament: ClassVar[bool] = False
    heads: ClassVar[int] = 0                   # toolheads shown as filament slots (0: none, or read from the printer)
    first_tool: ClassVar[int] = 1              # what the printer itself calls its first toolhead: T1 or T0
    remote_screen: ClassVar[bool] = False      # look for the extended firmware's Remote Screen (/screen/)
    screen_port: ClassVar[int] = 80            # nginx, even when Moonraker is set to 7125

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._http: Optional[HttpJson] = None
        self._static: Optional[dict] = None          # objects, sensors, fans, firmware, name
        self._meta_for: Optional[str] = None         # filename the cached metadata belongs to
        self._job_file: Optional[str] = None          # print seen running (see _printer_stopped)
        self._job_exc_base = None
        self._pause_excs: set = set()
        self._meta: Optional[dict] = None
        self._thumb_key: Optional[str] = None
        self._thumb_url: Optional[str] = None
        self._thumb_task: Optional[asyncio.Task] = None
        self._totals: Optional[dict] = None
        self._totals_at: Optional[float] = None       # None = read on the first poll
        self._booted_at = None                          # from /machine/proc_stats system_uptime
        self._uptime_at: Optional[float] = None
        self._screen_url: Optional[str] = None
        self._last_st: dict = {}
        self._upload: Optional[dict] = None
        self._screen_at: Optional[float] = None       # None = check on the next poll

    # ------------------------------------------------------------------ connection
    def _connect(self) -> HttpJson:
        """Find the Moonraker port (setting, else 80 then 7125)."""
        key = self.secret("api_key")
        port = self.setting("port")
        ports = (int(port),) if port else self.default_ports
        last: Exception = PrinterUnreachable(f"{self.config.host} not reachable")
        for p in ports:
            h = HttpJson(self.config.host, p, key)
            try:
                info = h.get("/server/info")
            except AuthFailed as e:
                raise AuthFailed(AUTH_HELP.format(e)) from e
            except (PrinterUnreachable, DriverError) as e:
                last = e
                continue
            if isinstance(info, dict) and "result" in info:
                return h
        raise last

    def _load_static(self, h: HttpJson) -> dict:
        objects = h.get("/printer/objects/list")["result"]["objects"]
        heaters = h.get("/printer/objects/query?heaters")["result"]["status"].get("heaters", {})
        sensors = heaters.get("available_sensors") or []
        info = h.get("/printer/info").get("result", {})
        static = {"objects": objects, "sensors": sensors, "heaters": heaters.get("available_heaters") or [],
                  "firmware": (info.get("software_version") or "").split("_")[0] or None,
                  "hostname": info.get("hostname"), "name": None, "serial": None}
        self._add_static(h, static)
        return static

    def _add_static(self, h: HttpJson, static: dict) -> None:
        """Children add model-specific facts (name, serial, firmware)."""

    def _query_path(self, static: dict) -> str:
        wanted = ["print_stats", "virtual_sdcard", "toolhead", "webhooks", "gcode_move"]
        wanted += [o for o in ("print_task_config", "save_variables") if o in static["objects"]]
        wanted += static["sensors"] + parse.fan_objects(static["objects"])
        return "/printer/objects/query?" + "&".join(quote(o).replace("/", "%2F")
                                                    for o in dict.fromkeys(wanted))

    def _read(self) -> tuple[dict, dict, Optional[dict]]:
        """Blocking: one full read. Returns (static, status, file metadata)."""
        if self._http is None or self._static is None:
            self._http = self._connect()
            self._static = self._load_static(self._http)
            self._screen_at = None                          # (re)connected, maybe after a reboot: look again
        h, static = self._http, self._static
        st = h.get(self._query_path(static))["result"]["status"]
        if self._totals_at is None or time.monotonic() - self._totals_at > 600:            # lifetime totals every 10 min
            self._totals_at = time.monotonic()
            try:
                self._totals = (h.get("/server/history/totals").get("result") or {}).get("job_totals")
            except DriverError:
                self._totals = None                             # history component disabled
        if self._uptime_at is None or time.monotonic() - self._uptime_at > UPTIME_EVERY_S:   # boot time, every 5 min
            self._uptime_at = time.monotonic()
            try:
                up = (h.get("/machine/proc_stats").get("result") or {}).get("system_uptime")
                self._booted_at = boot_time(up)
            except DriverError:
                self._booted_at = None                  # machine component missing / not allowed
        if self.remote_screen and (self._screen_at is None or time.monotonic() - self._screen_at > SCREEN_EVERY_S):
            self._screen_at = time.monotonic()
            self._screen_url = self._check_screen()
        self._last_st = st
        fname = (st.get("print_stats") or {}).get("filename") or None
        if fname != self._meta_for:
            self._meta_for, self._meta = fname, None
            if fname:
                try:
                    self._meta = h.get("/server/files/metadata?filename=" + quote(fname)).get("result")
                except DriverError:
                    self._meta = None                       # file deleted / not in gcodes root
        return static, st, self._meta

    # ------------------------------------------------------------------ poll
    async def _poll_once(self) -> None:
        try:
            static, st, meta = await asyncio.to_thread(self._read)
        except AuthFailed:
            self._http = self._static = None
            raise
        except DriverError:
            self._http = self._static = None                # reconnect + reload objects next time
            raise
        except (KeyError, TypeError) as e:
            self._http = self._static = None
            raise DriverError(f"unexpected Moonraker reply ({type(e).__name__}: {e})") from e
        status = parse.to_status(self.config.id, st, objects=static["objects"], sensors=static["sensors"],
                                 meta=meta, chamber_sensor=self.chamber_sensor, u1=self.u1_filament,
                                 firmware=static["firmware"], heads=self.heads, first_tool=self.first_tool)
        self._printer_stopped(st, status)
        status.device_name = static.get("name") or self._fallback_name(static)
        status.booted_at = self._booted_at
        status.screen_url = self._screen_url
        if isinstance(self._totals, dict) and isinstance(self._totals.get("total_print_time"), (int, float)):
            status.lifetime_print_s = float(self._totals["total_print_time"])
            jobs = self._totals.get("total_jobs")
            status.lifetime_jobs = int(jobs) if isinstance(jobs, (int, float)) else None
        if static.get("serial") and not self.config.serial:
            self.learned_serial = static["serial"]
        self._maybe_thumbnail(meta, status)
        if self._thumb_url and self._thumb_key == self._job_key(meta):
            status.job.thumbnail_url = self._thumb_url
            status.job.thumbnail_source = "printer"
        await self._publish(status)

    # ------------------------------------------------------------------ control
    can_control = True
    MOONRAKER_ACTION = {"pause": "pause", "resume": "resume", "stop": "cancel"}

    def control_blocked(self) -> Optional[str]:
        if self.status.connection != ConnState.ONLINE:
            return "Not connected to the printer right now."
        return None

    def _post_action(self, action: str) -> None:
        h = self._http or self._connect()
        h.post("/printer/print/" + self.MOONRAKER_ACTION[action])

    async def _control(self, action: str) -> str:
        try:
            await asyncio.to_thread(self._post_action, action)
        except AuthFailed as e:
            raise ControlRefused(AUTH_HELP.format(e)) from None
        except DriverError as e:
            raise ControlRefused(f"The printer refused it ({e}).") from None
        return "Sent. The printer accepted it."

    # ------------------------------------------------------------------ control panel
    can_panel = True
    PRINTABLE_EXT: ClassVar[tuple[str, ...]] = (".gcode", ".gco", ".g")

    def panel_blocked(self) -> Optional[str]:
        return self.control_blocked()

    def _heater_label(self, name: str) -> str:
        i = parse.tool_index(name)
        if i is not None:
            return "Nozzle" if i == 0 and len([h for h in (self._static or {}).get("heaters", [])
                                               if parse.tool_index(h) is not None]) <= 1 else f"T{i + self.first_tool} nozzle"
        if name == "heater_bed":
            return "Bed"
        return name.split(" ", 1)[-1].replace("_", " ").capitalize()

    def panel_info(self) -> dict:
        st, static = self._last_st or {}, self._static or {}
        heaters = [{"key": h, "label": self._heater_label(h), "target": (st.get(h) or {}).get("target")}
                   for h in static.get("heaters", [])]
        fan = "fan" in static.get("objects", [])
        sf = (st.get("gcode_move") or {}).get("speed_factor")
        return {"family": "klipper", "light": None, "speed_pct": round(sf * 100) if isinstance(sf, (int, float)) else None,
                "heaters": heaters, "fans": [{"key": "part", "label": "Part cooling",
                                               "percent": round(((st.get("fan") or {}).get("speed") or 0) * 100)}] if fan else [],
                "slots": [], "start": True, "upload": self._upload, "upload_types": list(self.PRINTABLE_EXT)}

    def _script(self, gcode: str) -> None:
        h = self._http or self._connect()
        h.post("/printer/gcode/script?script=" + quote(gcode))

    async def panel_do(self, action: str, a: dict) -> str:
        try:
            if action == "temp":
                name, t = str(a.get("heater")), int(a.get("target"))
                if name not in (self._static or {}).get("heaters", []):
                    raise ValueError("unknown heater")
                if not 0 <= t <= (130 if name == "heater_bed" else 320 if parse.tool_index(name) is not None else 100):   # else: a chamber
                    raise ValueError("temperature out of range")
                g = f"SET_HEATER_TEMPERATURE HEATER={name.split(' ', 1)[-1]} TARGET={t}"
            elif action == "fan":
                p = int(a.get("percent"))
                if not 0 <= p <= 100:
                    raise ValueError("fan must be 0-100 %")
                g = f"M106 S{round(p * 2.55)}"
            elif action == "speed":
                p = int(a.get("percent"))
                if not 10 <= p <= 300:
                    raise ValueError("speed must be 10-300 %")
                g = f"M220 S{p}"
            else:
                raise ControlRefused(f"unknown action {action!r}")
        except (TypeError, ValueError) as e:
            raise ControlRefused(str(e)) from None
        try:
            await asyncio.to_thread(self._script, g)
        except DriverError as e:
            raise ControlRefused(f"The printer refused it ({e}).") from None
        return "Done."

    async def printer_files(self) -> list[dict]:
        def run():
            h = self._http or self._connect()
            items = (h.get("/server/files/list?root=gcodes").get("result") or [])
            return sorted(({"path": f["path"], "name": f["path"].rsplit("/", 1)[-1],
                            "folder": f["path"].rsplit("/", 1)[0] if "/" in f["path"] else "Printer",
                            "modified": f.get("modified")} for f in items
                           if isinstance(f, dict) and str(f.get("path", "")).lower().endswith(self.PRINTABLE_EXT)),
                          key=lambda f: -(f.get("modified") or 0))[:300]
        try:
            return await asyncio.to_thread(run)
        except DriverError as e:
            raise ControlRefused(f"Couldn't read the printer's files ({e}).") from None

    async def file_plates(self, path: str) -> list[dict]:
        return [{"plate": 1, "filaments": [], "image": False}]   # G-code: one plate, tools as sliced

    async def start_file(self, path: str, plate: int, mapping: list[int], bed_leveling: bool = True) -> str:
        if self.status.state in (JobState.PRINTING, JobState.PREPARING, JobState.PAUSED):
            raise ControlRefused("The printer is busy with a print.")
        try:
            await asyncio.to_thread(lambda: (self._http or self._connect()).post("/printer/print/start?filename=" + quote(path)))
        except DriverError as e:
            raise ControlRefused(f"The printer refused it ({e}).") from None
        return "Started."

    async def upload_file(self, data: bytes, name: str) -> str:
        if not name.lower().endswith(self.PRINTABLE_EXT):
            raise ControlRefused("Only sliced G-code (.gcode) can be sent to a Klipper printer.")
        safe = name.replace("/", "_").replace("\\", "_")
        self._upload = {"name": safe, "sent": 0, "total": len(data)}
        try:
            await asyncio.to_thread(lambda: (self._http or self._connect()).post_file(
                "/server/files/upload", "file", safe, data, {"root": "gcodes"}))
        except DriverError as e:
            raise ControlRefused(f"Couldn't copy it to the printer ({e}).") from None
        finally:
            self._upload = None
        return safe

    def _check_screen(self) -> Optional[str]:
        """Blocking. The extended firmware serves /screen/ always; /screen/snapshot only answers (an image, or 401 when
        the firmware's web sign-in is on) while Remote Screen is turned on and running. Otherwise nginx gives 502."""
        base = f"http://{self.config.host}" + ("" if self.screen_port == 80 else f":{self.screen_port}")
        req = urllib.request.Request(base + "/screen/snapshot", headers={"User-Agent": "pf-printfloor"})
        try:
            with urllib.request.urlopen(req, timeout=4) as r:
                ok = r.status == 200 and (r.headers.get("Content-Type") or "").startswith("image/")
        except urllib.error.HTTPError as e:
            ok = e.code in (401, 403)                      # signed-in only, but running
        except Exception:  # noqa: BLE001 - not reachable / no extended firmware: no button
            ok = False
        return base + "/screen/" if ok else None

    def _printer_stopped(self, st: dict, status) -> None:
        """U1: a print the PRINTER stopped (e.g. "Corexy home is unstable" while homing) reports state "cancelled",
        the same as one a person cancelled; only print_stats.exception tells them apart. It's that print's failure
        when the exception is new since the print started and wasn't the reason for a pause (a pause exception
        stays set after resuming, so a later manual cancel would otherwise look like a failure). Then the job is
        Failed with the printer's message, so the card, history, success rate and notifications say so."""
        ps = st.get("print_stats") or {}
        exc = ps.get("exception") if isinstance(ps.get("exception"), dict) else None
        eid = exc.get("id") if exc and parse.exception_reason(exc) else None
        raw, fname = ps.get("state"), ps.get("filename") or None
        if raw in ("printing", "paused"):
            if fname != self._job_file:                       # a new print: what was there before isn't its fault
                self._job_file, self._job_exc_base, self._pause_excs = fname, eid, set()
            if raw == "paused" and eid is not None:
                self._pause_excs.add(eid)
        elif (raw == "cancelled" and fname and fname == self._job_file and eid is not None
              and eid != self._job_exc_base and eid not in self._pause_excs):
            why = parse.exception_reason(exc)
            status.state = JobState.FAILED
            status.reason = f"Stopped by the printer: {why}"
            if not any(e.code == f"u1_{exc.get('code')}" for e in status.errors):
                status.errors.append(PrinterError(code=f"u1_{exc.get('code')}", message=why))

    def _fallback_name(self, static: dict) -> Optional[str]:
        return static.get("hostname")

    # ------------------------------------------------------------------ thumbnails
    def _job_key(self, meta: Optional[dict]) -> Optional[str]:
        if not meta or not self._meta_for:
            return None
        return f"{self._meta_for}|{meta.get('modified')}|{meta.get('size')}"   # re-sliced file = new key

    def _maybe_thumbnail(self, meta: Optional[dict], status) -> None:
        key = self._job_key(meta)
        if not key or key == self._thumb_key or (self._thumb_task and not self._thumb_task.done()):
            return
        thumbs = [t for t in (meta.get("thumbnails") or []) if t.get("relative_path")]
        if not thumbs:
            self._thumb_key, self._thumb_url = key, None
            return
        best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
        folder = self._meta_for.rsplit("/", 1)[0] + "/" if "/" in self._meta_for else ""
        self._thumb_task = asyncio.create_task(self._fetch_thumbnail(key, folder + best["relative_path"]))

    async def _fetch_thumbnail(self, key: str, rel: str) -> None:
        try:
            data = await asyncio.to_thread(self._http.get_bytes, "/server/files/gcodes/" + quote(rel))
        except Exception as e:  # noqa: BLE001 - try again on the next job change / reconnect
            log.info("printer %s: thumbnail download failed: %s", self.config.id, e)
            return
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            log.info("printer %s: thumbnail %s is not a PNG", self.config.id, rel)
            return
        config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        (config.THUMB_DIR / f"{self.config.id}.png").write_bytes(data)
        self._thumb_key = key
        self._thumb_url = f"/api/printers/{self.config.id}/thumbnail?k={abs(hash(key)) % 10 ** 10}"
        log.info("printer %s: thumbnail %s", self.config.id, rel)


@register
class KlipperGeneric(KlipperPrinter):
    """Any stock Klipper/Moonraker printer (Voron, Mercury, ...). Filament shown is what the
    sliced file says (labeled 'From slicer')."""
    driver_key = "klipper.generic"
    maker = "Klipper (generic)"
    model_name = "Klipper / Moonraker"
    fields = _KLIPPER_FIELDS + [
        FieldSpec(key="model_label", label="Model (shown on the card)", required=False,
                  help='e.g. "Voron 2.4", "Mercury One"'),
    ]


@register
class SnapmakerU1(KlipperPrinter):
    """Snapmaker U1: 4 toolheads, print_task_config filament slots, cavity chamber sensor,
    name/serial/firmware from /machine/system_info product_info (verified on U1-A)."""
    driver_key = "snapmaker.u1"
    maker = "Snapmaker"
    model_name = "U1"
    fields = [_KLIPPER_FIELDS[0], _KLIPPER_FIELDS[1]]    # verified: port 80, no API key needed
    default_ports = (80, 7125)
    chamber_sensor = "temperature_sensor cavity"
    u1_filament = True
    remote_screen = True

    def _add_static(self, h: HttpJson, static: dict) -> None:
        try:
            si = h.get("/machine/system_info")["result"]["system_info"]
        except (DriverError, KeyError, TypeError):
            return
        pi: dict[str, Any] = si.get("product_info") or {}
        static["name"] = pi.get("device_name") or None
        static["serial"] = pi.get("serial_number") or None
        static["firmware"] = pi.get("firmware_version") or static["firmware"]

    def _fallback_name(self, static: dict) -> Optional[str]:
        return None                     # every U1 reports hostname "lava": not a useful name


@register
class SovolM1D(KlipperPrinter):
    """Sovol M1D (2026): IDEX with one fixed head (T0) and a changer for six more (T1-T6). Sovol's own Klipper and Moonraker.
    Written before one was here, from what owners and Sovol publish: check it on the real printer."""
    driver_key = "sovol.m1d"
    maker = "Sovol"
    model_name = "M1D"
    heads = 7
    first_tool = 0


def looks_like_m1d(klipper_path: Any, heaters: list) -> bool:
    """Sovol's firmware lives in /home/sovol; of its printers only the M1D has more than two heads."""
    return "/sovol/" in str(klipper_path or "") and sum(parse.tool_index(h) is not None for h in heaters) > 2


@register
class AnycubicRinkhals(KlipperPrinter):
    """Anycubic Kobra (S1, S1 Max, 3, 3 Max, 3 V2) with Rinkhals: community firmware that keeps the stock features and
    adds Moonraker (usually port 7125). No LAN Mode needed; the Anycubic app keeps working. Not yet checked on a real
    printer by this project."""
    driver_key = "anycubic.rinkhals"
    maker = "Anycubic"
    model_name = "Kobra with Rinkhals"
    default_ports = (7125, 80)
    fields = [_KLIPPER_FIELDS[0],
              FieldSpec(key="port", label="Port", kind="int", required=False, help="Leave blank to try 7125, then 80"),
              _KLIPPER_FIELDS[2]]
