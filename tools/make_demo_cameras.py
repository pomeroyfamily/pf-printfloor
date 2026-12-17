"""Draws the demo-mode camera pictures and the U1 Remote Screen picture (app/demo_models/cam-*.jpg, screen-u1.png).

Run by hand after changing a picture; the files are committed, so PrintFloor itself needs no imaging library.
Needs (dev only): pip install pillow

    python tools/make_demo_cameras.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "app" / "demo_models"
W, H = 640, 360
MODELS = ["gears", "planter", "keychains", "stand", "sign", "clips", "vase"]


def font(size):
    for f in ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def camera(model: str) -> Image.Image:
    im = Image.new("RGB", (W, H), (28, 30, 34))
    d = ImageDraw.Draw(im)
    for y in range(H):                                     # chamber: dark at the top, lit at the bottom
        v = int(24 + 40 * (y / H) ** 1.6)
        d.line([(0, y), (W, y)], fill=(v, v + 2, v + 6))
    d.polygon([(120, 250), (520, 250), (610, 350), (30, 350)], fill=(54, 56, 60))       # bed, in perspective
    d.polygon([(132, 254), (508, 254), (592, 344), (48, 344)], fill=(78, 80, 86))
    for i in range(1, 8):                                  # textured plate lines
        x0, x1 = 132 + (508 - 132) * i / 8, 48 + (592 - 48) * i / 8
        d.line([(x0, 254), (x1, 344)], fill=(70, 72, 78))
    m = Image.open(OUT / f"{model}.png").convert("RGBA").resize((180, 180))
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse([230, 300, 410, 336], fill=(0, 0, 0, 120))
    im.paste(shadow.filter(ImageFilter.GaussianBlur(8)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(8)))
    im.paste(m, (230, 168), m)
    d.rectangle([0, 0, W, 6], fill=(10, 10, 12))
    d.text((16, 16), "DEMO CAMERA", font=font(16), fill=(255, 255, 255))
    return im


def screen() -> Image.Image:
    im = Image.new("RGB", (480, 272), (22, 24, 30))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 480, 34], fill=(36, 40, 50))
    d.text((12, 8), "Demo printer screen", font=font(15), fill=(240, 240, 240))
    for i, (label, val) in enumerate([("Nozzle", "220 °C"), ("Bed", "65 °C"), ("Progress", "12 %")]):
        x = 16 + i * 156
        d.rounded_rectangle([x, 56, x + 140, 140], 12, fill=(44, 48, 60))
        d.text((x + 14, 66), label, font=font(14), fill=(170, 176, 190))
        d.text((x + 14, 96), val, font=font(24), fill=(255, 255, 255))
    for i, label in enumerate(["Pause", "Stop", "Tune"]):
        x = 16 + i * 156
        d.rounded_rectangle([x, 176, x + 140, 240], 12, fill=(64, 92, 200) if i == 0 else (60, 64, 78))
        d.text((x + 44, 198), label, font=font(18), fill=(255, 255, 255))
    return im


if __name__ == "__main__":
    for mdl in MODELS:
        camera(mdl).save(OUT / f"cam-{mdl}.jpg", quality=80)
    screen().save(OUT / "screen-u1.png")
    print("written to", OUT)
