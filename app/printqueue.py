"""Print Queue (PQ): what needs printing, and which printer it could go on next.

Simple on purpose. Every ticket is ONE print. The person sets everything on a ticket by hand; PQ only
suggests and never enforces anything. The only thing PQ reads from a file is its plate pictures.

- Categories (columns) are the person's own, each with a priority number (ties: board position).
- Tickets wait in a category until they are put on a printer's line-up (dragged there, or "Assign"); then
  they leave the queue. A finished, good print marks a ticket done.
- PrintFloor sees every print. The first print of a file shows up in the inbox (the printer reports the
  sliced file's name, the ticket has the raw file), the person links it once, and later prints of it are
  matched by name. Prints that match nothing wait in the inbox; it never interrupts.
- Printers come from PrintFloor; none are in PQ until added. Toolheads, color slots (live: AMS units move
  between machines) and size class are filled in from PrintFloor and can be changed by hand.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Optional

from .models import ConnState, JobState, PrinterStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS pq_categories (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    priority  INTEGER NOT NULL DEFAULT 1,
    position  INTEGER NOT NULL DEFAULT 0,
    sort      TEXT NOT NULL DEFAULT 'manual',      -- manual | az | za   (view only, remembered)
    filter    TEXT NOT NULL DEFAULT '{}'           -- {"max_colors": n, "multi": "any|multi|none", "sizes": [...]}
);
CREATE TABLE IF NOT EXISTS pq_printers (
    printer_id    TEXT PRIMARY KEY,                 -- PrintFloor printer id
    toolheads     INTEGER,                          -- set by hand (NULL = from PrintFloor)
    slots         INTEGER,
    size          TEXT,
    det_toolheads INTEGER,                          -- last seen in PrintFloor
    det_slots     INTEGER,
    position      INTEGER NOT NULL DEFAULT 0,
    added_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pq_tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    category_id TEXT,
    position    REAL NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'queued',     -- queued | assigned | done
    printer_id  TEXT,                               -- line-up it's on (assigned)
    line_pos    REAL,
    file_kind   TEXT NOT NULL DEFAULT 'none',       -- none | 3mf | stl | folder | path
    path_shown  TEXT,                               -- the path as the person sees / copies it
    loc_id      TEXT,                               -- file location (when PrintFloor can read the file)
    rel_path    TEXT,
    plate       INTEGER,
    picked      INTEGER NOT NULL DEFAULT 0,         -- plate chosen in the picker (name gets ": plate N")
    match_key   TEXT NOT NULL,                      -- what a linked print name points at
    colors      INTEGER,
    multi       INTEGER NOT NULL DEFAULT 0,
    min_size    TEXT,
    due         TEXT,
    customer    TEXT,
    order_no    TEXT,
    notes       TEXT,
    card_fields TEXT,                               -- JSON list, NULL = the defaults
    created_at  TEXT NOT NULL,
    done_at     TEXT,
    done_printer TEXT,
    done_job_id INTEGER,
    deleted_at  TEXT
);
CREATE INDEX IF NOT EXISTS ix_pq_tickets_status ON pq_tickets(status, deleted_at);
CREATE TABLE IF NOT EXISTS pq_memory (
    key      TEXT PRIMARY KEY,                      -- file key (name) or file key + '#' + plate (settings)
    value    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pq_links (
    print_name TEXT PRIMARY KEY,                    -- normalized name the printer reports
    match_key  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pq_customers (            -- 0.7.10: customers across time; tickets point by name
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email      TEXT,
    phone      TEXT,
    source     TEXT,                                 -- how they found us: FB Marketplace, Shopify, a market ...
    notes      TEXT,
    ext_ref    TEXT,                                 -- later: a store's customer id (Shopify ...)
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pq_inbox (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       INTEGER,
    printer_id   TEXT,
    printer_name TEXT,
    print_name   TEXT NOT NULL,
    ended_at     TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open'       -- open | resolved
);
"""
SETTINGS_KEY = "print_queue"
DEFAULT_CATEGORIES = [("Next", 1), ("Customer", 2), ("Resupply", 3), ("Filler", 4)]
DEFAULT_COLORS = {"Customer": "#22C55E"}    # tickets lined up on a printer show their category's color as a bar
SIZES = ["Mini", "Standard", "Large", "XL"]
CARD_FIELDS = ["due", "customer", "colors", "multi", "size", "notes", "path"]
SORTS = ("manual", "az", "za", "due")
# color slots per filament unit when the printer lists fewer (some report only loaded slots)
UNIT_SLOTS = {"AMS": 4, "AMS 2 Pro": 4, "AMS Lite": 4, "AMS HT": 1, "Canvas": 4}
NOT_COLOR_UNITS = {"external", "slicer"}
OPTIONS_SHOWN = 8
MAX_ENTRIES = 2000
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MODEL_EXTS = {".3mf": "3mf", ".stl": "stl", ".obj": "obj", ".step": "step", ".stp": "step"}   # shown in Browse
PRINT_EXTS = {".3mf": "3mf", ".gcode": "gcode"}   # Browse from the control panel: files a printer can print
THUMB_CACHE_MAX = 3000                       # cached Browse pictures kept on disk (oldest removed first)
UNDO_KEEP = timedelta(days=1)
_PLATE_RE = re.compile(r"^Metadata/plate_(\d+)\.png$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def norm_name(name: Optional[str]) -> str:
    """Print names as printers report them: case and spacing differ, and some add '.gcode.3mf' etc."""
    n = " ".join((name or "").strip().split()).lower()
    for ext in (".gcode.3mf", ".3mf", ".gcode", ".bgcode"):
        if n.endswith(ext):
            n = n[: -len(ext)]
    return n


def _clean(text: Any, limit: int) -> Optional[str]:
    t = " ".join(str(text or "").split())[:limit]
    return t or None


class PQError(ValueError):
    pass


# --------------------------------------------------------------------------- files
def plates_of(path: Path) -> list[int]:
    """Plate numbers in a 3MF: every plate listed in Metadata/model_settings.config (Bambu Studio / Orca list all
    plates there, sliced or not) plus any with a picture (Metadata/plate_N.png). An unsliced project often has a
    picture for plate 1 only."""
    nums: set[int] = set()
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "Metadata/model_settings.config" in names and \
                    z.getinfo("Metadata/model_settings.config").file_size <= 8 * 1024 * 1024:
                try:
                    root = ET.fromstring(z.read("Metadata/model_settings.config"))
                    for plate in root.iter("plate"):
                        for md in plate.findall("metadata"):
                            if md.get("key") == "plater_id" and (md.get("value") or "").isdigit():
                                nums.add(int(md.get("value")))
                except ET.ParseError:
                    pass
    except (zipfile.BadZipFile, OSError, KeyError):
        return []
    nums |= {int(m.group(1)) for n in names if (m := _PLATE_RE.match(n))}
    nums = sorted(n for n in nums if 0 < n < 1000)
    if not nums and "Metadata/thumbnail.png" in names:
        return [1]
    return nums


_REL_THUMB = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"
_REL_COVER = ("http://schemas.bambulab.com/package/2021/cover-thumbnail-middle",
              "http://schemas.bambulab.com/package/2021/cover-thumbnail-small")
_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")


def _project_image_name(z: zipfile.ZipFile, names: set[str]) -> Optional[str]:
    """The project's own picture, in the order Windows Explorer / Bambu Studio show it:
    the package thumbnail in _rels/.rels (MakerWorld: the project photo), Bambu's cover thumbnail,
    the first picture in Auxiliaries/Model Pictures, then Metadata/thumbnail.png."""
    if "_rels/.rels" in names:
        try:
            root = ET.fromstring(z.read("_rels/.rels"))
            rels = {r.get("Type"): (r.get("Target") or "").lstrip("/") for r in root}
        except (ET.ParseError, KeyError, zipfile.BadZipFile):
            rels = {}
        for t in (_REL_THUMB, *_REL_COVER):
            if rels.get(t) in names and rels[t].lower().endswith(_IMG_EXT):
                return rels[t]
    pics = sorted(n for n in names if n.startswith("Auxiliaries/Model Pictures/") and n.lower().endswith(_IMG_EXT))
    if pics:
        return pics[0]
    return "Metadata/thumbnail.png" if "Metadata/thumbnail.png" in names else None


def plate_image(path: Path, plate: Optional[int]) -> Optional[bytes]:
    """A plate's picture (Metadata/plate_N.png), or with no plate the project's own picture (falling back to
    plate 1). PNG, JPEG or WebP."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            # a plate with no picture of its own (unsliced project: often only plate 1 has one) gets the project's
            want = ([f"Metadata/plate_{plate}.png"] if plate else []) + [_project_image_name(z, names)]
            if not plate or f"Metadata/plate_{plate}.png" in names:
                want.append("Metadata/plate_1.png")
            for n in want:
                if n and n in names:
                    info = z.getinfo(n)
                    if info.file_size > MAX_IMAGE_BYTES:
                        return None
                    return z.read(n)
    except (zipfile.BadZipFile, OSError, KeyError):
        return None
    return None


def image_type(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def file_version(path: Path) -> Optional[str]:
    """Changes whenever the file is saved again: modified time + size."""
    try:
        st = path.stat()
    except OSError:
        return None
    return f"{st.st_mtime_ns:x}-{st.st_size:x}"


def cached_plate_image(path: Path, plate: Optional[int], cache_dir: Path) -> Optional[bytes]:
    """plate_image, kept on disk by path + modified time + size, so big folders in Browse's Icons view open fast
    and a file saved again gets a new picture. A file without a picture is remembered too (empty file)."""
    v = file_version(path)
    if v is None:
        return None
    key = hashlib.sha1(f"v3|{path}|{plate or ''}|{v}".encode()).hexdigest()   # v3: plate w/o picture = project picture
    f = cache_dir / f"{key}.png"
    try:
        data = f.read_bytes()
        return data or None
    except OSError:
        pass
    data = plate_image(path, plate)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data or b"")
        files = list(cache_dir.glob("*.png"))
        if len(files) > THUMB_CACHE_MAX:
            files.sort(key=lambda x: x.stat().st_mtime)
            for old in files[:len(files) - THUMB_CACHE_MAX]:
                old.unlink(missing_ok=True)
    except OSError:
        pass
    return data


def first_3mf(folder: Path) -> Optional[Path]:
    try:
        for p in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file() and p.suffix.lower() == ".3mf" and not p.name.startswith("."):
                return p
    except OSError:
        return None
    return None


def kind_of(path: Path) -> str:
    if path.is_dir():
        return "folder"
    return {".3mf": "3mf", ".stl": "stl"}.get(path.suffix.lower(), "path")


# --------------------------------------------------------------------------- printers
def detect_toolheads(st: Optional[PrinterStatus]) -> Optional[int]:
    if not st or st.connection != ConnState.ONLINE:
        return None
    tools = [t for t in st.temps if re.fullmatch(r"tool\d+", t.key)]
    return len(tools) if len(tools) > 1 else 1


def detect_slots(st: Optional[PrinterStatus]) -> Optional[int]:
    """Color slots right now: every AMS / Canvas / toolhead slot, loaded or empty. The external spool counts
    only when nothing else is attached (a print can't use an AMS and the external spool together)."""
    if not st or st.connection != ConnState.ONLINE:
        return None
    n = 0
    for u in st.filament:
        if u.id in NOT_COLOR_UNITS or u.kind in ("External spool", "From slicer"):
            continue
        n += max(len(u.slots), UNIT_SLOTS.get(u.kind, 0))
    return n or 1


def default_size(model: Optional[str]) -> str:
    return "Mini" if model and "mini" in model.lower() else "Standard"


def clean_tags(raw) -> list[str]:
    """Tags typed on a ticket: a list or "a, b" text; trimmed, max 30 characters, 12 tags, no repeats (any case)."""
    if isinstance(raw, str):
        raw = raw.split(",")
    out, seen = [], set()
    for t in raw or []:
        t = " ".join(str(t).split())[:30]
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t)
    return out[:12]


def warnings_for(t: dict, prn: dict) -> list[str]:
    out = []
    if t.get("colors") and prn.get("slots") and t["colors"] > prn["slots"]:
        out.append(f"Needs {t['colors']} colors, has {prn['slots']}")
    if t.get("multi") and prn.get("toolheads") == 1:
        out.append("Multi-toolhead preferred")
    if t.get("min_size") in SIZES and prn.get("size") in SIZES and SIZES.index(t["min_size"]) > SIZES.index(prn["size"]):
        out.append(f"Needs {t['min_size']}")
    return out


# --------------------------------------------------------------------------- path mapping (compose file)
ENV_PATHS = "PQ_PATHS"


def env_locations() -> list[dict]:
    """PQ_PATHS maps paths as your computers show them to folders this server can read, e.g.
    PQ_PATHS='Y:\\=/models' or several separated by ';'  ('Y:\\3DPrint=/models;/Volumes/3D=/mac3d')."""
    out = []
    for part in (os.environ.get(ENV_PATHS) or "").split(";"):
        if "=" not in part:
            continue
        shown, server = (x.strip().strip('"').strip("'") for x in part.rsplit("=", 1))
        if not shown or not server.startswith("/"):
            continue
        out.append({"id": "p" + re.sub(r"[^a-z0-9]+", "-", server.lower()).strip("-"),
                    "name": shown, "path": server, "show_as": shown, "env": True})
    return out


# --------------------------------------------------------------------------- the queue
class PrintQueue:
    def __init__(self, db: sqlite3.Connection, lock: threading.Lock, get_setting: Callable, set_setting: Callable):
        self.db, self.lock = db, lock
        self._get_setting, self._set_setting = get_setting, set_setting
        with self.lock:
            self.db.executescript(SCHEMA)
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(pq_categories)")}
            if "color" not in cols:                       # 0.7.2: category color (bar on lined-up tickets)
                self.db.execute("ALTER TABLE pq_categories ADD COLUMN color TEXT")
                for name, col in DEFAULT_COLORS.items():
                    self.db.execute("UPDATE pq_categories SET color = ? WHERE name = ?", (col, name))
            tcols = {r[1] for r in self.db.execute("PRAGMA table_info(pq_tickets)")}
            for c in ("fail_at", "fail_printer", "fail_result"):   # 0.7.8: last failed / cancelled try
                if c not in tcols:
                    self.db.execute(f"ALTER TABLE pq_tickets ADD COLUMN {c} TEXT")
            if "tags" not in tcols:                                # 0.7.9: free-typed tags, JSON list
                self.db.execute("ALTER TABLE pq_tickets ADD COLUMN tags TEXT")
            if "img_v" not in tcols:                               # 0.7.11: version of the file its picture is from
                self.db.execute("ALTER TABLE pq_tickets ADD COLUMN img_v TEXT")
            if "project_id" not in tcols:                          # 0.7.12: tickets for the plates of one project
                self.db.execute("ALTER TABLE pq_tickets ADD COLUMN project_id TEXT")
            # 0.7.10: every customer name already on a ticket gets a customer record
            self.db.execute("INSERT OR IGNORE INTO pq_customers (name, created_at) SELECT customer, MIN(created_at) "
                            "FROM pq_tickets WHERE customer IS NOT NULL AND customer != '' GROUP BY customer COLLATE NOCASE")
            if not self.db.execute("SELECT 1 FROM pq_categories LIMIT 1").fetchone():
                for i, (name, prio) in enumerate(DEFAULT_CATEGORIES):
                    self.db.execute("INSERT INTO pq_categories (id, name, priority, position, color) VALUES (?, ?, ?, ?, ?)",
                                    (uuid.uuid4().hex[:10], name, prio, i, DEFAULT_COLORS.get(name)))
            self.db.commit()

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict[str, Any]:
        v = self._get_setting(SETTINGS_KEY) or {}
        env = env_locations()
        return {"enabled": v.get("enabled", True) is not False,
                # compose-file mappings first, then any set in the app (older tickets keep their pictures)
                "locations": env + [l for l in (v.get("locations") or []) if l.get("id") not in {e["id"] for e in env}],
                "saved_locations": v.get("locations") or [],
                "env_locations": env,
                "done_days": int(v.get("done_days") or 3),
                # how often pictures are checked against their files (minutes; 0 = never)
                "image_check_min": int(v["image_check_min"]) if v.get("image_check_min") is not None else 10,
                # 0.8.0: the Inbox (prints PrintQueue couldn't match) is off until wanted; prints are still collected
                "show_inbox": bool(v.get("show_inbox", False)),
                "card_defaults": [f for f in (v.get("card_defaults") or []) if f in CARD_FIELDS]}

    def set_settings(self, enabled: Optional[bool] = None, locations: Optional[list[dict]] = None,
                     done_days: Optional[int] = None, card_defaults: Optional[list[str]] = None,
                     image_check_min: Optional[int] = None, show_inbox: Optional[bool] = None) -> dict[str, Any]:
        cur = self.settings()
        cur["locations"] = cur.pop("saved_locations")
        cur.pop("env_locations", None)
        if enabled is not None:
            cur["enabled"] = bool(enabled)
        if done_days is not None:
            cur["done_days"] = max(0, min(int(done_days), 365))
        if image_check_min is not None:
            cur["image_check_min"] = max(0, min(int(image_check_min), 1440))
        if show_inbox is not None:
            cur["show_inbox"] = bool(show_inbox)
        if card_defaults is not None:
            cur["card_defaults"] = [f for f in card_defaults if f in CARD_FIELDS]
        if locations is not None:
            out, seen = [], set()
            for loc in locations:
                name = _clean(loc.get("name"), 60)
                path = (loc.get("path") or "").strip()
                if not name or not path:
                    raise PQError("Each file location needs a name and a folder.")
                if not Path(path).is_absolute():
                    raise PQError(f"{name}: the folder must be a full path on the server, e.g. /models")
                lid = loc.get("id") or uuid.uuid4().hex[:8]
                if lid in seen:
                    continue
                seen.add(lid)
                out.append({"id": lid, "name": name, "path": path,
                            "show_as": (loc.get("show_as") or "").strip()[:200]})
            cur["locations"] = out
        self._set_setting(SETTINGS_KEY, cur)
        return cur

    def _loc(self, loc_id: Optional[str]) -> dict:
        loc = next((x for x in self.settings()["locations"] if x["id"] == loc_id), None)
        if not loc:
            raise PQError("unknown file location")
        return loc

    # ------------------------------------------------------------------ paths
    def resolve(self, loc_id: str, rel: str) -> Path:
        """A path inside a file location, refusing anything that steps outside it."""
        root = Path(self._loc(loc_id)["path"]).resolve()
        rel = (rel or "").replace("\\", "/").strip("/")
        target = (root / rel).resolve() if rel else root
        if target != root and root not in target.parents:
            raise PQError("that path is outside the file location")
        return target

    @staticmethod
    def shown(loc: dict, rel: str) -> str:
        """How the person sees the path: the location's "show as" prefix + the rest, in that prefix's style."""
        prefix = loc.get("show_as") or loc["path"]
        rel = (rel or "").replace("\\", "/").strip("/")
        if not rel:
            return prefix
        win = "\\" in prefix or re.match(r"^[A-Za-z]:", prefix)
        sep = "\\" if win else "/"
        return prefix.rstrip("\\/") + sep + rel.replace("/", sep)

    def from_pasted(self, text: str) -> tuple[Optional[str], Optional[str]]:
        """A pasted path that falls inside a location ('Y:\\3DPrint\\x.3mf' with Y:\\3DPrint shown as the
        location) -> (location id, relative path); else (None, None)."""
        t = text.strip().strip('"').replace("\\", "/")
        for loc in self.settings()["locations"]:
            for prefix in filter(None, (loc.get("show_as"), loc["path"])):
                p = prefix.replace("\\", "/").rstrip("/")
                if t.lower() == p.lower() or t.lower().startswith(p.lower() + "/"):
                    return loc["id"], t[len(p):].strip("/")
        return None, None

    def browse(self, loc_id: Optional[str], rel: str = "", kinds: str = "models") -> dict[str, Any]:
        if not loc_id:
            return {"loc": None, "path": "", "shown": "",
                    "entries": [{"name": l.get("show_as") or l["name"], "loc": l["id"], "path": "", "kind": "location",
                                 "shown": self.shown(l, "")} for l in self.settings()["locations"]]}
        loc = self._loc(loc_id)
        folder = self.resolve(loc_id, rel)
        if not folder.is_dir():
            raise PQError("folder not found (is it mounted into the container?)")
        root = Path(loc["path"]).resolve()
        entries = []
        try:
            items = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as e:
            raise PQError(f"can't read that folder: {e.strerror or e}") from e
        for p in items:
            if p.name.startswith(".") or len(entries) >= MAX_ENTRIES:
                continue
            try:
                k = kind_of(p)
                rp = p.resolve()
            except OSError:
                continue
            if rp != root and root not in rp.parents:
                continue                                   # links pointing outside the location
            ek = "folder" if k == "folder" else (PRINT_EXTS if kinds == "print" else MODEL_EXTS).get(p.suffix.lower())
            if ek:
                rel_p = rp.relative_to(root).as_posix()
                e = {"name": p.name, "loc": loc_id, "path": rel_p, "kind": ek, "shown": self.shown(loc, rel_p)}
                if ek == "3mf":
                    e["v"] = file_version(p)
                entries.append(e)
        rel_now = folder.relative_to(root).as_posix() if folder != root else ""
        return {"loc": loc_id, "loc_name": loc.get("show_as") or loc["name"], "path": rel_now,
                "shown": self.shown(loc, rel_now),
                "parent": (None if folder == root else (folder.parent.relative_to(root).as_posix()
                                                         if folder.parent != root else "")),
                "entries": entries}

    def file_info(self, loc_id: Optional[str], rel: Optional[str], pasted: Optional[str]) -> dict[str, Any]:
        """What the New box needs for a picked or pasted path: kind, plates, path as shown, remembered values.
        A pasted path inside a mapped folder is read from the server (plate pictures); anything else, or a
        file the server can't find, is kept exactly as typed."""
        typed = (pasted or "").strip().strip('"')
        if typed and not loc_id:
            loc_id, rel = self.from_pasted(typed)
        p = None
        if loc_id:
            loc = self._loc(loc_id)
            p = self.resolve(loc_id, rel or "")
            if not p.exists():
                if not typed:
                    raise PQError("file not found")
                p = None
        if p is not None:
            kind = kind_of(p)
            plates = plates_of(p) if kind == "3mf" else []
            key = self.file_key(loc_id, rel or "", None)
            name = p.stem if kind != "folder" else p.name
            info = {"loc": loc_id, "path": p.relative_to(Path(loc["path"]).resolve()).as_posix(),
                    "shown": typed[:500] or self.shown(loc, rel or ""), "kind": kind, "plates": plates,
                    "readable": True}
        else:
            if not typed:
                raise PQError("paste a path")
            pp = PureWindowsPath(typed) if "\\" in typed or re.match(r"^[A-Za-z]:", typed) else PurePosixPath(typed)
            name = pp.stem if pp.suffix else pp.name
            kind = {".3mf": "3mf", ".stl": "stl"}.get(pp.suffix.lower(), "path")
            key = self.file_key(None, None, typed)
            info = {"loc": None, "path": None, "shown": typed[:500], "kind": kind, "plates": [], "readable": False,
                    "mapped": bool(loc_id)}
        mem = self._mem(key) or {}
        info["key"] = key
        info["name"] = mem.get("name") or name
        info["remembered"] = bool(mem.get("name"))
        info["rows"] = {str(pl): self._mem(f"{key}#{pl}") or {} for pl in (info["plates"] or [""])}
        return info

    @staticmethod
    def file_key(loc_id: Optional[str], rel: Optional[str], pasted: Optional[str]) -> str:
        if loc_id:
            return f"loc:{loc_id}:{(rel or '').strip('/')}"
        return "path:" + (pasted or "").strip().strip('"').replace("\\", "/").lower()

    def _mem(self, key: str) -> Optional[dict]:
        with self.lock:
            r = self.db.execute("SELECT value FROM pq_memory WHERE key = ?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def _remember(self, key: str, value: dict) -> None:
        with self.lock:
            self.db.execute("INSERT INTO pq_memory (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                            "value = excluded.value", (key, json.dumps(value)))
            self.db.commit()

    def refresh_images(self) -> int:
        """Pictures follow their files. For every ticket still on the board (waiting, lined up, done inside the done
        window): a file saved again (new modified time / size) gets a new picture version, so browsers fetch it
        again; a pasted path that wasn't found before but now is (file copied in later) gets its picture. The
        link to its prints (match key) never changes. Returns how many tickets changed."""
        cut = _iso(_now() - timedelta(days=self.settings()["done_days"]))
        rows = self._rows("deleted_at IS NULL AND (status != 'done' OR done_at >= ?)", (cut,))
        changes: list[tuple[int, dict]] = []
        for t in rows:
            sets: dict[str, Any] = {}
            if not t["loc_id"] and t["path_shown"] and t["file_kind"] not in ("none",):
                loc, rel = self.from_pasted(t["path_shown"])
                if loc:
                    try:
                        info = self.file_info(loc, rel, None)
                    except (PQError, OSError):
                        info = None
                    if info and info.get("loc"):
                        sets.update(loc_id=info["loc"], rel_path=info["path"], file_kind=info["kind"])
                        t = {**t, **sets}
            src = self.image_path(t) if t.get("loc_id") else None
            v = file_version(src[0]) if src else None
            if v != t.get("img_v"):
                sets["img_v"] = v
            if sets:
                changes.append((t["id"], sets))
        if changes:
            with self.lock:
                for tid, sets in changes:
                    self.db.execute(f"UPDATE pq_tickets SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
                                    (*sets.values(), tid))
                self.db.commit()
        return len(changes)

    def image_path(self, t: dict) -> Optional[tuple[Path, Optional[int]]]:
        if not t.get("loc_id"):
            return None
        try:
            p = self.resolve(t["loc_id"], t.get("rel_path") or "")
        except PQError:
            return None
        if t["file_kind"] == "folder":
            f = first_3mf(p)
            return (f, None) if f else None
        if t["file_kind"] == "3mf":
            return p, t.get("plate")
        return None

    # ------------------------------------------------------------------ categories
    def categories(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id, name, priority, position, sort, filter, color FROM pq_categories "
                                   "ORDER BY position").fetchall()
        return [{"id": r[0], "name": r[1], "priority": r[2], "position": r[3], "sort": r[4],
                 "filter": json.loads(r[5] or "{}"), "color": r[6] or None} for r in rows]

    def set_categories(self, items: list[dict], moves: Optional[dict[str, str]] = None) -> list[dict]:
        """Whole list in board order. Removed categories' tickets go where `moves` says (else the first)."""
        if not items:
            raise PQError("keep at least one category")
        old = {c["id"] for c in self.categories()}
        keep, new_rows = set(), []
        for i, it in enumerate(items):
            name = _clean(it.get("name"), 40)
            if not name:
                raise PQError("each category needs a name")
            cid = it.get("id") if it.get("id") in old else uuid.uuid4().hex[:10]
            keep.add(cid)
            col = (it.get("color") or "").strip()
            col = col.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", col) else None
            new_rows.append((cid, name, max(1, min(int(it.get("priority") or 1), 999)), i, it.get("ref"), col))
        gone = old - keep
        moves = moves or {}
        ref_ids = {r[4]: r[0] for r in new_rows if r[4]}
        with self.lock:
            for cid, name, prio, pos, _ref, col in new_rows:
                self.db.execute("INSERT INTO pq_categories (id, name, priority, position, color) VALUES (?, ?, ?, ?, ?) "
                                "ON CONFLICT(id) DO UPDATE SET name = excluded.name, priority = excluded.priority, "
                                "position = excluded.position, color = excluded.color", (cid, name, prio, pos, col))
            for cid in gone:
                to = moves.get(cid)
                to = ref_ids.get(to, to)
                if to not in keep:
                    to = new_rows[0][0]
                self.db.execute("UPDATE pq_tickets SET category_id = ?, position = position + 100000 "
                                "WHERE category_id = ?", (to, cid))
                self.db.execute("DELETE FROM pq_categories WHERE id = ?", (cid,))
            self.db.commit()
        return self.categories()

    def set_view(self, cat_id: str, sort: str, flt: dict) -> None:
        if sort not in SORTS:
            raise PQError("unknown sort")
        f: dict[str, Any] = {}
        if flt.get("max_colors"):
            f["max_colors"] = max(1, min(int(flt["max_colors"]), 99))
        if flt.get("multi") in ("multi", "none"):
            f["multi"] = flt["multi"]
        if flt.get("group") == "customer":
            f["group"] = "customer"
        sizes = [s for s in flt.get("sizes") or [] if s in SIZES]
        if sizes:
            f["sizes"] = sizes
        with self.lock:
            cur = self.db.execute("UPDATE pq_categories SET sort = ?, filter = ? WHERE id = ?",
                                  (sort, json.dumps(f), cat_id))
            self.db.commit()
        if not cur.rowcount:
            raise KeyError(cat_id)

    def _cat_rank(self) -> dict[str, tuple]:
        return {c["id"]: (c["priority"], c["position"]) for c in self.categories()}

    # ------------------------------------------------------------------ tickets
    COLS = ("id, name, category_id, position, status, printer_id, line_pos, file_kind, path_shown, loc_id, rel_path, "
            "plate, picked, match_key, colors, multi, min_size, due, customer, order_no, notes, card_fields, "
            "created_at, done_at, done_printer, done_job_id, deleted_at, fail_at, fail_printer, fail_result, tags, img_v, "
            "project_id")

    def _rows(self, where: str, args: tuple = ()) -> list[dict]:
        names = [c.strip() for c in self.COLS.split(",")]
        with self.lock:
            rows = self.db.execute(f"SELECT {self.COLS} FROM pq_tickets WHERE {where}", args).fetchall()
        out = []
        for r in rows:
            d = dict(zip(names, r))
            d["multi"] = bool(d["multi"])
            d["picked"] = bool(d["picked"])
            d["card_fields"] = json.loads(d["card_fields"]) if d["card_fields"] else None
            d["tags"] = json.loads(d["tags"]) if d["tags"] else []
            d["has_image"] = bool(d["loc_id"] and d["file_kind"] in ("3mf", "folder"))
            out.append(d)
        return out

    def customer_names(self) -> list[str]:
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT name FROM pq_customers ORDER BY name COLLATE NOCASE")]

    def all_tags(self) -> list[str]:
        """Every tag on a ticket that isn't deleted, A-Z (for suggestions and the board's tag filter)."""
        seen: dict[str, str] = {}
        with self.lock:
            for (raw,) in self.db.execute("SELECT tags FROM pq_tickets WHERE deleted_at IS NULL AND tags IS NOT NULL "
                                          "AND tags != '[]'"):
                for t in json.loads(raw):
                    seen.setdefault(t.casefold(), t)
        return sorted(seen.values(), key=str.casefold)

    # ------------------------------------------------------------------ customers
    CUST_FIELDS = {"email": 120, "phone": 40, "source": 60, "notes": 2000}

    def _ensure_customer(self, name) -> None:
        name = _clean(name, 80)
        if name:
            with self.lock:
                self.db.execute("INSERT OR IGNORE INTO pq_customers (name, created_at) VALUES (?, ?)", (name, _iso(_now())))
                self.db.commit()

    def _cust(self, cid: int) -> dict:
        with self.lock:
            r = self.db.execute("SELECT id, name, email, phone, source, notes, ext_ref, created_at FROM pq_customers "
                                "WHERE id = ?", (cid,)).fetchone()
        if not r:
            raise KeyError(cid)
        return dict(zip(("id", "name", "email", "phone", "source", "notes", "ext_ref", "created_at"), r))

    def customers(self) -> dict:
        """Every customer with what they've had printed, newest activity first, plus totals per source (where to
        spend advertising time). An order = one order no.; tickets without one count one order per day made."""
        with self.lock:
            custs = self.db.execute("SELECT id, name, email, phone, source, notes, created_at FROM pq_customers").fetchall()
            rows = self.db.execute("SELECT customer, order_no, substr(created_at, 1, 10), status, created_at, done_at "
                                   "FROM pq_tickets WHERE deleted_at IS NULL AND customer IS NOT NULL AND customer != ''"
                                   ).fetchall()
        stats: dict[str, dict] = {}
        for cust, order_no, day, status, created, done in rows:
            s = stats.setdefault(cust.casefold(), {"orders": set(), "done": 0, "open": 0, "last": ""})
            s["orders"].add(f"#{order_no}" if order_no else f"@{day}")
            s["done" if status == "done" else "open"] += 1
            s["last"] = max(s["last"], done or created or "")
        out, by_src = [], {}
        for cid, name, email, phone, source, notes, created in custs:
            s = stats.get(name.casefold(), {"orders": set(), "done": 0, "open": 0, "last": ""})
            c = {"id": cid, "name": name, "email": email, "phone": phone, "source": source, "notes": notes,
                 "orders": len(s["orders"]), "prints_done": s["done"], "open": s["open"], "last": s["last"] or created}
            out.append(c)
            t = by_src.setdefault(source or "", {"source": source or "", "customers": 0, "repeat": 0, "orders": 0,
                                                 "prints_done": 0})
            t["customers"] += 1
            t["repeat"] += c["orders"] > 1
            t["orders"] += c["orders"]
            t["prints_done"] += c["prints_done"]
        out.sort(key=lambda c: c["last"], reverse=True)
        srcs = sorted(by_src.values(), key=lambda t: (t["source"] == "", -t["orders"], t["source"].casefold()))
        return {"customers": out, "sources": srcs}

    def customer(self, cid: int) -> dict:
        c = self._cust(cid)
        c["tickets"] = sorted(self._rows("deleted_at IS NULL AND customer = ? COLLATE NOCASE", (c["name"],)),
                              key=lambda t: (t["done_at"] or t["created_at"] or ""), reverse=True)
        return c

    def save_customer(self, cid: Optional[int], body: dict) -> dict:
        """New (cid None) or changed customer. A new name is also changed on all their tickets."""
        sets = {k: _clean(body.get(k), n) for k, n in self.CUST_FIELDS.items() if k in body}
        if "notes" in body:
            sets["notes"] = (body.get("notes") or "").strip()[:2000] or None
        name = _clean(body.get("name"), 80) if "name" in body else None
        with self.lock:
            if cid is None:
                if not name:
                    raise PQError("give the customer a name")
                if self.db.execute("SELECT 1 FROM pq_customers WHERE name = ?", (name,)).fetchone():
                    raise PQError(f"there's already a customer called {name}")
                cid = self.db.execute("INSERT INTO pq_customers (name, created_at) VALUES (?, ?)",
                                      (name, _iso(_now()))).lastrowid
            else:
                old = self.db.execute("SELECT name FROM pq_customers WHERE id = ?", (cid,)).fetchone()
                if not old:
                    raise KeyError(cid)
                if "name" in body:
                    if not name:
                        raise PQError("give the customer a name")
                    clash = self.db.execute("SELECT id FROM pq_customers WHERE name = ? AND id != ?", (name, cid)).fetchone()
                    if clash:
                        raise PQError(f"there's already a customer called {name}")
                    sets["name"] = name
                    self.db.execute("UPDATE pq_tickets SET customer = ? WHERE customer = ? COLLATE NOCASE", (name, old[0]))
            if sets:
                self.db.execute(f"UPDATE pq_customers SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
                                (*sets.values(), cid))
            self.db.commit()
        return self.customer(cid)

    def ticket(self, tid: int) -> dict:
        rows = self._rows("id = ?", (tid,))
        if not rows:
            raise KeyError(tid)
        return rows[0]

    def _next_pos(self, cat_id: str) -> float:
        with self.lock:
            r = self.db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM pq_tickets WHERE category_id = ? "
                                "AND status = 'queued' AND deleted_at IS NULL", (cat_id,)).fetchone()
        return float(r[0])

    def create(self, body: dict) -> list[dict]:
        """One ticket per copy of each plate row. body: name, category_id, source {loc, path, pasted}, rows
        [{plate, colors, multi, min_size, copies}], due, customer, order_no, notes, tags."""
        tags = clean_tags(body.get("tags"))
        self._ensure_customer(body.get("customer"))
        cats = {c["id"] for c in self.categories()}
        cat = body.get("category_id") if body.get("category_id") in cats else self.categories()[0]["id"]
        src = body.get("source") or {}
        base = _clean(body.get("name"), 120)
        loc_id = rel = None
        kind, shown, key, plates = "none", None, None, []
        if src.get("loc") or src.get("pasted"):
            info = self.file_info(src.get("loc"), src.get("path"), src.get("pasted"))
            loc_id, rel, kind, shown, key, plates = (info["loc"], info["path"], info["kind"], info["shown"],
                                                     info["key"], info["plates"])
            base = base or info["name"]
            self._remember(key, {"name": base})
        if not base:
            raise PQError("give the ticket a name")
        rows = body.get("rows") or [{}]
        picker = len(plates) > 1
        made = []
        now = _iso(_now())
        pos = self._next_pos(cat)
        with self.lock:
            for row in rows[:50]:
                plate = row.get("plate")
                plate = int(plate) if plate not in (None, "") else (plates[0] if len(plates) == 1 else None)
                picked = bool(picker and plate)
                name = f"{base} : plate {plate}" if picked else base
                vals = {"colors": int(row["colors"]) if row.get("colors") not in (None, "") else None,
                        "multi": bool(row.get("multi")),
                        "min_size": row.get("min_size") if row.get("min_size") in SIZES else None}
                if vals["colors"] is not None and not 0 <= vals["colors"] <= 99:
                    raise PQError("colors must be 0-99")
                mk = f"{key}#{plate or ''}" if key else "name:" + norm_name(name)
                copies = max(1, min(int(row.get("copies") or 1), 200))
                for _ in range(copies):
                    cur = self.db.execute(
                        "INSERT INTO pq_tickets (name, category_id, position, status, file_kind, path_shown, loc_id, "
                        "rel_path, plate, picked, match_key, colors, multi, min_size, due, customer, order_no, notes, "
                        "created_at, tags) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (name, cat, pos, kind, shown, loc_id, rel, plate, int(picked), mk, vals["colors"],
                         int(vals["multi"]), vals["min_size"], _clean(body.get("due"), 20),
                         _clean(body.get("customer"), 80), _clean(body.get("order_no"), 40),
                         (body.get("notes") or "").strip()[:2000] or None, now, json.dumps(tags)))
                    made.append(cur.lastrowid)
                    pos += 1
            self.db.commit()
        made_plates = {r.get("plate") for r in rows[:50] if r.get("plate") not in (None, "")}
        if len(made_plates) > 1:                       # several plates of one file in one go = one project
            with self.lock:
                self.db.execute(f"UPDATE pq_tickets SET project_id = ? WHERE id IN ({','.join('?' * len(made))})",
                                (f"p{made[0]}", *made))
                self.db.commit()
        if key:
            for row in rows[:50]:
                plate = row.get("plate")
                plate = int(plate) if plate not in (None, "") else (plates[0] if len(plates) == 1 else "")
                self._remember(f"{key}#{plate}", {k: row.get(k) for k in ("colors", "multi", "min_size", "copies")})
        return [self.ticket(i) for i in made]

    def edit(self, tid: int, body: dict) -> dict:
        t = self.ticket(tid)
        sets: dict[str, Any] = {}
        if "name" in body:
            name = _clean(body["name"], 120)
            if not name:
                raise PQError("give the ticket a name")
            sets["name"] = name
            if t["match_key"].startswith("name:"):
                sets["match_key"] = "name:" + norm_name(name)
        if "category_id" in body:
            if body["category_id"] not in {c["id"] for c in self.categories()}:
                raise PQError("unknown category")
            sets["category_id"] = body["category_id"]
        if "colors" in body:
            c = body["colors"]
            sets["colors"] = None if c in (None, "") else max(0, min(int(c), 99))
        if "multi" in body:
            sets["multi"] = int(bool(body["multi"]))
        if "min_size" in body:
            sets["min_size"] = body["min_size"] if body["min_size"] in SIZES else None
        for k, n in (("due", 20), ("customer", 80), ("order_no", 40)):
            if k in body:
                sets[k] = _clean(body[k], n)
        if "notes" in body:
            sets["notes"] = (body["notes"] or "").strip()[:2000] or None
        if "tags" in body:
            sets["tags"] = json.dumps(clean_tags(body["tags"]))
        if "customer" in body:
            self._ensure_customer(body["customer"])
        if "path_shown" in body and t["file_kind"] == "path" and "source" not in body:
            sets["path_shown"] = (body["path_shown"] or "").strip()[:500] or None
        if "source" in body:
            sets.update(self._edit_source(t, (body.get("source") or {}).get("pasted"), body.get("plate", t["plate"]),
                                          sets.get("name", t["name"])))
        if "card_fields" in body:
            cf = body["card_fields"]
            sets["card_fields"] = None if cf is None else json.dumps([f for f in cf if f in CARD_FIELDS])
        if sets:
            with self.lock:
                self.db.execute(f"UPDATE pq_tickets SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
                                (*sets.values(), tid))
                self.db.commit()
        t = self.ticket(tid)
        if t["match_key"] and not t["match_key"].startswith("name:"):
            self._remember(t["match_key"], {"colors": t["colors"], "multi": t["multi"], "min_size": t["min_size"]})
        return t

    def _edit_source(self, t: dict, pasted: Optional[str], plate: Any, name: str) -> dict[str, Any]:
        """Edit changed the path or the plate. Unchanged = nothing (keeps the ticket's link to its prints)."""
        text = (pasted or "").strip().strip('"')
        plate = int(plate) if plate not in (None, "") else None
        if not text:
            if t["file_kind"] == "none":
                return {}
            return {"file_kind": "none", "path_shown": None, "loc_id": None, "rel_path": None, "plate": None,
                    "picked": 0, "match_key": "name:" + norm_name(name)}
        if text == (t["path_shown"] or "") and plate == t["plate"]:
            return {}
        info = self.file_info(None, None, text)
        plates = info["plates"]
        if plate not in plates:
            plate = plates[0] if len(plates) == 1 else None
        return {"file_kind": info["kind"], "path_shown": info["shown"], "loc_id": info["loc"], "rel_path": info["path"],
                "plate": plate, "picked": int(len(plates) > 1 and plate is not None),
                "match_key": f"{info['key']}#{plate or ''}"}

    def duplicate(self, tid: int) -> dict:
        t = self.ticket(tid)
        with self.lock:
            if t["status"] == "assigned":
                self.db.execute("UPDATE pq_tickets SET line_pos = line_pos + 1 WHERE printer_id = ? AND status = "
                                "'assigned' AND line_pos > ?", (t["printer_id"], t["line_pos"]))
            else:
                self.db.execute("UPDATE pq_tickets SET position = position + 1 WHERE category_id = ? AND status = "
                                "'queued' AND position > ?", (t["category_id"], t["position"]))
            cur = self.db.execute(
                "INSERT INTO pq_tickets (name, category_id, position, status, printer_id, line_pos, file_kind, "
                "path_shown, loc_id, rel_path, plate, picked, match_key, colors, multi, min_size, due, customer, "
                "order_no, notes, card_fields, tags, project_id, created_at) SELECT name, category_id, position + 1, "
                "CASE status WHEN 'done' THEN 'queued' ELSE status END, "
                "CASE status WHEN 'done' THEN NULL ELSE printer_id END, "
                "CASE status WHEN 'done' THEN NULL ELSE line_pos + 1 END, file_kind, path_shown, loc_id, rel_path, "
                "plate, picked, match_key, colors, multi, min_size, due, customer, order_no, notes, card_fields, tags, project_id, ? "
                "FROM pq_tickets WHERE id = ?", (_iso(_now()), tid))
            new_id = cur.lastrowid
            if t["status"] == "done":
                pos = self.db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM pq_tickets WHERE category_id = ? "
                                      "AND status = 'queued'", (t["category_id"],)).fetchone()[0]
                self.db.execute("UPDATE pq_tickets SET position = ? WHERE id = ?", (pos, new_id))
            self.db.commit()
        return self.ticket(new_id)

    def duplicate_plates(self, tid: int) -> list[dict]:
        """One ticket per plate of the ticket's 3MF: the ticket keeps (or, for the whole file, takes the first) plate.
        Tickets already made for other plates of the same file (waiting or lined up, not in another project) join
        the project instead of being made again - so this also links tickets after the fact. Plates still missing
        get a copy each, right after it, everything else the same. One plate = nothing made.
        Returns {"made": [tickets], "linked": count}."""
        t = self.ticket(tid)
        src = self.image_path(t) if t["file_kind"] == "3mf" else None
        plates = plates_of(src[0]) if src else []
        if len(plates) <= 1:
            return {"made": [], "linked": 0}
        proj = t["project_id"] or f"p{tid}"
        base = re.sub(r"\s*:\s*plate\s*\d+\s*$", "", t["name"], flags=re.I) or t["name"]
        key = (t["match_key"] or "").rsplit("#", 1)[0]
        have = {r["plate"] for r in self._rows("deleted_at IS NULL AND project_id = ?", (proj,))} if t["project_id"] else set()
        sets = {"project_id": proj}
        if t["plate"] is None:                         # the whole file -> it becomes the first plate
            sets.update(plate=plates[0], picked=1, name=f"{base} : plate {plates[0]}", match_key=f"{key}#{plates[0]}")
        mine = sets.get("plate", t["plate"])
        have.add(mine)
        # the file's other open tickets with a plate join the project (after-the-fact linking)
        others = [r for r in self._rows("deleted_at IS NULL AND status != 'done' AND id != ?", (tid,))
                  if r["plate"] and (r["match_key"] or "").rsplit("#", 1)[0] == key and r["project_id"] in (None, proj)]
        join = [r["id"] for r in others if r["project_id"] != proj]
        have |= {r["plate"] for r in others}
        with self.lock:
            self.db.execute(f"UPDATE pq_tickets SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?", (*sets.values(), tid))
            if join:
                self.db.execute(f"UPDATE pq_tickets SET project_id = ? WHERE id IN ({','.join('?' * len(join))})",
                                (proj, *join))
            self.db.commit()
        made, last = [], tid
        for n in plates:
            if n in have:
                continue
            new = self.duplicate(last)
            mem = self._mem(f"{key}#{n}") or {}
            upd = {"plate": n, "picked": 1, "name": f"{base} : plate {n}", "match_key": f"{key}#{n}"}
            if str(mem.get("colors") or "").isdigit():
                upd["colors"] = int(mem["colors"])
            if mem.get("min_size") in SIZES:
                upd["min_size"] = mem["min_size"]
            if "multi" in mem:
                upd["multi"] = int(bool(mem["multi"]))
            with self.lock:
                self.db.execute(f"UPDATE pq_tickets SET {', '.join(k + ' = ?' for k in upd)}, fail_at = NULL, "
                                "fail_printer = NULL, fail_result = NULL WHERE id = ?", (*upd.values(), new["id"]))
                self.db.commit()
            made.append(new["id"])
            last = new["id"]
        return {"made": [self.ticket(i) for i in made], "linked": len(join)}

    def delete(self, tid: int) -> None:
        self.ticket(tid)
        with self.lock:
            self.db.execute("UPDATE pq_tickets SET deleted_at = ? WHERE id = ?", (_iso(_now()), tid))
            self.db.commit()

    def undelete(self, tid: int) -> dict:
        with self.lock:
            cur = self.db.execute("UPDATE pq_tickets SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                                  (tid,))
            self.db.commit()
        if not cur.rowcount:
            raise KeyError(tid)
        return self.ticket(tid)

    def requeue(self, tid: int) -> dict:
        """A done ticket back in the queue (marked done by mistake)."""
        t = self.ticket(tid)
        pos = self._next_pos(t["category_id"])
        with self.lock:
            self.db.execute("UPDATE pq_tickets SET status = 'queued', printer_id = NULL, line_pos = NULL, "
                            "done_at = NULL, done_printer = NULL, done_job_id = NULL, position = ? WHERE id = ?",
                            (pos, tid))
            self.db.commit()
        return self.ticket(tid)

    def mark_done(self, tid: int, printer_id: Optional[str] = None, job_id: Optional[int] = None) -> dict:
        self.ticket(tid)
        with self.lock:
            self.db.execute("UPDATE pq_tickets SET status = 'done', done_at = ?, done_printer = ?, done_job_id = ?, "
                            "line_pos = NULL, fail_at = NULL, fail_printer = NULL, fail_result = NULL WHERE id = ?",
                            (_iso(_now()), printer_id, job_id, tid))
            self.db.commit()
        return self.ticket(tid)

    def order_category(self, cat_id: str, ids: list[int]) -> None:
        """A category's queue in the order given (also how a ticket moves in from another category or back
        from a printer's line-up)."""
        if cat_id not in {c["id"] for c in self.categories()}:
            raise KeyError(cat_id)
        with self.lock:
            for i, tid in enumerate(ids):
                self.db.execute("UPDATE pq_tickets SET category_id = ?, position = ?, status = 'queued', "
                                "printer_id = NULL, line_pos = NULL WHERE id = ? AND status != 'done' "
                                "AND deleted_at IS NULL", (cat_id, i, int(tid)))
            self.db.commit()

    def order_lineup(self, printer_id: str, ids: list[int]) -> None:
        """A printer's line-up in the order given; tickets new to it leave the queue."""
        if not self._printer_row(printer_id):
            raise KeyError(printer_id)
        with self.lock:
            for i, tid in enumerate(ids):
                self.db.execute("UPDATE pq_tickets SET status = 'assigned', printer_id = ?, line_pos = ? "
                                "WHERE id = ? AND status != 'done' AND deleted_at IS NULL", (printer_id, i, int(tid)))
            self.db.commit()

    def assign(self, tid: int, printer_id: Optional[str]) -> dict:
        t = self.ticket(tid)
        if t["status"] == "done":
            raise PQError("that ticket is done")
        if printer_id is None:
            pos = self._next_pos(t["category_id"])
            with self.lock:
                self.db.execute("UPDATE pq_tickets SET status = 'queued', printer_id = NULL, line_pos = NULL, "
                                "position = ? WHERE id = ?", (pos, tid))
                self.db.commit()
            return self.ticket(tid)
        if not self._printer_row(printer_id):
            raise PQError("add that printer to the queue first")
        with self.lock:
            nxt = self.db.execute("SELECT COALESCE(MAX(line_pos), -1) + 1 FROM pq_tickets WHERE printer_id = ? "
                                  "AND status = 'assigned' AND deleted_at IS NULL", (printer_id,)).fetchone()[0]
            self.db.execute("UPDATE pq_tickets SET status = 'assigned', printer_id = ?, line_pos = ? WHERE id = ?",
                            (printer_id, nxt, tid))
            self.db.commit()
        return self.ticket(tid)

    def queued_in_order(self) -> list[dict]:
        rank = self._cat_rank()
        rows = self._rows("status = 'queued' AND deleted_at IS NULL")
        return sorted(rows, key=lambda t: (rank.get(t["category_id"], (999, 999)), t["position"], t["id"]))

    def lineup(self, printer_id: str) -> list[dict]:
        rows = self._rows("status = 'assigned' AND printer_id = ? AND deleted_at IS NULL", (printer_id,))
        return sorted(rows, key=lambda t: (t["line_pos"] or 0, t["id"]))

    def done(self, days: Optional[int] = None, archive: bool = False, limit: int = 200,
             before: Optional[str] = None) -> list[dict]:
        days = self.settings()["done_days"] if days is None else days
        cut = _iso(_now() - timedelta(days=days))
        if archive:
            rows = self._rows("status = 'done' AND deleted_at IS NULL AND done_at < ?" +
                              (" AND done_at < ?" if before else ""), (cut, before) if before else (cut,))
        else:
            rows = self._rows("status = 'done' AND deleted_at IS NULL AND done_at >= ?", (cut,))
        rows.sort(key=lambda t: (t["done_at"] or "", t["id"]), reverse=True)
        return rows[:limit]

    def purge(self) -> None:
        with self.lock:
            self.db.execute("DELETE FROM pq_tickets WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                            (_iso(_now() - UNDO_KEEP),))
            self.db.commit()

    # ------------------------------------------------------------------ printers
    def _printer_row(self, pid: str) -> Optional[tuple]:
        with self.lock:
            return self.db.execute("SELECT printer_id, toolheads, slots, size, det_toolheads, det_slots, position "
                                   "FROM pq_printers WHERE printer_id = ?", (pid,)).fetchone()

    def added_printers(self) -> list[str]:
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT printer_id FROM pq_printers ORDER BY position, added_at")]

    def add_printer(self, pid: str) -> None:
        with self.lock:
            nxt = self.db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM pq_printers").fetchone()[0]
            self.db.execute("INSERT OR IGNORE INTO pq_printers (printer_id, position, added_at) VALUES (?, ?, ?)",
                            (pid, nxt, _iso(_now())))
            self.db.commit()

    def remove_printer(self, pid: str) -> None:
        """Out of the queue; its line-up goes back to the queue."""
        for t in self.lineup(pid):
            self.assign(t["id"], None)
        with self.lock:
            self.db.execute("DELETE FROM pq_printers WHERE printer_id = ?", (pid,))
            self.db.commit()

    def set_printer(self, pid: str, toolheads: Any = "keep", slots: Any = "keep", size: Any = "keep") -> None:
        if not self._printer_row(pid):
            raise KeyError(pid)
        sets: dict[str, Any] = {}
        if toolheads != "keep":
            sets["toolheads"] = None if toolheads in (None, "") else max(1, min(int(toolheads), 16))
        if slots != "keep":
            sets["slots"] = None if slots in (None, "") else max(1, min(int(slots), 64))
        if size != "keep":
            sets["size"] = size if size in SIZES else None
        if sets:
            with self.lock:
                self.db.execute(f"UPDATE pq_printers SET {', '.join(k + ' = ?' for k in sets)} WHERE printer_id = ?",
                                (*sets.values(), pid))
                self.db.commit()

    def observe(self, st: PrinterStatus) -> bool:
        """Remember what PrintFloor last saw (offline printers keep it). True when it changed."""
        th, sl = detect_toolheads(st), detect_slots(st)
        if th is None:
            return False
        row = self._printer_row(st.printer_id)
        if not row or (row[4], row[5]) == (th, sl):
            return False
        with self.lock:
            self.db.execute("UPDATE pq_printers SET det_toolheads = ?, det_slots = ? WHERE printer_id = ?",
                            (th, sl, st.printer_id))
            self.db.commit()
        return True

    def forget_printer(self, pid: str) -> None:
        """Printer removed from PrintFloor."""
        if self._printer_row(pid):
            self.remove_printer(pid)

    def profile(self, pid: str, model: Optional[str]) -> dict:
        row = self._printer_row(pid)
        if not row:
            return {}
        det_size = default_size(model)
        return {"toolheads": row[1] or row[4], "slots": row[2] or row[5], "size": row[3] or det_size,
                "detected": {"toolheads": row[4], "slots": row[5], "size": det_size},
                "set": {"toolheads": row[1], "slots": row[2], "size": row[3]}}

    # ------------------------------------------------------------------ prints seen by PrintFloor
    def on_job_ended(self, ev: dict) -> Optional[str]:
        """A print ended. Finished = mark the matching ticket done, or put it in the inbox. Failed / cancelled =
        note it on the matching ticket. Returns what happened ('done' / 'inbox' / 'failed') or None."""
        if ev.get("type") == "job_ended" and ev.get("result") in ("failed", "cancelled"):
            return self._note_fail(ev)
        if ev.get("type") != "job_ended" or ev.get("result") != "finished":
            return None
        if not self._printer_row(ev.get("printer_id") or ""):
            return None                                    # printer not in the queue: not tracked
        name = ev.get("file_name") or ev.get("job") or ""
        key = norm_name(name)
        if not key:
            return None
        with self.lock:
            link = self.db.execute("SELECT match_key FROM pq_links WHERE print_name = ?", (key,)).fetchone()
        if link:
            t = self._match(link[0], ev.get("printer_id"))
            if t:
                self.mark_done(t["id"], ev.get("printer_id"), ev.get("job_id"))
                return "done"
        with self.lock:
            self.db.execute("INSERT INTO pq_inbox (job_id, printer_id, printer_name, print_name, ended_at) "
                            "VALUES (?, ?, ?, ?, ?)", (ev.get("job_id"), ev.get("printer_id"), ev.get("printer"),
                                                       (ev.get("job") or name)[:200], _iso(_now())))
            self.db.commit()
        return "inbox"

    def _note_fail(self, ev: dict) -> Optional[str]:
        """The ticket a failed / cancelled print was: a linked name, else the same name, on that printer's line-up
        first. Nothing matches = nothing to note (it never goes to the inbox)."""
        pid = ev.get("printer_id") or ""
        if not self._printer_row(pid):
            return None
        key = norm_name(ev.get("file_name") or ev.get("job") or "")
        if not key:
            return None
        with self.lock:
            link = self.db.execute("SELECT match_key FROM pq_links WHERE print_name = ?", (key,)).fetchone()
        t = (self._match(link[0], pid) if link else None) or self._match("name:" + key, pid)
        if not t:
            return None
        with self.lock:
            self.db.execute("UPDATE pq_tickets SET fail_at = ?, fail_printer = ?, fail_result = ? WHERE id = ?",
                            (_iso(_now()), pid, ev.get("result"), t["id"]))
            self.db.commit()
        return "failed"

    def clear_fail(self, tid: int) -> dict:
        self.ticket(tid)
        with self.lock:
            self.db.execute("UPDATE pq_tickets SET fail_at = NULL, fail_printer = NULL, fail_result = NULL WHERE id = ?",
                            (tid,))
            self.db.commit()
        return self.ticket(tid)

    def _match(self, match_key: str, printer_id: Optional[str]) -> Optional[dict]:
        """The ticket a print completes: lined up on that printer first, else the first in the queue."""
        if printer_id:
            for t in self.lineup(printer_id):
                if t["match_key"] == match_key:
                    return t
        return next((t for t in self.queued_in_order() if t["match_key"] == match_key), None)

    def inbox(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id, job_id, printer_id, printer_name, print_name, ended_at FROM pq_inbox "
                                   "WHERE status = 'open' AND printer_id IN (SELECT printer_id FROM pq_printers) "
                                   "ORDER BY id DESC LIMIT 500").fetchall()
        return [{"id": r[0], "job_id": r[1], "printer_id": r[2], "printer_name": r[3], "print_name": r[4],
                 "ended_at": r[5]} for r in rows]

    def inbox_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM pq_inbox WHERE status = 'open' AND printer_id IN "
                                   "(SELECT printer_id FROM pq_printers)").fetchone()[0]

    def _inbox_item(self, iid: int) -> dict:
        item = next((i for i in self.inbox() if i["id"] == iid), None)
        if not item:
            raise KeyError(iid)
        return item

    def _resolve_inbox(self, iid: int) -> None:
        with self.lock:
            self.db.execute("UPDATE pq_inbox SET status = 'resolved' WHERE id = ?", (iid,))
            self.db.commit()

    def inbox_link(self, iid: int, tid: int) -> dict:
        """'This print was that ticket': done, and later prints with this name match it by themselves."""
        item = self._inbox_item(iid)
        t = self.ticket(tid)
        if t["status"] == "done" or t["deleted_at"]:
            raise PQError("pick a ticket that is still waiting")
        with self.lock:
            self.db.execute("INSERT INTO pq_links (print_name, match_key) VALUES (?, ?) ON CONFLICT(print_name) "
                            "DO UPDATE SET match_key = excluded.match_key", (norm_name(item["print_name"]),
                                                                            t["match_key"]))
            self.db.commit()
        self._resolve_inbox(iid)
        return self.mark_done(tid, item["printer_id"], item["job_id"])

    def inbox_new(self, iid: int, category_id: Optional[str] = None) -> dict:
        """A new ticket for this print, already done."""
        item = self._inbox_item(iid)
        t = self.create({"name": item["print_name"], "category_id": category_id})[0]
        self._resolve_inbox(iid)
        return self.mark_done(t["id"], item["printer_id"], item["job_id"])

    def inbox_dismiss(self, iid: int) -> None:
        self._inbox_item(iid)
        self._resolve_inbox(iid)

    # ------------------------------------------------------------------ board
    def _suggest(self, pid: str, prof: dict, queued: list[dict]) -> Optional[dict]:
        """What this free printer could print next: the first queued ticket that fits it (no warnings), keeping a
        customer's order together on the printer that just finished part of it."""
        fits = [t for t in queued if not warnings_for(t, prof)]
        if not fits:
            return None
        with self.lock:
            last = self.db.execute("SELECT customer, order_no FROM pq_tickets WHERE status = 'done' AND done_printer = ? "
                                   "AND deleted_at IS NULL ORDER BY done_at DESC, id DESC LIMIT 1", (pid,)).fetchone()
        if last and last[0]:
            same = next((t for t in fits if t["customer"] == last[0] and (t["order_no"] or "") == (last[1] or "")), None)
            if same:
                return {"ticket_id": same["id"], "name": same["name"], "why": f"Same order: {last[0]}"}
        t = fits[0]
        return {"ticket_id": t["id"], "name": t["name"], "why": "Next in the queue that fits"}

    def board(self, printers: list[dict]) -> dict[str, Any]:
        """Everything the Queue tab shows. `printers` = PrintFloor's printer views (name, model, status)."""
        self.purge()
        s = self.settings()
        by_id = {p["id"]: p for p in printers}
        added = [pid for pid in self.added_printers() if pid in by_id]
        queued = self.queued_in_order()
        cats = self.categories()
        for c in cats:
            c["tickets"] = sorted((t for t in queued if t["category_id"] == c["id"]),
                                  key=lambda t: (t["position"], t["id"]))
        prs, offered = [], set()
        for pid in added:
            p = by_id[pid]
            prof = self.profile(pid, p.get("model"))
            st = p.get("status") or {}
            line = self.lineup(pid)
            for t in line:
                t["warnings"] = warnings_for(t, prof)
            opts = []
            for t in line + queued:
                opts.append({"ticket_id": t["id"], "name": t["name"], "lined_up": t["status"] == "assigned",
                             "warnings": warnings_for(t, prof)})
                if len(opts) >= OPTIONS_SHOWN:
                    break
            nxt = None
            if not line and st.get("connection") == "online" and st.get("state") not in ("printing", "preparing", "paused"):
                nxt = self._suggest(pid, prof, [t for t in queued if t["id"] not in offered])
                if nxt:
                    offered.add(nxt["ticket_id"])               # two free printers don't get the same suggestion
            prs.append({"printer_id": pid, "name": p.get("name"), "model": p.get("model"), "next": nxt,
                        "connection": st.get("connection"), "state": st.get("state"),
                        "job": (st.get("job") or {}).get("name"), "progress": (st.get("job") or {}).get("progress_pct"),
                        **prof, "lineup": line, "options": opts})
        return {"enabled": s["enabled"], "settings": {k: v for k, v in s.items()},
                "sizes": SIZES, "card_fields": CARD_FIELDS, "categories": cats, "printers": prs,
                "not_added": [{"id": p["id"], "name": p.get("name"), "model": p.get("model")}
                              for p in printers if p["id"] not in added],
                "done": self.done(), "inbox_count": self.inbox_count(), "tags": self.all_tags(),
                "customer_names": self.customer_names()}
