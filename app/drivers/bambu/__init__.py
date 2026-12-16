"""Bambu Lab family: Bambu's MQTT protocol (TLS 8883) + FTPS (990) for thumbnails.

Protocol details and real-hardware findings: docs/SPEC.md section 5.1.
Status: the only messages published are `pushing.pushall` and `info.get_version`. Control (pause / resume / stop,
from the dashboard's buttons only) publishes `print.pause` / `print.resume` / `print.stop`, on the LAN only: printers
on Bambu's authorization firmware take these only in Developer Mode (LAN Only Mode + Developer Mode).
Away from the LAN the same reports come through Bambu's cloud MQTT (connection setting auto / cloud) - no control there.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import socket
import ssl
import time
from typing import ClassVar, Optional

from ... import config
from ...errors import AuthFailed, ControlRefused, DriverError, PrinterUnreachable
from ...cloud import bambu as bambu_cloud
from ...models import ConnState, JobState
from ...transports.mqtt import MqttConnection
from ...transports.tls import cert_fingerprint, common_name, peer_cert, peer_common_name
from ..base import FieldSpec, PrinterBase
from ..registry import register
from . import control as ctl, parse, thumbnails
from ...transports import ftps

log = logging.getLogger(__name__)

PUSHALL = json.dumps({"pushing": {"sequence_id": "1", "command": "pushall", "version": 1, "push_target": 1}})
GET_VERSION = json.dumps({"info": {"sequence_id": "2", "command": "get_version"}})
CONTROL_CMDS = {"pause", "resume", "stop"}  # dashboard action -> Bambu print.command (same words)
# Answers to the dashboard's commands (never status): kept out of the status merge.
REPLY_CMDS = CONTROL_CMDS | {"print_speed", "gcode_line", "ams_filament_setting", "project_file", "ledctrl"}
DEV_MODE_HELP = ("Bambu printers take commands from other apps only in Developer Mode: on the printer, Settings -> "
                 "Network, turn on LAN Only Mode, then Developer Mode.")
PQ_ACTIVE_STATES = {JobState.PRINTING, JobState.PREPARING, JobState.PAUSED}
_THUMB_LIMIT = 2                             # at most 2 printers downloading over FTPS at once
_thumb_slots: dict[int, asyncio.Semaphore] = {}


def _slots() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    if loop_id not in _thumb_slots:
        _thumb_slots.clear()
        _thumb_slots[loop_id] = asyncio.Semaphore(_THUMB_LIMIT)
    return _thumb_slots[loop_id]


class BambuPrinter(PrinterBase):
    error_model: ClassVar[Optional[str]] = None   # model name in the error-text table (printer-specific texts)
    account_hours_unit_s: ClassVar[Optional[int]] = None   # unit of the account's total_print_time; None = unknown, not used
    family = "bambu"
    maker = "Bambu Lab"
    mode = "live"
    abstract = True
    fields = [
        FieldSpec(key="host", label="IP address"),
        FieldSpec(key="access_code", label="LAN access code", kind="secret",
                  help="Printer screen: Settings -> Network/WLAN -> Access Code"),
        FieldSpec(key="serial", label="Serial number", required=False,
                  help="Optional - read from the printer's certificate if left blank"),
    ]

    # ---- per-model differences (children override) ----
    full_reports: ClassVar[bool] = False         # X1 pushes full state; P1/A1 push deltas
    pushall_min_interval: ClassVar[float] = 300  # P1P lags if asked more often than every 5 min
    has_chamber_sensor: ClassVar[bool] = False
    has_aux_fan: ClassVar[bool] = True
    has_chamber_fan: ClassVar[bool] = True
    ssdp_model_codes: ClassVar[tuple[str, ...]] = ()   # DevModel.bambu.com values

    mqtt_port: ClassVar[int] = 8883
    ftps_port: ClassVar[int] = 990

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._state: dict = {}
        self._version: Optional[dict] = None
        self._serial: Optional[str] = self.config.serial
        self._thumb_key: Optional[str] = None        # job key the current thumbnail belongs to
        self._thumb_url: Optional[str] = None
        self._thumb_source: Optional[str] = None
        self._thumb_task: Optional[asyncio.Task] = None
        self._thumb_retry_at: float = 0.0
        self._thumb_done: set[str] = set()
        self._via_cloud = False
        self._local_down_since: Optional[float] = None
        self._link: Optional[str] = None
        self._conn: Optional[MqttConnection] = None   # the connection _pump is reading (for control commands)
        self._replies: dict[str, asyncio.Future] = {}  # control sequence_id -> the printer's answer
        self._ctl_seq = 0
        self._dev_report: Optional[str] = None         # Developer Mode as the report says: "on" / "off" / None
        # ... as a command showed (wins: the report's flag can be wrong). Saved in the printer's settings, so it
        # survives reconnects and restarts (A1 / P1 often never report it, and their connection drops often)
        saved = (self.config.settings or {}).get("dev_mode")
        self._dev_learned: Optional[str] = saved if saved in ("on", "off") else None
        self.learned_dev_mode: Optional[str] = None    # a new answer for the manager to save
        self._upload: Optional[dict] = None            # file being sent to the printer: {name, sent, total}

    # ---------------------------------------------------------------- session
    # Connection (Details): "auto" (default) = the printer's own MQTT on the LAN; if that fails for
    # CLOUD_AFTER_S and the printer is on the linked Bambu account (and the account says it's online), read
    # the same reports through Bambu's cloud MQTT, and look for it on the LAN again every LOCAL_RETRY_S.
    # "local" / "cloud" pin one path. Read-only either way: only pushall + get_version are ever published.
    CLOUD_AFTER_S: ClassVar[float] = 120
    LOCAL_RETRY_S: ClassVar[float] = 600

    def _conn_mode(self) -> str:
        m = str(self.setting("connection", "auto") or "auto")
        return m if m in ("auto", "local", "cloud") else "auto"

    async def _session(self) -> None:
        mode = self._conn_mode()
        if mode == "local":
            self._via_cloud = False
            await self._local_session()
            return
        if mode == "cloud":
            self._via_cloud = True
            await self._cloud_session(check_local=False)
            return
        while True:                                          # auto
            if not self._via_cloud:
                try:
                    await self._local_session()
                    return
                except PrinterUnreachable:
                    now = time.monotonic()
                    self._local_down_since = self._local_down_since or now
                    if now - self._local_down_since < self.CLOUD_AFTER_S:
                        raise
                    why = await asyncio.to_thread(self._cloud_unavailable)
                    if why:
                        log.info("printer %s: not on the LAN and no cloud fallback (%s)", self.config.id, why)
                        raise
                    log.info("printer %s: not on the LAN for %.0f s - switching to the Bambu cloud",
                             self.config.id, now - self._local_down_since)
                    self._via_cloud = True
            try:
                back = await self._cloud_session(check_local=True)
            except DriverError:
                self._via_cloud = False                      # next round: LAN first again
                raise
            if not back:
                self._via_cloud = False
                return
            log.info("printer %s: back on the LAN - switching to local", self.config.id)
            self._via_cloud, self._local_down_since = False, None

    def _account_access_code(self, rejected: str) -> Optional[str]:
        """The printer's current LAN access code from the linked Bambu account, if it differs from the rejected one."""
        acct = bambu_cloud.get_account()
        if not acct or acct.state != "linked" or not self._serial:
            return None
        now = time.monotonic()
        if now - getattr(self, "_code_checked_at", -1e9) < 300:     # ask the account at most every 5 minutes
            return None
        self._code_checked_at = now
        # Only hand the account's code to the printer this really is: the certificate it showed while it worked
        # at this address. Otherwise anyone could change the address to their own machine, answer "wrong code",
        # and receive the real one (security review 2026-11-17). Not remembered yet: the code has to be typed.
        pinned = self.setting("cert_sha256")
        der = peer_cert(self.config.host, int(self.setting("mqtt_port", self.mqtt_port)))
        if not pinned or cert_fingerprint(der) != pinned or common_name(der or b"") != self._serial:
            log.info("printer %s: not using the Bambu account's access code - this address isn't confirmed as the "
                     "printer; enter the code in Details", self.config.id)
            return None
        dev = acct.device(self._serial, fresh=True)
        code = str((dev or {}).get("dev_access_code") or "").strip()
        return code if code and code != rejected else None

    def _cloud_unavailable(self) -> Optional[str]:
        """None if the cloud path can be used now, else why not (blocking)."""
        acct = bambu_cloud.get_account()
        if not acct or acct.state != "linked":
            return "no linked Bambu account"
        if not self._serial:
            return "serial unknown"
        dev = acct.device(self._serial)
        if dev is None:
            return "not on the linked Bambu account"
        if dev.get("online") is False:
            return "the Bambu account says it is offline"
        return None

    async def _local_session(self) -> None:
        code = self.secret("access_code")
        if not code:
            raise AuthFailed("no LAN access code set")
        host = self.config.host
        port = int(self.setting("mqtt_port", self.mqtt_port))
        if not self._serial:
            self._serial = await asyncio.to_thread(peer_common_name, host, port)
            if not self._serial:
                raise DriverError("could not read the serial from the printer certificate - enter it manually")
            self.learned_serial = self._serial
        conn = MqttConnection(host, port, "bblp", code)
        try:
            await conn.connect()
        except AuthFailed:
            # The LAN access code changes when the printer is set up again (new Wi-Fi, re-added in Bambu Handy).
            # The linked Bambu account knows the current one: take it, and keep it if the printer accepts it.
            fresh = await asyncio.to_thread(self._account_access_code, code)
            if not fresh:
                raise
            log.info("printer %s: access code rejected - trying the current one from the Bambu account", self.config.id)
            conn = MqttConnection(host, port, "bblp", fresh)
            await conn.connect()                             # AuthFailed again: the account's code is wrong too
            self.learned_access_code = fresh                 # the manager saves it
            log.info("printer %s: access code updated from the Bambu account", self.config.id)
        self._local_down_since = None
        self._link = "local"
        if self._dev_learned == "off":                   # may have been switched on since: ask again
            self._learn_dev(None)
        try:
            await self._pump(conn)
        finally:
            await conn.close()

    async def _cloud_session(self, check_local: bool) -> bool:
        """Read through Bambu's cloud. Returns True when the printer answers on the LAN again (auto only)."""
        acct = bambu_cloud.get_account()
        if not acct or acct.state != "linked":
            raise AuthFailed("cloud connection needs a linked Bambu account (Settings -> Bambu account)")
        if not self._serial:
            raise DriverError("serial number unknown - enter it in Details to use the cloud connection")
        try:
            host, port, user, token = await asyncio.to_thread(acct.mqtt_login)
        except bambu_cloud.TokenExpired:
            raise AuthFailed("Bambu account needs to be linked again (Settings -> Bambu account)") from None
        except bambu_cloud.CloudError as e:
            raise PrinterUnreachable(f"Bambu cloud: {e}") from None
        ctx = None if acct.mqtt_host_override else ssl.create_default_context()   # cloud: real certificate
        conn = MqttConnection(host, port, user, token, ssl_context=ctx)
        try:
            await conn.connect()
        except AuthFailed as e:
            acct._rejected(e)                     # the whole app shows "sign in again" (and remembers it)
            raise AuthFailed("Bambu cloud refused the account login - link the account again") from None
        self._link = "cloud"
        try:
            return await self._pump(conn, check_local=check_local)
        finally:
            await conn.close()

    def _lan_answers(self) -> bool:
        try:
            with socket.create_connection((self.config.host, int(self.setting("mqtt_port", self.mqtt_port))), 3):
                return True
        except OSError:
            return False

    async def _pump(self, conn: MqttConnection, check_local: bool = False) -> bool:
        """Subscribe, ask for a full report, then process reports until the connection drops.
        With check_local (cloud path in auto mode): returns True once the printer answers on the LAN."""
        conn.subscribe(f"device/{self._serial}/report")
        self._conn = conn
        try:
            return await self._pump_loop(conn, check_local)
        finally:
            self._conn = None
            for f in self._replies.values():
                if not f.done():
                    f.set_result(None)

    async def _pump_loop(self, conn: MqttConnection, check_local: bool) -> bool:
        conn.publish(f"device/{self._serial}/request", PUSHALL)
        conn.publish(f"device/{self._serial}/request", GET_VERSION)
        last_pushall = last_lan_check = time.monotonic()
        idle_timeout = 90.0 if self.full_reports else self.pushall_min_interval + 90.0
        async for _topic, payload in conn.messages(idle_timeout):
            try:
                data = json.loads(payload)
            except (ValueError, UnicodeDecodeError):
                continue
            reply = next((data[k] for k in ("print", "system") if isinstance(data.get(k), dict)
                          and data[k].get("command") in REPLY_CMDS), None)
            if reply is not None:
                self._control_reply(reply)                # an answer to a button, not a status report
                continue
            if isinstance(data.get("print"), dict):
                self._dev_report = ctl.dev_mode_from_report(data["print"], self._dev_report)
            if isinstance(data.get("print"), dict):
                if parse.merge_report(self._state, data["print"]):
                    self._thumb_url = None
            if isinstance(data.get("info"), dict) and data["info"].get("command") == "get_version":
                self._version = data["info"]
            await self._publish_state()
            self._maybe_fetch_thumbnail()
            if not self.full_reports and time.monotonic() - last_pushall > self.pushall_min_interval:
                conn.publish(f"device/{self._serial}/request", PUSHALL)
                last_pushall = time.monotonic()
            if check_local and time.monotonic() - last_lan_check > self.LOCAL_RETRY_S:
                last_lan_check = time.monotonic()
                if await asyncio.to_thread(self._lan_answers):
                    return True
        return False

    # ---------------------------------------------------------------- control
    # Pause / resume / stop, and the control panel (light, speed, temps, fans, AMS slots, start a print).
    # Developer Mode is read from the report (print.fun / flag3, see control.py); a refused command also says so.
    can_control = True
    can_panel = True
    CONTROL_WAIT_S: ClassVar[float] = 6.0

    def _learn_dev(self, value: Optional[str]) -> None:
        if value != self._dev_learned:
            self._dev_learned = value
            self.learned_dev_mode = value or "unknown"   # the manager saves it (unknown = forget)

    @property
    def _dev_mode(self) -> Optional[str]:
        return self._dev_learned or self._dev_report

    def control_blocked(self) -> Optional[str]:
        if self.status.connection != ConnState.ONLINE or self._conn is None:
            return "Not connected to the printer right now."
        if self._link == "cloud":
            return "Reached through the Bambu cloud right now. Controls only work on the home network. " + DEV_MODE_HELP
        if self._dev_mode == "off":
            return ("The printer reports Developer Mode off. " + DEV_MODE_HELP +
                    " If it's already on, use Check Developer Mode.")
        return None

    def panel_blocked(self) -> Optional[str]:
        """The panel only shows once the printer itself reports Developer Mode on (or a command went through)."""
        why = self.control_blocked()
        if why:
            return why
        if self._dev_mode != "on":
            return ("This printer hasn't said whether Developer Mode is on. Use Check Developer Mode in Details, "
                    "or press Pause once while it prints.")
        return None

    def _control_reply(self, msg: dict) -> None:
        seq = str(msg.get("sequence_id") or "")
        fut = self._replies.get(seq)
        if fut is None:                                  # some firmware may not echo our id: match by command
            fut = next((f for k, f in self._replies.items() if k.endswith(":" + str(msg.get("command")))), None)
        if fut is not None and not fut.done():
            fut.set_result(msg)

    async def _send(self, payload: dict, wait: float = 0.0) -> Optional[dict]:
        """Publish one command with our own sequence_id; wait for its answer when wait > 0.
        Raises ControlRefused when the printer answers with a failure."""
        conn = self._conn
        if conn is None:
            raise ControlRefused("Not connected to the printer right now.")
        top = next(iter(payload))
        body = dict(payload[top])
        self._ctl_seq += 1
        seq = str(20000 + self._ctl_seq)
        body["sequence_id"] = seq
        key = f"{seq}:{body.get('command')}"
        fut = asyncio.get_running_loop().create_future()
        self._replies[key] = self._replies[seq] = fut
        try:
            conn.publish(f"device/{self._serial}/request", json.dumps({top: body}))
            reply = None
            if wait:
                try:
                    reply = await asyncio.wait_for(asyncio.shield(fut), wait)
                except asyncio.TimeoutError:
                    reply = None
        finally:
            self._replies.pop(key, None)
            self._replies.pop(seq, None)
        if reply is None:
            return None
        result = str(reply.get("result") or "").lower()
        if result in ("", "success", "ok"):
            self._learn_dev("on")                        # it took a command from us: Developer Mode is on
            return reply
        why = str(reply.get("reason") or reply.get("result") or "no reason given")
        if "verify" in why.lower() or "sign" in why.lower():
            self._learn_dev("off")
        await self._publish_state()
        raise ControlRefused(f"The printer refused it ({why}). " + DEV_MODE_HELP)

    async def _control(self, action: str) -> str:
        reply = await self._send({"print": {"command": action, "param": ""}}, wait=self.CONTROL_WAIT_S)
        if reply is None:
            return ("Sent, but the printer didn't answer. Watch its status; if nothing changes, check Developer "
                    "Mode. " + DEV_MODE_HELP)
        return "Sent. The printer confirmed."

    async def check_dev_mode(self) -> str:
        """On demand (Details): re-send the external spool's own settings unchanged - a harmless command that only
        Developer Mode accepts (the same check Bambuddy uses on A1 / P1 printers that don't report it)."""
        why = self.control_blocked()
        if why and self._dev_mode != "off":
            raise ControlRefused(why)
        t = self._state.get("vt_tray") if isinstance(self._state.get("vt_tray"), dict) else {}
        body = {"command": "ams_filament_setting", "ams_id": ctl.EXTERNAL_AMS, "tray_id": ctl.EXTERNAL_TRAY,
                "tray_info_idx": t.get("tray_info_idx") or "", "tray_color": t.get("tray_color") or "",
                "nozzle_temp_min": int(t.get("nozzle_temp_min") or 0), "nozzle_temp_max": int(t.get("nozzle_temp_max") or 0),
                "tray_type": t.get("tray_type") or ""}
        try:
            reply = await self._send({"print": body}, wait=self.CONTROL_WAIT_S)
        except ControlRefused:
            return "Developer Mode is off: the printer refused a command. " + DEV_MODE_HELP
        await self._publish_state()
        if reply is None:
            return "The printer didn't answer, so it's still not known. Try again, or press Pause once while it prints."
        return "Developer Mode is on. The control panel is available."

    # ---- panel
    def panel_info(self) -> dict:
        s = self._state
        light = next((l.get("mode") for l in (s.get("lights_report") or []) if isinstance(l, dict)
                      and l.get("node") == "chamber_light"), None)
        slots = []
        for u in self.status.filament:
            for sl in u.slots:
                if u.id == "external":
                    if sl.index:
                        continue                         # second external spool (H2D): not handled yet
                    ams_id, tray_id = ctl.EXTERNAL_AMS, ctl.EXTERNAL_TRAY
                elif u.id.startswith("ams") and u.id[3:].isdigit():
                    ams_id, tray_id = int(u.id[3:]), sl.index
                else:
                    continue
                slots.append({"unit": u.kind if u.id != "external" else "External", "ams_id": ams_id,
                              "tray_id": tray_id, "tray": ctl.global_tray(ams_id, tray_id),
                              "label": "Ext" if u.id == "external" else f"{chr(65 + ams_id)}{tray_id + 1}",
                              "material": sl.material, "color": sl.color_hex, "present": sl.present})
        fans = [{"key": f.key, "label": f.label, "percent": f.percent} for f in self.status.fans
                if f.key in ctl.FANS and (f.key == "part" or getattr(self, f"has_{f.key}_fan", True))]
        temps = {t.key: t.target for t in self.status.temps}
        return {"family": "bambu", "light": light, "speed": int(s["spd_lvl"]) if str(s.get("spd_lvl", "")).isdigit() else None,
                "speeds": ctl.SPEEDS, "heaters": [{"key": "nozzle", "label": "Nozzle", "target": temps.get("nozzle")},
                                                  {"key": "bed", "label": "Bed", "target": temps.get("bed")}],
                "fans": fans, "slots": slots, "materials": list(ctl.MATERIALS), "upload": self._upload,
                "start": True, "upload_types": [".3mf"]}

    async def panel_do(self, action: str, a: dict) -> str:
        try:
            if action == "light":
                p = ctl.p_light(bool(a.get("on")))
            elif action == "speed":
                p = ctl.p_speed(int(a.get("level")))
            elif action == "temp":
                p = ctl.p_temp(str(a.get("heater")), int(a.get("target")))
            elif action == "fan":
                p = ctl.p_fan(str(a.get("fan")), int(a.get("percent")))
            elif action == "slot":
                p = ctl.p_slot(int(a.get("ams_id")), int(a.get("tray_id")), str(a.get("material") or ""),
                               str(a.get("color") or ""), a.get("temp_min"), a.get("temp_max"))
            else:
                raise ControlRefused(f"unknown action {action!r}")
        except (TypeError, ValueError) as e:
            raise ControlRefused(str(e)) from None
        reply = await self._send(p, wait=self.CONTROL_WAIT_S)
        return "Done." if reply is not None else "Sent. The printer didn't answer; watch its status."

    # ---- files on the printer
    def _ftp(self):
        return ftps.connect(self.config.host, "bblp", self.secret("access_code") or "",
                            int(self.setting("ftps_port", self.ftps_port)))

    def _list_files_blocking(self) -> list[dict]:
        ftp = self._ftp()
        try:
            out = []
            for folder in ("/", "/cache"):
                for n in ftps.list_names(ftp, folder):
                    if ctl.PRINTABLE.search(n):
                        out.append({"path": (folder.rstrip("/") + "/" + n).lstrip("/"), "name": n,
                                    "folder": "SD card" if folder == "/" else "Cache"})
            return sorted(out, key=lambda f: (f["folder"] != "SD card", f["name"].lower()))
        finally:
            try:
                ftp.quit()
            except Exception:  # noqa: BLE001
                pass

    async def printer_files(self) -> list[dict]:
        if self.panel_blocked():
            raise ControlRefused(self.panel_blocked())
        async with _slots():
            try:
                return await asyncio.to_thread(self._list_files_blocking)
            except Exception as e:  # noqa: BLE001 - FTPS refused / no SD card
                raise ControlRefused(f"Couldn't read the printer's files ({e}). Is there an SD card in it?") from None

    def _plates_blocking(self, path: str) -> list[dict]:
        ftp = self._ftp()
        try:
            z = ftps.ZipOnFtp(ftp, "/" + path.lstrip("/"), allow_ranged=self.setting("ranged_ftp", True))
            names = z.names()
            si = z.read("Metadata/slice_info.config") if "Metadata/slice_info.config" in names else None
            return ctl.read_plates(names, si)
        finally:
            try:
                ftp.quit()
            except Exception:  # noqa: BLE001
                pass

    async def file_plates(self, path: str) -> list[dict]:
        async with _slots():
            try:
                plates = await asyncio.to_thread(self._plates_blocking, path)
            except Exception as e:  # noqa: BLE001
                raise ControlRefused(f"Couldn't read that file on the printer ({e}).") from None
        if not plates:
            raise ControlRefused("That file isn't sliced (no plate G-code inside). Slice it and send or upload it again.")
        return plates

    async def start_file(self, path: str, plate: int, mapping: list[int], bed_leveling: bool = True) -> str:
        if self.panel_blocked():
            raise ControlRefused(self.panel_blocked())
        if PQ_ACTIVE_STATES & {self.status.state}:
            raise ControlRefused("The printer is busy with a print.")
        reply = await self._send(ctl.p_start(path, plate, mapping, bed_leveling=bed_leveling), wait=10)
        return "Started." if reply is not None else "Sent. Watch the printer: it should start in a moment."

    async def upload_file(self, data: bytes, name: str) -> str:
        """Send a sliced 3MF from the NAS to the printer's SD card (root). Returns the path on the printer."""
        if self.panel_blocked():
            raise ControlRefused(self.panel_blocked())
        if not ctl.PRINTABLE.search(name):
            raise ControlRefused("Only sliced .3mf files can be sent to a Bambu printer.")
        safe = name.replace("/", "_").replace("\\", "_")
        self._upload = {"name": safe, "sent": 0, "total": len(data)}

        def run():
            ftp = self._ftp()
            try:
                ftps.upload(ftp, "/" + safe, data, progress=lambda n: self._upload and self._upload.update(sent=n))
            finally:
                try:
                    ftp.quit()
                except Exception:  # noqa: BLE001
                    pass
        try:
            async with _slots():
                await asyncio.to_thread(run)
        except Exception as e:  # noqa: BLE001
            raise ControlRefused(f"Couldn't copy it to the printer ({e}). Is there an SD card with free space?") from None
        finally:
            self._upload = None
        return safe

    async def _publish_state(self) -> None:
        if not self._state.get("gcode_state") and not self._state.get("nozzle_temper"):
            return                                   # wait for the first full report
        st = parse.to_status(self.config.id, self._state, self._version,
                             has_chamber_sensor=self.has_chamber_sensor, has_aux_fan=self.has_aux_fan,
                             has_chamber_fan=self.has_chamber_fan, model=self.error_model)
        st.connection, st.connection_detail = ConnState.ONLINE, None
        st.link = self._link
        st.dev_mode = self._dev_mode
        seq = str(self._state.get("sequence_id") or "")
        st.report_seq = int(seq) if seq.isdigit() else None
        if self._thumb_url and self._thumb_key == self._job_key():
            st.job.thumbnail_url = self._thumb_url
            st.job.thumbnail_source = self._thumb_source
        await self._publish(st)

    # ---------------------------------------------------------------- thumbnails
    def _job_key(self) -> Optional[str]:
        s = self._state
        parts = [str(s.get(k) or "") for k in ("task_id", "subtask_name", "gcode_file", "plate_idx")]
        return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16] if any(parts[:3]) else None

    def _maybe_fetch_thumbnail(self) -> None:
        if self.setting("thumbnails", True) is False:
            return
        state = self.status.state
        key = self._job_key()
        if key is None or state in (JobState.IDLE, JobState.UNKNOWN):
            return
        if state == JobState.PREPARING and str(self._state.get("gcode_file_prepare_percent", "100")) != "100":
            return                                   # file still downloading to the printer
        if key in self._thumb_done or time.monotonic() < self._thumb_retry_at:
            return
        if self._thumb_task and not self._thumb_task.done():
            return
        self._thumb_task = asyncio.create_task(self._fetch_thumbnail(key))

    cloud_retry_s: ClassVar[float] = 30        # cloud task can lag the job start a little
    cloud_tries: ClassVar[int] = 4

    async def _fetch_thumbnail(self, key: str) -> None:
        s = self._state
        acct = bambu_cloud.get_account()
        if acct and acct.state == "linked" and s.get("print_type") == "cloud":
            for n in range(1, self.cloud_tries + 1):
                data, how = await asyncio.to_thread(acct.cover_for, self._serial, s.get("task_id"),
                                                    s.get("subtask_name"))
                if data:
                    await self._store_thumbnail(key, data, how, "cloud")
                    return
                log.info("printer %s: cloud cover not available (%s), try %d/%d", self.config.id, how, n,
                         self.cloud_tries)
                if acct.state != "linked" or n == self.cloud_tries:
                    break
                await asyncio.sleep(self.cloud_retry_s)
                if key != self._job_key():
                    return                                 # job changed while waiting
            log.info("printer %s: falling back to the file on the printer (best effort)", self.config.id)
        if self._link == "cloud":                          # not on the LAN: the printer's files can't be read
            self._thumb_retry_at = time.monotonic() + 600
            return
        async with _slots():
            try:
                data, how = await asyncio.to_thread(
                    thumbnails.fetch_thumbnail, self.config.host, self.secret("access_code") or "",
                    s.get("gcode_file"), s.get("subtask_name"), self.status.job.plate,
                    s.get("print_type") == "cloud", self.setting("ranged_ftp", True),
                    int(self.setting("ftps_port", self.ftps_port)))
            except Exception as e:  # noqa: BLE001 - network hiccup: try again in 2 minutes
                log.info("printer %s: thumbnail fetch failed: %s", self.config.id, e)
                self._thumb_retry_at = time.monotonic() + 120
                return
        await self._store_thumbnail(key, data, how, "printer")

    async def _store_thumbnail(self, key: str, data: Optional[bytes], how: str, source: str) -> None:
        self._thumb_done.add(key)
        log.info("printer %s: thumbnail %s", self.config.id, how)
        if data and key == self._job_key():
            config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
            (config.THUMB_DIR / f"{self.config.id}.png").write_bytes(data)   # may be PNG/JPEG/WebP
            self._thumb_key, self._thumb_source = key, source
            self._thumb_url = f"/api/printers/{self.config.id}/thumbnail?k={key}"
            await self._publish_state()


@register
class BambuX1C(BambuPrinter):
    driver_key = "bambu.x1c"
    error_model = "X1C"
    account_hours_unit_s = 1     # account total_print_time in seconds (verified 2026-10-30: 8,345 h on screen)
    model_name = "X1 Carbon"
    full_reports = True
    pushall_min_interval = 60
    has_chamber_sensor = True        # fw 01.12: device.ctc.info.temp (chamber_temper removed)
    ssdp_model_codes = ("BL-P001",)  # verified on a real X1C


@register
class BambuP1P(BambuPrinter):
    driver_key = "bambu.p1p"
    error_model = "P1P"
    account_hours_unit_s = 60    # minutes (verified 2026-10-30: P1 718,664 = 11,978 h on screen)
    model_name = "P1P"
    ssdp_model_codes = ("C11",)      # verified on P1 / P2


@register
class BambuA1(BambuPrinter):
    driver_key = "bambu.a1"
    error_model = "A1"
    account_hours_unit_s = 60    # minutes (verified 2026-10-30: A1 368,263 = 6,137 h on screen)
    model_name = "A1"
    has_aux_fan = False
    has_chamber_fan = False
    ssdp_model_codes = ("N2S",)      # verified on A1-A


@register
class BambuA1Mini(BambuPrinter):
    driver_key = "bambu.a1mini"
    error_model = "A1MINI"
    account_hours_unit_s = 60    # minutes (A1 family; 250,001 = 4,167 h - screen not checked)
    model_name = "A1 Mini"
    has_aux_fan = False
    has_chamber_fan = False
    ssdp_model_codes = ("N1",)       # verified on Mini-Demo
