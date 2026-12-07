"""A render killed together with its app (the computer stopped, the app was force quit) is cleaned
up on the next launch, from a record the app keeps while the render runs: only the files that
render made, in whatever folders it used, and only once nothing of it is still running."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from conftest import open_sheet, wait_idle

import fake_engine
from selamark_app import mark_page, runner
from selamark_app.model import MarkJob
from test_quit import listed


def a_dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def a_live_process() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])


def made(path: Path, text: str = "", when: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if when is not None:
        os.utime(path, (when, when))
    return path


def records(store) -> list[Path]:
    return sorted(store.renders_dir.glob("*.json")) if store.renders_dir.exists() else []


def test_a_render_is_recorded_while_it_runs_and_the_record_goes_when_it_ends(window, fake_source, fake_render,
                                                                             monkeypatch, qtbot, tmp_path):
    monkeypatch.setattr(mark_page, "run_render", fake_engine.waits)
    w = window()
    m = w.mark
    assert m.load_source(fake_source())
    m.add_names(["Name One", "اسم تجريبي"])
    m.job_name.setText("recorded")
    m.copies.set_path(tmp_path / "Somewhere Else" / "copies")
    assert m.render()
    qtbot.waitUntil(lambda: m.driver.run.stage == "encode", timeout=5000)
    [rec] = records(w.store)
    r = json.loads(rec.read_text(encoding="utf-8"))
    assert r["job"] == "recorded" and Path(r["copies_dir"]) == (tmp_path / "Somewhere Else" / "copies").resolve()
    assert Path(r["keys_dir"]) == (tmp_path / "keys").resolve()
    assert r["files"] == ["recorded_r001_NameOne.mp4", "recorded_r002_اسمتجريبي.mp4"]
    assert os.getpid() in r["pids"] and r["started"] <= time.time()
    m.cancel()
    wait_idle(qtbot, m)
    assert records(w.store) == [], "a render that ended cleanly leaves no record"


RUN = "0a1b2c3d"            # the run id the app gave the killed render before it started


def interrupted(store, tmp_path, pids, names=("Name One", "اسم تجريبي", "Name Three")):
    """A render of job "dead" in folders that are not the preferences' ones, recorded as started
    ten minutes ago by processes `pids`, with the files it made by then."""
    copies, keys = tmp_path / "Elsewhere" / "copies", tmp_path / "Elsewhere" / "keys"
    job = MarkJob(Path("src.mp4"), "dead", names, copies, keys, run_id=RUN)
    started = time.time() - 600
    runner.record_render(store.renders_dir, job, pids, started)
    return job, started


def offered(sheet) -> dict:
    return {f: sorted(n) for f, n in listed(sheet).items()} if sheet is not None else {}


def test_a_render_killed_with_its_app_is_cleaned_up_in_the_folders_it_used(window, make_store, tmp_path):
    """Only what the killed run claimed and never finished: its own partial copies and its own
    locks (each holds its run id), never a published copy or the job's key file."""
    store = make_store()
    job, started = interrupted(store, tmp_path, [a_dead_pid(), a_dead_pid()])
    copies, keys = job.copies_dir, job.keys_dir
    owned = [made(keys / "dead.lock", RUN), made(copies / ".dead.lock", RUN),
             made(copies / f"dead_r002_اسمتجريبي.mp4.{RUN}.partial", "half a copy"),
             made(copies / f"dead_r003_NameThree.mp4.{RUN}.partial", "half a copy")]
    an_hour_ago = time.time() - 3600
    kept = [made(copies / "other_r001_NameOne.mp4.99aa88bb.partial", "another job's render, written just now"),
            made(copies / "dead_r002_اسمتجريبي.mp4.99aa88bb.partial", "another run of this job"),
            made(copies / "notes.partial", "not the engine's"),
            made(keys / "uv.lock", "another tool's lock"),
            made(keys / "older.manifest.json", "{}", an_hour_ago),
            # published before the app died: a copy, and the key file, which is never offered
            made(copies / "dead_r001_NameOne.mp4", "a published copy"),
            made(keys / "dead.manifest.json", "{}"),
            # the preferences' folders hold files of the same names: not this render's
            made(tmp_path / "copies" / f"dead_r002_اسمتجريبي.mp4.{RUN}.partial", "another run's", an_hour_ago),
            made(tmp_path / "keys" / "dead.lock", RUN, an_hour_ago)]

    w = window(store)
    sheet = open_sheet(w)
    assert sheet is not None, "the record names what the killed render made"
    assert offered(sheet) == {copies.resolve(): sorted(p.name for p in owned if p.parent == copies),
                              keys.resolve(): ["dead.lock"]}
    sheet.buttons["Remove Them"].click()
    assert [p for p in owned if p.exists()] == [] and [p for p in kept if not p.exists()] == []
    assert records(store) == []
    assert open_sheet(window(make_store())) is None, "told once"


def test_a_foreign_copy_and_lock_at_the_expected_paths_are_never_offered(window, make_store, tmp_path):
    """The app died after publishing; a copy was moved in by hand and another run took the
    job's lock. Both sit where the dead run would have written, after it started: neither is its."""
    store = make_store()
    job, _ = interrupted(store, tmp_path, [a_dead_pid()])
    copies, keys = job.copies_dir, job.keys_dir
    foreign = [made(copies / "dead_r001_NameOne.mp4", "a copy moved here by hand"),
               made(keys / "dead.lock", "fedcba98"), made(copies / ".dead.lock", ""),
               made(keys / "dead.manifest.json", "{}")]
    part = made(copies / f"dead_r002_اسمتجريبي.mp4.{RUN}.partial", "half a copy")
    sheet = open_sheet(window(store))
    assert offered(sheet) == {copies.resolve(): [part.name]}
    sheet.buttons["Remove Them"].click()
    assert all(p.exists() for p in foreign) and not part.exists()


def test_a_crash_between_reserving_and_filling_the_last_copy_is_unfinished(window, make_store, tmp_path):
    """On a drive without hard links a copy is published by reserving its name (a file holding the
    run id) and renaming the partial over it: a crash in between leaves both, and both are the run's."""
    store = make_store()
    job, _ = interrupted(store, tmp_path, [a_dead_pid()])
    copies, keys = job.copies_dir, job.keys_dir
    done = [made(keys / "dead.manifest.json", "{}"), made(copies / "dead_r001_NameOne.mp4", "published"),
            made(copies / "dead_r002_اسمتجريبي.mp4", "published")]
    reserved = made(copies / "dead_r003_NameThree.mp4", RUN)
    part = made(copies / f"dead_r003_NameThree.mp4.{RUN}.partial", "the last copy, whole")
    sheet = open_sheet(window(store))
    assert offered(sheet) == {copies.resolve(): sorted([reserved.name, part.name])}
    assert all(p.exists() for p in done)


def test_a_published_job_with_a_copy_moved_away_offers_nothing(window, make_store, tmp_path):
    """A stale record, the key file, 3 of 4 copies and no partial file. The
    run finished publishing; a copy was moved away later. Nothing there is unfinished."""
    store = make_store()
    names = ("Name One", "Name Two", "Name Three", "Name Four")
    job, _ = interrupted(store, tmp_path, [a_dead_pid()], names)
    files = [made(job.keys_dir / "dead.manifest.json", "{}")] + \
        [made(job.copies_dir / f"dead_r00{i}_Name{n}.mp4", "a finished copy") for i, n in ((1, "One"), (2, "Two"),
                                                                                          (4, "Four"))]
    assert open_sheet(window(store)) is None
    assert all(p.exists() for p in files) and records(store) == []


def test_a_render_still_running_without_its_window_is_left_alone(window, make_store, tmp_path):
    """An engine can outlive its window; until it ends, its files are its own."""
    store = make_store()
    engine = a_live_process()
    try:
        job, _ = interrupted(store, tmp_path, [a_dead_pid(), engine.pid])
        partial = made(job.copies_dir / "dead_r001_NameOne.mp4.0a1b2c3d.partial", "being written")
        assert open_sheet(window(store)) is None
        assert partial.exists() and len(records(store)) == 1
        assert engine.poll() is None, "looking did not stop it"
    finally:
        engine.kill()
        engine.wait()
    assert open_sheet(window(make_store())) is not None, "named once it has ended"


def test_a_render_that_finished_as_its_app_died_keeps_its_copies(window, make_store, tmp_path):
    store = make_store()
    job, _ = interrupted(store, tmp_path, [a_dead_pid()])
    finished = [made(job.copies_dir / f, "a finished copy") for f in
                ("dead_r001_NameOne.mp4", "dead_r002_اسمتجريبي.mp4", "dead_r003_NameThree.mp4")]
    finished.append(made(job.keys_dir / "dead.manifest.json", "{}"))
    assert open_sheet(window(store)) is None
    assert all(p.exists() for p in finished) and records(store) == []


def test_a_process_is_seen_alive_without_being_touched():
    """On Windows os.kill(pid, 0) would end the process; asking must not."""
    p = a_live_process()
    try:
        assert runner.pid_alive(p.pid) and runner.pid_alive(os.getpid())
        time.sleep(0.2)
        assert p.poll() is None
    finally:
        p.kill()
        p.wait()
    assert not runner.pid_alive(p.pid) and not runner.pid_alive(a_dead_pid())


APP = r'''
import os, sys, time
from pathlib import Path


def main(root: Path, clip: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    import fake_engine
    from selamark_app import mark_page
    from selamark_app.main_window import MainWindow
    from selamark_app.store import Store, fixed_key
    mark_page.run_render = fake_engine.stages_files      # a render that stays mid-encode
    from fractions import Fraction                      # and a source never decoded, as fake_source
    import numpy as np
    from selamark_app import engine, viewer
    from selamark_app.model import ClipFacts
    engine.clip_facts = lambda p: ClipFacts(Path(p), 1920, 1080, Fraction(24), 10.0, 240, True, "aac", False,
                                            Path(p).stat().st_size, "fps=24/1")
    viewer.grab_frame = lambda path, t, size, pre=None, info=None: np.full((size[1], size[0], 3), 90, np.uint8)
    app = QApplication([])
    w = MainWindow(Store(QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat), root / "data",
                         fixed_key), detect_encoders=False)
    m = w.mark
    assert m.load_source(clip)
    m.add_names(["Name One", "Name Two"])
    m.job_name.setText("killed")
    m.copies.set_path(root.parent / "Other Copies")
    assert m.render()
    deadline = time.monotonic() + 120
    while m.driver.run.stage != "encode":
        assert time.monotonic() < deadline
        app.processEvents()
        time.sleep(0.02)
    (root / "engine.pid").write_text(str(m.driver.proc.pid), encoding="utf-8")
    os._exit(9)             # killed: no clean up, no atexit; its engine is left running


if __name__ == "__main__":  # the engine process imports this file again
    main(Path(sys.argv[1]), Path(sys.argv[2]))
'''


def end(pid: int) -> None:
    try:
        os.kill(pid, 9)             # on Windows: TerminateProcess
    except OSError:
        pass
    deadline = time.monotonic() + 10
    while runner.pid_alive(pid):
        assert time.monotonic() < deadline, f"process {pid} would not end"
        time.sleep(0.05)


def test_an_app_killed_mid_render_is_cleaned_up_after_on_the_next_launch(window, make_store, fake_source, tmp_path):
    make_store()                                    # the preferences the killed app starts with
    script, said = tmp_path / "app.py", tmp_path / "app.txt"
    script.write_text(APP, encoding="utf-8")
    root = Path(__file__).parent
    with open(said, "w", encoding="utf-8") as out:  # a file, not a pipe: the orphaned engine holds it open
        app = subprocess.Popen([sys.executable, str(script), str(tmp_path / "state"), str(fake_source())],
                               stdout=out, stderr=subprocess.STDOUT,
                               env=dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, (root.parents[1], root)))))
        code = app.wait(120)
    pid_file = tmp_path / "state" / "engine.pid"
    assert code == 9 and pid_file.exists(), said.read_text(encoding="utf-8")[-2000:]
    engine = int(pid_file.read_text(encoding="utf-8"))
    copies = tmp_path / "Other Copies"
    try:
        assert runner.pid_alive(engine), "the engine outlived its app"
        assert open_sheet(window(make_store())) is None, "a render still running is left alone"
        parts = sorted(p.name for p in copies.glob("killed_r*.partial"))
        assert len(parts) == 2
    finally:
        end(engine)
    sheet = open_sheet(window(make_store()))
    assert sheet is not None
    assert {f: sorted(n) for f, n in listed(sheet).items()} == {
        copies.resolve(): [".killed.lock"] + parts, (tmp_path / "keys").resolve(): ["killed.lock"]}
    sheet.buttons["Remove Them"].click()
    assert list(copies.iterdir()) == [] and list((tmp_path / "keys").iterdir()) == []


def test_an_empty_file_at_a_copys_name_beside_the_runs_partial_is_not_offered(window, make_store, tmp_path):
    """The run died mid-encode; a zero-byte file someone else made sits at one copy's name
    beside the run's own partial. An empty file proves nothing: only the partial is the run's."""
    store = make_store()
    job, _ = interrupted(store, tmp_path, [a_dead_pid()])
    foreign = made(job.copies_dir / "dead_r001_NameOne.mp4", "")
    part = made(job.copies_dir / f"dead_r001_NameOne.mp4.{RUN}.partial", "half a copy")
    sheet = open_sheet(window(store))
    assert offered(sheet) == {job.copies_dir.resolve(): [part.name]}
    sheet.buttons["Remove Them"].click()
    assert foreign.exists() and not part.exists()


def test_a_file_offered_is_proved_the_runs_again_right_before_it_is_removed(window, make_store, tmp_path):
    """The files are offered at launch and removed when Remove Them is pressed, maybe much later.
    A lock that another run took in between is no longer the dead run's, and stays."""
    store = make_store()
    job, _ = interrupted(store, tmp_path, [a_dead_pid()])
    lock = made(job.keys_dir / "dead.lock", RUN)
    part = made(job.copies_dir / f"dead_r001_NameOne.mp4.{RUN}.partial", "half a copy")
    sheet = open_sheet(window(store))
    assert offered(sheet) == {job.copies_dir.resolve(): [part.name], job.keys_dir.resolve(): [lock.name]}
    lock.write_text("fedcba98", encoding="utf-8")          # another run of the job started meanwhile
    sheet.buttons["Remove Them"].click()
    assert lock.read_text(encoding="utf-8") == "fedcba98" and not part.exists()
