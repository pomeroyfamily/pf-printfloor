"""Windows retries a refused TCP connection for about 2 seconds before giving up (Linux and macOS answer at once).
Tests that wait for "printer unreachable" allow that much longer there."""
import sys

REFUSED_S = 3.0 if sys.platform == "win32" else 0.0
