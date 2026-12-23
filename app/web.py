"""Web app: JSON API + live events (SSE) + the dashboard page.

Run:  python -m app            (http://localhost:8765)
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, config, demo, files, shell, updates
from .guard import Guard, allowed_hosts_from_env, csp, script_hashes
from .cloud import bambu as bambu_cloud
from .discovery import klipper_scan
from .discovery.bambu_ssdp import BambuSSDP
from .drivers import catalog, get_driver
from .errors import ControlRefused, DriverError
from .cameras import CameraUnavailable, FRAME_TIMEOUT_S
from .history import usage_key
from .plugs import GoveeAuthError, GoveeError, suggest_plugs
from .manager import Manager
from . import mcp as mcp_server
from . import remote_screen
from .store import DuplicatePrinter, PrinterStore

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
KEEPALIVE_S = 15
REPO_URL = "https://github.com/pomeroyfamily/pf-printfloor"


class AddPrinter(BaseModel):
    driver: str
    name: Optional[str] = Field(default=None, max_length=60)   # blank: use the printer's own name
    host: str = Field(min_length=1)
    serial: Optional[str] = None
    settings: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    location: Optional[str] = Field(default=None, max_length=40)


class EditPrinter(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    host: Optional[str] = None
    serial: Optional[str] = None
    secrets: dict[str, str] = Field(default_factory=dict)
    tags: Optional[list[str]] = None
    camera_url: Optional[str] = Field(default=None, max_length=500)
    camera_kind: Optional[str] = Field(default=None, pattern="^(auto|mjpeg|snapshot)$")
    location: Optional[str] = Field(default=None, max_length=40)
    connection: Optional[str] = Field(default=None, pattern="^(auto|local|cloud)$")   # Bambu only
    follow_name: Optional[bool] = None    # "Use the printer's name"


class LocationItem(BaseModel):
    id: Optional[str] = Field(default=None, max_length=40)     # None = new
    ref: Optional[str] = Field(default=None, max_length=40)    # client key for a new one (to pick it as default)
    name: str = Field(max_length=60)


class Locations(BaseModel):
    items: list[LocationItem] = Field(min_length=1, max_length=50)
    default: Optional[str] = Field(default=None, max_length=40)


class Dashboard(BaseModel):
    name: Optional[str] = Field(default=None, max_length=60)
    banner: Optional[bool] = None
    tz: Optional[str] = Field(default=None, max_length=64)


class AutoCycleIn(BaseModel):
    enabled: bool
    time: str = Field(default="06:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    idle_min: int = Field(default=30, ge=1, le=1440)
    tz: Optional[str] = Field(default=None, max_length=64)    # the browser's zone, used if none is set yet


class GoveeKey(BaseModel):
    key: str = Field(min_length=8, max_length=200)


class PlugPick(BaseModel):
    device: Optional[str] = None


class Power(BaseModel):
    on: bool
    confirm: Optional[str] = Field(default=None, max_length=100)


class Baseline(BaseModel):
    hours: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    jobs: Optional[int] = Field(default=None, ge=0, le=10_000_000)


class LinkHistory(BaseModel):
    key: str


def _cell(v):
    """CSV text from printers / job names: a leading = + - @ would run as a formula in Excel; make it plain text."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


class NotifyUrl(BaseModel):
    id: Optional[str] = Field(default=None, max_length=32)     # keep a saved address
    url: Optional[str] = Field(default=None, max_length=1000)  # or add a new one


class NotifyPerson(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    urls: list[NotifyUrl] = Field(default_factory=list, max_length=6)
    all: dict[str, Optional[bool]] = Field(default_factory=dict)
    printers: dict[str, dict[str, Optional[bool]]] = Field(default_factory=dict)


class NotifyDefaults(BaseModel):
    defaults: dict[str, bool]


class ControlIn(BaseModel):
    action: str        # pause | resume | stop


class ScreenTouch(BaseModel):
    a: str
    x: int
    y: int


class NotifyLink(BaseModel):
    link: str = ""


class NotifyTest(BaseModel):
    url_id: Optional[str] = Field(default=None, max_length=32)


class TagPrinters(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    printers: list[str] = Field(default_factory=list, max_length=500)


class Retag(BaseModel):
    old: str = Field(min_length=1)
    new: Optional[str] = None           # missing/blank = delete the tag everywhere


class Order(BaseModel):
    ids: list[str]


class CloudLogin(BaseModel):
    email: str
    password: str
    region: str = "global"


class CloudCode(BaseModel):
    code: str


class ImportPick(BaseModel):
    serial: str
    host: Optional[str] = None


class ImportBambu(BaseModel):
    printers: list[ImportPick]
    location: Optional[str] = Field(default=None, max_length=40)


class RevalidatedStatic(StaticFiles):
    """Static files with Cache-Control: no-cache.

    Without it the browser guesses how long to keep CSS/JS and, after an update,
    can pair the new page with an old cached stylesheet. no-cache makes it ask each
    time; an unchanged file costs a 304 (ETag), so it's cheap on the LAN.
    """

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


def create_app(db_path: Optional[Path] = None, start_drivers: bool = True,
               ssdp_ports: Optional[tuple[int, ...]] = None, app_transport=None) -> FastAPI:
    state: dict[str, Any] = {"pending_login": None}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = PrinterStore(db_path or config.DB_PATH)
        demo.seed(store)                       # PF_DEMO=1 on an empty dashboard: pretend printers to try it out
        mgr = Manager(store, BambuSSDP(ssdp_ports) if ssdp_ports is not None else None)
        app.state.mgr = mgr
        app.state.connector = mcp_server.Connector(store)
        app.state.mcp_tools = mcp_server.Tools(mgr)
        await mgr.start(drivers=start_drivers)
        app.state.updater.start()
        try:
            yield
        finally:
            await app.state.updater.stop()
            await mgr.stop()
            store.close()

    app = FastAPI(title="PF PrintFloor", version=__version__, lifespan=lifespan)
    app.state.updater = updates.Updater()

    def mgr(request: Request) -> Manager:
        return request.app.state.mgr

    # ------------------------------------------------------------------ file locations (PF_PATHS): Browse
    def _files(fn, *a):
        try:
            return fn(*a)
        except files.FilesError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/files/browse")
    async def files_browse(loc: Optional[str] = None, path: str = "", kinds: str = "print"):
        return await asyncio.to_thread(_files, files.browse, loc, path, kinds)

    @app.get("/api/files/image")
    async def files_image(loc: str, path: str = "", v: Optional[str] = None):
        p = _files(files.resolve, loc, path)
        if p.is_dir():
            p = files.first_3mf(p)
        if not p or p.suffix.lower() != ".3mf":
            raise HTTPException(404, "no picture")
        data = await asyncio.to_thread(files.cached_plate_image, p, None, config.THUMB_DIR / "browse")
        if not data:
            raise HTTPException(404, "no picture")
        cache = "private, max-age=604800, immutable" if v else "private, max-age=300"
        return Response(data, media_type=files.image_type(data), headers={"Cache-Control": cache})

    # ------------------------------------------------------------------ PrintQueue's one-time move (0.10.0)
    # PrintQueue used to live inside PrintFloor; it's its own app now. Its old data stays in this database
    # untouched; the new app copies it from here once. Answers 404 when there is nothing to hand over.
    @app.get("/api/pq/export")
    async def pq_export(request: Request):
        out = await asyncio.to_thread(mgr(request).store.export_tables, "pq_")
        if not out["tables"].get("pq_tickets", {}).get("rows"):
            raise HTTPException(404, "no print queue here")
        out["settings"] = {"print_queue": mgr(request).store.get_app_setting("print_queue")}
        return out

    # ------------------------------------------------------------------ page
    # The page asks for app.css / app.js with ?v=<content hash>: after an update the browser fetches the new files
    # instead of using cached old ones (2026-10-30: new toggle showed up but the old CSS ignored it).
    import hashlib
    _ver = hashlib.sha1(b"".join((STATIC / f).read_bytes() for f in ("app.css", "theme.css", "look-b.css", "pf-ui.css", "pf-ui.js", "app.js", "files.js", "panel.js", "find.js", "settings.js", "shell.js"))).hexdigest()[:10]
    _page = (STATIC / "index.html").read_text(encoding="utf-8").replace('href="/static/app.css"', f'href="/static/app.css?v={_ver}"') \
        .replace('href="/static/theme.css"', f'href="/static/theme.css?v={_ver}"') \
        .replace('href="/static/look-b.css"', f'href="/static/look-b.css?v={_ver}"') \
        .replace('href="/static/pf-ui.css"', f'href="/static/pf-ui.css?v={_ver}"') \
        .replace('src="/static/pf-ui.js"', f'src="/static/pf-ui.js?v={_ver}"') \
        .replace('src="/static/app.js"', f'src="/static/app.js?v={_ver}"') \
        .replace('src="/static/files.js"', f'src="/static/files.js?v={_ver}"') \
        .replace('src="/static/panel.js"', f'src="/static/panel.js?v={_ver}"')\
        .replace('src="/static/find.js"', f'src="/static/find.js?v={_ver}"')\
        .replace('src="/static/settings.js"', f'src="/static/settings.js?v={_ver}"')\
        .replace('src="/static/shell.js"', f'src="/static/shell.js?v={_ver}"')
    # your own apps at /<key>/ (PF_APPS); the guard wraps them too
    apps = shell.apps_from_env()
    if apps:
        app.add_middleware(shell.ShellProxy, apps=apps, transport_factory=app_transport)
    app.add_middleware(Guard, page_csp=csp(script_hashes(_page)), extra_hosts=allowed_hosts_from_env(),
                       framed=[a.key for a in apps])

    switch = shell.switch_from_env()

    @app.get("/api/shell/apps")
    async def shell_apps():
        return switch

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index(request: Request):
        # the dashboard's own name, so "Add to Home Screen" offers it (the page sets it again live)
        name = html.escape(mgr(request).dashboard()["name"], quote=True)
        page = _page.replace("<title>PF PrintFloor</title>", f"<title>{name}</title>") \
            .replace('name="apple-mobile-web-app-title" content="PF PrintFloor"', f'name="apple-mobile-web-app-title" content="{name}"')
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/api/about")
    async def about():
        return {"name": "PF PrintFloor", "version": __version__, "repo": REPO_URL, "license": "MIT",
                "copyright": "© 2026 Danny Pomeroy"}

    # ------------------------------------------------------------------ offered updates (Windows install)
    @app.get("/api/update")
    async def update_state(request: Request):
        u = request.app.state.updater
        if updates.enabled() and u.checked_at is None:
            return await u.check()                  # first page load after a start: don't wait for the timer
        return u.state()

    @app.post("/api/update/check")
    async def update_check(request: Request):
        return await request.app.state.updater.check()

    @app.post("/api/update/install")
    async def update_install(request: Request):
        try:
            return await request.app.state.updater.install()
        except updates.UpdateError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest(request: Request):
        """Lets the dashboard be installed as an app (iPad/iPhone: Share > Add to Home Screen)."""
        name = mgr(request).dashboard()["name"]
        icons = [{"src": f"/static/icons/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)]
        icons.append({"src": "/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
                      "purpose": "maskable"})
        return JSONResponse({"name": name, "short_name": name[:30], "id": "/", "start_url": "/", "scope": "/",
                             "display": "standalone", "background_color": "#14191F", "theme_color": "#14191F",
                             "icons": icons}, media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})

    app.mount("/static", RevalidatedStatic(directory=STATIC), name="static")

    # ------------------------------------------------------------------ data
    @app.get("/api/catalog")
    async def get_catalog():
        return catalog()

    @app.get("/api/printers")
    async def list_printers(request: Request):
        return mgr(request).printers()

    @app.post("/api/printers", status_code=201)
    async def add_printer(body: AddPrinter, request: Request):
        try:
            cls = get_driver(body.driver)
        except KeyError:
            raise HTTPException(400, f"unknown printer model {body.driver}")
        if not getattr(cls, "available", True):
            raise HTTPException(400, f"{cls.maker} {cls.model_name} support is not built yet")
        missing = [f.label for f in cls.fields if f.required and f.key not in ("host",)
                   and not (body.secrets.get(f.key) if f.kind == "secret" else
                            (body.serial if f.key == "serial" else body.settings.get(f.key)))]
        if missing:
            raise HTTPException(400, "Fill in: " + ", ".join(missing))
        try:
            cfg = await mgr(request).add(body.name, body.driver, body.host.strip(),
                                         (body.serial or "").strip() or None, body.settings, body.secrets,
                                         body.location)
        except DuplicatePrinter as e:
            raise HTTPException(409, str(e))
        return mgr(request).printer_view(cfg)

    @app.patch("/api/printers/{pid}")
    async def edit_printer(pid: str, body: EditPrinter, request: Request):
        try:
            url = body.camera_url
            if url and not url.strip().lower().startswith(("http://", "https://")):
                raise HTTPException(400, "camera URL must start with http:// or https:// (MJPEG stream or JPEG snapshot)")
            cfg = await mgr(request).update(pid, body.name, body.host, body.serial, body.secrets, body.tags,
                                            camera_url=url, camera_kind=body.camera_kind, location=body.location,
                                            connection=body.connection, follow_name=body.follow_name)
        except KeyError:
            raise HTTPException(404, "printer not found")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return mgr(request).printer_view(cfg)

    # ------------------------------------------------------------------ job history + usage
    def _cfg(request: Request, pid: str):
        cfg = mgr(request).store.get(pid)
        if not cfg:
            raise HTTPException(404, "printer not found")
        return cfg

    # ------------------------------------------------------------------ Govee plugs
    def _govee_view(request: Request) -> dict:
        m = mgr(request)
        v = m.plugs.account_view()
        taken = set(m.plugs.assigned().keys())
        used = {p["device"] for p in m.plugs.assigned().values()}
        v["suggestions"] = suggest_plugs([(c.id, c.name) for c in m.store.list() if c.id not in taken],
                                         m.plugs.plug_list, used)
        return v

    @app.get("/api/govee")
    async def govee_get(request: Request, fresh: bool = False):
        if fresh:                                  # window opened: read the plugs so offline ones show
            await mgr(request).plugs.refresh_listed()
        return _govee_view(request)

    @app.put("/api/govee")
    async def govee_link(body: GoveeKey, request: Request):
        try:
            await mgr(request).plugs.link(body.key)
        except GoveeAuthError:
            raise HTTPException(400, "Govee rejected that API key. Check it and paste it again.")
        except GoveeError as e:
            raise HTTPException(502, str(e))
        mgr(request).broadcast_printers()
        return _govee_view(request)

    @app.delete("/api/govee", status_code=204)
    async def govee_unlink(request: Request):
        mgr(request).plugs.unlink()
        mgr(request).broadcast_printers()

    @app.put("/api/printers/{pid}/plug")
    async def assign_plug(pid: str, body: PlugPick, request: Request):
        m = mgr(request)
        cfg = _cfg(request, pid)
        settings = dict(cfg.settings)
        if body.device:
            plug = next((p for p in m.plugs.plug_list if p["device"] == body.device), None)
            if not plug:
                raise HTTPException(400, "that plug isn't on the Govee account")
            other = next((c for c in m.store.list() if c.id != pid and (c.settings.get("plug") or {}).get("device") == body.device), None)
            if other:
                raise HTTPException(409, f"that plug is already set for {other.name}")
            settings["plug"] = dict(plug)
        else:
            settings.pop("plug", None)
        new = m.store.update(pid, settings=settings)
        if pid in m.drivers:
            m.drivers[pid].config = new
        if body.device:
            await m.plugs.refresh_one(body.device)   # read it now, so an unplugged plug shows as offline right away
        m.plugs._wake.set()
        m.broadcast_printers()
        return m.printer_view(new)

    @app.get("/api/printers/{pid}/power")
    async def power_info(pid: str, request: Request):
        m = mgr(request)
        cfg = _cfg(request, pid)
        dev = (cfg.settings.get("plug") or {}).get("device")
        if dev:
            await m.plugs.refresh_one(dev)
        return {"power": m.plugs.view(pid, cfg.settings.get("plug"), m.status.get(pid)), "log": m.plugs.log_rows(pid)}

    @app.post("/api/printers/{pid}/power")
    async def set_power(pid: str, body: Power, request: Request):
        m = mgr(request)
        cfg = _cfg(request, pid)
        try:
            was_off = (m.plugs.states.get((cfg.settings.get("plug") or {}).get("device"), {}) or {}).get("on") is False
            r = await m.plugs.set_power(cfg, m.status.get(pid), body.on, body.confirm)
        except GoveeError as e:
            raise HTTPException(502, str(e))
        if body.on and r.get("ok") and was_off:
            m.autocycle.manual_cycle(pid)              # turned back on from the dashboard = a power cycle
        m.broadcast_printers()
        return r

    @app.put("/api/printers/{pid}/autocycle")
    async def put_autocycle(pid: str, body: AutoCycleIn, request: Request):
        try:
            return mgr(request).set_autocycle(pid, body.enabled, body.time, body.idle_min, body.tz)
        except KeyError:
            raise HTTPException(404, "printer not found")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/printers/{pid}/autocycle/{action}", status_code=204)
    async def autocycle_action(pid: str, action: str, request: Request):
        m = mgr(request)
        cfg = _cfg(request, pid)
        if action == "pause":
            m.autocycle.pause(cfg)
        elif action == "resume":
            m.autocycle.resume(pid)
        elif action == "restart":
            m.autocycle.restart_countdown(pid)
        else:
            raise HTTPException(404, "unknown action")
        m.autocycle._views.pop(pid, None)
        m.broadcast_printers()
        return Response(status_code=204)

    # ------------------------------------------------------------------ control (pause / resume / stop)
    @app.post("/api/printers/{pid}/control")
    async def printer_control(pid: str, body: ControlIn, request: Request):
        m = mgr(request)
        _cfg(request, pid)
        try:
            r = await m.control(pid, body.action)
        except KeyError:
            raise HTTPException(404, "printer not found")
        except ControlRefused as e:
            raise HTTPException(409, str(e))
        m.broadcast_printers()
        return r

    # ------------------------------------------------------------------ control panel (light, temps, fans, AMS, start)
    def _drv(request: Request, pid: str, panel: bool = True):
        _cfg(request, pid)
        drv = mgr(request).drivers.get(pid)
        if drv is None:
            raise HTTPException(404, "printer not running")
        why = drv.panel_blocked() if panel else None
        if why:
            raise HTTPException(409, why)
        return drv

    async def _ctl(coro):
        try:
            return await coro
        except ControlRefused as e:
            raise HTTPException(409, str(e))

    @app.get("/api/printers/{pid}/panel")
    async def panel_get(pid: str, request: Request):
        drv = _drv(request, pid, panel=False)
        return {**drv.panel_info(), "blocked": drv.panel_blocked(), "state": drv.status.state.value,
                "dev_mode": drv.status.dev_mode}

    @app.post("/api/printers/{pid}/panel")
    async def panel_post(pid: str, body: dict, request: Request):
        drv = _drv(request, pid)
        note = await _ctl(drv.panel_do(str(body.get("action") or ""), body))
        log.info("printer %s: panel %s sent", pid, body.get("action"))
        return {"ok": True, "message": note}

    @app.post("/api/printers/{pid}/devmode")
    async def panel_devmode(pid: str, request: Request):
        drv = _drv(request, pid, panel=False)
        if not hasattr(drv, "check_dev_mode"):
            raise HTTPException(400, "only Bambu printers have Developer Mode")
        msg = await _ctl(drv.check_dev_mode())
        mgr(request).broadcast_printers()
        return {"message": msg, "dev_mode": drv.status.dev_mode}

    @app.get("/api/printers/{pid}/files")
    async def panel_files(pid: str, request: Request):
        return await _ctl(_drv(request, pid).printer_files())

    def _default_maps(drv, plates: list[dict]) -> dict:
        from .drivers.bambu import control as bctl
        slots = drv.panel_info().get("slots") or []
        avail = [s for s in slots if s.get("present")]
        return {str(p["plate"]): bctl.default_mapping(p["filaments"], avail) for p in plates}

    @app.get("/api/printers/{pid}/files/plates")
    async def panel_plates(pid: str, path: str, request: Request):
        drv = _drv(request, pid)
        plates = await _ctl(drv.file_plates(path))
        return {"path": path, "plates": plates, "default": _default_maps(drv, plates)}

    @app.post("/api/printers/{pid}/send")
    async def panel_send(pid: str, body: dict, request: Request):
        """Copy a file from a mapped folder (Browse) to the printer, ready to start."""
        from .drivers.bambu import control as bctl
        drv = _drv(request, pid)
        m = mgr(request)
        try:
            p = files.resolve(str(body.get("loc") or ""), str(body.get("path") or ""))
        except Exception as e:  # noqa: BLE001 - unknown location / outside it
            raise HTTPException(400, str(e))
        if not p.is_file():
            raise HTTPException(404, "file not found")
        if p.stat().st_size > 512 * 1024 * 1024:
            raise HTTPException(400, "that file is too big to send (over 512 MB)")
        data = await asyncio.to_thread(p.read_bytes)
        plates = []
        if drv.family == "bambu":
            try:
                plates = bctl.plates_from_local(data)
            except Exception:  # noqa: BLE001 - not a zip
                plates = []
            if not plates:
                raise HTTPException(400, "That 3MF isn't sliced (no plate G-code inside). In your slicer use "
                                         "Export plate sliced file (or Export all sliced file) and pick that.")
        name = await _ctl(drv.upload_file(data, p.name))
        plates = plates or await _ctl(drv.file_plates(name))
        return {"path": name, "plates": plates, "default": _default_maps(drv, plates)}

    @app.post("/api/printers/{pid}/start")
    async def panel_start(pid: str, body: dict, request: Request):
        drv = _drv(request, pid)
        mapping = [int(x) for x in (body.get("mapping") or [])][:32]
        msg = await _ctl(drv.start_file(str(body.get("path") or ""), int(body.get("plate") or 1), mapping,
                                        bool(body.get("bed_leveling", True))))
        log.info("printer %s: started %s plate %s", pid, body.get("path"), body.get("plate"))
        return {"ok": True, "message": msg}

    # ------------------------------------------------------------------ cameras
    NO_STORE = {"Cache-Control": "no-store"}

    def _feed(request: Request, pid: str):
        return mgr(request).cameras.feed(_cfg(request, pid))

    @app.get("/api/printers/{pid}/camera")
    async def camera_info(pid: str, request: Request):
        f = _feed(request, pid)
        return {"running": f.running, "label": f.label, "error": f.error, "viewers": f.viewers, "seq": f.seq,
                "player_url": f.player_url}

    # ------------------------------------------------------------------ U1 Remote Screen (extended firmware)
    def _screen_base(request: Request, pid: str) -> str:
        m = mgr(request)
        cfg = m.store.get(pid)
        st = m.status.get(pid)
        url = st.screen_url if st else None
        if not cfg or not url or not url.startswith(f"http://{cfg.host}") or not url.endswith("/screen/"):
            raise HTTPException(404, "Remote Screen isn't running on this printer")
        return url

    def _demo_screen(request: Request, pid: str) -> bool:
        cfg = mgr(request).store.get(pid)
        return bool(demo.ENABLED and cfg and cfg.driver.startswith("demo.") and (mgr(request).status.get(pid) or None)
                    and mgr(request).status[pid].screen_url)

    @app.get("/api/printers/{pid}/screen.png")
    async def screen_png(pid: str, request: Request):
        if _demo_screen(request, pid):                   # demo mode: a picture, nothing on the network
            png = demo.screen_png()
            if png:
                return Response(png, media_type="image/png", headers=NO_STORE)
        base = _screen_base(request, pid)
        try:
            png, etag = await asyncio.to_thread(remote_screen.snapshot, base, request.headers.get("if-none-match"))
        except remote_screen.ScreenError as e:
            raise HTTPException(502, str(e))
        hdr = {**NO_STORE, **({"ETag": etag} if etag else {})}
        if png is None:
            return Response(status_code=304, headers=hdr)
        return Response(png, media_type="image/png", headers=hdr)

    @app.post("/api/printers/{pid}/screen/touch")
    async def screen_touch(pid: str, body: ScreenTouch, request: Request):
        if _demo_screen(request, pid):                   # demo: touches go nowhere
            return Response(status_code=204)
        base = _screen_base(request, pid)
        try:
            await asyncio.to_thread(remote_screen.touch, base, body.a, body.x, body.y)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except remote_screen.ScreenError as e:
            raise HTTPException(502, str(e))
        return Response(status_code=204)

    @app.get("/api/printers/{pid}/camera.jpg")
    async def camera_snapshot(pid: str, request: Request, after: int = 0, wait: float = 1.5):
        """Newest frame (camera wall). after=<seq>: wait up to `wait` s for a newer one, else 204."""
        f = _feed(request, pid)
        try:
            f.lease()
        except CameraUnavailable as e:
            raise HTTPException(404, str(e))
        got = await f.next_frame(after, min(max(wait, 0.0), 5.0) if after and f.seq else FRAME_TIMEOUT_S)
        hdr = {**NO_STORE, "X-Frame-Seq": str(f.seq), "X-Camera-Source": f.label}
        if got is None:
            if f.seq and after:
                return Response(status_code=204, headers=hdr)
            raise HTTPException(503, f.error or "camera did not send a picture yet")
        return Response(got[1], media_type="image/jpeg", headers={**hdr, "X-Frame-Seq": str(got[0])})

    @app.get("/api/printers/{pid}/camera.mjpg")
    async def camera_stream(pid: str, request: Request):
        """Live MJPEG for one viewer (popup). The upstream is shared and closes after the last viewer."""
        f = _feed(request, pid)
        try:
            f.lease()           # checks the camera and starts it; the viewer is counted once streaming begins
        except CameraUnavailable as e:
            raise HTTPException(404, str(e))

        def part(img: bytes) -> bytes:
            return (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(img)).encode()
                    + b"\r\n\r\n" + img + b"\r\n")

        async def gen():
            seq, first = 0, True
            f.add_viewer()      # here, not above: a browser that leaves before the stream starts must not keep
            try:                # the camera running forever (finally only runs once the generator has started)
                while True:
                    # A browser shows a part once the next one starts. A camera whose picture doesn't change (dark
                    # chamber, idle printer) sends no new frames, so the popup sat on "Connecting…": send the
                    # first picture twice, and repeat the last one when nothing new came for 3 seconds.
                    got = await f.next_frame(seq, 3)
                    if await request.is_disconnected():
                        break
                    if got is None:
                        if f.frame:
                            yield part(f.frame)
                        continue
                    seq, img = got
                    yield part(img) + (part(img) if first else b"")
                    first = False
            finally:
                f.remove_viewer()
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame", headers=NO_STORE)

    def _named(request: Request, rows: list[dict]) -> list[dict]:
        """Job rows show each printer's current name (history follows the printer, not the name it had then)."""
        now = {usage_key(c): c.name for c in mgr(request).store.list()}
        for r in rows:
            r["printer_name"] = now.get(r["usage_key"]) or r["printer_name"]
        return rows

    def _usage_view(request: Request, cfg) -> dict:
        h = mgr(request).history
        u = h.usage(usage_key(cfg))
        u["recent"] = _named(request, h.jobs([u["key"]], limit=5))
        live = {usage_key(c) for c in mgr(request).store.list()}
        u["linkable"] = h.orphan_keys(live)
        return u

    @app.get("/api/printers/{pid}/usage")
    async def printer_usage(pid: str, request: Request):
        return _usage_view(request, _cfg(request, pid))

    @app.put("/api/printers/{pid}/usage")
    async def set_usage(pid: str, body: Baseline, request: Request):
        cfg = _cfg(request, pid)
        mgr(request).history.set_baseline(usage_key(cfg), None if body.hours is None else body.hours * 3600, body.jobs)
        return _usage_view(request, cfg)

    @app.post("/api/printers/{pid}/usage/accept-reported")
    async def accept_reported(pid: str, request: Request):
        cfg = _cfg(request, pid)
        try:
            mgr(request).history.accept_reported(usage_key(cfg))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return _usage_view(request, cfg)

    @app.post("/api/printers/{pid}/usage/link")
    async def link_history(pid: str, body: LinkHistory, request: Request):
        cfg = _cfg(request, pid)
        live = {usage_key(c) for c in mgr(request).store.list()}
        if body.key in live:
            raise HTTPException(400, "that history belongs to a printer on the dashboard")
        mgr(request).history.rekey(body.key, usage_key(cfg))
        return _usage_view(request, cfg)

    @app.get("/api/history")
    async def history(request: Request, printer_id: Optional[str] = None, result: Optional[str] = None,
                      limit: int = 50, before: Optional[int] = None):
        keys = None
        if printer_id:
            keys = [usage_key(_cfg(request, printer_id))]
        return _named(request, mgr(request).history.jobs(keys, result, min(max(limit, 1), 500), before))

    @app.get("/api/history/summary")
    async def history_summary(request: Request):
        h = mgr(request).history
        rows = []
        for cfg in mgr(request).store.list():
            u = h.usage(usage_key(cfg))
            rows.append({"printer_id": cfg.id, "name": cfg.name, **{k: u[k] for k in (
                "total_seconds", "total_jobs", "tracked_seconds", "tracked_jobs", "finished", "failed",
                "success_rate", "baseline_source")}, "audit_flagged": bool(u["audit"] and u["audit"]["flagged"])})
        fin, fail = sum(r["finished"] for r in rows), sum(r["failed"] for r in rows)
        return {"printers": rows, "fleet": {"total_seconds": sum(r["total_seconds"] for r in rows),
                                            "total_jobs": sum(r["total_jobs"] for r in rows),
                                            "finished": fin, "failed": fail,
                                            "success_rate": round(100 * fin / (fin + fail)) if fin + fail else None}}

    @app.get("/api/history.csv")
    async def history_csv(request: Request):
        import csv
        import io
        rows = _named(request, mgr(request).history.jobs(None, None, 100000, None))
        buf = io.StringIO()
        wr = csv.writer(buf)
        wr.writerow(["printer", "job", "file", "started_utc", "ended_utc", "result", "print_hours", "filament", "source"])
        for r in reversed(rows):
            wr.writerow([_cell(r["printer_name"]), _cell(r["job"]), _cell(r["file_name"]), r["started_at"],
                         r["ended_at"] or "", r["result"], round(r["print_seconds"] / 3600, 2),
                         _cell("; ".join(r["filament"])), r["source"]])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=print-history.csv"})

    @app.get("/api/tags")
    async def list_tags(request: Request):
        return mgr(request).tags()

    # ------------------------------------------------------------------ notifications
    @app.get("/api/notify")
    async def notify_get(request: Request):
        return mgr(request).notifier.view()

    @app.put("/api/notify/defaults")
    async def notify_defaults(body: NotifyDefaults, request: Request):
        n = mgr(request).notifier
        n.set_defaults(body.defaults)
        return n.view()

    @app.put("/api/notify/link")
    async def notify_link(body: NotifyLink, request: Request):
        n = mgr(request).notifier
        try:
            n.set_link(body.link)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return n.view()

    def _save_person(request: Request, pid: Optional[str], body: NotifyPerson):
        m = mgr(request)
        try:
            m.notifier.save_person(pid, body.name, [u.model_dump() for u in body.urls], body.all, body.printers,
                                   {c.id for c in m.store.list()})
        except ValueError as e:
            raise HTTPException(400, str(e))
        except KeyError:
            raise HTTPException(404, "person not found")
        return m.notifier.view()

    @app.post("/api/notify/people")
    async def notify_add(body: NotifyPerson, request: Request):
        return _save_person(request, None, body)

    @app.put("/api/notify/people/{person_id}")
    async def notify_update(person_id: str, body: NotifyPerson, request: Request):
        return _save_person(request, person_id, body)

    @app.delete("/api/notify/people/{person_id}")
    async def notify_delete(person_id: str, request: Request):
        n = mgr(request).notifier
        if not n.delete_person(person_id):
            raise HTTPException(404, "person not found")
        return n.view()

    @app.post("/api/notify/people/{person_id}/test")
    async def notify_test(person_id: str, body: NotifyTest, request: Request):
        try:
            ok, err = await mgr(request).notifier.test(person_id, body.url_id)
        except KeyError:
            raise HTTPException(404, "person not found")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": ok, "error": err}

    @app.put("/api/tags")
    async def set_tag(body: TagPrinters, request: Request):
        """Create a tag (it's kept even with no printers) and set exactly which printers have it."""
        try:
            return mgr(request).set_tag_printers(body.name, body.printers)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except KeyError:
            raise HTTPException(404, "printer not found")

    @app.post("/api/tags/retag")
    async def retag(body: Retag, request: Request):
        new = " ".join((body.new or "").split()) or None
        return {"changed": mgr(request).retag(body.old, new)}

    @app.delete("/api/printers/{pid}", status_code=204)
    async def remove_printer(pid: str, request: Request):
        if not await mgr(request).remove(pid):
            raise HTTPException(404, "printer not found")
        return Response(status_code=204)

    @app.put("/api/printers/order", status_code=204)
    async def reorder(body: Order, request: Request):
        try:
            mgr(request).reorder(body.ids)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return Response(status_code=204)

    @app.get("/api/printers/{pid}/thumbnail")
    async def thumbnail(pid: str):
        path = config.THUMB_DIR / f"{pid}.png"
        if not path.is_file():
            raise HTTPException(404, "no thumbnail")
        with path.open("rb") as fh:
            head = fh.read(12)
        media = "image/jpeg" if head[:3] == b"\xff\xd8\xff" else \
            "image/webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else "image/png"
        return FileResponse(path, media_type=media, headers={"Cache-Control": "max-age=86400"})

    # ------------------------------------------------------------------ live updates
    @app.get("/api/layout")
    async def get_layout(request: Request):
        return mgr(request).layout()

    @app.put("/api/locations")
    async def put_locations(body: Locations, request: Request):
        try:
            return mgr(request).set_locations([i.model_dump() for i in body.items], body.default)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.put("/api/dashboard")
    async def put_dashboard(body: Dashboard, request: Request):
        try:
            return mgr(request).set_dashboard(body.name, body.banner, body.tz)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/events")
    async def events(request: Request):
        m = mgr(request)
        q = m.subscribe()

        async def stream():
            try:
                yield _sse({"type": "printers", "printers": m.printers(), "layout": m.layout()})
                while True:
                    if await request.is_disconnected():
                        break
                    if not m.subscribed(q) and q.empty():
                        break                  # dropped for falling behind: end it, the browser reconnects fresh
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_S)
                    except asyncio.TimeoutError:
                        yield _sse({"type": "ping"})   # a real event, so the browser can tell a dead stream
                        continue
                    yield _sse(ev)
            finally:
                m.unsubscribe(q)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------------ AI connector (read-only MCP)
    @app.get("/api/connector")
    async def connector_get(request: Request):
        return request.app.state.connector.view()

    @app.post("/api/connector")
    async def connector_create(request: Request):
        c = request.app.state.connector
        token = c.create()
        return {**c.view(), "token": token}

    @app.delete("/api/connector", status_code=204)
    async def connector_delete(request: Request):
        request.app.state.connector.disable()
        return Response(status_code=204)

    MCP_MAX_BODY = 1 << 20

    @app.post("/mcp", include_in_schema=False)
    @app.post("/mcp/{path_token}", include_in_schema=False)
    async def mcp_endpoint(request: Request, path_token: Optional[str] = None):
        c = request.app.state.connector
        if not c.enabled:
            raise HTTPException(404, "The AI connector is off. Turn it on in Settings.")
        if c.throttled():
            return JSONResponse({"detail": "too many wrong tokens, try again in a minute"}, status_code=429,
                                headers={"Retry-After": "60"})
        if not c.check(c.token_from(request.headers.get("authorization"), request.headers.get("x-api-key"), path_token)):
            return JSONResponse({"detail": "missing or wrong token"}, status_code=401,
                                headers={"WWW-Authenticate": 'Bearer realm="pf-printfloor"'})
        body = await request.body()
        if len(body) > MCP_MAX_BODY:
            raise HTTPException(413, "request too large")
        try:
            msg = json.loads(body)
        except ValueError:
            return JSONResponse(mcp_server._err(None, -32700, "Parse error"), status_code=400)
        tools, name = request.app.state.mcp_tools, mgr(request).dashboard()["name"]
        if isinstance(msg, list):
            out = [r for r in [await mcp_server.handle(m, tools, name) for m in msg[:20]] if r]
        else:
            out = await mcp_server.handle(msg, tools, name)
        if not out:
            return Response(status_code=202)
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
    @app.api_route("/mcp/{path_token}", methods=["GET", "DELETE"], include_in_schema=False)
    async def mcp_other(path_token: Optional[str] = None):
        return Response(status_code=405, headers={"Allow": "POST"})

    # ------------------------------------------------------------------ Bambu account (optional)
    @app.get("/api/bambu-account")
    async def account_status(request: Request):
        acct = bambu_cloud.get_account()
        pending = state["pending_login"]
        return {"linked": bool(acct), "email": acct.email if acct else None,
                "state": acct.state if acct else None,
                "pending_step": pending["step"] if pending else None}

    @app.post("/api/bambu-account/login")
    async def account_login(body: CloudLogin, request: Request):
        cloud = bambu_cloud.BambuCloud(region=body.region)
        email = body.email.strip()
        try:
            await asyncio.to_thread(cloud.login, email, body.password)
        except bambu_cloud.NeedsEmailCode:
            state["pending_login"] = {"step": "email_code", "cloud": cloud, "email": email}
            return {"step": "email_code"}
        except bambu_cloud.NeedsTfa as e:
            state["pending_login"] = {"step": "tfa", "cloud": cloud, "email": email, "tfa_key": e.tfa_key}
            return {"step": "tfa"}
        except bambu_cloud.CloudError as e:
            raise HTTPException(400, str(e))
        return _finish_login(request, cloud, email)

    @app.post("/api/bambu-account/code")
    async def account_code(body: CloudCode, request: Request):
        p = state["pending_login"]
        if not p:
            raise HTTPException(400, "Start again: enter your email and password first")
        try:
            if p["step"] == "tfa":
                await asyncio.to_thread(p["cloud"].login_tfa, p["tfa_key"], body.code)
            else:
                await asyncio.to_thread(p["cloud"].login_with_code, p["email"], body.code)
        except bambu_cloud.CloudError as e:
            raise HTTPException(400, f"Code not accepted: {e}")
        return _finish_login(request, p["cloud"], p["email"])

    async def _account_devices() -> list[dict]:
        acct = bambu_cloud.get_account()
        if not acct or acct.state != "linked":
            raise HTTPException(409, "Sign in to your Bambu account first")
        try:
            return await asyncio.to_thread(acct.cloud.devices)
        except bambu_cloud.TokenExpired as e:
            acct._rejected(e)
            raise HTTPException(409, "Bambu stopped accepting the saved sign-in. Sign in again")
        except bambu_cloud.CloudError as e:
            raise HTTPException(502, f"Could not reach Bambu: {e}")

    @app.get("/api/bambu-account/printers")
    async def account_printers(request: Request):
        return mgr(request).account_printers(await _account_devices())

    @app.post("/api/bambu-account/printers")
    async def account_import(body: ImportBambu, request: Request):
        devices = await _account_devices()
        return await mgr(request).import_bambu(devices, [p.model_dump() for p in body.printers],
                                                 body.location)

    # Network search for U1 / Klipper printers: started by the user, polled for progress.
    @app.get("/api/anycubic/detect")
    async def anycubic_detect(host: str):
        """Read-only check of one address: Rinkhals (Moonraker), LAN Mode on / off, model."""
        from .drivers.anycubic import detect
        host = host.strip()
        if not host or len(host) > 253 or any(c in host for c in "/?#@ "):
            raise HTTPException(400, "enter the printer's IP address")
        return await asyncio.to_thread(detect, host, 4)

    # ---- Anycubic cloud (unofficial, bring your own Slicer Next credentials; docs/printers/anycubic.md)
    @app.get("/api/anycubic/cloud")
    async def anycubic_cloud_get():
        from .drivers.anycubic import cloud
        return cloud.creds().view()

    @app.put("/api/anycubic/cloud")
    async def anycubic_cloud_put(request: Request, body: dict):
        from .drivers.anycubic import cloud
        try:
            new = cloud.validate(body, cloud.creds())
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        mgr(request).store.set_app_setting(cloud.SETTING, new)
        cloud.reset_link()
        return cloud.creds().view()

    @app.delete("/api/anycubic/cloud")
    async def anycubic_cloud_delete(request: Request):
        from .drivers.anycubic import cloud
        mgr(request).store.delete_app_setting(cloud.SETTING)
        cloud.reset_link()
        return cloud.creds().view()

    @app.get("/api/anycubic/cloud/printers")
    async def anycubic_cloud_printers(request: Request):
        from .drivers.anycubic import cloud, driver_for_model, parse as ac_parse
        c = cloud.creds()
        if not c.complete:
            raise HTTPException(400, "Set up the Anycubic cloud first.")
        try:
            items = await asyncio.to_thread(cloud.list_printers, c)
        except DriverError as e:
            raise HTTPException(502, str(e)) from None
        added = {(p.settings.get("cloud_key")): p.id for p in mgr(request).store.list() if p.settings.get("cloud_key")}
        return [{**p, "driver": driver_for_model(p["model_id"]),
                 "model": p["model"] or ac_parse.model_name(p["model_id"]), "added_id": added.get(p["key"])}
                for p in items]

    @app.post("/api/discover/network", status_code=202)
    async def discover_start(request: Request):
        old = state.get("scan")
        if old and not old.done:
            old.cancel.set()
        job = klipper_scan.ScanJob()
        state["scan"] = job
        asyncio.get_running_loop().run_in_executor(None, job.run)
        return {"started": True}

    @app.get("/api/discover/network")
    async def discover_status(request: Request):
        job = state.get("scan")
        if not job:
            return {"done": True, "checked": 0, "total": 0, "found": [], "started": False}
        snap = job.snapshot()
        snap["found"] = mgr(request).mark_network(snap["found"])
        snap["started"] = True
        return snap

    @app.delete("/api/discover/network", status_code=204)
    async def discover_stop():
        job = state.get("scan")
        if job:
            job.cancel.set()
        return Response(status_code=204)

    @app.delete("/api/bambu-account", status_code=204)
    async def account_unlink(request: Request):
        state["pending_login"] = None
        mgr(request).store.delete_app_setting("bambu_cloud")
        mgr(request).set_bambu_account(None)
        return Response(status_code=204)

    def _finish_login(request: Request, cloud: bambu_cloud.BambuCloud, email: str) -> dict:
        state["pending_login"] = None
        m = mgr(request)
        bambu_cloud.save_link(m.store, email, cloud)
        m.set_bambu_account(bambu_cloud.account_from_store(m.store))
        return {"step": "done", "email": email}

    return app


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, separators=(',', ':'))}\n\n"
