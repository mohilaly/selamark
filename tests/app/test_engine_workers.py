"""The engine process may start worker processes of its own: a long mark read runs on them."""

import time

import fake_engine

from selamark_app.model import Finished
from selamark_app.runner import EngineProcess


def test_the_engine_process_can_start_a_reads_workers(tmp_path, monkeypatch):
    """The engine runs as a daemonic process, and Python refuses a daemonic process children: a
    feature-length read on workers failed in the app (found by the self-test)."""
    monkeypatch.setenv("SELAMARK_READ_WORKERS", "2")
    proc = EngineProcess(fake_engine.reads_on_workers, None, log_dir=tmp_path)
    proc.start()
    events, deadline = [], time.monotonic() + 90
    while not proc.done:
        assert time.monotonic() < deadline, events[-3:]
        events += proc.poll()
        time.sleep(0.05)
    assert isinstance(events[-1], Finished) and events[-1].outcome is True, events[-1]
