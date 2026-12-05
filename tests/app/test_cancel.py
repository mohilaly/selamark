"""Cancelling a render leaves nothing behind: no copies, no partial files, no key, no locks."""
import time
from pathlib import Path

import fake_engine
import pytest
from conftest import wait_idle

from selamark_app.model import CancelledEv, Failed, MarkJob, Phase, ProblemKind, Progressed, RowStatus
from selamark_app.runner import EngineProcess, render_leftovers, run_render


def files_in(*dirs):
    return sorted(p.name for d in dirs if d.exists() for p in d.iterdir())


def test_cancel_mid_render_leaves_no_files(qtbot, window, media, tmp_path):
    w = window()
    m = w.mark
    assert m.load_source(media["long"])
    m.add_names(["Name One", "Name Two", "Name Three"])
    assert m.render()
    qtbot.waitUntil(lambda: m.driver.run.stage == "encode" and m.driver.run.done > 0.05, timeout=60_000)
    assert m.cancel_btn.isEnabled()
    m.cancel()
    assert m.driver.run.phase is Phase.CANCELLING
    wait_idle(qtbot, m, 60)
    assert m.driver.run.phase is Phase.CANCELLED
    assert all(r.status is RowStatus.CANCELLED for r in m.rows)
    assert "No copies were kept" in m.rows_msg.text.text()
    assert files_in(tmp_path / "copies", tmp_path / "keys") == []
    assert w.library.entries == ()


def test_hard_stop_after_grace_removes_partial_files(qtbot, media, tmp_path):
    """If the engine does not stop in time it is killed, and the app removes what the run wrote."""
    job = MarkJob(media["long"], "hard", ("Name One", "Name Two"), tmp_path / "copies", tmp_path / "keys")
    proc = EngineProcess(run_render, job, leftovers_of=render_leftovers(job), grace_s=0.0)
    proc.start()
    events = []
    deadline = time.monotonic() + 60
    while not any(isinstance(e, Progressed) and e.stage == "encode" and e.done > 0.1 for e in events):
        assert time.monotonic() < deadline, events[-3:]
        events += proc.poll()
        time.sleep(0.05)
    assert list((tmp_path / "copies").glob("*.partial")), "the run had partial copies on disk"
    proc.cancel()
    while not proc.done:
        assert time.monotonic() < deadline + 30
        events += proc.poll()
        time.sleep(0.05)
    assert isinstance(events[-1], CancelledEv) and events[-1].leftovers == ()
    assert files_in(tmp_path / "copies", tmp_path / "keys") == []


def made(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_runs_clean_up_lists_only_what_it_can_prove_its_own(tmp_path):
    """The clean-up went by file date, so it listed the published copy, the key
    file, another run's lock and another run's partial with this run's own partial."""
    copies, keys = tmp_path / "copies", tmp_path / "keys"
    job = MarkJob(Path("src.mp4"), "pubjob", ("Name One",), copies, keys, run_id="deadbeef")
    made(keys / "pubjob.manifest.json", "{}")
    made(copies / "pubjob_r001_NameOne.mp4", "a published copy")
    made(keys / "pubjob.lock", "12345678")
    made(copies / "pubjob_r001_NameOne.mp4.12345678.partial", "another run's")
    own = made(copies / "pubjob_r001_NameOne.mp4.deadbeef.partial", "this run's")
    assert list(render_leftovers(job)()) == [own]


def test_an_engine_that_dies_after_publishing_keeps_its_copies_and_key_file(tmp_path):
    """An engine that dies after embed published (during SourceTrack.keep()) lost
    every finished copy and the key file, and another run's partial, lock and copies with them."""
    copies, keys = tmp_path / "copies", tmp_path / "keys"
    job = MarkJob(Path("src.mp4"), "pubjob", ("Name One", "Name Two"), copies, keys, run_id="deadbeef")
    theirs = [made(copies / "pubjob_r002_NameTwo.mp4.12345678.partial", "another run's"),
              made(keys / "pubjob.lock", "12345678"), made(copies / ".pubjob.lock", "12345678"),
              made(copies / "other_r001_NameOne.mp4", "another job's copy"),
              made(keys / "other.manifest.json", "{}")]
    proc = EngineProcess(fake_engine.publishes_then_dies, job, leftovers_of=render_leftovers(job))
    proc.start()
    events = []
    deadline = time.monotonic() + 60
    while not proc.done:
        assert time.monotonic() < deadline, events[-3:]
        events += proc.poll()
        time.sleep(0.05)
    assert isinstance(events[-1], Failed) and events[-1].problem.kind is ProblemKind.ENGINE_CRASHED
    assert files_in(copies, keys) == sorted([".pubjob.lock", "other.manifest.json", "other_r001_NameOne.mp4",
                                             "pubjob.lock", "pubjob.manifest.json", "pubjob_r001_NameOne.mp4",
                                             "pubjob_r002_NameTwo.mp4", "pubjob_r002_NameTwo.mp4.12345678.partial"])
    assert all(p.exists() for p in theirs)


def _stopped(window, fake_source, monkeypatch, engine_fn):
    import selamark_app.mark_page as mark_page
    from conftest import InlineEngine
    monkeypatch.setattr(mark_page, "EngineProcess", InlineEngine)
    monkeypatch.setattr(mark_page, "run_render", engine_fn)
    w = window()
    m = w.mark
    assert m.load_source(fake_source())
    m.add_names(["Name One", "Name Two"])
    assert m.render()
    return w, m


def test_a_render_stopped_hard_after_publishing_says_its_copies_are_kept(qtbot, window, fake_source, monkeypatch,
                                                                         tmp_path):
    """After a hard stop the page said "No copies were kept" though the run had published its key file
    and every copy (which a hard stop keeps): the words now say what is on disk."""
    w, m = _stopped(window, fake_source, monkeypatch, fake_engine.publishes_then_is_stopped)
    wait_idle(qtbot, m, 10)
    text = m.rows_msg.text.text()
    assert "No copies were kept" not in text and "No copies were kept" not in m.bar.stage.text()
    assert "all 2 copies" in text and str(tmp_path / "copies") in text and str(tmp_path / "keys") in text
    assert all(r.status is RowStatus.DONE for r in m.rows)
    assert [e.job for e in w.library.entries] == [m.job.job]       # Jobs lists it, as after any finished render


def test_an_engine_that_crashed_after_publishing_does_not_ask_to_try_again(qtbot, window, fake_source, monkeypatch,
                                                                         tmp_path):
    w, m = _stopped(window, fake_source, monkeypatch, fake_engine.publishes_then_crashes)
    wait_idle(qtbot, m, 10)
    text = m.rows_msg.text.text()
    assert "Try again" not in text
    assert "all 2 copies" in text and str(tmp_path / "copies") in text and str(tmp_path / "keys") in text
    assert all(r.status is RowStatus.DONE for r in m.rows)
    assert [e.job for e in w.library.entries] == [m.job.job]


def test_a_render_killed_while_publishing_names_what_was_kept_and_what_was_not(qtbot, window, fake_source,
                                                                              monkeypatch):
    w, m = _stopped(window, fake_source, monkeypatch, fake_engine.publishes_one_then_crashes)
    wait_idle(qtbot, m, 10)
    text = m.rows_msg.text.text()
    assert "Try again" not in text
    assert "1 of 2 copies" in text and "Name Two" in text and "key file" in text and "new job" in text
    assert [r.status for r in m.rows] == [RowStatus.DONE, RowStatus.FAILED]


def test_a_plain_cancel_still_says_no_copies_were_kept(qtbot, window, fake_source, monkeypatch):
    w, m = _stopped(window, fake_source, monkeypatch, fake_engine.waits)
    m.cancel()
    wait_idle(qtbot, m, 10)
    assert "No copies were kept" in m.rows_msg.text.text()
    assert w.library.entries == ()


@pytest.mark.parametrize("content", [None, b""], ids=["holding the run id", "empty"])
def test_a_key_name_reserved_and_never_filled_is_no_key(qtbot, window, fake_source, monkeypatch, content):
    """Stopped after the key file's name was reserved but before it was filled (a drive without
    hard links): the page said a key file was kept. A key is reported only when the file there is a
    key file this job can use."""
    from functools import partial
    from selamark_app.runner import kept_after_stop
    w, m = _stopped(window, fake_source, monkeypatch, partial(fake_engine.leaves_at_the_key_name, content=content))
    wait_idle(qtbot, m, 10)
    assert kept_after_stop(m.job).key is None
    text = m.rows_msg.text.text()
    name = m.job.keys_dir / f"{m.job.job}.manifest.json"
    if content == b"":          # nothing proves an empty file the run's: it is named, never removed
        assert name.exists() and str(name) in text and "cannot prove" in text
        text = text.replace(str(name), "")
    assert "No copies were kept" in text and "key" not in text.lower().replace("keep the key private", "")
    assert w.library.entries == ()


def test_an_empty_file_at_a_copys_name_is_not_a_kept_copy(qtbot, window, fake_source, monkeypatch):
    """A copy's name reserved and stopped before the run id was written in it: an empty file, not a
    copy (a published copy is never empty)."""
    from functools import partial
    from selamark_app.runner import kept_after_stop
    w, m = _stopped(window, fake_source, monkeypatch, partial(fake_engine.leaves_at_the_key_name, copy=b""))
    wait_idle(qtbot, m, 10)
    assert kept_after_stop(m.job).copies == ()
    assert "No copies were kept" in m.rows_msg.text.text()


def test_the_runs_unfilled_key_reservation_is_cleaned_up_with_its_other_files(tmp_path):
    from selamark_app.runner import run_files
    copies, keys = tmp_path / "copies", tmp_path / "keys"
    copies.mkdir()
    keys.mkdir()
    (keys / "job.manifest.json").write_text("abcd1234", encoding="ascii")
    (keys / "other.manifest.json").write_text("abcd1234", encoding="ascii")
    (keys / "kept.manifest.json").write_text("{}", encoding="utf-8")
    assert list(run_files("job", copies, keys, ["job_r001_A.mp4"], "abcd1234")) == [keys / "job.manifest.json"]
    assert list(run_files("kept", copies, keys, ["kept_r001_A.mp4"], "abcd1234")) == [], "a key file is never removed"
