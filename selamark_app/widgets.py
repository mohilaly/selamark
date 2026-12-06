"""Building blocks shared by the pages: panels, sections, messages, drop zones, path fields, bars."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QKeySequence, QMouseEvent, QPainter
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QProgressBar, QPushButton, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from . import theme
from .model import app_title, native_shortcut
from .theme import C

REMOVE_KEY = Qt.Key.Key_Backspace if sys.platform == "darwin" else Qt.Key.Key_Delete   # what the keyboard calls Delete


def _qt_native(seq) -> str:
    return QKeySequence(seq).toString(QKeySequence.SequenceFormat.NativeText)


_native = _qt_native


def shortcut(seq: str | QKeySequence.StandardKey | Qt.Key) -> str:
    """A shortcut as this computer writes it, for hints and tooltips: "Ctrl+O" on Windows, "⌘O"
    on a Mac. Every shortcut the app shows goes through here; a plain Ctrl+key through the same
    rule as text made without Qt (model.native_shortcut)."""
    if isinstance(seq, str) and re.fullmatch(r"Ctrl\+[^+]", seq) and _native is _qt_native:
        return native_shortcut(seq)
    return _native(seq)


def set_prop(w: QWidget, name: str, value) -> None:
    """Set a style property and re-apply the sheet (Qt does not on its own)."""
    if w.property(name) == value:
        return
    w.setProperty(name, value)
    w.style().unpolish(w)
    w.style().polish(w)


def label(text: str = "", role: str | None = None, name: str | None = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


def tool_button(text: str, icon_name: str | None = None, tip: str = "", kind: str = "tool",
                slot: Callable | None = None) -> QToolButton:
    b = QToolButton()
    b.setText(text)
    b.setProperty("kind", kind)
    if icon_name:
        b.setIcon(theme.icon(icon_name))
        b.setIconSize(QSize(14, 14))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text else
                             Qt.ToolButtonStyle.ToolButtonIconOnly)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def button(text: str, kind: str | None = None, icon_name: str | None = None, slot: Callable | None = None,
           icon_color: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        b.setIcon(theme.icon(icon_name, icon_color or C["text"], icon_color or C["text"]))
        b.setIconSize(QSize(14, 14))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def reveal(path: Path) -> None:
    """Show a file in Explorer or Finder (a folder opens as itself)."""
    from .engine import reveal_target
    p = reveal_target(path)
    if sys.platform == "win32":
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            subprocess.Popen(["explorer", str(p)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)] if p.is_file() else ["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])


class Panel(QFrame):
    """A titled panel: uppercase header with optional tools on the right, then the body."""

    def __init__(self, title: str, body: QWidget | None = None, tools: list[QWidget] = ()):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QFrame()
        head.setObjectName("PanelHeader")
        h = QHBoxLayout(head)
        h.setContentsMargins(10, 0, 6, 0)
        h.setSpacing(4)
        self.title = label(title.upper(), name="PanelTitle")
        self.count = label("", name="PanelCount")
        h.addWidget(self.title)
        h.addWidget(self.count)
        h.addStretch(1)
        self.tools = h
        for t in tools:
            h.addWidget(t)
        lay.addWidget(head)
        self.header = head
        if body is not None:
            lay.addWidget(body, 1)

    def set_count(self, n: int | None) -> None:
        self.count.setText("" if n is None else str(n))


class Section(QWidget):
    """A collapsible inspector section."""

    def __init__(self, title: str, body: QWidget, expanded: bool = True):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = QToolButton()
        self.head.setObjectName("SectionHeader")
        self.head.setText(title.upper())
        self.head.setCheckable(True)
        self.head.setChecked(expanded)
        self.head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.head.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.head.setIconSize(QSize(12, 12))
        self.head.setCursor(Qt.CursorShape.PointingHandCursor)
        body.setObjectName("SectionBody")
        self.body = body
        lay.addWidget(self.head)
        lay.addWidget(body)
        self.head.toggled.connect(self._toggle)
        self._toggle(expanded)

    def _toggle(self, on: bool) -> None:
        self.head.setIcon(theme.icon("chevron-down" if on else "chevron-right", C["dim"], C["text"]))
        self.body.setVisible(on)


def form(rows: list[tuple[str, QWidget] | QWidget], margins=(12, 10, 12, 12), label_w: int = 92) -> QWidget:
    """Label-left form rows, the way inspectors in NLEs line up."""
    w = QWidget()
    g = QGridLayout(w)
    g.setContentsMargins(*margins)
    g.setHorizontalSpacing(10)
    g.setVerticalSpacing(7)
    g.setColumnMinimumWidth(0, label_w)
    g.setColumnStretch(1, 1)
    for i, row in enumerate(rows):
        if isinstance(row, QWidget):
            g.addWidget(row, i, 0, 1, 2)
        else:
            k, v = row
            lb = label(k, "key")
            lb.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lb.setFixedHeight(24)
            g.addWidget(lb, i, 0, Qt.AlignmentFlag.AlignTop)
            g.addWidget(v, i, 1)
    return w


class ElidedLabel(QLabel):
    """A path that shortens in the middle to fit, with the whole of it in the tooltip."""

    def __init__(self, text: str = "", role: str = "value"):
        super().__init__()
        self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ""
        self.setText(text)

    def setText(self, text: str) -> None:
        self._full = text
        self.setToolTip(text if len(text) > 24 else "")
        self._elide()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        w = max(20, self.width())
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, w))


class FactsGrid(QWidget):
    """Key/value facts about a file, in two aligned columns. Keys in `paths` shorten in the middle."""

    def __init__(self, keys: list[str], label_w: int = 78, paths: tuple[str, ...] = ()):
        super().__init__()
        g = QGridLayout(self)
        g.setContentsMargins(12, 8, 12, 8)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(5)
        g.setColumnMinimumWidth(0, label_w)
        g.setColumnStretch(1, 1)
        self.values: dict[str, QLabel] = {}
        for i, k in enumerate(keys):
            kl = label(k, "key")
            if k in paths:
                vl = ElidedLabel("–")
            else:
                vl = label("–", "value")
                vl.setWordWrap(True)
            vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            g.addWidget(kl, i, 0, Qt.AlignmentFlag.AlignTop)
            g.addWidget(vl, i, 1, Qt.AlignmentFlag.AlignTop)
            self.values[k] = vl

    def set(self, values: dict[str, str]) -> None:
        """Show these facts; with none, the grid hides rather than show a column of dashes."""
        for k, lb in self.values.items():
            lb.setText(values.get(k, "–"))
        self.setVisible(bool(values))


class EmptyState(QWidget):
    """What a panel shows before there is anything in it: an icon, what it is for, how to start.

    The hint is not word-wrapped: its own line breaks keep Qt's height measure right."""

    def __init__(self, icon_name: str, title: str, hint: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(6)
        ic = QLabel()
        ic.setPixmap(theme.icon(icon_name, "#45454d").pixmap(34, 34))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t = label(title, name="EmptyTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h = label(hint, "empty")
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        lay.addWidget(ic)
        lay.addSpacing(4)
        lay.addWidget(t)
        lay.addWidget(h)
        lay.addStretch(1)


class InlineMessage(QFrame):
    """A message in place, never a pop-up: what happened and what to do, with an optional action."""

    def __init__(self):
        super().__init__()
        self.setObjectName("InlineMessage")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 6, 5)
        lay.setSpacing(8)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.action = QPushButton()
        self.action.setProperty("kind", "flat")
        self.action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action.hide()
        self.close_btn = tool_button("", "close", "Dismiss", "flat", self.clear)
        self.close_btn.setIconSize(QSize(12, 12))
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.action, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        self._slot = None
        self.hide()

    def show_message(self, text: str, tone: str = "error", action: tuple[str, Callable] | None = None) -> None:
        set_prop(self, "tone", tone)
        color = {"error": "#f0a39c", "warning": "#f2c47c", "info": "#9cc2f0"}[tone]
        self.icon.setPixmap(theme.icon({"error": "alert", "warning": "alert", "info": "info"}[tone], color)
                            .pixmap(16, 16))
        self.text.setText(text)
        if self._slot is not None:
            self.action.clicked.disconnect(self._slot)
            self._slot = None
        if action:
            self.action.setText(action[0])
            self._slot = action[1]
            self.action.clicked.connect(self._slot)
            self.action.show()
        else:
            self.action.hide()
        self.show()

    def clear(self) -> None:
        self.text.setText("")
        self.hide()


class DropZone(QFrame):
    """Drop a file here, or click to browse."""

    dropped = Signal(Path)
    browse = Signal()

    def __init__(self, title: str, hint: str, icon_name: str = "film"):
        super().__init__()
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(92)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 14, 12, 14)
        lay.setSpacing(4)
        ic = QLabel()
        ic.setPixmap(theme.icon(icon_name, C["faint"]).pixmap(26, 26))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.full_title = title
        self.title = label(title, name="DropTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = label(hint, name="DropHint", wrap=True)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        lay.addWidget(ic)
        lay.addWidget(self.title)
        lay.addWidget(self.hint)
        lay.addStretch(1)

    def set_text(self, title: str, hint: str) -> None:
        self.full_title = title
        self.title.setToolTip(title)
        self.hint.setText(hint)
        self._fit_title()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit_title()

    def _fit_title(self) -> None:
        """A long file name keeps its start and its end (the person and the extension)."""
        width = max(40, self.contentsRect().width() - 28)
        self.title.setText(self.title.fontMetrics().elidedText(self.full_title, Qt.TextElideMode.ElideMiddle, width))

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.browse.emit()

    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        if e.mimeData().hasUrls() and e.mimeData().urls()[0].isLocalFile():
            e.acceptProposedAction()
            set_prop(self, "hover", True)

    def dragLeaveEvent(self, e) -> None:
        set_prop(self, "hover", False)

    def dropEvent(self, e: QDropEvent) -> None:
        set_prop(self, "hover", False)
        self.dropped.emit(Path(e.mimeData().urls()[0].toLocalFile()))


class PathField(QWidget):
    """A folder or file path with a browse button. A long path shows its end, the part that tells
    two folders apart (Copies, Keys); the whole path is in the tooltip."""

    changed = Signal(Path)

    def __init__(self, caption: str, directory: bool = True, file_filter: str = "",
                 placeholder: str = ""):
        super().__init__()
        self.caption, self.directory, self.file_filter = caption, directory, file_filter
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.editingFinished.connect(lambda: (self.edit.end(False), self.changed.emit(self.path())))
        self.btn = tool_button("", "folder", f"Choose {caption.lower()}", "tool", self.choose)
        self.btn.setFixedWidth(28)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.btn)

    def path(self) -> Path | None:
        t = self.edit.text().strip()
        return Path(t).expanduser() if t else None

    def set_path(self, p: Path | None, emit: bool = False) -> None:
        self.edit.setText(str(p) if p else "")
        self.edit.end(False)
        self.edit.setToolTip(str(p) if p else "")
        if emit:
            self.changed.emit(self.path())

    def choose(self) -> None:
        start = str(self.path() or Path.home())
        if self.directory:
            got = QFileDialog.getExistingDirectory(self, self.caption, start)
        else:
            got, _ = QFileDialog.getOpenFileName(self, self.caption, start, self.file_filter)
        if got:
            self.set_path(Path(got), emit=True)


class ActionBar(QFrame):
    """The bar under a page's work: primary action, Cancel, progress, stage and time left."""

    def __init__(self, primary: QPushButton, cancel: QPushButton, extra: list[QWidget] = ()):
        super().__init__()
        self.setObjectName("ActionBar")
        self.setFixedHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(10)
        primary.setMinimumWidth(120)
        primary.setMinimumHeight(28)
        cancel.setMinimumHeight(28)
        lay.addWidget(primary)
        lay.addWidget(cancel)
        lay.addSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(4)
        col.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.stage = label("", name="StageLabel")
        self.eta = label("", name="EtaLabel")
        top.addWidget(self.stage, 1)
        top.addWidget(self.eta)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.detail = label("", name="BarDetail")
        self.detail.hide()
        col.addStretch(1)
        col.addLayout(top)
        col.addWidget(self.bar)
        col.addWidget(self.detail)
        col.addStretch(1)
        lay.addLayout(col, 1)
        for w in extra:
            lay.addWidget(w)

    def show_progress(self, done: float, stage: str, eta: str = "", state: str = "", detail: str = "") -> None:
        """Progress and its stage; `detail` is a line under the bar (what is about to be made)."""
        self.bar.setValue(round(done * 1000))
        set_prop(self.bar, "state", state)
        self.stage.setText(stage)
        self.eta.setText(eta)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))


class PageBar(QFrame):
    """Resolve-style page switcher along the bottom of the window."""

    page_changed = Signal(int)

    def __init__(self, pages: list[tuple[str, str]], right: list[QWidget] = ()):
        super().__init__()
        self.setObjectName("PageBar")
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(0)
        mark = label(app_title(), name="Wordmark")
        mark.setFixedWidth(140)
        lay.addWidget(mark)
        lay.addStretch(1)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QToolButton] = []
        for i, (title, icon_name) in enumerate(pages):
            b = QToolButton()
            b.setObjectName("PageButton")
            b.setText(title.upper())
            b.setIcon(theme.icon(icon_name, C["dim"], C["accent"], px=22))
            b.setIconSize(QSize(22, 22))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"{title} page ({shortcut(f'Ctrl+{i + 1}')})")
            self.group.addButton(b, i)
            self.buttons.append(b)
            lay.addWidget(b)
        lay.addStretch(1)
        side = QWidget()
        side.setFixedWidth(140)
        sl = QHBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addStretch(1)
        for w in right:
            sl.addWidget(w)
        lay.addWidget(side)
        self.buttons[0].setChecked(True)
        self.group.idClicked.connect(self.page_changed.emit)

    def select(self, i: int) -> None:
        self.buttons[i].setChecked(True)


class Sheet(QWidget):
    """A question or notice inside the window, never a native box. It dims the window, keeps the
    keyboard and shortcuts away from what is under it, and closes when one of its buttons is
    pressed (the last is the main one: Enter; the first is the way out: Esc). With no buttons it
    is a busy notice that the caller closes."""

    def __init__(self, host: QWidget, title: str, text: str = "",
                 buttons: list[tuple[str, Callable | None] | tuple[str, Callable | None, str]] = ()):
        win = host.window()
        super().__init__(win)
        self.setObjectName("Sheet")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        card = self.card = QFrame()
        card.setObjectName("SheetCard")
        card.setFixedWidth(460)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        self.title = label(title, name="SheetTitle", wrap=True)
        self.text = label(text, name="SheetText", wrap=True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for lb in (self.title, self.text):          # a fixed width lets a wrapped label report its full height
            lb.setFixedWidth(card.width() - 44)
        self.text.setVisible(bool(text))
        lay.addWidget(self.title)
        lay.addWidget(self.text)
        self.buttons: dict[str, QPushButton] = {}
        self._order: list[QPushButton] = []
        if buttons:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addStretch(1)
            for i, spec in enumerate(buttons):
                name, slot = spec[0], spec[1]
                kind = spec[2] if len(spec) > 2 else ("primary" if i == len(buttons) - 1 else None)
                b = button(name, kind, None, lambda _=False, slot=slot: self._pressed(slot))
                b.setMinimumWidth(96)
                row.addWidget(b)
                self.buttons[name] = b
                self._order.append(b)
            lay.addSpacing(6)
            lay.addLayout(row)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        self._fit()
        outer.addStretch(2)
        self._covered = [w for w in win.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                         if w is not self and w.isEnabled() and not (isinstance(w, Sheet) and w.isHidden())]
        for w in self._covered:
            w.setEnabled(False)
        win.installEventFilter(self)
        QApplication.instance().installEventFilter(self)
        self.setGeometry(win.rect())
        self.show()
        self.raise_()
        (self._order[-1] if self._order else self).setFocus()

    def set_text(self, text: str) -> None:
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self._fit()

    def _fit(self) -> None:
        """Centred, the card gets its size hint, which knows nothing of wrapped lines: give it the
        height its text needs at its width."""
        self.card.setFixedHeight(self.card.heightForWidth(self.card.width()))

    def _pressed(self, slot: Callable | None) -> None:
        self.dismiss()
        if slot is not None:
            slot()

    def dismiss(self) -> None:
        QApplication.instance().removeEventFilter(self)
        self.window().removeEventFilter(self)
        for w in self._covered:
            w.setEnabled(True)
        self.close()

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.window() and ev.type() == QEvent.Type.Resize:
            self.setGeometry(self.window().rect())
        elif ev.type() == QEvent.Type.Shortcut and not (isinstance(obj, QWidget) and self.isAncestorOf(obj)):
            return True
        return False

    def keyPressEvent(self, e) -> None:
        if self._order and e.key() == Qt.Key.Key_Escape:
            self._order[0].click()
        elif self._order and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            (self.focusWidget() if self.focusWidget() in self._order else self._order[-1]).click()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, e) -> None:
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 150))


def table_header(view) -> QHeaderView:
    """Left-aligned, flat column headers, as NLE bins have."""
    h = view.horizontalHeader()
    h.setHighlightSections(False)
    h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    h.setMinimumSectionSize(36)
    return h


def eat_wheel(w: QWidget) -> QWidget:
    """Combos and spin boxes in a scrolled inspector should not change on a passing wheel."""
    class _F(QWidget):
        def eventFilter(self, obj, ev):
            return ev.type() == QEvent.Type.Wheel and not obj.hasFocus()
    f = _F(w)
    w.installEventFilter(f)
    w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return w
