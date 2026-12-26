"""The saved reference in the app: switched on the Mark page, said on the Jobs page (and made there for an
older job), and named in the answer, the report and the evidence when a trace read it."""

import json
import os
from dataclasses import replace
from pathlib import Path

import fake_engine
import pytest
from conftest import InlineEngine
from PySide6.QtCore import QSignalBlocker
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from selamark_app import jobs_page, mark_page, model
from selamark_app.model import (
    Finished,
    Library,
    LibraryEntry,
    MarkJob,
    Progressed,
    RecipientRow,
    RenderOutcome,
    RowStatus,
    Started,
    job_from_raw,
    job_to_raw,
    rows_for_progress,
)
from selamark_app.runner import reference_note, run_files
from selamark_app.widgets import Sheet

KEY = bytes(range(32))
JOB = {  # a key file as Underprint 0.13 wrote it: no reference
    "version": 2,
    "job": "oldjob",
    "key_hex": KEY.hex(),
    "source": "",
    "source_sha256": "ab" * 32,
    "width": 1920,
    "height": 1080,
    "fps": "24/1",
    "n_frames": 240,
    "seg_frames": 24,
    "n_bits": 40,
    "exclude": [],
    "settings": {"alpha": 1.2},
    "recipients": [{"id": "r001", "name": "Name One", "file": "f.mp4", "sha256": ""}],
    "scheme": __import__("sela_mark.keys", fromlist=["SCHEME"]).SCHEME,
    "chain": "fps=24/1",
}
FIELD = {
    "file": "oldjob.reference",
    "sha256": "ef" * 32,
    "size": 6,
    "plain_sha256": "01" * 32,
    "chain": "setpts=PTS-STARTPTS,fps=24/1",
    "width": 640,
    "height": 360,
}


# ---------- the Mark page ----------


def test_the_switch_is_in_more_settings_and_on_as_it_comes(window, fake_source):
    w = window()
    m = w.mark
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    assert m.save_reference.isChecked() and m.current_job().save_reference
    assert not m.save_reference.isVisible(), "out of the first view: the right panel still fits"
    m.more_btn.click()
    sheet = [s for s in w.findChildren(Sheet) if s.isVisible()][-1]
    assert sheet.isAncestorOf(m.save_reference) and m.save_reference.isVisible()
    said = " ".join(lb.text() for lb in sheet.findChildren(QLabel))
    assert "Save a small reference of the film with the key" in said
    assert "encrypted low-resolution copy" in said and "after the original is moved" in said
    assert "as private as the film" in said
    m.save_reference.click()
    sheet.buttons["Done"].click()
    assert not m.current_job().save_reference and "no reference" in m.more_note.text()
    assert m.show_job(replace(m.current_job(), save_reference=True))
    assert m.save_reference.isChecked() and "no reference" not in m.more_note.text()


def test_the_switch_travels_with_a_queued_job_and_an_old_queue_reads_as_on(tmp_path):
    job = MarkJob(
        tmp_path / "a.mp4", "a", ("Name One",), tmp_path / "c", tmp_path / "k", save_reference=False
    )
    raw = job_to_raw(job)
    assert raw["save_reference"] is False and job_from_raw(raw).save_reference is False
    del raw["save_reference"]
    assert job_from_raw(raw).save_reference is True
    assert job_from_raw({**raw, "save_reference": "no"}) is None
    from selamark_app.engine import settings_for

    assert (
        settings_for(job).save_reference is False
        and settings_for(replace(job, save_reference=True)).save_reference
    )


def test_the_rows_stay_made_while_the_reference_is_saved():
    rows = (RecipientRow("Name One"), RecipientRow("Name Two"))
    after = rows_for_progress(rows, Progressed("reference", 0.97))
    assert all(r.status is RowStatus.DONE and r.progress == 1.0 for r in after)
    assert model.STAGE_WORDS["reference"] == "Saving a small reference of the film"


def renders_without_reference(job, q, cancel, key=None) -> None:
    q.put(Started(os.getpid()))
    out = __import__("selamark_app.engine", fromlist=["x"]).expected_outputs(job)
    q.put(
        Finished(
            RenderOutcome(
                out[-1],
                tuple(out[:-1]),
                reference_note(
                    "The small reference of the film could not be saved: the drive holding K is full: 3 MB free. "
                    "The copies and the key are made."
                ),
            )
        )
    )


def test_a_reference_that_could_not_be_saved_is_said_after_the_render(
    window, fake_source, monkeypatch, qtbot
):
    monkeypatch.setattr(mark_page, "EngineProcess", InlineEngine)
    monkeypatch.setattr(mark_page, "run_render", renders_without_reference)
    w = window()
    m = w.mark
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    m.render()
    qtbot.waitUntil(lambda: not m.driver.busy, timeout=10_000)
    text = m.rows_msg.text.text()
    assert "1 copy ready" in text and "could not be saved" in text and "drive holding K is full" in text
    assert "Make Reference on the Jobs page" in text


def test_the_engines_words_become_the_note_and_nothing_else_does():
    assert reference_note("Encoding copies") == ""
    said = reference_note(
        "The small reference of the film could not be saved: ffmpeg stopped. The copies and the key are made."
    )
    assert said.startswith("The small reference of the film could not be saved") and "Make Reference" in said


def test_a_killed_render_leaves_its_half_saved_reference_to_be_removed(tmp_path):
    keys, copies = tmp_path / "keys", tmp_path / "copies"
    keys.mkdir()
    copies.mkdir()
    mine = keys / "job.reference.abcd1234.tmp"
    mine.write_bytes(b"half")
    other = keys / "job.reference.99999999.tmp"
    other.write_bytes(b"another run's")
    assert list(run_files("job", copies, keys, ["job_r001_A.mp4"], "abcd1234")) == [mine]


# ---------- the Jobs page ----------


def job_entry(tmp_path, reference: dict | None = None, original: bool = True) -> LibraryEntry:
    keys = tmp_path / "keys"
    keys.mkdir(exist_ok=True)
    src = tmp_path / "film.mov"
    if original:
        src.write_bytes(b"the film")
    d = {**JOB, "source": str(src)}
    if reference:
        d["reference"] = reference
        (keys / reference["file"]).write_bytes(b"sealed")
    man = keys / "oldjob.manifest.json"
    man.write_text(json.dumps(d), encoding="utf-8")
    return LibraryEntry(man, "oldjob", "2026-12-01T10:00:00", src, ("Name One",), None)


def jobs_window(window, entry):
    w = window()
    w.jobs.set_library(Library((entry,)))
    w.jobs.table.selectRow(0)
    return w, w.jobs


def test_each_job_says_whether_it_has_a_reference(window, tmp_path):
    w, page = jobs_window(window, job_entry(tmp_path, FIELD))
    assert page.details.values["Reference"].text() == "saved"
    assert page.model.data(page.model.index(0, page.model.HEAD.index("Reference"))) == "saved"
    assert not page.make_ref_btn.isEnabled(), "a job with one needs no other"


def test_an_old_job_whose_original_is_at_hand_offers_make_reference(window, tmp_path, monkeypatch, qtbot):
    entry = job_entry(tmp_path)
    w, page = jobs_window(window, entry)
    assert page.details.values["Reference"].text() == "none"
    assert page.make_ref_btn.isEnabled()
    monkeypatch.setattr(jobs_page, "EngineProcess", InlineEngine)
    monkeypatch.setattr(jobs_page, "run_make_reference", fake_engine.makes_reference)
    page.make_ref_btn.click()
    qtbot.waitUntil(lambda: not page.ref_driver.busy, timeout=10_000)
    assert page.details.values["Reference"].text() == "saved"
    assert "saved" in page.msg.text.text() and "oldjob" in page.msg.text.text()
    assert json.loads(entry.manifest.read_text(encoding="utf-8"))["reference"]["file"] == "oldjob.reference"


def test_make_reference_can_be_cancelled(window, tmp_path, monkeypatch, qtbot):
    entry = job_entry(tmp_path)
    w, page = jobs_window(window, entry)
    monkeypatch.setattr(jobs_page, "EngineProcess", InlineEngine)
    monkeypatch.setattr(jobs_page, "run_make_reference", fake_engine.waits)
    page.make_ref_btn.click()
    qtbot.waitUntil(lambda: page.ref_driver.busy, timeout=5_000)
    assert page.make_ref_btn.text() == "Cancel Reference"
    page.make_ref_btn.click()
    qtbot.waitUntil(lambda: not page.ref_driver.busy, timeout=10_000)
    assert page.make_ref_btn.text() == "Make Reference" and "cancelled" in page.msg.text.text().lower()
    assert "reference" not in json.loads(entry.manifest.read_text(encoding="utf-8"))


def test_without_its_original_an_old_job_cannot_make_one_and_says_why(window, tmp_path):
    w, page = jobs_window(window, job_entry(tmp_path, original=False))
    assert not page.make_ref_btn.isEnabled()
    assert "original" in page.make_ref_btn.toolTip().lower()


# ---------- the answer, the report and the evidence ----------


def test_the_report_says_the_trace_read_the_saved_reference(tmp_path):
    from fractions import Fraction

    from selamark_app import report
    from selamark_app.model import Answer, ClipFacts, SearchOutcome, TraceOutcome, Tried, Verdict

    man = tmp_path / "jobR.manifest.json"
    t = TraceOutcome(
        Verdict.MATCH,
        ("Name Two",),
        (model.ScoreRow("r002", "Name Two", 9.0, 0.9, -12.0, True),),
        9.0,
        800,
        900,
        400,
        1.0,
        1e-6,
        1,
        {},
        1,
        used_reference=True,
    )
    o = SearchOutcome(
        Answer.MATCH, (Tried(man, "jobR", reference=True, verdict=Verdict.MATCH),), 1, 1e-6, man, t
    )
    e = LibraryEntry(
        man, "jobR", "2026-12-01T10:00:00", tmp_path / "gone.mov", ("Name One", "Name Two"), None
    )
    facts = ClipFacts(
        tmp_path / "leak.mp4", 640, 360, Fraction(24), 10.0, 240, False, None, False, 1000, "fps=24/1"
    )
    import html

    text = html.unescape(report.report_html(report.Report(o, e, facts)))
    assert "read against the job's saved reference, because its original film was not found" in text
    assert "not found: the job's saved reference was read" in text


def test_the_evidence_labels_the_right_picture_as_the_reference():
    from selamark_app.evidence_view import original_title

    assert original_title("film.mov", False) == "ORIGINAL   film.mov"
    assert original_title("film.mov", True) == "SAVED REFERENCE (LOW RESOLUTION)"


def test_the_app_removes_a_reference_a_killed_run_left_unencrypted(window, tmp_path, monkeypatch):
    import tempfile

    from sela_mark import reference

    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    left = root / f"{reference.PREFIX}crashed"
    left.mkdir()
    (left / reference.OWNER).write_text("999999999", encoding="ascii")
    (left / "reference.mkv").write_bytes(b"the film, unencrypted")
    window()
    assert not left.exists()


class Opened:
    """Stands in for a saved reference opened for the pictures."""

    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


def answered(t, monkeypatch, tmp_path):
    """A finished answer in view, read against the job's saved reference: where Show Evidence is used."""
    from selamark_app.model import Answer, Phase, Run, SearchOutcome, TraceOutcome, Tried, Verdict

    man = tmp_path / "jobR.manifest.json"
    tr = TraceOutcome(
        Verdict.MATCH,
        ("Name Two",),
        (model.ScoreRow("r002", "Name Two", 9.0, 0.9, -12.0, True),),
        9.0,
        800,
        900,
        400,
        1.0,
        1e-6,
        1,
        {},
        1,
        used_reference=True,
    )
    o = SearchOutcome(
        Answer.MATCH, (Tried(man, "jobR", reference=True, verdict=Verdict.MATCH),), 1, 1e-6, man, tr
    )
    monkeypatch.setattr(type(t), "run", property(lambda self: Run(Phase.DONE, outcome=o)))
    return o


def test_hiding_the_evidence_removes_the_unencrypted_reference_at_once(window, monkeypatch, tmp_path):
    """Show Evidence opens the reference (the film, unencrypted, in a temporary folder). It stayed
    there with the evidence hidden, until another answer came or the app closed."""
    t = window().trace
    held = Opened()
    t._reference, t._evidence_for = held, answered(t, monkeypatch, tmp_path)
    t._evidence_toggled(False)
    assert held.closed == 1 and t._reference is None and t._evidence_for is None
    assert t.pair.src is None, "and nothing on the page still points at it"


def test_leaving_the_trace_page_removes_the_unencrypted_reference(window, monkeypatch, tmp_path):
    """With the evidence open, another page was shown: the pictures were off the screen and the film
    stayed unencrypted in the temporary folder until something else cleared it."""
    w = window()
    w.show_page(1)
    t = w.trace
    held = Opened()
    t.card.evidence_btn.setEnabled(True)
    with QSignalBlocker(t.card.evidence_btn):
        t.card.evidence_btn.setChecked(True)
    t._reference, t._evidence_for = held, answered(t, monkeypatch, tmp_path)
    w.show_page(2)
    assert held.closed == 1 and t._reference is None and not t.card.evidence_btn.isChecked()


def test_a_report_written_with_the_evidence_hidden_leaves_no_reference_open(window, tmp_path, monkeypatch):
    from fractions import Fraction

    from selamark_app import report, trace_page
    from selamark_app.model import Answer, ClipFacts, SearchOutcome, TraceOutcome, Tried, Verdict

    t = window().trace
    man = tmp_path / "jobR.manifest.json"
    tr = TraceOutcome(
        Verdict.MATCH,
        ("Name Two",),
        (model.ScoreRow("r002", "Name Two", 9.0, 0.9, -12.0, True),),
        9.0,
        800,
        900,
        400,
        1.0,
        1e-6,
        1,
        {},
        1,
        used_reference=True,
    )
    o = SearchOutcome(
        Answer.MATCH, (Tried(man, "jobR", reference=True, verdict=Verdict.MATCH),), 1, 1e-6, man, tr
    )
    facts = ClipFacts(
        tmp_path / "leak.mp4", 640, 360, Fraction(24), 10.0, 240, False, None, False, 1000, "fps=24/1"
    )
    monkeypatch.setattr(trace_page.TracePage, "result", property(lambda self: report.Report(o, None, facts)))
    held = Opened()

    def prepare():
        t._reference, t._evidence_for = held, o
        return True

    monkeypatch.setattr(t, "_prepare_evidence", prepare)
    monkeypatch.setattr(t, "_pictures", lambda: None)
    monkeypatch.setattr(report, "write_pdf", lambda path, r: Path(path).write_bytes(b"%PDF"))
    assert not t.card.evidence_btn.isChecked()
    assert t.export_pdf(tmp_path / "r.pdf") == tmp_path / "r.pdf"
    assert held.closed == 1 and t._reference is None

    shown = Opened()  # with the evidence on screen, the pictures keep it
    t.card.evidence_btn.setChecked(True)
    t._reference, t._evidence_for = shown, o
    monkeypatch.setattr(t, "_prepare_evidence", lambda: True)
    t.export_pdf(tmp_path / "r2.pdf")
    assert shown.closed == 0 and t._reference is shown
    t._reference = None


def with_evidence(t, monkeypatch, tmp_path, used_reference: bool, key_file: bool = True):
    """A finished answer in view with its evidence (as a trace gives it), the pictures' drawing left out;
    its key file written as 0.14 does (with a reference) unless `key_file` is False."""
    from fractions import Fraction

    from sela_mark.detect import Evidence
    from selamark_app import trace_page
    from selamark_app.model import Answer, ClipFacts, Phase, Run, SearchOutcome, TraceOutcome, Tried, Verdict

    man = tmp_path / "jobR.manifest.json"
    if key_file:
        man.write_text(
            json.dumps(
                {
                    **JOB,
                    "job": "jobR",
                    "source": str(tmp_path / "Film.mp4"),
                    "reference": {**FIELD, "file": "jobR.reference"},
                }
            )
        )
    ev = Evidence(
        "24/1", 24, 240, 240, [[0, 0]], [24] * 10, [6] * 10, [1.0] * 10, {"r002": [0.1] * 10}, [[0, 0]]
    )
    tr = TraceOutcome(
        Verdict.MATCH,
        ("Name Two",),
        (model.ScoreRow("r002", "Name Two", 9.0, 0.9, -12.0, True),),
        9.0,
        800,
        900,
        400,
        1.0,
        1e-6,
        1,
        {},
        1,
        evidence=ev,
        used_reference=used_reference,
    )
    o = SearchOutcome(
        Answer.MATCH, (Tried(man, "jobR", reference=used_reference, verdict=Verdict.MATCH),), 1, 1e-6, man, tr
    )
    monkeypatch.setattr(type(t), "run", property(lambda self: Run(Phase.DONE, outcome=o)))
    facts = ClipFacts(
        tmp_path / "leak.mp4", 640, 360, Fraction(24), 10.0, 240, False, None, False, 1000, "fps=24/1"
    )
    t.shown = trace_page.Suspect(facts)
    drawn = []
    monkeypatch.setattr(t.pair, "set_trace", lambda *a: drawn.append(a))
    return o, drawn


@pytest.mark.parametrize("damage", ["gone", "damaged"])
def test_show_evidence_with_a_key_file_gone_or_damaged_says_why(window, monkeypatch, tmp_path, damage):
    """A key file removed or damaged after the trace: Show Evidence raised in the window's code (nothing
    on screen in a packaged app), and the evidence was marked as made, so it stayed blank."""
    t = window().trace
    o, drawn = with_evidence(t, monkeypatch, tmp_path, used_reference=False, key_file=damage == "damaged")
    if damage == "damaged":
        o.manifest.write_text("{not json", encoding="utf-8")
    t.card.evidence_btn.setEnabled(True)
    t.card.evidence_btn.setChecked(True)
    assert t._evidence_for is None and drawn == []
    said = t.result_msg.text.text()
    assert said.startswith("The pictures can't be shown:") and "key file" in said, said


def test_export_pdf_with_a_damaged_key_file_writes_the_report_without_its_pictures(
    window, monkeypatch, tmp_path
):
    from selamark_app import report, trace_page
    from selamark_app.model import ClipFacts

    t = window().trace
    o, _drawn = with_evidence(t, monkeypatch, tmp_path, used_reference=False)
    o.manifest.write_text("{not json", encoding="utf-8")
    facts = ClipFacts(
        tmp_path / "leak.mp4",
        640,
        360,
        __import__("fractions").Fraction(24),
        10.0,
        240,
        False,
        None,
        False,
        1000,
        "fps=24/1",
    )
    monkeypatch.setattr(trace_page.TracePage, "result", property(lambda self: report.Report(o, None, facts)))
    written = []
    monkeypatch.setattr(
        report, "write_pdf", lambda path, r: written.append(r) or Path(path).write_bytes(b"%PDF")
    )
    assert t.export_pdf(tmp_path / "r.pdf") == tmp_path / "r.pdf"
    assert written and written[0].pictures is None
    said = t.result_msg.text.text()
    assert "Report saved" in said and "without its pictures" in said and "key file" in said, said


def test_the_saved_reference_opens_while_the_window_keeps_running(window, monkeypatch, tmp_path, qtbot):
    """Show Evidence decrypted the saved reference on the window's thread: seconds for a long film, with
    the window frozen. It opens on a worker; the window says so and keeps running; the pictures come
    when it is open."""
    import contextlib
    import threading
    import time

    from PySide6.QtCore import QTimer

    from selamark_app import trace_page

    t = window().trace
    o, drawn = with_evidence(t, monkeypatch, tmp_path, used_reference=True)
    ref = tmp_path / "plain.mkv"
    ref.write_bytes(b"film")
    on = []

    @contextlib.contextmanager
    def slow(manifest):
        on.append(threading.current_thread() is threading.main_thread())
        time.sleep(1.0)
        yield ref

    monkeypatch.setattr(trace_page, "opened", slow)
    ticks, said = [], []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(20)
    QTimer.singleShot(300, lambda: said.append(t.result_msg.text.text()))
    t.card.evidence_btn.setEnabled(True)
    t.card.evidence_btn.setChecked(True)
    qtbot.waitUntil(lambda: t._evidence_for is o, timeout=5000)
    timer.stop()
    assert said and "Opening the saved reference" in said[0], said
    assert on == [False], "decrypted off the window's thread"
    assert len(ticks) >= 10, f"the window kept running: {len(ticks)} ticks in a second"
    assert drawn and drawn[-1][0].original == ref and drawn[-1][0].reference
    assert "Opening the saved reference" not in t.result_msg.text.text()
    t.card.evidence_btn.setChecked(False)
    assert t._reference is None


def test_leaving_the_page_while_the_reference_opens_keeps_nothing_open(window, monkeypatch, tmp_path, qtbot):
    import contextlib
    import time

    from selamark_app import trace_page

    w = window()
    w.show_page(1)
    t = w.trace
    with_evidence(t, monkeypatch, tmp_path, used_reference=True)
    closed = []

    @contextlib.contextmanager
    def slow(manifest):
        time.sleep(0.5)
        try:
            yield tmp_path / "plain.mkv"
        finally:
            closed.append(True)

    monkeypatch.setattr(trace_page, "opened", slow)
    from PySide6.QtCore import QTimer

    QTimer.singleShot(100, lambda: w.show_page(2))  # while it opens
    t.card.evidence_btn.setEnabled(True)
    t.card.evidence_btn.setChecked(True)
    qtbot.waitUntil(lambda: closed == [True], timeout=5000)
    assert t._reference is None and t._evidence_for is None


def test_closing_the_app_while_the_reference_opens_waits_for_it_to_be_removed(
    window, monkeypatch, tmp_path, qtbot
):
    """The worker was a daemon thread: closing the window while the reference opened ended the
    process before its cleanup ran, and the unencrypted film stayed in the temporary folder."""
    import contextlib
    import threading
    import time

    from PySide6.QtCore import QTimer

    from selamark_app import trace_page

    w = window()
    w.show_page(1)
    t = w.trace
    with_evidence(t, monkeypatch, tmp_path, used_reference=True)
    workers = []

    @contextlib.contextmanager
    def slow(manifest):
        workers.append(threading.current_thread())
        time.sleep(0.5)
        yield tmp_path / "plain.mkv"

    monkeypatch.setattr(trace_page, "opened", slow)
    QTimer.singleShot(100, t.shutdown)  # the window closes while it opens
    t.card.evidence_btn.setEnabled(True)
    t.card.evidence_btn.setChecked(True)
    qtbot.waitUntil(lambda: bool(workers), timeout=5000)
    assert not workers[0].daemon, "the process must wait for the worker, which removes what it opened"
