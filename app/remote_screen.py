"""U1 extended firmware "Remote Screen", passed through the dashboard so it works away from home too.

The printer serves the touchscreen as a PNG at /screen/snapshot (ETag; 304 when unchanged) and takes touches as
POST /screen/touch?a=down|move|up|tap&x=..&y=.. in screen pixels (checked in paxx12/screen-apps fb-http.py).
Touch control means anyone who can open the dashboard can work the printer's screen; that's on purpose (asked for),
and is why the dashboard's own protections (Guard: same-origin writes; Cloudflare Access) matter.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from typing import Optional

ACTIONS = {"down", "move", "up", "tap"}
MAX_COORD = 4096
MAX_PNG = 4 << 20
TIMEOUT = 5


class ScreenError(Exception):
    """Plain-words reason for the viewer."""


def _open(req):
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            raise
        if e.code in (401, 403):
            raise ScreenError("the printer's Firmware Config sign-in is on; open the screen on the printer's own page")
        if e.code in (502, 503, 504):
            raise ScreenError("Remote Screen isn't running on the printer (turned off, or the printer is restarting)")
        raise ScreenError(f"the printer answered {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise ScreenError(f"can't reach the printer ({getattr(e, 'reason', e)})")


def snapshot(base: str, etag: Optional[str]) -> tuple[Optional[bytes], Optional[str]]:
    """Blocking. (png, etag); png is None when the screen hasn't changed since `etag`."""
    headers = {"User-Agent": "pf-printfloor"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with _open(urllib.request.Request(base + "snapshot", headers=headers)) as r:
            data = r.read(MAX_PNG + 1)
            if len(data) > MAX_PNG or not data.startswith(b"\x89PNG"):
                raise ScreenError("the printer sent something that isn't a screen picture")
            return data, r.headers.get("ETag")
    except urllib.error.HTTPError as e:          # 304 only (others become ScreenError in _open)
        return None, e.headers.get("ETag") or etag


def touch(base: str, action: str, x: int, y: int) -> None:
    """Blocking. One touch event, in screen pixels."""
    if action not in ACTIONS:
        raise ValueError("unknown touch action")
    if not (0 <= x <= MAX_COORD and 0 <= y <= MAX_COORD):
        raise ValueError("touch is off the screen")
    req = urllib.request.Request(f"{base}touch?a={action}&x={int(x)}&y={int(y)}", data=b"", method="POST",
                                 headers={"User-Agent": "pf-printfloor"})
    with _open(req) as r:
        r.read(4096)
