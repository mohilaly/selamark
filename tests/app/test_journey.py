"""The whole journey through the app, as a producer would take it, on a 12 s synthetic clip."""

import json
from pathlib import Path
from dataclasses import replace

from conftest import open_sheet, reencode, wait_idle
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from sela_mark.checks import checks_log
from selamark_app.model import Answer, Phase, RowStatus

CLI_RECORD_KEYS = {
    "date",
    "suspect",
    "suspect_sha256",
    "manifest_sha256",
    "epsilon",
    "tests",
    "verdict",
    "accused",
    "tool",
    "original",
    "force",
    "frames_per_segment",
}


def trace(qtbot, w, suspect):
    """Drop the file: the search starts by itself, over every job."""
    t = w.trace
    assert t.load_suspect(suspect) and t.driver.busy, t.result_msg.text.text()
    wait_idle(qtbot, t)
    assert t.driver.run.phase is Phase.DONE, t.result_msg.text.text()
    return t.outcome


def phone_note(card) -> list[str]:
    return [
        lb.text() for lb in card.findChildren(QLabel) if lb.isVisibleTo(card) and "phone" in lb.text().lower()
    ]


def test_full_journey(qtbot, window, make_store, media, tmp_path, monkeypatch):
    store = make_store()
    w = window(store)
    m = w.mark
    assert m.load_source(media["clip"])
    assert m.job_name.text().startswith("Screener_Clip_")

    m.add_names(["Name One"])
    m.add_input.setText("Name Two")
    m.add_from_input()
    names_file = tmp_path / "names.txt"
    names_file.write_text("اسم تجريبي\n", encoding="utf-8")
    m.import_names(names_file)
    assert [r.name for r in m.rows] == ["Name One", "Name Two", "اسم تجريبي"]
    assert m.viewer.recipient.count() == 3

    assert m.render()
    qtbot.waitUntil(lambda: m.driver.run.done > 0, timeout=60_000)
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE, m.rows_msg.text.text()
    assert all(r.status is RowStatus.DONE for r in m.rows)
    copies = m.outcome.copies
    assert len(copies) == 3 and all(c.exists() for c in copies)
    assert sorted(p.name for p in (tmp_path / "copies").iterdir()) == sorted(c.name for c in copies)
    manifest = m.outcome.manifest
    assert manifest.exists() and manifest.parent == (tmp_path / "keys").resolve()
    assert m.reveal_btn.isVisible()
    hashed = copies[2].name
    assert "اسمتجريبي" in hashed, "an Arabic name stays readable in its file name"
    tip = m.model.data(m.model.index(2, 2), Qt.ItemDataRole.ToolTipRole)
    assert "اسم تجريبي" in tip and hashed in tip

    assert [e.job for e in w.library.entries] == [m.job.job]
    assert store.library().entries[0].manifest == manifest, "library saved to disk"
    assert "1 job" in w.trace.jobs_note.text(), "the trace page knows the new job"

    w.show_page(1)
    t = w.trace
    o = trace(qtbot, w, copies[2])
    assert o.answer is Answer.EXACT and o.trace.accused == ("اسم تجريبي",)
    assert t.card.badge.text() == "EXACT COPY" and t.card.head.text() == "اسم تجريبي"
    assert copies[2].name in t.card.line.text() and m.job.job in t.card.line.text(), (
        "which copy, by job and file"
    )
    assert t.card.sure.text() == "Byte-for-byte identical copy." and phone_note(t.card) == []
    assert t.card.evidence_btn.isVisible() and not t.evidence.isVisible(), "evidence waits behind its button"

    leak = reencode(copies[1], tmp_path / "leak.mp4", "-ss", "1", "-vf", "scale=480:-2")
    o = trace(qtbot, w, leak)
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",) and o.tests == 1
    assert o.trace.rows[0].name == "Name Two" and o.trace.rows[0].accused
    assert t.card.badge.text() == "MATCH" and t.card.head.text() == "Name Two"
    assert t.card.sure.text().startswith(
        "Someone who never had this copy would score this high at most 1 in "
    )
    assert t.card.sure.text().endswith(" times.")
    assert "hidden mark" in t.card.how.text() and phone_note(t.card) == []
    assert not t.result_msg.isVisible(), "no planned-checks warning: the search sets the split itself"
    t.card.evidence_btn.setChecked(True)
    assert t.evidence.isVisible() and not t.table.isVisible()
    t.details.setChecked(True)
    assert not t.table.isColumnHidden(3) and not t.table.isColumnHidden(4), "z and bits agree under Details"
    t.details.setChecked(False)

    plain = reencode(media["clip"], tmp_path / "plain.mp4", "-vf", "scale=480:-2")
    o = trace(qtbot, w, plain)
    assert o.answer is Answer.NOT_OURS and o.trace.accused == ()
    assert t.card.badge.text() == "NO MARK FOUND" and t.card.head.text() == "Our film, no mark of ours found"
    assert t.card.sure.text().startswith("Nobody named, nobody cleared"), "no mark found clears nobody"
    assert not t.evidence.isVisible(), "each answer starts with its evidence closed"
    assert len(phone_note(t.card)) == 1, "a phone recording may come back like this: said where it matters"

    lines = checks_log(manifest).read_text(encoding="utf-8").splitlines()
    records = [json.loads(ln) for ln in lines]
    assert [r["verdict"] for r in records] == ["exact copy", "match", "mark not found"]
    assert all(set(r) == CLI_RECORD_KEYS for r in records), "same fields as `selamark detect`"
    assert records[1]["accused"] == ["Name Two"] and records[1]["original"] == "as in manifest"

    pdf = w.trace.export_pdf(tmp_path / "report.pdf")
    assert pdf.read_bytes()[:5] == b"%PDF-" and pdf.stat().st_size > 5000

    opened = []
    monkeypatch.setattr(
        "selamark_app.trace_page.QDesktopServices.openUrl", lambda url: opened.append(Path(url.toLocalFile()))
    )
    store.settings.setValue("folders/report", str(tmp_path / "reports"))
    (tmp_path / "reports").mkdir()
    w.trace.pdf_btn.click()  # the button itself: it passed "checked" as the path
    w.trace.pdf_btn.click()
    first, second = sorted((tmp_path / "reports").glob("*.pdf"), key=lambda f: len(f.name))
    assert first.read_bytes()[:5] == b"%PDF-" and first != second, (
        "the button writes without a dialog, never over"
    )
    assert opened == [first, second], "and opens each report"
    assert w.trace.result_msg.action.text() == "Show in Folder"

    w.show_page(2)
    assert w.jobs.model.rowCount() == 1 and w.jobs.model.data(w.jobs.model.index(0, 6)) == "3"
    assert w.jobs.history.count() == 3
    listed = w.jobs.names.item(2).text()
    assert "اسم تجريبي" in listed and hashed in listed, "Jobs details name each copy's recipient"

    w.apply_prefs(replace(w.prefs, header="Private screening copy", encoder="x264", crf=19))
    w.mark.left.setSizes([400, 400])
    kept = w.mark.left.sizes()[0]  # the film's panel: a message above the bar may take room from the list
    w.shutdown()

    w2 = window(make_store())
    assert w2.prefs.header == "Private screening copy" and w2.prefs.crf == 19
    assert w2.mark.header.text() == "Private screening copy" and w2.mark.crf.value() == 19
    assert [e.manifest for e in w2.library.entries] == [manifest]
    assert w2.jobs.model.rowCount() == 1
    assert abs(w2.mark.left.sizes()[0] - kept) <= 2, "panel sizes remembered"

    w2.show_page(2)
    w2.jobs.remove_selected()
    sheet = open_sheet(w2)
    assert sheet is not None and "nothing is deleted" in sheet.text.text()
    sheet.buttons["Cancel"].click()
    assert w2.jobs.model.rowCount() == 1
    w2.jobs.remove_selected()
    open_sheet(w2).buttons["Remove from Library"].click()
    assert w2.library.entries == () and manifest.exists() and all(c.exists() for c in copies)
