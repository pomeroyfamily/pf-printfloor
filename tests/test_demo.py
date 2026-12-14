"""Demo mode (PF_DEMO=1): pretend printers on an empty dashboard only, never offered in Add printer.

Runs in a fresh interpreter because PF_DEMO is read when the app is imported."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = r"""
import asyncio, json, sys, pathlib
from app import config, demo
from app.drivers import catalog, get_driver
from app.store import PrinterStore
tmp = pathlib.Path(sys.argv[1]); config.THUMB_DIR = tmp / "thumbs"
store = PrinterStore(tmp / "db.sqlite")
added = demo.seed(store)
again = demo.seed(store)                       # not empty any more: adds nothing
async def statuses():
    out = {}
    for cfg in store.list():
        drv = get_driver(cfg.driver)(cfg)
        st = drv._status()
        out[cfg.name] = [st.connection.value, st.state.value, st.job.progress_pct, len(st.filament[0].slots) if st.filament else 0]
    return out
png = demo.model_png("#2E86DE")
print(json.dumps({"enabled": demo.ENABLED, "added": added, "again": again, "statuses": asyncio.run(statuses()),
                  "makers": [m["maker"] for m in catalog()],
                  "demo_in_catalog": any(x["driver"].startswith("demo.") for m in catalog() for x in m["models"]),
                  "png_ok": png[:8] == b"\x89PNG\r\n\x1a\n",
                  "thumbs": sorted(p.suffix for p in (tmp / "thumbs").glob("*"))[:1]}))
"""


def run(tmp_path, demo_flag):
    env = dict(os.environ, PF_DEMO=demo_flag)
    out = subprocess.run([sys.executable, "-c", SCRIPT, str(tmp_path)], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_demo_fills_an_empty_dashboard(tmp_path):
    r = run(tmp_path, "1")
    assert r["enabled"] and r["added"] == 9 and r["again"] == 0
    st = r["statuses"]
    assert st["X1C"][:2] == ["online", "printing"] and 0 < st["X1C"][2] < 100 and st["X1C"][3] == 4
    assert st["A1 mini"][1] == "paused" and st["Centauri Carbon"][1] == "failed"
    assert st["U1-2"][1:3] == ["finished", 100.0] and st["Garage A1"][0] == "offline"
    assert not r["demo_in_catalog"] and "Bambu Lab" in r["makers"]
    assert r["png_ok"]


def test_without_pf_demo_nothing_is_added(tmp_path):
    r = run(tmp_path, "")
    assert not r["enabled"] and r["added"] == 0 and r["statuses"] == {}


def test_every_demo_job_has_its_model_picture():
    from app import demo
    jobs = [sc for _, _, sc in demo.PRINTERS if sc.get("job")]
    assert jobs and all(sc.get("model") for sc in jobs)
    for sc in jobs:
        png = demo.plate_png(sc)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert png == (demo.MODELS_DIR / f"{sc['model']}.png").read_bytes()
    assert demo.plate_png({"colors": ["#123456"]})[:8] == b"\x89PNG\r\n\x1a\n"     # no model: plain block
    assert demo.plate_png({"model": "../x", "colors": ["#123456"]}) == demo.model_png("#123456")
