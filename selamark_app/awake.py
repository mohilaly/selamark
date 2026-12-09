"""Keep the computer from sleeping while the engine works.

The engine's child process makes the request, so the request ends with that process however it
ends: finished, failed, cancelled, killed after a Cancel, or stopped because the app quit.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
CAFFEINATE = "/usr/bin/caffeinate"


@contextmanager
def keep_awake() -> Iterator[None]:
    if sys.platform == "win32":
        import ctypes

        set_state = ctypes.windll.kernel32.SetThreadExecutionState
        set_state.argtypes, set_state.restype = [ctypes.c_uint32], ctypes.c_uint32
        set_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        try:
            yield
        finally:
            set_state(ES_CONTINUOUS)
    elif sys.platform == "darwin":
        # -w: caffeinate also lets go by itself the moment this process ends.
        hold = subprocess.Popen(
            [CAFFEINATE, "-i", "-w", str(os.getpid())],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            yield
        finally:
            hold.terminate()
            hold.wait()
    else:
        yield
