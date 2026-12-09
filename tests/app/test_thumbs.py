"""A little picture beside each job and each finished copy, made off the UI thread and kept on
disk, with a bigger one on hover where the name card can be read."""

import threading

from conftest import wait_idle
from PySide6.QtCore import Qt

from selamark_app import thumbs
from selamark_app.model import Phase


def test_jobs_and_finished_copies_show_their_picture(qtbot, window, media, monkeypatch):
    on_ui_thread = []
    real = thumbs.grab_frame

    def spy(*a, **kw):
        on_ui_thread.append(threading.current_thread() is threading.main_thread())
        return real(*a, **kw)

    monkeypatch.setattr(thumbs, "grab_frame", spy)

    w = window()
    m = w.mark
    assert m.load_source(media["clip"])
    m.job_name.setText("thumbs")
    m.add_names(["Name One", "Name Two"])
    copy_cell = m.model.index(1, 1)  # beside the name: the file's own column is not shown
    assert m.model.data(copy_cell, Qt.ItemDataRole.DecorationRole) is None, (
        "no picture before the copy exists"
    )
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE
    qtbot.waitUntil(
        lambda: m.model.data(copy_cell, Qt.ItemDataRole.DecorationRole) is not None, timeout=20_000
    )
    assert "<img" in m.model.data(copy_cell, Qt.ItemDataRole.ToolTipRole), "a bigger picture on hover"

    w.show_page(2)
    j = w.jobs
    job_cell = j.model.index(0, 1)
    qtbot.waitUntil(
        lambda: j.model.data(job_cell, Qt.ItemDataRole.DecorationRole) is not None, timeout=20_000
    )
    assert on_ui_thread and not any(on_ui_thread), "pictures are made off the UI thread"

    m.add_names(["Name Three"])
    assert m.model.data(copy_cell, Qt.ItemDataRole.DecorationRole) is None, (
        "an edit after the render clears them"
    )
