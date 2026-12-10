"""In-app sheets stack: Update Now's progress sheet can be covered by another (a question, an error)
and close under it when the download ends. Whatever order sheets open, close and are deleted in,
closing one never touches a covered sheet that is gone, and once all are closed the window is
usable again.

A sheet that re-enabled a covered sheet deleted meanwhile raised RuntimeError at the end of a
download (B107).
"""

from __future__ import annotations

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from selamark_app.widgets import Sheet

steps = st.lists(st.tuples(st.sampled_from(["open", "close"]), st.integers(0, 5)), max_size=12)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(steps)
def test_sheets_closed_in_any_order_never_touch_one_that_is_gone(qapp, plan):
    """Rule: for any order of opening sheets and closing any of them (each deleted once closed),
    no close raises, and when every sheet is closed every control of the window is enabled again.
    Harm: an error at the end of an update's download, or a window left disabled."""
    win = QWidget()
    lay = QVBoxLayout(win)
    controls = [QPushButton(f"b{i}") for i in range(3)]
    for b in controls:
        lay.addWidget(b)
    win.resize(800, 600)
    win.show()
    sheets: list[Sheet] = []
    try:
        for what, i in plan:
            if what == "open":
                sheets.append(Sheet(win, f"sheet {len(sheets)}", "text"))
            else:
                live = [s for s in sheets if isValid(s)]
                if live:
                    live[i % len(live)].dismiss()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # closed sheets go
        for s in reversed(sheets):
            if isValid(s):
                s.dismiss()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert all(b.isEnabled() for b in controls)
    finally:
        win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
