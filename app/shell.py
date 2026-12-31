"""Other apps inside PrintFloor (one tab, one address).

PF_APPS lists your own web apps, e.g. ``notes|Notes|http://192.168.0.20:8080;wiki|Wiki|http://...``.
Each one gets a button in the app switch and is passed through at ``/<key>/`` on PrintFloor's own address, so the
apps share one origin: one theme, one browser tab, links between them. Nothing set = no extra apps.

The pass-through streams both ways (live updates over SSE work), keeps the browser's Host header, moves the app's
cookies under ``/<key>/`` so two apps can't overwrite each other's, and turns the app's own redirects into
``/<key>/...`` ones.
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import re
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

KEY_RE = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
RESERVED = {"api", "static", "mcp", "docs", "redoc", "openapi.json", "manifest.webmanifest", "floor"}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te", "trailer",
       "trailers", "transfer-encoding", "upgrade"}
COOKIE_PATH = re.compile(r"(;\s*path\s*=\s*)([^;]*)", re.I)


@dataclass(frozen=True)
class ShellApp:
    key: str
    name: str
    url: str          # base address of the app's own container, no trailing slash

    def public(self) -> dict:
        return {"key": self.key, "name": self.name}


def parse_apps(raw: str) -> list[ShellApp]:
    """``key|Name|http://host:port`` entries separated by ``;``. Bad entries are logged and skipped."""
    out: list[ShellApp] = []
    seen: set[str] = set()
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part or part.lower() == "floor":      # bare `floor` = PrintFloor's place (floor_position)
            continue
        bits = [b.strip() for b in part.split("|")]
        if len(bits) != 3:
            log.warning("PF_APPS: %r should be key|Name|http://address", part)
            continue
        key, name, url = bits[0].lower(), bits[1], bits[2].rstrip("/")
        u = urlsplit(url)
        if not KEY_RE.match(key) or key in RESERVED or key in seen:
            log.warning("PF_APPS: can't use %r as an app key", key)
            continue
        if u.scheme not in ("http", "https") or not u.netloc or not name:
            log.warning("PF_APPS: %r needs a name and an http(s) address", part)
            continue
        seen.add(key)
        out.append(ShellApp(key, name[:40], url))
    return out


def apps_raw() -> str:
    """PF_APPS, then the lines of ``apps.txt`` in the data folder (same ``key|Name|http://address`` form, one per
    line, ``#`` for notes). The file lets an installer on the same computer add its app without touching
    PrintFloor's settings; PF_APPS wins if both name the same key. Read when PrintFloor starts."""
    from . import config
    parts = [os.environ.get("PF_APPS", "")]
    try:
        lines = (config.DATA_DIR / "apps.txt").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        lines = []
    parts += [ln.split("#", 1)[0].strip() for ln in lines]
    return ";".join(p for p in parts if p and p.strip())


def apps_from_env() -> list[ShellApp]:
    return parse_apps(apps_raw())


def floor_position(raw: str) -> int:
    """Where PrintFloor's own button goes among the apps: a bare `floor` entry in PF_APPS marks it
    (`queue|PrintQueue|http://…;floor;hub|PrintHub|http://…`). Without one, PrintFloor comes first."""
    n = 0
    for part in (raw or "").split(";"):
        part = part.strip()
        if part.lower() == "floor":
            return n
        if part and parse_apps(part):
            n += 1
    return 0


def switch_from_env() -> list[dict]:
    """The app switch in order: PrintFloor's place plus your apps (no addresses)."""
    raw = apps_raw()
    out = [a.public() for a in parse_apps(raw)]
    if out:
        out.insert(floor_position(raw), {"key": "floor", "name": "PrintFloor"})
    return out


def _rewrite_location(loc: str, app: ShellApp, prefix: str) -> str:
    if loc.startswith(app.url + "/") or loc == app.url:
        loc = loc[len(app.url):] or "/"
    if loc.startswith("/") and not loc.startswith("//") and not loc.startswith(prefix + "/") and loc != prefix:
        return prefix + loc
    return loc


def _rewrite_cookie(value: str, prefix: str) -> str:
    def fix(m: re.Match) -> str:
        p = m.group(2).strip()
        if p.startswith("/") and not p.startswith(prefix + "/"):
            p = prefix + p
        return m.group(1) + p
    if COOKIE_PATH.search(value):
        return COOKIE_PATH.sub(fix, value, count=1)
    return f"{value}; Path={prefix}/"


def _page(status: int, title: str, text: str) -> tuple[int, list, bytes]:
    body = (f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title>"
            "<body style=\"font:15px system-ui,sans-serif;padding:40px;color:#889\">"
            f"<h2 style=\"font-weight:600\">{html.escape(title, quote=False)}</h2><p>{html.escape(text, quote=False)}</p>").encode()
    return status, [(b"content-type", b"text/html; charset=utf-8"), (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store")], body


class ShellProxy:
    """ASGI middleware: ``/<key>`` and ``/<key>/...`` go to that app, everything else to PrintFloor."""

    def __init__(self, app, apps: list[ShellApp],
                 transport_factory: Optional[Callable[[ShellApp], Any]] = None):
        self.app = app
        self.apps = {a.key: a for a in apps}
        self.transport_factory = transport_factory     # tests hand in an in-process transport
        self._clients: dict[str, httpx.AsyncClient] = {}

    def _client(self, app: ShellApp) -> httpx.AsyncClient:
        """One client per app, kept: its open connections are used again (a new client costs several ms per request)."""
        http = self._clients.get(app.key)
        if http is None:
            kw: dict = {"timeout": httpx.Timeout(10.0, read=None), "follow_redirects": False, "trust_env": False,
                        # live updates hold connections, so no upper limit; spare ones close before the app closes them (5 s)
                        "limits": httpx.Limits(max_connections=None, max_keepalive_connections=20, keepalive_expiry=3)}
            if self.transport_factory:
                kw["transport"] = self.transport_factory(app)
            http = self._clients[app.key] = httpx.AsyncClient(**kw)
            # Everyone's requests go through it: it must never remember a cookie (one person's login) for the next one
            http.cookies.jar.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        return http

    def match(self, path: str) -> Optional[ShellApp]:
        seg = path[1:].split("/", 1)[0] if path.startswith("/") else ""
        return self.apps.get(seg)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not self.apps:
            return await self.app(scope, receive, send)
        app = self.match(scope["path"])
        if app is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1003})
            return
        prefix = "/" + app.key
        if scope["path"] == prefix:                   # relative links need the trailing slash
            qs = scope.get("query_string", b"")
            loc = (prefix + "/" + ("?" + qs.decode("latin-1") if qs else "")).encode("latin-1")
            await send({"type": "http.response.start", "status": 308,
                        "headers": [(b"location", loc), (b"content-length", b"0")]})
            await send({"type": "http.response.body", "body": b""})
            return
        if self._bare(scope, prefix):                 # typed, bookmarked or linked: with PrintFloor's bar round it (shell.js)
            await send({"type": "http.response.start", "status": 302,
                        "headers": [(b"location", f"/?app={app.key}".encode()), (b"cache-control", b"no-store"),
                                    (b"vary", b"Sec-Fetch-Dest"), (b"content-length", b"0")]})
            await send({"type": "http.response.body", "body": b""})
            return
        await self._forward(app, prefix, scope, receive, send)

    @staticmethod
    def _bare(scope, prefix: str) -> bool:
        """An app's own front page asked for as a whole browser page, not in PrintFloor's frame. Browsers say which it is
        (Sec-Fetch-Dest) on https and localhost; on a plain-http address they don't, and the app opens by itself."""
        return (scope["method"] == "GET" and scope["path"] == prefix + "/" and not scope.get("query_string")
                and any(k.lower() == b"sec-fetch-dest" and v == b"document" for k, v in scope.get("headers", [])))

    async def _forward(self, app: ShellApp, prefix: str, scope, receive, send):
        raw_path = scope.get("raw_path") or scope["path"].encode()
        sub = raw_path[len(prefix):] or b"/"
        target = app.url + sub.decode("latin-1")
        if scope.get("query_string"):
            target += "?" + scope["query_string"].decode("latin-1")

        headers: list[tuple[str, str]] = []
        host = ""
        for k, v in scope.get("headers", []):
            name = k.decode("latin-1").lower()
            if name in HOP or name in ("x-forwarded-prefix", "x-forwarded-for", "x-forwarded-host",
                                       "x-forwarded-proto"):
                continue
            if name == "host":
                host = v.decode("latin-1")
            headers.append((name, v.decode("latin-1")))
        client = scope.get("client")
        headers += [("x-forwarded-prefix", prefix), ("x-forwarded-proto", scope.get("scheme", "http"))]
        if host:
            headers.append(("x-forwarded-host", host))
        if client:
            headers.append(("x-forwarded-for", client[0]))

        disconnected = asyncio.Event()

        async def body():
            while True:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    disconnected.set()
                    return
                if msg.get("body"):
                    yield msg["body"]
                if not msg.get("more_body"):
                    return

        has_body = scope["method"] not in ("GET", "HEAD", "OPTIONS")
        http = self._client(app)
        try:
            req = http.build_request(scope["method"], target, headers=headers,
                                     content=body() if has_body else None)
            resp = await http.send(req, stream=True)
        except httpx.HTTPError as e:
            log.info("app %s not answering: %s", app.key, e)
            status, h, b = _page(502, f"{app.name} isn't answering",
                                 f"PrintFloor couldn't reach {app.name} at its address. Check that it's "
                                 f"running, then reload.")
            await send({"type": "http.response.start", "status": status, "headers": h})
            await send({"type": "http.response.body", "body": b})
            return
        try:
            out: list[tuple[bytes, bytes]] = []
            for k, v in resp.headers.multi_items():
                lk = k.lower()
                if lk in HOP:
                    continue
                if lk == "location":
                    v = _rewrite_location(v, app, prefix)
                elif lk == "set-cookie":
                    v = _rewrite_cookie(v, prefix)
                out.append((lk.encode("latin-1"), v.encode("latin-1")))
            await send({"type": "http.response.start", "status": resp.status_code, "headers": out})
            if scope["method"] == "HEAD":
                await send({"type": "http.response.body", "body": b""})
                return
            if not has_body:            # watch for the browser going away (SSE streams never end)
                async def watch():
                    while True:
                        if (await receive())["type"] == "http.disconnect":
                            disconnected.set()
                            return
                watcher = asyncio.create_task(watch())
            else:
                watcher = None
            try:
                it = resp.aiter_raw().__aiter__()
                while True:
                    nxt = asyncio.ensure_future(it.__anext__())
                    gone = asyncio.ensure_future(disconnected.wait())
                    done, _ = await asyncio.wait({nxt, gone}, return_when=asyncio.FIRST_COMPLETED)
                    if gone in done:
                        nxt.cancel()
                        return
                    gone.cancel()
                    try:
                        chunk = nxt.result()
                    except StopAsyncIteration:
                        break
                    if chunk:
                        await send({"type": "http.response.body", "body": chunk, "more_body": True})
                await send({"type": "http.response.body", "body": b""})
            finally:
                if watcher:
                    watcher.cancel()
        except httpx.HTTPError as e:
            log.info("app %s stream ended: %s", app.key, e)
        finally:
            await resp.aclose()
