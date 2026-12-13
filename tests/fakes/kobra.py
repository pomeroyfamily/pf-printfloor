"""In-process fake Anycubic Kobra in LAN Mode: HTTP /info + signed /ctrl (AES-encrypted login) and an MQTT 3.1.1
broker over TLS that answers queries like the protocol notes describe (anycubic-lan docs/PROTOCOL.md)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import ssl
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .bambu_server import _publish_pkt, _read_pkt, free_port, make_cert

TOKEN = "0123456789abcdeffedcba9876543210"
DEVICE = "372d94454cf5d746d07a8100df8674aa"
PREFIX = "anycubic/anycubicCloud/v1"


def encrypt(obj: dict, key: str, iv_source: str) -> str:
    iv = iv_source.encode()[:16].ljust(16, b"\0")
    p = padding.PKCS7(128).padder()
    raw = p.update(json.dumps(obj).encode()) + p.finalize()
    enc = Cipher(algorithms.AES(key.encode()), modes.CBC(iv)).encryptor()
    return base64.b64encode(enc.update(raw) + enc.finalize()).decode()


class FakeKobra:
    def __init__(self, tmp: Path, model_id: str = "20025", lan: bool = True):
        self.model_id, self.lan = model_id, lan
        self.http_port, self.mqtt_port = free_port(), free_port()
        self.user, self.password = "printer-user", "printer-pass"
        self.cert, self.key = make_cert(tmp, "kobra")
        self.requests: list[dict] = []
        self.bad_signatures = 0
        self.printing = False
        self.paused = False
        self.refuse_commands = False
        self._server = None
        self._http: Optional[ThreadingHTTPServer] = None

    # ------------------------------------------------------------------ HTTP
    def _http_handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/plain")       # the real printer doesn't say JSON either
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/info":
                    return self._send({"ctrlType": "lan" if fake.lan else "cloud", "token": TOKEN,
                                       "ctrlInfoUrl": f"http://127.0.0.1:{fake.http_port}/ctrl",
                                       "modelId": fake.model_id, "cn": "SERIAL123", "modelName": "Anycubic Kobra S1",
                                       "deviceName": "Kobra S1", "deviceType": "fdm"})
                self._send({"code": 404}, 404)

            def do_POST(self):
                u = urlsplit(self.path)
                if u.path != "/ctrl":
                    return self._send({"code": 404}, 404)
                if not fake.lan:
                    return self._send({"code": 403, "message": "lan mode off"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                keyed = hashlib.md5(TOKEN[:16].encode()).hexdigest()
                want = hashlib.md5(f"{keyed}{q.get('ts')}{q.get('nonce')}".encode()).hexdigest()
                if q.get("sign") != want or len(q.get("did", "")) != 32:
                    fake.bad_signatures += 1
                    return self._send({"code": 401, "message": "bad sign"})
                iv = "ivsource-abc"
                info = encrypt({"broker": f"mqtts://127.0.0.1:{fake.mqtt_port}", "username": fake.user,
                                "password": fake.password, "deviceId": DEVICE}, TOKEN[16:32], iv)
                self._send({"code": 200, "data": {"info": info, "token": iv}})
        return H

    # ------------------------------------------------------------------ MQTT
    def _report(self, kind: str, action: str, data, msgid: str = "", state: str = "done", code: int = 200) -> bytes:
        topic = f"{PREFIX}/printer/public/{self.model_id}/{DEVICE}/{kind}/report"
        return _publish_pkt(topic, json.dumps({"type": kind, "action": action, "timestamp": 1, "msgid": msgid,
                                               "state": state, "code": code, "msg": "done", "data": data}).encode())

    def _info(self) -> dict:
        project = None
        if self.printing:
            project = {"remain_time": 42, "curr_layer": 3, "total_layers": 5, "print_time": 7, "progress": 60,
                       "state": "paused" if self.paused else "printing", "print_status": 1,
                       "pause": 1 if self.paused else 0, "task_id": 614707220,
                       "filename": ".3mf_temp/Wolf_plate(01)_PLA.gcode"}
        return {"printerName": "Kobra S1", "model": "Anycubic Kobra S1", "version": "2.7.2.7",
                "state": "busy" if self.printing else "free",
                "urls": {"rtspUrl": "http://127.0.0.1:18088/flv", "fileUploadurl": "http://x/gcode_upload?s=SECRET"},
                "temp": {"curr_hotbed_temp": 60, "curr_nozzle_temp": 210, "target_hotbed_temp": 60,
                         "target_nozzle_temp": 210},
                "fan_speed_pct": 55, "aux_fan_speed_pct": 0, "project": project}

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter):
        try:
            h, body = await _read_pkt(r)
            plen = struct.unpack("!H", body[:2])[0]
            flags = body[2 + plen + 1]
            i = 2 + plen + 4

            def s(i):
                ln = struct.unpack("!H", body[i:i + 2])[0]
                return body[i + 2:i + 2 + ln].decode(), i + 2 + ln
            _cid, i = s(i)
            user = pw = None
            if flags & 0x80:
                user, i = s(i)
            if flags & 0x40:
                pw, i = s(i)
            ok = user == self.user and pw == self.password
            w.write(bytes([0x20, 2, 0, 0 if ok else 5]))
            await w.drain()
            if not ok:
                w.close()
                return
            while True:
                h, body = await _read_pkt(r)
                typ = h >> 4
                if typ == 8:
                    w.write(bytes([0x90, 3]) + body[:2] + b"\x00")
                elif typ == 3:
                    tl = struct.unpack("!H", body[:2])[0]
                    topic = body[2:2 + tl].decode()
                    msg = json.loads(body[2 + tl:])
                    self.requests.append({"topic": topic, "payload": msg})
                    if not topic.startswith(f"{PREFIX}/web/printer/{self.model_id}/{DEVICE}/"):
                        continue
                    kind, action, mid = msg.get("type"), msg.get("action"), msg.get("msgid", "")
                    if kind == "info" and action == "query":
                        w.write(self._report("info", "report", self._info()))
                    elif kind == "tempature":
                        w.write(self._report("tempature", "query", {"curr_nozzle_temp": 211, "target_nozzle_temp": 210,
                                                                    "curr_hotbed_temp": 60, "target_hotbed_temp": 60,
                                                                    "curr_chamber_temp": 0}))
                    elif kind == "multiColorBox" and action == "getInfo":
                        w.write(self._report("multiColorBox", "getInfo", {"multi_color_box": [{
                            "id": 0, "model_id": 40001, "loaded_slot": 1, "temp": 25, "slots": [
                                {"index": 0, "type": "PLA", "color": [255, 255, 255], "status": 4, "edit_status": 0},
                                {"index": 1, "type": "PETG", "color": [26, 26, 26], "status": 5, "edit_status": 1},
                                {"index": 2, "type": "", "color": [0, 0, 0], "status": 0, "edit_status": 2}]}]},
                            state="success"))
                    elif kind == "print" and action in ("pause", "resume", "stop"):
                        if self.refuse_commands:
                            w.write(self._report("print", action, None, mid, state="failed", code=10110))
                        else:
                            self.paused = action == "pause"
                            if action == "stop":
                                self.printing = False
                            w.write(self._report("print", action, {"taskid": msg["data"].get("taskid")}, mid))
                            w.write(self._report("info", "report", self._info()))
                    elif kind == "light" and action == "control":
                        w.write(self._report("light", "control", msg.get("data"), mid))
                    elif kind == "video":
                        w.write(self._report("video", "startCapture", {}, mid))
                    w.write(_publish_pkt(f"{PREFIX}/printer/public/{self.model_id}/{DEVICE}/response", b'{"msgid":""}'))
                elif typ == 12:
                    w.write(b"\xd0\x00")
                elif typ == 14:
                    break
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError, ssl.SSLError):
            pass
        finally:
            w.close()

    async def __aenter__(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.cert, self.key)
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.mqtt_port, ssl=ctx)
        self._http = ThreadingHTTPServer(("127.0.0.1", self.http_port), self._http_handler())
        threading.Thread(target=self._http.serve_forever, daemon=True).start()
        return self

    async def __aexit__(self, *exc):
        self._server.close()
        self._http.shutdown()
        self._http.server_close()
