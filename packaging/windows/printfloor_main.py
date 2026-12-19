"""Entry point for the Windows build (PyInstaller can't run ``python -m app``)."""
import multiprocessing

from app.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
