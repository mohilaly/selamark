"""Before Render: what will be made and roughly how big, room for it on the drive, and a question
before a long job."""

import shutil
from pathlib import Path

from conftest import open_sheet, wait_idle

from selamark_app import model
from selamark_app.model import Phase


def test_the_bar_says_what_render_will_make(window, media):
    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    m.add_names(["Name One", "Name Two"])
    line = m.bar.detail.text()
    assert m.bar.detail.isVisible()
    for words in ("H.264 MP4", "x264", "in total (estimate)", "finished copies appear when all are done"):
        assert words in line, line
    m.crf.setValue(m.crf.value() + 6)
    assert m.bar.detail.text() != line, "the estimate follows the quality"


def test_render_stops_when_the_copies_drive_has_too_little_space(qtbot, window, media, monkeypatch, tmp_path):
    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    m.add_names(["Name One", "Name Two"])
    need = model.estimate_render(m.facts, 2, m.encoder.currentData(), m.crf.value()).space_needed
    asked = []
    real = shutil.disk_usage

    def disk_usage(path):
        asked.append(Path(path))
        return real(path)._replace(free=int(need / 2))

    monkeypatch.setattr(shutil, "disk_usage", disk_usage)

    assert not m.render()
    text = m.rows_msg.text.text()
    assert model.size_text(need) in text and model.size_text(int(need / 2)) in text, text
    assert "free" in text and str(tmp_path / "copies") in text, text
    assert asked and (tmp_path / "copies").is_relative_to(asked[0]), (
        "a copies folder not made yet is checked on the drive that will hold it"
    )
    assert m.driver.run.phase is Phase.IDLE and not (tmp_path / "copies").exists()

    monkeypatch.setattr(shutil, "disk_usage", lambda path: real(path)._replace(free=int(need) + 1))
    assert m.render()
    m.cancel()
    wait_idle(qtbot, m)


def test_a_long_job_asks_first_in_the_window(qtbot, window, media, monkeypatch):
    monkeypatch.setattr(model, "LONG_JOB_S", 0.0)
    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    m.add_names(["Name One"])
    assert not m.render()
    sheet = open_sheet(w)
    assert sheet is not None and "estimate" in sheet.text.text()
    sheet.buttons["Cancel"].click()
    assert m.driver.run.phase is Phase.IDLE and open_sheet(w) is None

    assert not m.render()
    open_sheet(w).buttons["Render"].click()
    assert m.driver.busy
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE, m.rows_msg.text.text()
