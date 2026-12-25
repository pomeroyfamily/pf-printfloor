"""Take the README's screenshots again (docs/screenshots), from demo mode only: pretend printers, never a real setup.

    pip install playwright pillow && python -m playwright install chromium
    python tools/make_screenshots.py
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
PORT = 8799
URL = f"http://127.0.0.1:{PORT}/"


def shoot(browser, name, look="dark", view="full", size=(1440, 810), steps=()):
    phone = size[0] < 500
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, device_scale_factor=2, color_scheme=look, is_mobile=phone, has_touch=phone)
    ctx.add_init_script(f"localStorage.setItem('theme', '{look}'); if (!localStorage.view) localStorage.setItem('view', '{view}')")
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector(".card, .lane, .row")
    page.wait_for_timeout(1500)
    for s in steps:
        page.locator(s).first.click()
        page.wait_for_timeout(900)
    page.mouse.move(size[0] - 1, size[1] - 1)
    page.wait_for_timeout(300)
    file = OUT / f"{name}.png"
    page.screenshot(path=file)
    img = Image.open(file).convert("RGB")
    if not phone:
        img = img.resize((1600, round(1600 * size[1] / size[0])), Image.LANCZOS)
    img.quantize(256, dither=Image.Dither.NONE).save(file)
    ctx.close()


def main():
    with tempfile.TemporaryDirectory() as data:
        env = {**os.environ, "PF_DEMO": "1", "PF_APPS": "", "PF_PATHS": "", "PRINTER_DASH_DATA": data, "PRINTER_DASH_PORT": str(PORT), "PRINTER_DASH_HOST": "127.0.0.1"}
        server = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                try:
                    urllib.request.urlopen(URL, timeout=1)
                    break
                except OSError:
                    time.sleep(0.5)
            with sync_playwright() as p:
                b = p.chromium.launch()
                shoot(b, "dashboard-full")
                shoot(b, "dashboard-light", "light")
                shoot(b, "lanes-view", view="lanes")
                shoot(b, "compact-view", view="compact")
                shoot(b, "list-view", view="list")
                shoot(b, "camera-wall", steps=["#wallBtn"])
                shoot(b, "details-panel", steps=[".card [data-details]"])
                shoot(b, "settings", steps=["#settingsBtn", '#setNav [data-topic="printers"]'])
                shoot(b, "add-printer", steps=["#settingsBtn", '#setNav [data-topic="printers"]', "#addBtn"])
                phone = (390, 844)
                shoot(b, "phone-light", "light", size=phone)
                shoot(b, "phone-dark", size=phone)
                shoot(b, "phone-filter", size=phone, steps=["#foldBtn"])
                b.close()
        finally:
            server.terminate()


if __name__ == "__main__":
    main()
