"""The first thing the engine process runs: its stderr and the traceback of any fatal error go to
a log file, so an engine that dies leaves more than an exit code. Kept apart from the runner so a
child process starts without importing the engine twice."""

from __future__ import annotations

import faulthandler
import multiprocessing
import os
import sys


def run(target, request, q, cancel, log: str) -> None:
    """Call target(request, q, cancel) with stderr (Python's and the C runtime's) and fatal-error
    tracebacks written to `log`. The targets put their own last word for every failure they can
    catch and return False after one (its traceback written to the log): the log is then kept, and
    removed after any other return."""
    # The app starts the engine as a daemonic process (ended with the app), and Python refuses a
    # daemonic process children of its own: a long mark read runs on worker processes, which end
    # with this one (sela_mark.detect._watch_parent). The app's side of this process is unchanged.
    multiprocessing.current_process()._config["daemon"] = False
    f = open(log, "w", encoding="utf-8", errors="replace", buffering=1)
    os.dup2(f.fileno(), 2)  # what C code and ffmpeg's own children print, too
    sys.stderr = f
    faulthandler.enable(f, all_threads=True)
    ended = target(request, q, cancel)
    faulthandler.disable()
    sys.stderr = sys.__stderr__
    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)
    f.close()
    if ended is False:
        return  # a failure: its traceback stays for whoever looks into it
    try:
        os.remove(log)
    except OSError:
        pass
