"""What the app says and how it takes input: lengths, sizes, honest claims, paste, and in-app notices."""

from dataclasses import replace

from conftest import open_sheet
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import QApplication, QLabel

from selamark_app import engine
from selamark_app.model import clock_text, size_text


def test_lengths_read_as_hours_minutes_seconds(window, media):
    assert clock_text(12.4) == "0:00:12"
    assert clock_text(2 * 3600 + 3 * 60 + 3) == "2:03:03"
    w = window()
    assert w.mark.load_source(media["long"])
    assert w.mark.facts_grid.values["Duration"].text().startswith("0:00:40")
    assert w.trace.load_suspect(media["clip"])
    assert w.trace.suspect_facts.values["Duration"].text() == "0:00:12"


def test_no_page_claims_phone_recording_is_proven(window):
    w = window()
    for page in (w.mark.inspector_body, w.trace):
        texts = [lb.text() for lb in page.findChildren(QLabel)]
        phone = [t for t in texts if "phone" in t.lower()]
        assert phone and all("simulated" in t and "mark not found" in t for t in phone), phone


def test_file_sizes_read_in_the_unit_that_fits(window, media, monkeypatch):
    facts = engine.clip_facts
    monkeypatch.setattr(engine, "clip_facts", lambda path: replace(facts(path), size_bytes=2_460_000_000))
    w = window()
    assert w.mark.load_source(media["clip"])
    assert w.mark.facts_grid.values["Size"].text() == size_text(2_460_000_000) == "2.5 GB"
    assert w.trace.load_suspect(media["clip"])
    assert w.trace.suspect_facts.values["Size"].text() == "2.5 GB"


def test_paste_adds_names_unless_a_text_field_has_the_keys(qtbot, window):
    w = window()
    m = w.mark
    w.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is w, timeout=5_000)
    paste = QKeySequence(QKeySequence.StandardKey.Paste)
    native = paste.toString(QKeySequence.SequenceFormat.NativeText)
    menu = next(a for a in w.findChildren(QAction) if a.text() == "Paste Recipients")
    assert menu.shortcut() == paste, "the menu names the same keys"
    assert any(native in lb.text() for lb in m.empty.findChildren(QLabel)), (
        "the empty list names the same keys"
    )

    QGuiApplication.clipboard().setText("Name One\nName Two\n")
    m.viewer.view.setFocus()
    qtbot.keyClick(m.viewer.view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert [r.name for r in m.rows] == ["Name One", "Name Two"]

    QGuiApplication.clipboard().setText("Name Three")
    m.add_input.setFocus()
    qtbot.keyClick(m.add_input, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert m.add_input.text() == "Name Three" and len(m.rows) == 2


def test_about_is_an_in_app_sheet(window):
    w = window()
    about = next(a for a in w.findChildren(QAction) if a.text() == "About Underprint")
    about.trigger()
    sheet = open_sheet(w)
    assert sheet is not None and sheet.title.text().startswith("Underprint")
    sheet.buttons["OK"].click()
    assert open_sheet(w) is None


def test_trace_counts_every_library_job_found_or_not(window, tmp_path):
    """A job whose key file is on an unplugged drive is still one of the jobs: it is counted, and
    the search lists it as not found rather than leaving it out."""
    from selamark_app.model import Library, LibraryEntry

    w = window()
    gone = LibraryEntry(
        tmp_path / "unplugged" / "jobB.manifest.json",
        "jobB",
        "2026-12-04T11:00:00",
        tmp_path / "Film.mp4",
        ("Name Two",),
        None,
    )
    w.set_library(Library((gone,)))
    assert w.trace.jobs_note.text().startswith("Searches the 1 job on this computer"), (
        w.trace.jobs_note.text()
    )


def test_jobs_page_says_every_other_job_is_still_searched(window, tmp_path):
    """Trace a File read as if only that job were checked, and Remove from Library as if the
    job left every search, while Trace still searches a key file left in the keys folder."""
    from test_decide import job, write

    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Library

    w = window()
    tip = w.jobs.trace_btn.toolTip()
    assert "first" in tip and "every other job" in tip, tip
    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    assert m.parent == w.prefs.keys_dir
    w.set_library(Library((entry_from_manifest(m, None),)))
    w.show_page(2)
    w.jobs.remove_selected()
    sheet = open_sheet(w)
    assert (
        sheet is not None and "still searches" in sheet.text.text() and "keys folder" in sheet.text.text()
    ), sheet.text.text()
    sheet.buttons["Cancel"].click()
