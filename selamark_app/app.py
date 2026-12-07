"""Start the desktop app."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

from . import theme
from .model import app_title


def stored_colours(settings: QSettings) -> tuple[str, str]:
    """The main colour and the accent chosen in Preferences ("" for the ones SELAMARK comes with)."""
    return tuple(str(settings.value(f"prefs/{k}", "") or "") for k in ("main_colour", "accent_colour"))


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
    if sys.platform == "win32":                 # own taskbar group and icon, not python.exe's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SELA.selamark")
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationDisplayName(app_title())      # Qt adds it to a window's title unless the title ends with it
    # The colours chosen in Preferences, before any page is read: some take theirs as they load.
    theme.set_colours(*stored_colours(stored))
    theme.apply(app)
    from .main_window import MainWindow
    w = MainWindow()
    w.show()
    w.show_update_outcome()              # after Update Now: whether it worked
    w.check_updates_on_launch()          # at most once a day, if Preferences allow it
    return app.exec()
