"""An error nobody foresaw in the window's own code (a slot, a timer) vanished: a packaged app has no
console, and Qt only prints it. It is now written whole to a log in the app's logs folder, and a plain
message says so and where."""

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from selamark_app import app


def raised() -> tuple:
    def slot():
        raise TypeError(
            "int() argument must be a string, a bytes-like object or a real number, not 'NoneType'"
        )

    try:
        slot()
    except TypeError as e:
        return type(e), e, e.__traceback__


def test_an_uncaught_error_is_written_to_a_log_and_said(qapp, tmp_path):
    log = app.on_uncaught(*raised(), folder=tmp_path / "logs")
    assert log is not None and log.parent == tmp_path / "logs" and log.name.startswith("app-")
    said = log.read_text(encoding="utf-8")
    assert "Traceback" in said and "in slot" in said and "TypeError" in said, said
    boxes = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]
    assert boxes and str(log) in boxes[-1].text() and "Traceback" not in boxes[-1].text(), [
        b.text() for b in boxes
    ]
    for b in boxes:
        b.close()


def test_the_app_installs_it_as_it_starts(monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    app.install_excepthook()
    assert sys.excepthook is app.on_uncaught


def test_a_log_that_cannot_be_written_still_says_what_happened(qapp, tmp_path):
    blocked = tmp_path / "logs"
    blocked.write_text("a file where the folder should be", encoding="utf-8")
    assert app.on_uncaught(*raised(), folder=blocked) is None
    boxes = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]
    assert boxes and "TypeError" in boxes[-1].text(), [b.text() for b in boxes]
    for b in boxes:
        b.close()
