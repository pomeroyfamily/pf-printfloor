"""Anycubic cloud (unofficial, bring your own credentials, read-only).

For a Kobra with LAN Mode off and no Rinkhals. Anycubic has no public API: the cloud only accepts what Anycubic
Slicer Next sends (its app id / secret, its TLS client certificate and an account token). PrintFloor ships none of
those. The person enters their own, copied from their own Slicer Next, after reading the risks (docs/printers/
anycubic.md#anycubic-cloud). Anycubic can change or revoke any of it at any time.

What's used (protocol facts, no code copied): REST GET https://cloud-universe.anycubic.com/p/p/workbench/api
/work/printer/getPrinters with signed Xx- headers lists the printers (id, name, key, machine_type); MQTT over TLS to
mqtt-universe.anycubic.com:8883 with the client certificate; client id md5(email + "pcf"); password = the account
token RSA-encrypted (PKCS#1 v1.5) with the CA certificate's public key, base64; username
"user|pcf|<email>|md5(client_id + password + client_id)". Printer reports arrive on
anycubic/anycubicCloud/v1/printer/app/<machine_type>/<key>/# and .../+/public/<machine_type>/<key>/#.

One MQTT connection per account (the cloud allows one per client id), shared by every cloud printer.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import secrets
import ssl
import string
import tempfile
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from ...errors import AuthFailed, DriverError, PrinterUnreachable

log = logging.getLogger(__name__)

SETTING = "anycubic_cloud"
API = "https://cloud-universe.anycubic.com/p/p/workbench/api"
MQTT_HOST, MQTT_PORT = "mqtt-universe.anycubic.com", 8883
TOPIC = "anycubic/anycubicCloud/v1"
FIELDS = ("email", "token", "app_id", "app_version", "app_secret", "ca_pem", "cert_pem", "key_pem")
SECRET_FIELDS = ("token", "app_secret", "key_pem")


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()                     # noqa: S324 - Anycubic's choice


class CloudCreds:
    def __init__(self, d: Optional[dict]):
        d = d or {}
        self.values = {k: (d.get(k) or "").strip() for k in FIELDS}
        self.accepted_risks = bool(d.get("accepted_risks"))

    @property
    def complete(self) -> bool:
        return self.accepted_risks and all(self.values.values())

    def __getattr__(self, k):
        if k in FIELDS:
            return self.values[k]
        raise AttributeError(k)

    def view(self) -> dict:
        """Safe for the browser: which fields are set, the email, never the secrets or certificates."""
        return {"configured": self.complete, "email": self.values["email"], "accepted_risks": self.accepted_risks,
                "set": {k: bool(v) for k, v in self.values.items()}}


def validate(body: dict, old: CloudCreds) -> dict:
    """New settings from the form. Blank secret fields keep the saved value."""
    if not body.get("accepted_risks"):
        raise ValueError("Tick that you've read the risks first.")
    out = {"accepted_risks": True}
    for k in FIELDS:
        v = (body.get(k) or "").strip()
        out[k] = v or old.values[k]
        if not out[k]:
            raise ValueError(f"{LABELS[k]} is missing.")
        if len(out[k]) > 20000:
            raise ValueError(f"{LABELS[k]} is too long.")
    if "@" not in out["email"]:
        raise ValueError("Enter the Anycubic account's email.")
    for k in ("ca_pem", "cert_pem"):
        if "BEGIN CERTIFICATE" not in out[k]:
            raise ValueError(f"{LABELS[k]} should start with -----BEGIN CERTIFICATE-----")
    if "PRIVATE KEY" not in out["key_pem"]:
        raise ValueError(f"{LABELS['key_pem']} should be a PEM private key")
    try:
        _ca_public_key(out["ca_pem"])
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"The CA certificate couldn't be read ({type(e).__name__}).") from None
    return out


LABELS = {"email": "Account email", "token": "Slicer Next token", "app_id": "App ID", "app_version": "App version",
          "app_secret": "App secret", "ca_pem": "CA certificate", "cert_pem": "Client certificate",
          "key_pem": "Client private key"}


# ---------------------------------------------------------------------- REST (list printers)
def _headers(c: CloudCreds) -> dict:
    nonce = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    ts = int(time.time() * 1000)
    sig = _md5(f"{c.app_id}{ts}{c.app_version}{c.app_secret}{nonce}{c.app_id}")
    return {"Xx-Device-Type": "pcf", "Xx-Is-Cn": "2", "Xx-Nonce": nonce, "Xx-Signature": sig,
            "Xx-Timestamp": str(ts), "Xx-Version": c.app_version, "XX-Token": c.token, "XX-LANGUAGE": "US",
            "Content-Type": "application/json"}


def list_printers(c: CloudCreds, api: str = API, timeout: float = 15) -> list[dict]:
    """The account's printers: [{name, key, model_id, model, cloud_id}]. Blocking."""
    req = urllib.request.Request(f"{api}/work/printer/getPrinters", headers=_headers(c))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 - fixed https host
            d = json.loads(r.read(2 * 1024 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise AuthFailed("the Anycubic cloud refused the login (token or app values)") from None
        raise PrinterUnreachable(f"Anycubic cloud: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
        raise PrinterUnreachable(f"Anycubic cloud unreachable: {getattr(e, 'reason', e)}") from None
    if not isinstance(d, dict) or not isinstance(d.get("data"), list):
        msg = d.get("msg") if isinstance(d, dict) else None
        raise AuthFailed(f"the Anycubic cloud didn't list printers{f' ({msg})' if msg else ''}")
    out = []
    for p in d["data"]:
        if not isinstance(p, dict) or not p.get("key"):
            continue
        out.append({"name": str(p.get("name") or "Anycubic printer"), "key": str(p["key"]),
                    "model_id": str(p.get("machine_type") or ""), "model": str(p.get("model") or ""),
                    "cloud_id": str(p.get("id") or "")})
    return out


# ---------------------------------------------------------------------- MQTT login
def _ca_public_key(ca_pem: str):
    from cryptography import x509
    return x509.load_pem_x509_certificate(ca_pem.encode()).public_key()


def mqtt_login(c: CloudCreds) -> tuple[str, str, str]:
    """(client_id, username, password)."""
    from cryptography.hazmat.primitives.asymmetric import padding
    client_id = _md5(c.email + "pcf")
    password = base64.b64encode(_ca_public_key(c.ca_pem).encrypt(c.token.encode(), padding.PKCS1v15())).decode()
    sig = _md5(client_id + password + client_id)
    return client_id, f"user|pcf|{c.email}|{sig}", password


@contextlib.contextmanager
def _pem_files(c: CloudCreds):
    """load_cert_chain wants files: private temp files, removed right after loading."""
    d = tempfile.mkdtemp(prefix="pf-ac-")
    try:
        cert, key = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
        for path, data in ((cert, c.cert_pem), (key, c.key_pem)):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(data)
        yield cert, key
    finally:
        for n in os.listdir(d):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(d, n))
        with contextlib.suppress(OSError):
            os.rmdir(d)


def ssl_context(c: CloudCreds) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE                 # Anycubic's broker certificate isn't from a public CA
    with contextlib.suppress(ssl.SSLError):
        ctx.set_ciphers("ALL:@SECLEVEL=0")
    with _pem_files(c) as (cert, key):
        try:
            ctx.load_cert_chain(cert, key)
        except ssl.SSLError as e:
            raise AuthFailed(f"the client certificate and key don't load ({e.reason or e})") from None
    return ctx


# ---------------------------------------------------------------------- one shared connection per account
Listener = Callable[[str, dict], None]


class CloudLink:
    """Account-wide MQTT connection. Printers register with (model_id, key); messages go to the matching one."""

    def __init__(self, get_creds: Callable[[], CloudCreds], host: str = MQTT_HOST, port: int = MQTT_PORT):
        self.get_creds, self.host, self.port = get_creds, host, port
        self.listeners: dict[str, tuple[str, Listener]] = {}      # key -> (model_id, listener)
        self.state = "idle"                                       # idle | connecting | online | error
        self.error: Optional[str] = None
        self._task: Optional[asyncio.Task] = None
        self._conn = None
        self._changed = asyncio.Event()

    def add(self, key: str, model_id: str, listener: Listener) -> None:
        self.listeners[key] = (model_id, listener)
        if self._conn is not None:
            self._subscribe(key, model_id)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="anycubic-cloud")

    def remove(self, key: str) -> None:
        self.listeners.pop(key, None)
        if not self.listeners and self._task:
            self._task.cancel()
            self._task = None

    def _subscribe(self, key: str, model_id: str) -> None:
        self._conn.subscribe(f"{TOPIC}/printer/app/{model_id}/{key}/#")
        self._conn.subscribe(f"{TOPIC}/+/public/{model_id}/{key}/#")

    async def _run(self) -> None:
        from ...transports.mqtt import MqttConnection
        delay = 5.0
        while self.listeners:
            c = self.get_creds()
            if not c.complete:
                self.state, self.error = "error", "Anycubic cloud isn't set up (Add printer > Anycubic > cloud)"
                self._fail_all(AuthFailed(self.error))
                return
            try:
                self.state = "connecting"
                ctx = await asyncio.to_thread(ssl_context, c)
                cid, user, pw = await asyncio.to_thread(mqtt_login, c)
                conn = MqttConnection(self.host, self.port, user, pw, keepalive=60, client_id=cid, ssl_context=ctx)
                await conn.connect()
                self._conn, self.state, self.error, delay = conn, "online", None, 5.0
                try:
                    for key, (mid, _l) in list(self.listeners.items()):
                        self._subscribe(key, mid)
                    async for topic, payload in conn.messages(20 * 60):
                        self._dispatch(topic, payload)
                finally:
                    self._conn = None
                    await conn.close()
            except asyncio.CancelledError:
                raise
            except AuthFailed as e:
                self.state, self.error = "error", f"Anycubic cloud refused the login: {e}"
                self._fail_all(AuthFailed(self.error))
                delay = 300.0
            except (DriverError, OSError) as e:
                self.state, self.error = "error", f"Anycubic cloud: {e}"
                self._fail_all(PrinterUnreachable(self.error))
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300.0)
        self.state = "idle"

    def _fail_all(self, err: Exception) -> None:
        for _key, (_m, listener) in list(self.listeners.items()):
            with contextlib.suppress(Exception):
                listener("", {"__error__": err})

    def _dispatch(self, topic: str, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(msg, dict):
            return
        for key, (_m, listener) in list(self.listeners.items()):
            if f"/{key}/" in topic:
                try:
                    listener(topic, msg)
                except Exception:  # noqa: BLE001 - one printer's parsing must not stop the others
                    log.exception("anycubic cloud: printer %s message failed", key)


_LINK: Optional[CloudLink] = None
_GET: Optional[Callable[[str], Optional[dict]]] = None


def configure(get_setting: Callable[[str], Optional[dict]]) -> None:
    """The manager hands over where the settings live (app settings, server-side only)."""
    global _GET
    _GET = get_setting


def creds() -> CloudCreds:
    return CloudCreds(_GET(SETTING) if _GET else None)


def link() -> CloudLink:
    global _LINK
    if _LINK is None:
        _LINK = CloudLink(creds)
    return _LINK


def reset_link() -> None:
    """Credentials changed or removed: every cloud printer reconnects with the new ones."""
    global _LINK
    old, _LINK = _LINK, None
    if old:
        if old._task:
            old._task.cancel()
        old._fail_all(PrinterUnreachable("Anycubic cloud login changed - reconnecting"))
