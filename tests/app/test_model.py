"""The app's domain rules, without Qt or the engine."""

from fractions import Fraction
from pathlib import Path

import pytest

from sela_mark.progress import Batch
from selamark_app.model import (
    CancelledEv,
    ClipFacts,
    Failed,
    Finished,
    IllegalTransition,
    Library,
    LibraryEntry,
    Phase,
    Preferences,
    Problem,
    ProblemKind,
    Progressed,
    RecipientRow,
    RenderOutcome,
    RowStatus,
    Run,
    add_names,
    estimate_render,
    folder_problem,
    job_problems,
    parse_names,
    rename,
    rows_for_progress,
    timecode,
)


def test_run_moves_through_its_phases():
    r = Run().start(10.0)
    assert r.phase is Phase.RUNNING and r.busy
    r = r.apply(Progressed("encode", 0.5))
    assert r.done == 0.5 and r.stage == "encode"
    r = r.apply(Progressed("encode", 0.4))
    assert r.done == 0.5, "progress never goes back"
    r = r.cancel()
    assert r.phase is Phase.CANCELLING
    r = r.apply(CancelledEv())
    assert r.phase is Phase.CANCELLED and not r.busy
    r = r.apply(Finished(RenderOutcome(Path("m"), ())))
    assert r.phase is Phase.CANCELLED, "a straggler after the end changes nothing"
    r = r.start(20.0)
    assert r.phase is Phase.RUNNING and r.done == 0.0


def test_run_refuses_a_second_start_and_reports_failure():
    r = Run().start(0.0)
    with pytest.raises(IllegalTransition):
        r.start(1.0)
    r = r.apply(Failed(Problem(ProblemKind.LOCKED, "locked")))
    assert r.phase is Phase.FAILED and r.problem.kind is ProblemKind.LOCKED


def test_an_edit_returns_a_finished_run_to_idle_and_leaves_a_busy_one_alone():
    done = Run().start(0.0).apply(Finished(RenderOutcome(Path("m"), (Path("c"),))))
    back = done.edited()
    assert back.phase is Phase.IDLE and back.outcome is None and back.done == 0.0
    for ended in (
        Run().start(0.0).apply(Failed(Problem(ProblemKind.LOCKED, "locked"))),
        Run().start(0.0).cancel().apply(CancelledEv()),
    ):
        assert ended.edited().phase is Phase.IDLE
    running = Run().start(0.0)
    assert running.edited() is running, "the running job keeps the form it started from"
    assert running.cancel().edited().phase is Phase.CANCELLING
    assert Run().edited() == Run()


def test_time_left_needs_a_rate():
    r = Run().start(0.0).apply(Progressed("encode", 0.25))
    assert r.seconds_left(1.0) is None
    assert r.seconds_left(10.0) == pytest.approx(30.0)


def clip(seconds: float, w: int = 1920, h: int = 1080, audio: bool = True) -> ClipFacts:
    return ClipFacts(Path("s.mp4"), w, h, Fraction(24), seconds, round(seconds * 24), audio, "aac", False, 1)


def test_render_estimate_scales_with_the_job_and_flags_a_long_one():
    one = estimate_render(clip(60), 1, "x264", 17)
    assert estimate_render(clip(60), 10, "x264", 17).bytes == pytest.approx(10 * one.bytes)
    assert estimate_render(clip(120), 1, "x264", 17).seconds == pytest.approx(2 * one.seconds)
    video = estimate_render(clip(60, audio=False), 1, "x264", 17).bytes
    assert estimate_render(clip(60, audio=False), 1, "x264", 23).bytes == pytest.approx(
        video / 2, rel=0.01
    ), "6 steps of quality halve the size"
    assert 50e6 < video < 200e6, "a minute of 1080p at quality 17 is tens of MB"
    assert not estimate_render(clip(12, 640, 360), 3, "x264", 17).long
    assert estimate_render(clip(2 * 3600), 10, "nvenc", 17).long, "ten copies of a feature film"
    assert estimate_render(clip(2 * 3600), 1, "nvenc", 17).seconds < 30 * 60


def test_names_refuse_empty_and_duplicates():
    ch = add_names((), ["Name One", "  name   one ", "", "اسم تجريبي", "Name Two"])
    assert [r.name for r in ch.rows] == ["Name One", "اسم تجريبي", "Name Two"]
    assert len(ch.refused) == 2 and "Skipped 2 names" in ch.message
    ch2 = rename(ch.rows, 2, "NAME ONE")
    assert ch2.rows == ch.rows and "already in the list" in ch2.message
    assert rename(ch.rows, 2, "").message == "A recipient needs a name."
    assert rename(ch.rows, 2, "Name Three").rows[2].name == "Name Three"


def test_parse_names_from_paste_txt_and_csv():
    assert parse_names("Name One\r\n\r\nName Two\tx\n") == ["Name One", "Name Two"]
    assert parse_names('﻿Name,Email\nName One,a@b\n"Two, Jr",c@d\n', csv_like=True) == ["Name One", "Two, Jr"]
    assert parse_names("الاسم;x\nاسم تجريبي;y\n", csv_like=True) == ["اسم تجريبي"]


def test_a_one_column_csv_gives_one_name_per_row_without_its_header():
    """A sheet saved with only a Name column has no delimiter to find."""
    assert parse_names("Name\nName One\nاسم تجريبي\n", csv_like=True) == ["Name One", "اسم تجريبي"]
    assert parse_names("﻿الاسم\r\nاسم تجريبي\r\nName Two\r\n", csv_like=True) == ["اسم تجريبي", "Name Two"]
    assert parse_names('Name\n"Two, Jr"\nName One\n', csv_like=True) == ["Two, Jr", "Name One"]


def test_rows_follow_the_batch_the_engine_reports():
    rows = tuple(RecipientRow(f"n{i}") for i in range(5))
    assert all(r.status is RowStatus.QUEUED for r in rows_for_progress(rows, Progressed("prepare", 0.005)))
    mid = rows_for_progress(rows, Progressed("encode", 0.7, batch=Batch(2, 4, 0.25)))
    assert [r.status for r in mid] == [RowStatus.ENCODING] * 4 + [RowStatus.QUEUED]
    assert [r.progress for r in mid] == [1.0, 1.0, 0.25, 0.25, 0.0]
    assert all(r.status is RowStatus.CHECKING for r in rows_for_progress(rows, Progressed("verify", 0.95)))


def test_keys_folder_rule(tmp_path):
    assert folder_problem(tmp_path / "copies", tmp_path / "copies" / "keys")
    assert folder_problem(tmp_path / "x", tmp_path / "x")
    assert folder_problem(tmp_path / "copies", tmp_path / "keys") is None
    probs = job_problems(False, "bad name", (), tmp_path / "c", tmp_path / "c" / "k")
    assert len(probs) == 4


def test_timecode():
    assert timecode(0, Fraction(24)) == "00:00:00:00"
    assert timecode(24 * 3661 + 5, Fraction(24)) == "01:01:01:05"
    assert timecode(30, Fraction(30000, 1001)) == "00:00:01:00"


def test_preferences_parse_and_never_keep_keys_inside_copies(tmp_path):
    d = Preferences(copies_dir=tmp_path / "c", keys_dir=tmp_path / "k")
    p = Preferences.from_raw({"encoder": "nvenc", "crf": "20", "visible": "false", "ui_scale": "125"}, d)
    assert (p.encoder, p.crf, p.visible, p.ui_scale) == ("nvenc", 20, False, 125)
    p = Preferences.from_raw({"encoder": "bogus", "crf": "x", "keys_dir": str(tmp_path / "c" / "k")}, d)
    assert (p.encoder, p.crf, p.keys_dir) == ("x264", 17, d.keys_dir)


def test_library_round_trip_skips_bad_entries(tmp_path):
    e = LibraryEntry(
        tmp_path / "k" / "j.manifest.json",
        "j",
        "2026-12-03T10:00:00+03:00",
        tmp_path / "s.mp4",
        ("Name One", "اسم تجريبي"),
        None,
    )
    lib = Library().put(e)
    text = lib.dumps().replace('"jobs": [', '"jobs": [{"job": "broken"}, ')
    back = Library.loads(text)
    assert back.entries == (e,)
    assert Library.loads("not json").entries == ()
    assert lib.drop(e.manifest).entries == ()
