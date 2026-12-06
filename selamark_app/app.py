"""Start the desktop app."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

from . import theme
from .main_window import MainWindow
from .model import app_title


def run(argv: list[str] | None = None) -> int:
    QCoreApplication.setOrganizationName("SELA")
    QCoreApplication.setApplicationName("selamark")
    try:
        scale = int(QSettings("SELA", "selamark").value("prefs/ui_scale", 100))
    except (TypeError, ValueError):
        scale = 100
    if scale != 100 and "QT_SCALE_FACTOR" not in os.environ:
        os.environ["QT_SCALE_FACTOR"] = f"{scale / 100:g}"
    if sys.platform == "win32":                 # own taskbar group and icon, not python.exe's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SELA.selamark")
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationDisplayName(app_title())      # Qt adds it to a window's title unless the title ends with it
    theme.apply(app)
    w = MainWindow()
    w.show()
    w.check_updates_on_launch()          # at most once a day, if Preferences allow it
    return app.exec()
