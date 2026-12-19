"""Build PrintFloor.exe (a folder, not one file: starts faster and Windows Defender likes it better).

    python packaging/windows/build.py      ->  build/windows/dist/PrintFloor/PrintFloor.exe

Run on Windows for the real thing; it also runs on Linux/macOS, which is handy to check nothing is left out.
"""
import os
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "windows"

args = [
    str(ROOT / "packaging" / "windows" / "printfloor_main.py"),
    "--name", "PrintFloor",
    "--noconfirm", "--clean", "--console",
    "--distpath", str(OUT / "dist"), "--workpath", str(OUT / "work"), "--specpath", str(OUT),
    "--paths", str(ROOT),
    "--collect-submodules", "app",
    # loaded by name at run time
    "--collect-submodules", "uvicorn",
    "--collect-all", "apprise",
    # not used: PyAV only needs it for to_ndarray()
    "--exclude-module", "numpy",
]
# the web page, demo pictures and printer data that live next to the code: every non-Python file under app/
for f in sorted((ROOT / "app").rglob("*")):
    if f.is_file() and f.suffix not in (".py", ".pyc") and "__pycache__" not in f.parts:
        args += ["--add-data", f"{f}{os.pathsep}{f.parent.relative_to(ROOT).as_posix()}"]
icon = ROOT / "packaging" / "windows" / "printfloor.ico"
if icon.exists():
    args += ["--icon", str(icon)]
if sys.platform == "win32":
    args += ["--version-file", str(OUT / "version.txt")] if (OUT / "version.txt").exists() else []
PyInstaller.__main__.run(args)
