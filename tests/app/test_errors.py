"""Bad inputs and engine refusals reach the user as a sentence saying what to do."""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import reencode, wait_idle

from sela_mark import errors
from selamark_app.engine import explain
from selamark_app.model import Answer, Phase, ProblemKind, RowStatus, Verdict
from selamark_app.prefs import PrefsDialog

NAMED = [
    errors.KeysInsideCopies(),
    errors.JobLocked("j", Path("k/j.lock")),
    errors.WouldOverwrite(["j_r001.mp4"]),
    errors.Unmarkable("no room", 2, 10),
    errors.Unmarkable("byte-identical"),
    errors.TextDoesNotFit("Name One", (640, 360)),
    errors.OriginalDiffers(),
    errors.NotAVideo(Path("x.mp4"), "no video stream"),
    errors.TooShort(Path("s.mp4")),
    errors.WrongDuration(),
    errors.OtherScheme("selamark-v1", "selamark-v2"),
    errors.BadJobName(),
    errors.EncoderFailed(["exit 1"]),
    errors.NoFfmpeg("ffmpeg and ffprobe not found"),
    errors.SourceChanged(Path("src.mp4")),
    errors.DiskFull(Path("D:/Copies"), 12 << 20),
    errors.FilterUnavailable(["zscale"]),
    errors.UnsafeChain("they use the filter “movie”, which Underprint does not run"),
    errors.UnreadableVideo(Path("found.mp4"), "moov atom not found"),
    errors.DamagedKeyFile("fps can't be read.", Path("k/j.manifest.json")),
    errors.ReferenceDamaged("it was changed or cut short since it was saved", Path("k/j.reference")),
    errors.ReferenceFailed("Could not write header"),
    errors.ReferenceNotMade("the film was changed or replaced while it was read"),
]


def msg(m) -> str:
    return m.text.text() if m.isVisibleTo(m.window()) or not m.isHidden() else ""


def test_form_refusals(window, media, tmp_path):
    w = window()
    m = w.mark
    assert not m.render()
    assert "Open the film first" in msg(m.rows_msg)

    bogus = tmp_path / "notes.mp4"
    bogus.write_text("not a video", encoding="utf-8")
    assert not m.load_source(bogus)
    assert "can't be read as a video" in msg(m.source_msg)

    assert m.load_source(media["clip"])
    m.add_input.setText("   ")
    m.add_from_input()
    assert msg(m.rows_msg) == "A recipient needs a name."
    m.add_names(["Name One"])
    m.add_names(["name one"])
    assert "already in the list" in msg(m.rows_msg) and len(m.rows) == 1
    m.add_names(["Name Two"])
    m.rename_row(1, "NAME ONE")
    assert "already in the list" in msg(m.rows_msg) and m.rows[1].name == "Name Two"

    m.job_name.setText("my job")
    assert not m.render()
    assert "only letters, digits" in msg(m.rows_msg)
    m.job_name.setText("errjob")

    m.keys.set_path(tmp_path / "copies" / "keys", emit=True)
    assert "can't be the copies folder or inside it" in msg(m.folder_msg)
    assert not m.render()
    assert "can't be the copies folder or inside it" in msg(m.rows_msg)
    assert m.driver.run.phase is Phase.IDLE


def test_name_too_long_for_the_picture(qtbot, window, media):
    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    long_name = "A very long recipient name " * 5
    m.add_names(["Name One", long_name])
    m.viewer.show_recipient(m.rows[1].name)
    qtbot.waitUntil(lambda: "too long to fit a 640x360 picture" in m.viewer.view.notice, timeout=5_000)
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.FAILED
    assert m.driver.run.problem.kind is ProblemKind.NAME_TOO_LONG
    assert "too long to fit" in msg(m.rows_msg) and "Shorten it" in msg(m.rows_msg)
    assert m.rows[1].status is RowStatus.FAILED


def test_a_name_too_long_fails_only_its_own_row(qtbot, window, fake_source, fake_render, monkeypatch):
    import fake_engine

    from selamark_app import mark_page

    monkeypatch.setattr(mark_page, "run_render", fake_engine.refuses_the_longest_name)
    m = window().mark
    assert m.load_source(fake_source())
    m.add_names(["Name One", "A very long recipient name " * 5, "Name Three"])
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.problem.kind is ProblemKind.NAME_TOO_LONG
    assert [r.status for r in m.rows] == [RowStatus.READY, RowStatus.FAILED, RowStatus.READY]
    assert [ix.row() for ix in m.table.selectionModel().selectedRows()] == [1]


def test_black_source_is_refused(qtbot, window, media, tmp_path):
    w = window()
    m = w.mark
    assert m.load_source(media["black"])
    m.add_names(["Name One", "Name Two"])
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.problem.kind is ProblemKind.UNMARKABLE
    assert "too dark or flat to carry the hidden mark" in msg(m.rows_msg)
    assert not any((tmp_path / "copies").glob("*.mp4"))


def test_locked_job(qtbot, window, media, tmp_path):
    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    m.add_names(["Name One"])
    m.job_name.setText("lockedjob")
    (tmp_path / "keys").mkdir(exist_ok=True)
    (tmp_path / "keys" / "lockedjob.lock").write_text("", encoding="utf-8")
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.problem.kind is ProblemKind.LOCKED
    assert "is locked" in msg(m.rows_msg) and m.rows_msg.action.text() == "Show Lock File"


def test_existing_copies_are_never_overwritten(qtbot, window, media):
    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    m.add_names(["Name One"])
    m.job_name.setText("twice")
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE
    assert not m.render()
    assert "already has copies or a key here" in msg(m.rows_msg)


def test_trace_needs_a_file_and_asks_for_a_moved_original_only_when_it_needs_it(
    qtbot, window, media, tmp_path
):
    original = tmp_path / "orig.mp4"
    shutil.copy(media["clip"], original)
    w = window()
    m, t = w.mark, w.trace
    assert not t.trace()
    assert "Choose the suspect file first" in msg(t.result_msg)
    assert m.load_source(original)
    m.add_names(["Name One", "Name Two"])
    m.save_reference.setChecked(False)  # a job without a saved reference: the original is all it has
    assert m.render()
    wait_idle(qtbot, m)
    manifest, copy = m.outcome.manifest, m.outcome.copies[0]

    moved = tmp_path / "moved" / "orig.mp4"
    moved.parent.mkdir()
    original.rename(moved)
    assert t.load_suspect(copy)
    wait_idle(qtbot, t)
    assert t.outcome.answer is Answer.EXACT and t.outcome.trace.accused == ("Name One",), (
        "an exact copy needs no original"
    )
    assert t.card.relink_btn.isHidden()

    leak = reencode(m.outcome.copies[1], tmp_path / "leak.mp4", "-vf", "scale=480:-2")
    assert t.load_suspect(leak)
    wait_idle(qtbot, t)
    assert t.outcome.answer is Answer.NEEDS_ORIGINAL and t.outcome.manifest == manifest
    assert "The original video is not at" in t.card.line.text() and not t.card.relink_btn.isHidden()
    t.relink(moved)
    assert w.library.entries[0].original == moved.resolve(), "relink saved in the library"
    assert t.driver.busy, "and the search runs again"
    wait_idle(qtbot, t)
    assert t.outcome.answer is Answer.MATCH and t.outcome.trace.accused == ("Name Two",)
    assert t.outcome.trace.record["original"] == str(moved.resolve())


def test_preferences_refuse_keys_inside_copies(window, tmp_path):
    w = window()
    dlg = PrefsDialog(replace(w.prefs, copies_dir=tmp_path / "c"), ["x264"], w)
    dlg.keys.set_path(tmp_path / "c" / "keys", emit=True)
    assert not dlg.save_btn.isEnabled()
    assert "can't be the copies folder" in msg(dlg.folder_msg)
    dlg.keys.set_path(tmp_path / "private", emit=True)
    assert dlg.save_btn.isEnabled()
    dlg.reject()


def test_a_full_drive_is_named_with_what_is_free_not_blamed_on_the_encoder():
    import errno

    p = explain(errors.DiskFull(Path("D:/Copies"), 12_000_000))
    assert "D:" in p.message and "full" in p.message and "12 MB free" in p.message and "x264" not in p.message
    assert p.path == Path("D:/Copies")
    keys = explain(OSError(errno.ENOSPC, "No space left on device", "K:/keys/j.manifest.json"))
    assert "full" in keys.message and "K:" in keys.message, keys.message


def test_a_stopped_nvenc_encoder_names_the_driver_it_needs():
    """FFmpeg 9.1's NVENC interface (nv-codec-headers 13.1.15) needs NVIDIA driver 610.0 or later."""
    p = explain(errors.EncoderFailed(["OpenEncodeSessionEx failed: unsupported device (2)"], encoder="nvenc"))
    assert "NVIDIA driver 610.0 or later" in p.message and "x264" in p.message, p.message
    assert "610" not in explain(errors.EncoderFailed(["exit 1"], encoder="x264")).message


def test_every_named_engine_error_has_its_own_sentence():
    assert {type(e) for e in NAMED} == set(errors.EngineError.__subclasses__()), (
        "a new engine error needs a sentence"
    )
    for e in NAMED:
        p = explain(e)
        assert not p.message.startswith("Something went wrong") and str(e) in p.detail, type(e).__name__
    assert explain(errors.JobLocked("j", Path("k/j.lock"))).path == Path("k/j.lock")
    assert "only 2 of 10 seconds" in explain(NAMED[3]).message


def test_a_pre_filter_with_a_filter_ffmpeg_lacks_is_named_when_entered_and_blocks_the_render(
    window, fake_source, monkeypatch
):
    """The Pre-filter is checked against the bundled ffmpeg's own filters when it is entered: a
    filter it lacks is named there, not found by a failed render."""
    import selamark_app.mark_page as mark_page

    monkeypatch.setattr(mark_page, "available_filters", lambda: frozenset({"delogo", "fps", "crop", "scale"}))
    w = window()
    m = w.mark
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    m.pre_filter.setText("zscale=t=linear,delogo=x=1:y=1:w=2:h=2")
    m.pre_filter.editingFinished.emit()
    text = msg(m.pre_filter_msg)
    assert "“zscale”" in text and "delogo" not in text
    assert m.pre_filter.property("invalid") is True
    assert not m.render()
    assert "“zscale”" in m.rows_msg.text.text()
    m.pre_filter.setText("delogo=x=1:y=1:w=2:h=2")
    m.pre_filter.editingFinished.emit()
    assert msg(m.pre_filter_msg) == "" and not m.pre_filter.property("invalid")


@pytest.mark.parametrize("have", [frozenset({"delogo", "fps", "movie", "metadata"}), None])
def test_a_pre_filter_that_could_touch_files_is_named_when_entered_and_blocks_the_render(
    window, fake_source, monkeypatch, have
):
    """A Pre-filter that reads or writes files (movie, metadata's file=) would make a key file that a
    trace refuses: it is said when entered, also when the bundled ffmpeg's filters can't be read."""
    import selamark_app.mark_page as mark_page

    def filters():
        if have is None:
            raise OSError("no ffmpeg")
        return have

    monkeypatch.setattr(mark_page, "available_filters", filters)
    w = window()
    m = w.mark
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    m.pre_filter.setText("delogo=x=1:y=1:w=2:h=2,movie=a.png")
    m.pre_filter.editingFinished.emit()
    text = msg(m.pre_filter_msg)
    assert "“movie”" in text and "Underprint does not run" in text, text
    assert m.pre_filter.property("invalid") is True
    assert not m.render()
    m.pre_filter.setText("delogo=x=1:y=1:w=2:h=2")
    m.pre_filter.editingFinished.emit()
    assert msg(m.pre_filter_msg) == "" and not m.pre_filter.property("invalid")
