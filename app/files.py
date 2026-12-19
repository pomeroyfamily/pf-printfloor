"""Your file locations (PF_PATHS): browse a mapped folder for a file to print from the control panel.

PF_PATHS maps paths as your computers show them to folders this server can read, e.g. PF_PATHS='Y:\\=/models',
several separated by ';' ('Y:\\3DPrint=/models;/Volumes/3D=/mac3d'). PQ_PATHS (older name) works too.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Optional

MAX_ENTRIES = 2000
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MODEL_EXTS = {".3mf": "3mf", ".stl": "stl", ".obj": "obj", ".step": "step", ".stp": "step"}
PRINT_EXTS = {".3mf": "3mf", ".gcode": "gcode"}   # files a printer can print
THUMB_CACHE_MAX = 3000                       # cached Browse pictures kept on disk (oldest removed first)


class FilesError(ValueError):
    pass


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




def _windows_drives() -> list[str]:
    """The drive letters this Windows computer has (C:\\, D:\\, ...)."""
    return [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(f"{c}:\\")]


def env_locations() -> list[dict]:
    raw = os.environ.get("PF_PATHS") or os.environ.get("PQ_PATHS") or ""
    if not raw.strip() and sys.platform == "win32":
        # PrintFloor installed on Windows: its own drives, as they are (nothing to map)
        raw = ";".join(f"{d}={d}" for d in _windows_drives())
    out = []
    for part in raw.split(";"):
        if "=" not in part:
            continue
        shown, server = (x.strip().strip('"').strip("'") for x in part.rsplit("=", 1))
        if not shown or not os.path.isabs(server):
            continue
        out.append({"id": "p" + re.sub(r"[^a-z0-9]+", "-", server.lower()).strip("-"),
                    "name": shown, "path": server, "show_as": shown})
    return out


def _loc(loc_id: Optional[str]) -> dict:
    loc = next((x for x in env_locations() if x["id"] == loc_id), None)
    if not loc:
        raise FilesError("unknown file location")
    return loc


def resolve(loc_id: str, rel: str) -> Path:
    """A path inside a file location, refusing anything that steps outside it."""
    root = Path(_loc(loc_id)["path"]).resolve()
    rel = (rel or "").replace("\\", "/").strip("/")
    target = (root / rel).resolve() if rel else root
    if target != root and root not in target.parents:
        raise FilesError("that path is outside the file location")
    return target


def shown(loc: dict, rel: str) -> str:
    """How you see the path: the location's "show as" prefix + the rest, in that prefix's style."""
    prefix = loc.get("show_as") or loc["path"]
    rel = (rel or "").replace("\\", "/").strip("/")
    if not rel:
        return prefix
    win = "\\" in prefix or re.match(r"^[A-Za-z]:", prefix)
    sep = "\\" if win else "/"
    return prefix.rstrip("\\/") + sep + rel.replace("/", sep)


def browse(loc_id: Optional[str], rel: str = "", kinds: str = "print") -> dict[str, Any]:
    locs = env_locations()
    if not loc_id:
        return {"loc": None, "path": "", "shown": "",
                "entries": [{"name": l.get("show_as") or l["name"], "loc": l["id"], "path": "", "kind": "location",
                             "shown": shown(l, "")} for l in locs]}
    loc = _loc(loc_id)
    folder = resolve(loc_id, rel)
    if not folder.is_dir():
        raise FilesError("folder not found (is it mounted into the container?)")
    root = Path(loc["path"]).resolve()
    entries = []
    try:
        items = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as e:
        raise FilesError(f"can't read that folder: {e.strerror or e}") from e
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
            e = {"name": p.name, "loc": loc_id, "path": rel_p, "kind": ek, "shown": shown(loc, rel_p)}
            if ek == "3mf":
                e["v"] = file_version(p)
            entries.append(e)
    rel_now = folder.relative_to(root).as_posix() if folder != root else ""
    return {"loc": loc_id, "loc_name": loc.get("show_as") or loc["name"], "path": rel_now,
            "shown": shown(loc, rel_now),
            "parent": (None if folder == root else (folder.parent.relative_to(root).as_posix()
                                                     if folder.parent != root else "")),
            "entries": entries}
