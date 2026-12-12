"""Anycubic Kobra printers on stock firmware (Kobra OS): the printer's own LAN Mode.

LAN Mode (printer: Settings > Network > LAN Mode, then restart it) runs an MQTT broker on the printer. There is no
access code: the printer hands its broker login to anyone on the network who asks (GET :18910/info, then a signed
request to its control URL; the reply is AES-encrypted with half of the /info token). The login changes when the
printer restarts, so it's only kept in memory, never saved. The broker is MQTT 3.1.1 over TLS on 9883 with a
self-signed certificate. Locally the printer answers questions rather than streaming, so we ask every 15 s.

Protocol facts: the anycubic-lan project (github.com/Nino6689/anycubic-lan, docs/PROTOCOL.md, MIT), captured on a
Kobra S1 on firmware 2.7.2.7. Not yet checked on a real printer by this project.

With Rinkhals (community firmware that adds Moonraker), use Anycubic > "Kobra with Rinkhals" instead: that's the
Klipper driver (see klipper/__init__.py).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import secrets
import string
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from typing import ClassVar, Optional

from ...errors import AuthFailed, ControlRefused, DriverError, PrinterUnreachable
from ...models import ConnState, JobState
from ...transports.mqtt import MqttConnection
from ..base import FieldSpec, PrinterBase
from ..registry import register
from . import parse

log = logging.getLogger(__name__)

INFO_PORT = 18910
BROKER_PORT = 9883
TOPIC = "anycubic/anycubicCloud/v1"
QUERY_EVERY_S = 15.0
QUERIES = (("info", "query"), ("tempature", "query"), ("fan", "query"), ("light", "query"),
           ("multiColorBox", "getInfo"), ("print", "query"), ("peripherie", "query"))
LAN_OFF = ("LAN Mode is off on the printer: turn it on (Settings > Network > LAN Mode), then restart the printer. "
           "While LAN Mode is on, the Anycubic app and cloud can't reach it.")
LIGHT_TYPE = 2                 # the S1's controllable light (protocol notes)


class LanModeOff(AuthFailed):
    """The printer answered, but LAN Mode is off (it won't hand out a login)."""


@dataclass
class Discovery:
    ctrl_type: Optional[str]
    token: Optional[str]
    ctrl_url: Optional[str]
    model_id: Optional[str]
    model_name: Optional[str]
    serial: Optional[str]
    name: Optional[str]


@dataclass
class Broker:
    host: str
    port: int
    username: str
    password: str
    device_id: str
    model_id: str


# ---------------------------------------------------------------------- handshake (blocking: run in a thread)
def _http(url: str, method: str = "GET", timeout: float = 10) -> dict:
    req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:            # noqa: S310 - printer on the LAN
        body = r.read(256 * 1024)
    try:
        d = json.loads(body.decode("utf-8", "replace"))   # served without a JSON content type: don't insist on one
    except ValueError:
        raise DriverError("the printer's answer wasn't JSON") from None
    if not isinstance(d, dict):
        raise DriverError("the printer's answer wasn't a JSON object")
    return d


def discover(host: str, timeout: float = 10, port: int = INFO_PORT) -> Discovery:
    """GET :18910/info. Raises PrinterUnreachable when nothing answers there."""
    try:
        d = _http(f"http://{host}:{port}/info", timeout=timeout)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise PrinterUnreachable(f"no answer on port {port} ({getattr(e, 'reason', e)})") from None
    mid = d.get("modelId")
    return Discovery(ctrl_type=d.get("ctrlType") if isinstance(d.get("ctrlType"), str) else None,
                     token=d.get("token") if isinstance(d.get("token"), str) else None,
                     ctrl_url=d.get("ctrlInfoUrl") if isinstance(d.get("ctrlInfoUrl"), str) else None,
                     model_id=str(mid) if mid is not None else None,
                     model_name=d.get("modelName") if isinstance(d.get("modelName"), str) else None,
                     serial=d.get("cn") if isinstance(d.get("cn"), str) else None,
                     name=d.get("deviceName") if isinstance(d.get("deviceName"), str) else None)


def sign(signing_key: str, ts: int, nonce: str) -> str:
    keyed = hashlib.md5(signing_key.encode()).hexdigest()                       # noqa: S324 - printer's choice
    return hashlib.md5(f"{keyed}{ts}{nonce}".encode()).hexdigest()              # noqa: S324


def decrypt(info_b64: str, aes_key: str, iv_source: str) -> dict:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    iv = iv_source.encode()[:16].ljust(16, b"\0")
    try:
        dec = Cipher(algorithms.AES(aes_key.encode()), modes.CBC(iv)).decryptor()
        raw = dec.update(base64.b64decode(info_b64)) + dec.finalize()
        unpad = padding.PKCS7(128).unpadder()
        d = json.loads((unpad.update(raw) + unpad.finalize()).decode("utf-8"))
    except (ValueError, TypeError) as e:
        raise DriverError(f"couldn't read the printer's login ({type(e).__name__})") from None
    if not isinstance(d, dict):
        raise DriverError("couldn't read the printer's login")
    return d


def handshake(host: str, timeout: float = 10, port: int = INFO_PORT) -> Broker:
    """The printer's broker login, fresh. Raises LanModeOff / PrinterUnreachable / DriverError."""
    d = discover(host, timeout, port)
    if d.ctrl_type == "cloud":
        raise LanModeOff(LAN_OFF)
    if not (d.token and len(d.token) >= 32 and d.ctrl_url and d.model_id):
        raise DriverError("this Anycubic printer doesn't offer LAN Mode (older model or firmware)")
    ts = int(time.time() * 1000)
    nonce = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(6))
    did = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(32))
    q = urllib.parse.urlencode({"ts": ts, "nonce": nonce, "sign": sign(d.token[:16], ts, nonce), "did": did})
    try:
        r = _http(f"{d.ctrl_url}?{q}", "POST", timeout)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise PrinterUnreachable(f"the printer's control address didn't answer ({getattr(e, 'reason', e)})") from None
    if r.get("code") != 200:
        raise AuthFailed(f"the printer refused the login request ({r.get('code')}: {r.get('message') or r.get('msg')})")
    data = r.get("data") if isinstance(r.get("data"), dict) else {}
    if not isinstance(data.get("info"), str) or not isinstance(data.get("token"), str):
        raise DriverError("the printer's login answer was incomplete")
    creds = decrypt(data["info"], d.token[16:32], data["token"])
    if not all(isinstance(creds.get(k), str) and creds[k] for k in ("broker", "username", "password", "deviceId")):
        raise DriverError("the printer's login was incomplete")
    u = urllib.parse.urlsplit(creds["broker"])
    return Broker(host=u.hostname or host, port=u.port or BROKER_PORT, username=creds["username"],
                  password=creds["password"], device_id=creds["deviceId"], model_id=d.model_id)


def detect(host: str, timeout: float = 4, info_port: int = INFO_PORT, moonraker_ports=(7125, 80)) -> dict:
    """What's on this address: Rinkhals (Moonraker), stock LAN Mode on/off, or nothing Anycubic.
    Read-only; used by Add printer and the network search."""
    out: dict = {"host": host, "rinkhals": False, "lan_mode": None, "model": None, "model_id": None,
                 "serial": None, "name": None, "driver": None, "note": None}
    for port in moonraker_ports:
        try:
            info = _http(f"http://{host}:{port}/server/info", timeout=timeout).get("result") or {}
            if "moonraker_version" in info or "klippy_state" in info:
                out["rinkhals"] = True
                out["moonraker_port"] = port
                break
        except (DriverError, urllib.error.URLError, OSError, TimeoutError, AttributeError):
            continue
    try:
        d = discover(host, timeout, info_port)
        out.update(lan_mode=d.ctrl_type == "lan" if d.ctrl_type in ("lan", "cloud") else None,
                   model_id=d.model_id, model=parse.model_name(d.model_id) if d.model_id else d.model_name,
                   serial=d.serial, name=d.name)
    except DriverError:
        pass
    if out["rinkhals"]:
        out["driver"], out["note"] = "anycubic.rinkhals", "Rinkhals (Moonraker) found"
    elif out["lan_mode"]:
        out["driver"] = MODEL_DRIVERS.get(out["model_id"] or "", "anycubic.other_kobra")
        out["note"] = "LAN Mode on"
    elif out["lan_mode"] is False:
        out["driver"] = MODEL_DRIVERS.get(out["model_id"] or "", "anycubic.other_kobra")
        out["note"] = LAN_OFF
    return out


# ---------------------------------------------------------------------- the printer
class AnycubicPrinter(PrinterBase):
    family = "anycubic"
    maker = "Anycubic"
    mode = "live"
    abstract = True
    can_control = True
    fields = [FieldSpec(key="host", label="IP address",
                        help="Turn on LAN Mode on the printer first: Settings > Network > LAN Mode, then restart it")]
    model_ids: ClassVar[tuple[str, ...]] = ()
    CONTROL_WAIT_S: ClassVar[float] = 8.0

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._state = parse.State()
        self._conn: Optional[MqttConnection] = None
        self._broker: Optional[Broker] = None
        self._replies: dict[str, asyncio.Future] = {}
        _LIVE[self.config.id] = self

    @property
    def _info_port(self) -> int:
        return int(self.setting("info_port") or INFO_PORT)

    # ------------------------------------------------------------------ session
    @property
    def _cloud(self) -> bool:
        return self.setting("connection") == "cloud"

    async def _session(self) -> None:
        if self._cloud:
            return await self._cloud_session()
        if not self.config.host:
            raise DriverError("the printer's IP address isn't set")
        try:
            b = await asyncio.to_thread(handshake, self.config.host, 10, self._info_port)
        except LanModeOff as e:
            # Rinkhals installed? Say so: the Klipper driver is the better fit then.
            det = await asyncio.to_thread(detect, self.config.host, 3, self._info_port)
            if det.get("rinkhals"):
                raise LanModeOff(str(e) + " This printer runs Rinkhals: add it as Anycubic > Kobra with Rinkhals "
                                 "instead (no LAN Mode needed).") from None
            raise
        self._broker = b
        if b.model_id and self.model_ids and b.model_id not in self.model_ids:
            log.info("printer %s: reports model %s (%s)", self.config.id, b.model_id, parse.model_name(b.model_id))
        conn = MqttConnection(b.host, b.port, b.username, b.password, keepalive=60,
                              client_id="pf-" + secrets.token_hex(6))
        try:
            await conn.connect()
        except AuthFailed:
            raise AuthFailed("the printer refused its own login (it may have just restarted) - retrying") from None
        self._conn = conn
        self._state = parse.State()
        try:
            conn.subscribe(f"{TOPIC}/printer/public/{b.model_id}/{b.device_id}/#")
            asker = asyncio.create_task(self._ask_loop())
            try:
                await self._pump(conn)
            finally:
                asker.cancel()
        finally:
            self._conn = None
            for f in self._replies.values():
                if not f.done():
                    f.set_result(None)
            self._replies.clear()
            await conn.close()

    def _topic(self, kind: str) -> str:
        b = self._broker
        return f"{TOPIC}/web/printer/{b.model_id}/{b.device_id}/{kind}"

    def _publish_msg(self, kind: str, action: str, data=None, msgid: Optional[str] = None) -> str:
        msgid = msgid or str(uuid.uuid4())
        if self._conn is None or self._broker is None:
            raise ControlRefused("Not connected to the printer right now.")
        self._conn.publish(self._topic(kind), json.dumps({"type": kind, "action": action,
                                                          "timestamp": int(time.time() * 1000), "msgid": msgid,
                                                          "data": {} if data is None else data}))
        return msgid

    async def _ask_loop(self) -> None:
        while True:
            for kind, action in QUERIES:
                try:
                    self._publish_msg(kind, action)
                except ControlRefused:
                    return
            await asyncio.sleep(QUERY_EVERY_S)

    async def _pump(self, conn: MqttConnection) -> None:
        async for topic, payload in conn.messages(QUERY_EVERY_S * 4):
            try:
                msg = json.loads(payload)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(msg, dict):
                continue
            kind = msg.get("type")
            if kind is None:
                parts = topic.split("/")
                kind = parts[-2] if parts[-1] == "report" and len(parts) > 1 else parts[-1]
            if not isinstance(kind, str) or not kind:
                continue                          # bare acknowledgements and empty kinds carry nothing
            fut = self._replies.get(str(msg.get("msgid") or ""))
            if fut is not None and not fut.done():
                fut.set_result(msg)
            if kind == "video":
                continue
            if self._state.merge(msg, kind):
                await self._publish(self._state.status(self.config.id))

    async def _cloud_session(self) -> None:
        """Read-only, through the Anycubic cloud with the person's own Slicer Next credentials (cloud.py)."""
        from . import cloud
        key, mid = self.setting("cloud_key"), str(self.setting("cloud_model") or "")
        if not key or not mid:
            raise DriverError("this printer's Anycubic cloud id is missing - add it again from the cloud list")
        if not cloud.creds().complete:
            raise AuthFailed("Anycubic cloud isn't set up (Add printer > Anycubic > From my Anycubic cloud)")
        q: asyncio.Queue = asyncio.Queue(maxsize=500)

        def listener(topic: str, msg: dict) -> None:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait((topic, msg))
        lk = cloud.link()
        lk.add(key, mid, listener)
        self._state = parse.State()
        await self._set_conn(ConnState.CONNECTING, "waiting for the printer's first report from the Anycubic cloud")
        try:
            while True:
                try:
                    topic, msg = await asyncio.wait_for(q.get(), 25 * 60)
                except asyncio.TimeoutError:
                    raise PrinterUnreachable("no report from the Anycubic cloud for 25 minutes") from None
                if "__error__" in msg:
                    raise msg["__error__"]
                kind = msg.get("type")
                if kind is None:
                    parts = topic.split("/")
                    kind = parts[-2] if parts[-1] == "report" and len(parts) > 1 else parts[-1]
                if isinstance(kind, str) and kind and self._state.merge(msg, kind):
                    st = self._state.status(self.config.id)
                    st.link = "cloud"
                    await self._publish(st)
        finally:
            lk.remove(key)

    # ------------------------------------------------------------------ control
    def control_blocked(self) -> Optional[str]:
        if self._cloud:
            return "Read-only through the Anycubic cloud: PrintFloor can't control it this way."
        if self.status.connection != ConnState.ONLINE or self._conn is None:
            return "Not connected to the printer right now."
        return None

    async def _command(self, kind: str, action: str, data) -> dict:
        msgid = str(uuid.uuid4())
        fut = asyncio.get_running_loop().create_future()
        self._replies[msgid] = fut
        try:
            self._publish_msg(kind, action, data, msgid)
            try:
                reply = await asyncio.wait_for(fut, self.CONTROL_WAIT_S)
            except asyncio.TimeoutError:
                return {}                          # sent; the printer just didn't confirm
        finally:
            self._replies.pop(msgid, None)
        if reply and (reply.get("state") == "failed" or reply.get("code") not in (None, 200)):
            raise ControlRefused(f"The printer refused: {reply.get('msg') or reply.get('code')}")
        return reply or {}

    async def _control(self, action: str) -> str:
        st = self._state
        if action == "pause" and self.status.state not in (JobState.PRINTING, JobState.PREPARING):
            raise ControlRefused("Nothing is printing." if self.status.state != JobState.PAUSED
                                 else "The print is already paused.")
        if action == "stop" and self.status.state not in (JobState.PRINTING, JobState.PAUSED, JobState.PREPARING):
            raise ControlRefused("Nothing is printing.")
        if action == "resume" and self.status.state != JobState.PAUSED:
            raise ControlRefused("The print isn't paused.")
        await self._command("print", action, {"taskid": st.task_id or "-1"})
        return {"pause": "Pausing…", "resume": "Resuming…", "stop": "Stopping…"}[action]

    async def set_light(self, on: bool) -> str:
        await self._command("light", "control", {"type": LIGHT_TYPE, "status": 1 if on else 0,
                                                 "brightness": 100 if on else 0})
        return "Light on" if on else "Light off"

    # ------------------------------------------------------------------ camera
    def camera_url(self) -> Optional[str]:
        """HTTP-FLV stream; asks the printer to start it first (cameras.AnycubicFlv). LAN Mode only."""
        if self._conn is None or self._cloud:
            return None
        try:
            self._publish_msg("video", "startCapture")
        except ControlRefused:
            return None
        return self._state.camera_url or (f"http://{self.config.host}:18088/flv" if self.config.host else None)

    async def stop(self) -> None:
        _LIVE.pop(self.config.id, None)
        await super().stop()


_LIVE: dict[str, AnycubicPrinter] = {}         # printer id -> running driver (the camera asks it to start the stream)


def live_driver(printer_id: str) -> Optional[AnycubicPrinter]:
    return _LIVE.get(printer_id)


@register
class KobraS1(AnycubicPrinter):
    driver_key = "anycubic.kobra_s1"
    model_name = "Kobra S1 (LAN Mode)"
    model_ids = ("20025",)


@register
class KobraS1Max(AnycubicPrinter):
    driver_key = "anycubic.kobra_s1_max"
    model_name = "Kobra S1 Max (LAN Mode)"
    model_ids = ("20029",)


@register
class KobraLan(AnycubicPrinter):
    """Other Kobra OS printers with LAN Mode (Kobra 3 / 3 Max / 3 V2 / X). Same protocol, less tested."""
    driver_key = "anycubic.other_kobra"
    model_name = "Other Kobra (LAN Mode)"


MODEL_DRIVERS = {"20025": "anycubic.kobra_s1", "20029": "anycubic.kobra_s1_max"}


def driver_for_model(model_id: str) -> str:
    return MODEL_DRIVERS.get(str(model_id), "anycubic.other_kobra")
