"""Less to download, on every PF app. One file shared by the PF apps: change it in pf-printfloor and copy it.

* ``Compress``: JSON, pages, scripts and styles go out gzipped (a board is 13x smaller). Live updates, camera
  streams, pictures and files are passed on untouched.
* ``VersionedStatic``: a file asked for with the current ``?v=`` never changes, so the browser keeps it; an update
  changes the ``v``. Any other address is checked each time, so an update never mixes a new page with old CSS/JS.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import re
from pathlib import Path
from urllib.parse import parse_qs

from starlette.staticfiles import StaticFiles

TYPES = ("application/json", "application/javascript", "application/manifest+json", "image/svg+xml", "text/")
MIN_BYTES, MAX_BYTES = 1000, 16 * 1024 * 1024
NEVER = {b"content-encoding", b"content-range"}


class Compress:
    """Only answers whose length is known up front (so nothing that streams) and only for browsers that ask."""

    def __init__(self, app, level: int = 5):
        self.app, self.level = app, level

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] == "HEAD" or not self._wanted(scope):
            return await self.app(scope, receive, send)
        start, parts = None, []

        async def out(msg):
            nonlocal start
            if msg["type"] == "http.response.start":
                if self._fits(msg):
                    start = msg
                    return
                return await send(msg)
            if start is None or msg["type"] != "http.response.body":
                return await send(msg)
            parts.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            body = b"".join(parts)
            if len(body) > 256 * 1024:
                small = await asyncio.to_thread(gzip.compress, body, self.level, mtime=0)
            else:
                small = gzip.compress(body, self.level, mtime=0)
            headers = []
            for k, v in start["headers"]:
                name = k.lower()
                if name == b"content-length":
                    continue
                if name == b"etag" and not v.startswith(b"W/"):
                    v = b"W/" + v                     # same content, other bytes
                headers.append((k, v))
            headers += [(b"content-encoding", b"gzip"), (b"content-length", str(len(small)).encode()),
                        (b"vary", b"Accept-Encoding")]
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": small})

        await self.app(scope, receive, out)

    @staticmethod
    def _wanted(scope) -> bool:
        for k, v in scope.get("headers", []):
            if k.lower() == b"accept-encoding":
                for part in v.decode("latin-1").lower().split(","):
                    name, _, q = part.strip().partition(";")
                    if name.strip() == "gzip":
                        return q.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
        return False

    @staticmethod
    def _fits(msg) -> bool:
        h = {k.lower(): v for k, v in msg.get("headers", [])}
        ctype = h.get(b"content-type", b"").decode("latin-1").lower()
        size = h.get(b"content-length", b"")
        return (msg["status"] not in (204, 206, 304) and not NEVER & set(h) and size.isdigit()
                and MIN_BYTES <= int(size) <= MAX_BYTES
                and ctype.startswith(TYPES) and not ctype.startswith("text/event-stream"))


class VersionedStatic(StaticFiles):
    def __init__(self, *args, version: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.version = version

    def file_response(self, full_path, stat_result, scope, status_code: int = 200):
        resp = super().file_response(full_path, stat_result, scope, status_code)
        asked = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("v", [""])[-1]
        if asked and asked == self.version:
            keep = "public, max-age=31536000, immutable"
        elif str(full_path).endswith(".woff2"):       # fonts: the same file for good, named without a version in the CSS
            keep = "public, max-age=2592000"
        else:
            keep = "no-cache"
        resp.headers["Cache-Control"] = keep
        return resp


ASSET = re.compile(r'((?:href|src)=")(/?static/([^"?]+\.(?:css|js|svg)))(")')


def versioned_page(static: Path, page: str) -> tuple[str, str]:
    """The page with ``?v=`` on each of its own scripts and styles, and that version. It is made from the content of
    every script and style there is, so one that a script loads later counts too."""
    files = sorted(p for p in static.rglob("*") if p.suffix in (".css", ".js", ".mjs", ".svg") and p.is_file())
    version = hashlib.sha1(b"".join(p.read_bytes() for p in files)).hexdigest()[:10]
    return ASSET.sub(rf"\1\2?v={version}\4", page), version
