"""Offered updates for PrintFloor installed on Windows.

The maintainer offers a version with the "Offer update" workflow, which writes ``windows.json`` (version, installer
URL, SHA-256) to the repo's ``updates`` branch. PrintFloor for Windows checks that file now and then; when it names a
newer version, the top bar shows "Update to …". One click downloads the installer, checks its SHA-256 and runs it
silently as SYSTEM through a one-time scheduled task (outside the PrintFloor service, which the installer stops and
starts again). Printers and settings are kept. Other releases are never offered.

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


def parse_manifest(raw: bytes, custom_source: bool = False) -> dict:
    try:
        m = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise UpdateError(f"update info unreadable: {e}") from None
    if not isinstance(m, dict):
        raise UpdateError("update info unreadable")
    version, url, sha = str(m.get("version", "")).strip(), str(m.get("url", "")).strip(), str(m.get("sha256", ""))
    if not re.fullmatch(r"\d+(\.\d+){1,3}", version):
        raise UpdateError("update info has no version")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise UpdateError("update info has no SHA-256")
    # only PrintFloor's own releases (a manifest from PF_UPDATE_URL, for tests, may point anywhere)
    if not (url.startswith(INSTALLER_PREFIX) or (custom_source and re.match(r"https?://", url))):
        raise UpdateError("update info points somewhere unexpected")
    return {"version": version, "url": url, "sha256": sha.lower(), "notes_url": str(m.get("notes_url") or ""),
            "offered_at": str(m.get("offered_at") or "")}


def run_installer_as_system(path: Path) -> None:
    """Start the installer silently as SYSTEM, outside this service (the installer stops the service, and the
    service wrapper ends its child processes when it stops)."""
    cmd = f'"{path}" /S'
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for args in (["schtasks", "/Create", "/TN", TASK, "/TR", cmd, "/SC", "ONCE", "/ST", "00:00", "/RU", "SYSTEM",
                  "/RL", "HIGHEST", "/F"], ["schtasks", "/Run", "/TN", TASK]):
        r = subprocess.run(args, capture_output=True, text=True, creationflags=flags, timeout=30)  # noqa: S603
        if r.returncode:
            raise UpdateError(f"couldn't start the installer: {(r.stderr or r.stdout).strip()}")


class Updater:
    def __init__(self, fetch: Callable[[str], bytes] = _fetch,
                 launcher: Callable[[Path], None] = run_installer_as_system) -> None:
        self.url = os.environ.get("PF_UPDATE_URL") or MANIFEST_URL
        self.custom = bool(os.environ.get("PF_UPDATE_URL"))
        self.fetch = fetch
        self.launcher = launcher
        self.offer: Optional[dict] = None
        self.checked_at: Optional[float] = None
        self.error = ""
        self.installing = False
        self._task: Optional[asyncio.Task] = None

    def state(self) -> dict[str, Any]:
        on = enabled()
        offer = self.offer if on and self.offer and newer(self.offer["version"]) else None
        return {"enabled": on, "current": __version__, "available": bool(offer),
                "version": offer["version"] if offer else None, "notes_url": offer["notes_url"] if offer else None,
                "checked_at": self.checked_at, "error": self.error, "installing": self.installing}

    async def check(self) -> dict:
        try:
            raw = await asyncio.to_thread(self.fetch, self.url)
            self.offer = parse_manifest(raw, self.custom)
            self.error = ""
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
        if not self.offer or not newer(self.offer["version"]):
            await self.check()
        offer = self.offer
        if not offer or not newer(offer["version"]):
            raise UpdateError("no update is offered")
        self.installing = True
        try:
            data = await asyncio.to_thread(self.fetch, offer["url"])
            if hashlib.sha256(data).hexdigest() != offer["sha256"]:
                raise UpdateError("the downloaded installer doesn't match; nothing was changed")
            folder = config.DATA_DIR / "updates"
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob("PrintFloor-Setup-*.exe"):
                try:
                    old.unlink()
                except OSError:
                    pass                    # still open somewhere; the next update tries again
            path = folder / f"PrintFloor-Setup-{offer['version']}.exe"
            path.write_bytes(data)
            await asyncio.to_thread(self.launcher, path)
            log.info("updating to %s", offer["version"])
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
