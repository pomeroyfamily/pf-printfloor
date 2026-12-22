"""Offered updates for PrintFloor installed on Windows.

The maintainer offers a version with the "Offer update" workflow, which writes ``windows.json`` (version, installer
URL, SHA-256) to the repo's ``updates`` branch. PrintFloor for Windows checks that file now and then; when it names a
newer version, the top bar shows "Update to …". One click downloads the installer, checks its SHA-256 and runs it
silently as SYSTEM through a one-time scheduled task (outside the PrintFloor service, which the installer stops and
starts again). Printers and settings are kept. Other releases are never offered.

The offer can also name apps installed next to PrintFloor (listed in ``apps.txt`` by their own installer), each
under ``apps.<key>`` with its own version, installer URL and SHA-256. One click then updates PrintFloor and those apps
together; an app is only updated where it's installed and older than offered.

Off unless PrintFloor runs from the Windows installer (or ``PF_UPDATES=1``). ``PF_UPDATE_URL`` points at another
manifest (tests).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from . import __version__, config

log = logging.getLogger(__name__)

MANIFEST_URL = "https://raw.githubusercontent.com/pomeroyfamily/pf-printfloor/updates/windows.json"
INSTALLER_PREFIX = "https://github.com/pomeroyfamily/pf-printfloor/releases/download/"
TASK = "PrintFloor update"
CHECK_EVERY_S = 6 * 3600


def enabled() -> bool:
    flag = os.environ.get("PF_UPDATES", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    if flag in ("1", "true", "yes", "on"):
        return True
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def version_key(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (v or "").split("+")[0].split("-")[0])
    return tuple(int(n) for n in nums[:4]) or (0,)


def newer(candidate: str, current: str = __version__) -> bool:
    return version_key(candidate) > version_key(current)


class UpdateError(Exception):
    pass


def _fetch(url: str, timeout: float = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"PrintFloor/{__version__}", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 - https (or a test URL set by env)
        return r.read()


def _part(m: dict, custom_source: bool) -> dict:
    version, url, sha = str(m.get("version", "")).strip(), str(m.get("url", "")).strip(), str(m.get("sha256", ""))
    if not re.fullmatch(r"\d+(\.\d+){1,3}", version):
        raise UpdateError("update info has no version")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise UpdateError("update info has no SHA-256")
    # only PrintFloor's own releases (a manifest from PF_UPDATE_URL, for tests, may point anywhere)
    if not (url.startswith(INSTALLER_PREFIX) or (custom_source and re.match(r"https?://", url))):
        raise UpdateError("update info points somewhere unexpected")
    return {"version": version, "url": url, "sha256": sha.lower()}


def parse_manifest(raw: bytes, custom_source: bool = False) -> dict:
    try:
        m = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise UpdateError(f"update info unreadable: {e}") from None
    if not isinstance(m, dict):
        raise UpdateError("update info unreadable")
    out = _part(m, custom_source)
    out.update(notes_url=str(m.get("notes_url") or ""), offered_at=str(m.get("offered_at") or ""), apps={})
    for key, a in (m.get("apps") or {}).items():
        if not (isinstance(a, dict) and re.fullmatch(r"[a-z][a-z0-9-]{0,19}", str(key))):
            raise UpdateError("update info names an app oddly")
        out["apps"][key] = {**_part(a, custom_source), "name": str(a.get("name") or key)[:40]}
    return out


def app_version(key: str, timeout: float = 3) -> Optional[str]:
    """The version of an app PrintFloor shows (from apps.txt / PF_APPS), asked over its own /api/about; None when it
    isn't set up here or doesn't answer."""
    from . import shell
    app = next((a for a in shell.apps_from_env() if a.key == key), None)
    if not app:
        return None
    try:
        v = json.loads(_fetch(app.url + "/api/about", timeout=timeout)).get("version")
        return str(v) if v else None
    except Exception:
        return None


def run_installer_as_system(paths: list[Path]) -> None:
    """Run the installers silently, one after the other (PrintFloor first), as SYSTEM, outside this service (an
    installer stops the service, and the service wrapper ends its child processes when it stops)."""
    script = paths[0].parent / "run-update.cmd"
    lines = "@echo off\r\n" + "".join(f'"{p}" /S\r\n' for p in paths)
    script.write_text(lines, encoding="utf-8", newline="")     # already \r\n; no doubling on Windows
    cmd = f'"{script}"'
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for args in (["schtasks", "/Create", "/TN", TASK, "/TR", cmd, "/SC", "ONCE", "/ST", "00:00", "/RU", "SYSTEM",
                  "/RL", "HIGHEST", "/F"], ["schtasks", "/Run", "/TN", TASK]):
        r = subprocess.run(args, capture_output=True, text=True, creationflags=flags, timeout=30)  # noqa: S603
        if r.returncode:
            raise UpdateError(f"couldn't start the installer: {(r.stderr or r.stdout).strip()}")


class Updater:
    def __init__(self, fetch: Callable[[str], bytes] = _fetch,
                 launcher: Callable[[list[Path]], None] = run_installer_as_system,
                 versions: Callable[[str], Optional[str]] = app_version) -> None:
        self.url = os.environ.get("PF_UPDATE_URL") or MANIFEST_URL
        self.custom = bool(os.environ.get("PF_UPDATE_URL"))
        self.fetch = fetch
        self.launcher = launcher
        self.versions = versions
        self.installed: dict[str, str] = {}          # app key -> version found here at the last check
        self.offer: Optional[dict] = None
        self.checked_at: Optional[float] = None
        self.error = ""
        self.installing = False
        self._task: Optional[asyncio.Task] = None

    def parts(self) -> list[dict]:
        """What one click would update: PrintFloor and/or apps installed here, each older than offered."""
        o = self.offer
        if not (enabled() and o):
            return []
        out = []
        if newer(o["version"]):
            out.append({"key": "floor", "name": "PrintFloor", "from": __version__, "to": o["version"], **o})
        for key, a in o.get("apps", {}).items():
            have = self.installed.get(key)
            if have and newer(a["version"], have):
                out.append({"key": key, "from": have, "to": a["version"], **a})
        return out

    def state(self) -> dict[str, Any]:
        parts = self.parts()
        floor = next((p for p in parts if p["key"] == "floor"), None)
        return {"enabled": enabled(), "current": __version__, "available": bool(parts),
                "version": floor["to"] if floor else None, "notes_url": (self.offer or {}).get("notes_url") if parts else None,
                "parts": [{"key": p["key"], "name": p["name"], "from": p["from"], "to": p["to"]} for p in parts],
                "installed": dict(self.installed),
                "checked_at": self.checked_at, "error": self.error, "installing": self.installing}

    async def check(self) -> dict:
        try:
            raw = await asyncio.to_thread(self.fetch, self.url)
            self.offer = parse_manifest(raw, self.custom)
            self.error = ""
            for key in self.offer["apps"]:
                v = await asyncio.to_thread(self.versions, key)
                if v:
                    self.installed[key] = v
                else:
                    self.installed.pop(key, None)
        except UpdateError as e:
            self.error = str(e)
        except Exception as e:                                   # offline, GitHub down: try again later
            self.error = f"couldn't check for updates ({type(e).__name__})"
        self.checked_at = time.time()
        return self.state()

    async def install(self) -> dict:
        if not enabled():
            raise UpdateError("updates are only for PrintFloor installed on Windows")
        if self.installing:
            return self.state()
        if not self.parts():
            await self.check()
        parts = self.parts()
        if not parts:
            raise UpdateError("no update is offered")
        self.installing = True
        try:
            folder = config.DATA_DIR / "updates"
            folder.mkdir(parents=True, exist_ok=True)
            for old in [*folder.glob("*-Setup-*.exe"), folder / "run-update.cmd"]:
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    pass                    # still open somewhere; the next update tries again
            paths = []
            for p in parts:                 # every installer downloaded and checked before anything runs
                data = await asyncio.to_thread(self.fetch, p["url"])
                if hashlib.sha256(data).hexdigest() != p["sha256"]:
                    raise UpdateError(f"the downloaded {p['name']} installer doesn't match; nothing was changed")
                stem = re.sub(r"[^A-Za-z0-9]+", "", p["name"]) or p["key"]
                path = folder / f"{stem}-Setup-{p['to']}.exe"
                path.write_bytes(data)
                paths.append(path)
            await asyncio.to_thread(self.launcher, paths)
            log.info("updating %s", ", ".join(f"{p['name']} to {p['to']}" for p in parts))
        except Exception:
            self.installing = False
            raise
        return self.state()

    def start(self) -> None:
        if enabled() and not self._task:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        every = float(os.environ.get("PF_UPDATE_EVERY", CHECK_EVERY_S))
        await asyncio.sleep(5)
        while True:
            await self.check()
            await asyncio.sleep(every)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
