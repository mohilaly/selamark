"""Start the desktop app."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from . import theme
from .model import app_title


def stored_colours(settings: QSettings) -> tuple[str, str]:
    """The main colour and the accent chosen in Preferences ("" for the ones Underprint comes with)."""
    return tuple(str(settings.value(f"prefs/{k}", "") or "") for k in ("main_colour", "accent_colour"))


_shown: list[QMessageBox] = []  # the messages on screen, kept from the garbage collector


def on_uncaught(kind, value, tb, folder: Path | None = None) -> Path | None:
    """An error nobody foresaw in the window's own code: Qt would only print it, and a packaged app has
    no console. Its traceback goes to a log in the app's logs folder (`folder`, else the one the engines
    use), and a message says what happened and where the log is. Returns the log, or None if it could
    not be written. The message is not modal, so nothing waits on it (offscreen too)."""
    from . import runner

    log = None
    try:
        where = Path(folder or runner.LOG_DIR or Path(tempfile.gettempdir()) / "selamark-logs")
        where.mkdir(parents=True, exist_ok=True)
        log = where / f"app-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
        with open(log, "a", encoding="utf-8") as f:
            f.write("".join(traceback.format_exception(kind, value, tb)))
    except OSError:
        log = None
    if sys.stderr is not None:  # none in a packaged windowed app
        sys.__excepthook__(kind, value, tb)
    if QApplication.instance() is not None:
        what = f"{kind.__name__}: {str(value)[:200]}".rstrip(": ")
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            "Underprint",
            "Something went wrong in Underprint and what you just did may not have finished. "
            + (f"What happened is written in {log}. " if log else f"({what}) ")
            + "If it happens again, send that to whoever looks after Underprint.",
        )
        box.finished.connect(lambda _r, b=box: _shown.remove(b) if b in _shown else None)
        _shown.append(box)
        box.open()
    return log


def install_excepthook() -> None:
    sys.excepthook = on_uncaught


def run(argv: list[str] | None = None) -> int:
    QCoreApplication.setOrganizationName("SELA")
    QCoreApplication.setApplicationName("selamark")
    stored = QSettings("SELA", "selamark")
    try:
        scale = int(stored.value("prefs/ui_scale", 100))
    except (TypeError, ValueError):
        scale = 100
    if scale != 100 and "QT_SCALE_FACTOR" not in os.environ:
        os.environ["QT_SCALE_FACTOR"] = f"{scale / 100:g}"
    if sys.platform == "win32":  # own taskbar group and icon, not python.exe's
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SELA.selamark")
    app = QApplication(argv if argv is not None else sys.argv)
    install_excepthook()
    app.setApplicationDisplayName(app_title())  # Qt adds it to a window's title unless the title ends with it
    # The colours chosen in Preferences, before any page is read: some take theirs as they load.
    theme.set_colours(*stored_colours(stored))
    theme.apply(app)
    from .main_window import MainWindow

    w = MainWindow()
    w.show()
    w.show_launch_sheets()  # after Update Now whether it worked; a newer version's notes
    w.check_updates_on_launch()  # at most once a day, if Preferences allow it
    return app.exec()
