"""An answer belongs to the file it was made for. Drop another file and the answer goes until the
new search ends; the report is built only from the search that finished. A job picked on the Jobs
page is read first, and every other job is still searched."""

from conftest import reencode, wait_idle

from selamark_app.model import Answer, Phase


def render(qtbot, m, job: str, names: list[str]):
    m.job_name.setText(job)
    m.add_names(names)
    assert m.render(), m.rows_msg.text.text()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE, m.rows_msg.text.text()
    return m.outcome


def no_answer(t, tmp_path) -> None:
    assert t.outcome is None
    assert t.card.isHidden() and t.evidence.isHidden()
    assert not t.pdf_btn.isEnabled()
    assert t.export_pdf(tmp_path / "stale.pdf") is None and not (tmp_path / "stale.pdf").exists()
    assert t.bar.stage.text() != "Trace finished"


def test_dropping_another_file_replaces_the_answer(qtbot, window, media, tmp_path):
    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    a = render(qtbot, m, "job_a", ["Name One"])
    b = render(qtbot, m, "job_b", ["Name Two"])
    w.show_page(1)

    assert t.load_suspect(a.copies[0])
    wait_idle(qtbot, t)
    assert t.outcome.answer is Answer.EXACT and t.outcome.manifest == a.manifest
    assert not t.card.isHidden() and t.pdf_btn.isEnabled()
    t.refresh()
    assert t.outcome is not None, "re-reading the jobs keeps the answer"

    assert t.load_suspect(b.copies[0])
    no_answer(t, tmp_path)
    wait_idle(qtbot, t)
    assert t.outcome.answer is Answer.EXACT and t.outcome.manifest == b.manifest, (
        "job_b holds Name One and Two"
    )
    pdf = t.export_pdf(tmp_path / "b.pdf")
    assert pdf is not None and pdf.read_bytes()[:5] == b"%PDF-"
    bad = tmp_path / "no such folder" / "c.pdf"  # T10d: never "Report saved" for a file not written
    assert t.export_pdf(bad) is None and not bad.exists()
    assert t.result_msg.text.text().startswith("Could not write the report") and t.result_msg.isVisibleTo(t)


def test_a_job_picked_on_the_jobs_page_is_read_first(qtbot, window, media, tmp_path):
    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    a = render(qtbot, m, "job_a", ["Name One", "Name Two"])
    b = render(qtbot, m, "job_b", ["Name Three"])
    w.show_page(1)
    t.select_job(b.manifest)
    assert t.first_label.text() == "Starting with job job_b" and t.first_row.isVisibleTo(t)
    leak = reencode(a.copies[1], tmp_path / "leak.mp4", "-vf", "scale=480:-2")
    assert t.load_suspect(leak)
    wait_idle(qtbot, t)
    o = t.outcome
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",) and o.manifest == a.manifest
    assert [x.job for x in o.tried][:2] == ["job_b", "job_a"], "job_b read first, then job_a, which names her"
    t.select_job(None)
    assert not t.first_row.isVisibleTo(t)


def test_cancel_stops_a_search_and_leaves_no_answer(qtbot, window, media, tmp_path):
    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    a = render(qtbot, m, "job_a", ["Name One", "Name Two"])
    w.show_page(1)
    leak = reencode(a.copies[1], tmp_path / "leak.mp4", "-vf", "scale=480:-2")
    assert t.load_suspect(leak)
    qtbot.waitUntil(lambda: t.driver.run.stage == "mark", timeout=120_000)
    assert t.steps.isVisible() and t.cancel_btn.isEnabled()
    t.cancel()
    wait_idle(qtbot, t)
    assert t.driver.run.phase is Phase.CANCELLED
    no_answer(t, tmp_path)
    assert t.drop.isEnabled() and t.trace_btn.isEnabled()
    t.trace()
    wait_idle(qtbot, t)
    assert t.outcome.answer is Answer.MATCH and t.outcome.trace.accused == ("Name Two",), (
        "the same file traces again"
    )
