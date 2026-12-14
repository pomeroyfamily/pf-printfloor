"""Draws the plate pictures for demo mode (app/demo_models/*.png).

Run by hand after changing a model; the PNGs are committed, so PrintFloor itself needs no imaging library.
Needs (dev only): pip install numpy pillow trimesh shapely mapbox_earcut matplotlib

    python tools/make_demo_models.py
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath
from PIL import Image
from shapely import affinity
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

OUT = Path(__file__).resolve().parent.parent / "app" / "demo_models"
SIZE, SS = 240, 3                       # picture size, supersampling


def rgb(h: str) -> np.ndarray:
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], float) / 255


# ------------------------------------------------------------------ shapes (millimetres, z up)
def extrude(poly, h, z0=0.0, color="#888888"):
    polys = list(getattr(poly, "geoms", [poly]))
    m = trimesh.util.concatenate([trimesh.creation.extrude_polygon(p, h) for p in polys])
    m.apply_translation((0, 0, z0))
    return m, color


def lathe(profile, color, seg=96, twist=0.0, sides=None):
    """profile: [(r, z)] bottom to top. sides: polygon sides (None = round). twist: degrees over the height."""
    zs = [z for _, z in profile]
    ztop = max(zs) or 1
    n = sides or seg
    verts, faces = [], []
    for r, z in profile:
        tw = math.radians(twist) * z / ztop
        for i in range(seg):
            a = 2 * math.pi * i / seg
            rr = r
            if sides:                                   # polygon with rounded-ish corners
                k = math.pi / n
                rr = r * math.cos(k) / math.cos((a % (2 * k)) - k)
            verts.append((rr * math.cos(a + tw), rr * math.sin(a + tw), z))
    rings = len(profile)
    for j in range(rings - 1):
        for i in range(seg):
            a, b = j * seg + i, j * seg + (i + 1) % seg
            c, d = a + seg, b + seg
            faces += [(a, b, d), (a, d, c)]
    bottom = len(verts)
    verts.append((0, 0, profile[0][1]))
    for i in range(seg):
        faces.append((bottom, (i + 1) % seg, i))
    return trimesh.Trimesh(verts, faces, process=False), color


def rounded_rect(w, h, r):
    return box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r).buffer(r, quad_segs=12)


def gear(teeth, r, depth, hole):
    pts = []
    for i in range(teeth * 4):
        a = 2 * math.pi * i / (teeth * 4)
        rr = r if (i % 4) in (1, 2) else r - depth
        pts.append((rr * math.cos(a), rr * math.sin(a)))
    g = Polygon(pts).buffer(0.6, quad_segs=4).buffer(-0.6, quad_segs=4)
    return g.difference(Point(0, 0).buffer(hole, quad_segs=16))


def text_poly(s, size):
    path = TextPath((0, 0), s, size=size, prop=FontProperties(family="DejaVu Sans", weight="bold"))
    polys = [Polygon(p) for p in path.to_polygons() if len(p) > 2]
    out = Polygon()
    for p in polys:                                    # even-odd: letter holes cut themselves out
        out = out.symmetric_difference(p.buffer(0))
    b = out.bounds
    return affinity.translate(out, -(b[0] + b[2]) / 2, -(b[1] + b[3]) / 2)


# ------------------------------------------------------------------ the models
def m_gears(c):
    return [extrude(gear(18, 30, 4, 4), 8, color=c[2]),
            (lambda m: (m[0].apply_translation((47, -8, 0)) or m[0], m[1]))(extrude(gear(11, 19, 4, 3), 8, color=c[3])),
            (lambda m: (m[0].apply_translation((-12, 44, 0)) or m[0], m[1]))(extrude(gear(8, 14, 3.5, 3), 8, color=c[1]))]


def m_planter(c):
    prof = [(0, 0), (24, 0), (25, 2), (31, 34), (35, 36), (35, 40), (31.5, 40), (28, 6), (0, 6)]
    saucer = [(0, -3), (36, -3), (38, 0), (38, 1), (36, 1), (0, 1)]
    return [lathe(prof, c[0], sides=8), lathe(saucer, c[2])]


def m_keychains(c):
    tag = rounded_rect(22, 30, 5).difference(Point(0, 10).buffer(3, quad_segs=12))
    star = Polygon([(math.cos(math.radians(90 + i * 36)) * (7 if i % 2 == 0 else 3),
                     math.sin(math.radians(90 + i * 36)) * (7 if i % 2 == 0 else 3) - 3) for i in range(10)])
    out, cols = [], [c[0], c[1], c[2]]
    for i in range(3):
        for j in range(3):
            x, y = (i - 1) * 28, (j - 1) * 36
            k = (i + j) % 3
            out.append(extrude(affinity.translate(tag, x, y), 3, color=cols[k]))
            out.append(extrude(affinity.translate(star, x, y), 1.5, 3, color=c[3]))
    return out


def m_stand(c):
    side = Polygon([(0, 0), (60, 0), (60, 6), (18, 6), (40, 52), (34, 55), (8, 8), (8, 18), (2, 18), (0, 12)])
    m = trimesh.creation.extrude_polygon(side, 50)
    m.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))
    m.apply_translation((-30, 25, 0))
    m.apply_transform(trimesh.transformations.rotation_matrix(math.radians(75), (0, 0, 1)))
    return [(m, c[0])]


def m_sign(c):
    base = rounded_rect(110, 52, 8)
    out = [extrude(base, 3, color=c[0]),
           extrude(base.difference(base.buffer(-4)), 2, 3, color=c[3])]
    out.append(extrude(text_poly("PF", 30), 4, 3, color=c[1]))
    return out


def m_clips(c):
    ring = Point(0, 0).buffer(9, quad_segs=24).difference(Point(0, 0).buffer(5.5, quad_segs=24))
    gap = Polygon([(0, 0), (12, -5), (12, 5)])
    clip = ring.difference(gap).union(box(-15, -2, -8, 2))
    out = []
    for i in range(3):
        for j in range(2):
            out.append(extrude(affinity.rotate(affinity.translate(clip, 0, 0), 90), 8)[0])
            out[-1].apply_translation(((i - 1) * 30, (j - 0.5) * 34, 0))
    return [(m, c[0] if k % 2 == 0 else c[1]) for k, m in enumerate(out)]


def m_vase(c):
    prof = [(0, 0), (16, 0)]
    for k in range(1, 31):
        z = k * 3
        prof.append((16 + 10 * math.sin(math.pi * z / 90 * 1.2) + 4 * (z / 90), z))
    prof.append((0, 90))
    return [lathe(prof, c[0], sides=6, twist=90)]


MODELS = {"gears": (m_gears, ["#1F1F1F", "#E8E8E8", "#C0392B", "#2E86DE"]),
          "planter": (m_planter, ["#3E8E41", "#F4F1EA", "#8E6E53", "#FFFFFF"]),
          "keychains": (m_keychains, ["#F1C40F", "#8E44AD", "#16A085", "#FFFFFF"]),
          "stand": (m_stand, ["#E67E22", "#FFFFFF", "#000000", "#BDC3C7"]),
          "sign": (m_sign, ["#FFFFFF", "#D35400", "#2C3E50", "#27AE60"]),
          "clips": (m_clips, ["#7F8C8D", "#FFFFFF", "#000000", "#E74C3C"]),
          "vase": (m_vase, ["#9B59B6", "#ECF0F1", "#34495E", "#F39C12"])}


# ------------------------------------------------------------------ a small z-buffer renderer
def render(parts) -> Image.Image:
    rz, rx = math.radians(-35), math.radians(-58)
    Rz = np.array([[math.cos(rz), -math.sin(rz), 0], [math.sin(rz), math.cos(rz), 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]])
    R = Rx @ Rz
    tris, cols = [], []
    for m, color in parts:
        tris.append(m.vertices[m.faces])
        cols.append(np.repeat(rgb(color)[None], len(m.faces), 0))
    T = np.concatenate(tris) @ R.T                    # view space: x right, y up, z towards viewer
    C = np.concatenate(cols)
    lo, hi = T.reshape(-1, 3).min(0), T.reshape(-1, 3).max(0)
    N = SIZE * SS
    scale = 0.80 * N / max(hi[0] - lo[0], hi[1] - lo[1])
    mid = (lo + hi) / 2
    P = np.empty_like(T)
    P[..., 0] = (T[..., 0] - mid[0]) * scale + N / 2
    P[..., 1] = N / 2 - (T[..., 1] - mid[1]) * scale
    P[..., 2] = T[..., 2]
    nrm = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    ln = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = nrm / np.where(ln == 0, 1, ln)
    light = np.array([-0.45, 0.65, 0.62]); light /= np.linalg.norm(light)
    nz = np.where(nrm[:, 2:3] < 0, -nrm, nrm)          # two-sided
    diff = np.clip(nz @ light, 0, 1)
    half = light + np.array([0, 0, 1]); half /= np.linalg.norm(half)
    spec = np.clip(nz @ half, 0, 1) ** 40
    shade = C * (0.38 + 0.66 * diff)[:, None] + 0.22 * spec[:, None]
    img = np.zeros((N, N, 4))
    zb = np.full((N, N), -np.inf)
    for t in range(len(P)):
        a, b, c = P[t]
        x0, x1 = int(max(min(a[0], b[0], c[0]), 0)), int(min(max(a[0], b[0], c[0]) + 1, N - 1))
        y0, y1 = int(max(min(a[1], b[1], c[1]), 0)), int(min(max(a[1], b[1], c[1]) + 1, N - 1))
        if x1 < x0 or y1 < y0:
            continue
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-9:
            continue
        w0 = ((b[1] - c[1]) * (xs - c[0]) + (c[0] - b[0]) * (ys - c[1])) / den
        w1 = ((c[1] - a[1]) * (xs - c[0]) + (a[0] - c[0]) * (ys - c[1])) / den
        w2 = 1 - w0 - w1
        ins = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        z = w0 * a[2] + w1 * b[2] + w2 * c[2]
        sub = zb[y0:y1 + 1, x0:x1 + 1]
        win = ins & (z > sub)
        sub[win] = z[win]
        img[y0:y1 + 1, x0:x1 + 1][win] = (*np.clip(shade[t], 0, 1), 1)
    img = img.reshape(SIZE, SS, SIZE, SS, 4)
    a = img[..., 3].mean((1, 3))
    rgbm = (img[..., :3] * img[..., 3:]).sum((1, 3)) / np.maximum(img[..., 3].sum((1, 3)), 1e-9)[..., None]
    out = np.dstack([rgbm, a])
    return Image.fromarray((out * 255).round().astype(np.uint8), "RGBA")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, (fn, colors) in MODELS.items():
        render(fn(colors)).save(OUT / f"{name}.png")
        print("wrote", name)
