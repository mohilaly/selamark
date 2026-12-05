"""Quitting mid-render keeps its promise: the window stays responsive while the engine stops, a
stopped render keeps no files, and files the system would not let go are named on the next launch."""
import os
import signal
import time
from pathlib import Path

import fake_engine
from conftest import open_sheet

from selamark_app import runner
from selamark_app.model import Failed, MarkJob, Phase, ProblemKind, Progressed, Started
from selamark_app.runner import EngineProcess, render_leftovers, run_render


def files_in(*dirs):
    return sorted(p.name for d in dirs if d.exists() for p in d.iterdir())


def listed(sheet) -> dict:
    """The files a leftovers sheet names: each folder on its own line, its file names indented under it."""
    out, folder = {}, None
    for ln in sheet.text.text().splitlines():
        if ln.startswith("    ") and folder is not None:
            out[folder].append(ln.strip())
        elif ln and Path(ln).is_absolute():
            folder = Path(ln)
            out[folder] = []
        else:
            folder = None
    return out


def ask_to_quit(w):
    assert not w.close(), "the window stays open while it asks"
    sheet = open_sheet(w)
    assert sheet is not None and "running" in sheet.text.text()
    return sheet


def test_quit_mid_render_stops_it_in_the_event_loop_and_leaves_no_files(qtbot, window, media, tmp_path):
    w = window()
    m = w.mark
    assert m.load_source(media["long"])
    m.add_names(["Name One", "Name Two"])
    assert m.render()
    qtbot.waitUntil(lambda: m.driver.run.stage == "encode" and m.driver.run.done > 0.05, timeout=60_000)

    ask_to_quit(w).buttons["Keep Working"].click()
    assert open_sheet(w) is None and m.driver.run.phase is Phase.RUNNING

    sheet = ask_to_quit(w)
    t0 = time.perf_counter()
    sheet.buttons["Stop and Quit"].click()
    assert time.perf_counter() - t0 < 0.5, "Stop and Quit returns to the event loop at once"
    stopping = open_sheet(w)
    assert stopping is not None and stopping.title.text().startswith("Stopping")
    assert not w.close(), "a second close waits for the stop"
    qtbot.waitUntil(lambda: not w.isVisible(), timeout=60_000)
    assert m.driver.run.phase is Phase.CANCELLED
    assert files_in(tmp_path / "copies", tmp_path / "keys") == []


def test_files_a_stuck_engine_leaves_are_named_on_the_next_launch(qtbot, window, make_store, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "CLEANUP_S", 0.5)
    stuck = tmp_path / "copies" / "job_r001_NameOne.mp4.1a2b3c4d.partial"
    stuck.mkdir(parents=True)
    (stuck / "held").write_text("the system will not let this go", encoding="utf-8")
    w = window(make_store())
    m = w.mark
    m.job = MarkJob(Path("src.mp4"), "job", ("Name One",), tmp_path / "copies", tmp_path / "keys",
                    run_id="1a2b3c4d")          # the run the stuck file is named for (proof of whose it is)
    m.driver.start(EngineProcess(fake_engine.hang, None, leftovers_of=lambda: [stuck], grace_s=0.3))
    ask_to_quit(w).buttons["Stop and Quit"].click()
    qtbot.waitUntil(lambda: not w.isVisible(), timeout=30_000)
    assert m.driver.run.leftovers == (stuck,)

    w2 = window(make_store())
    sheet = open_sheet(w2)
    assert sheet is not None and listed(sheet) == {stuck.parent: [stuck.name]}
    sheet.buttons["Not Now"].click()
    assert open_sheet(w2) is None

    (stuck / "held").unlink()
    stuck.rmdir()
    stuck.write_text("a partial copy", encoding="utf-8")
    w3 = window(make_store())
    open_sheet(w3).buttons["Remove Them"].click()
    assert not stuck.exists() and open_sheet(w3) is None
    assert open_sheet(window(make_store())) is None, "told once they are gone"


def test_an_engine_crash_removes_its_partial_copies_and_locks(qtbot, media, tmp_path):
    job = MarkJob(media["long"], "crash", ("Name One", "Name Two"), tmp_path / "copies", tmp_path / "keys")
    proc = EngineProcess(run_render, job, leftovers_of=render_leftovers(job))
    proc.start()
    events = []
    deadline = time.monotonic() + 60
    while not any(isinstance(e, Progressed) and e.stage == "encode" and e.done > 0.1 for e in events):
        assert time.monotonic() < deadline, events[-3:]
        events += proc.poll()
        time.sleep(0.05)
    assert list((tmp_path / "copies").glob("*.partial")), "the run had partial copies on disk"
    pid = next(e.pid for e in events if isinstance(e, Started))
    os.kill(pid, signal.SIGTERM)
    while not proc.done:
        assert time.monotonic() < deadline + 30
        events += proc.poll()
        time.sleep(0.05)
    assert isinstance(events[-1], Failed) and events[-1].problem.kind is ProblemKind.ENGINE_CRASHED
    assert files_in(tmp_path / "copies", tmp_path / "keys") == []


def test_an_engine_killed_while_checking_cancel_never_blocks_the_window():
    """The engine checks Cancel every frame. Killed in the middle of a check, it must not leave the
    window waiting forever on a lock the dead process held."""
    import threading
    for attempt in range(5):
        proc = EngineProcess(fake_engine.checks_cancel, None)
        proc.start()
        deadline = time.monotonic() + 30
        events = []
        while not any(isinstance(e, Started) for e in events):
            assert time.monotonic() < deadline
            events += proc.poll()
            time.sleep(0.02)
        time.sleep(0.3)
        os.kill(events[0].pid, signal.SIGTERM)
        last = []

        def finish():
            proc.cancel()
            while not proc.done:
                last.extend(proc.poll())
                time.sleep(0.02)

        t = threading.Thread(target=finish, daemon=True)
        t.start()
        t.join(20)
        assert not t.is_alive(), f"attempt {attempt + 1}: the window would hang after the engine died"
        assert last, "the run still ends with a last word"


def test_a_hard_stop_at_exit_removes_the_runs_files(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "STOP_S", 0.3)       # this engine never stops on its own
    made = tmp_path / "job_r001_NameOne.mp4.1a2b.partial"
    made.write_text("a partial copy", encoding="utf-8")
    proc = EngineProcess(fake_engine.hang, None, leftovers_of=lambda: [made])
    proc.start()
    deadline = time.monotonic() + 30
    while not any(isinstance(e, Started) for e in proc.poll()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert proc.kill_now() == ()
    assert not made.exists()
