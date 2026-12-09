"""Building blocks shared by the pages: panels, sections, messages, drop zones, path fields, bars."""

from __future__ import annotations

import html
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QValidator,
)
from PySide6.QtGui import Qt as GuiQt  # QtGui's part of the Qt namespace: mightBeRichText
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .model import CRF_RANGE, app_title, native_shortcut, parse_seconds, quality_name, seconds_text
from .theme import C

REMOVE_KEY = (
    Qt.Key.Key_Backspace if sys.platform == "darwin" else Qt.Key.Key_Delete
)  # what the keyboard calls Delete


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


def tool_button(
    text: str, icon_name: str | None = None, tip: str = "", kind: str = "tool", slot: Callable | None = None
) -> QToolButton:
    b = QToolButton()
    b.setText(text)
    b.setProperty("kind", kind)
    if icon_name:
        b.setIcon(theme.icon(icon_name))
        b.setIconSize(QSize(14, 14))
        b.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(lambda _=False: slot())  # never the button's "checked" as the slot's first argument
    return b


def button(
    text: str,
    kind: str | None = None,
    icon_name: str | None = None,
    slot: Callable | None = None,
    icon_color: str | None = None,
) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        b.setIcon(theme.icon(icon_name, icon_color or C["text"], icon_color or C["text"]))
        b.setIconSize(QSize(14, 14))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(lambda _=False: slot())  # a click says "do it": `slot(False)` took False for a path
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

    def __init__(
        self, title: str, body: QWidget | None = None, tools: list[QWidget] = (), step: int | None = None
    ):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QFrame()
        head.setObjectName("PanelHeader")
        h = QHBoxLayout(head)
        h.setContentsMargins(10, 0, 6, 0)
        h.setSpacing(4)
        if step is not None:  # where this panel comes in the order of work
            self.step = label(str(step), name="PanelStep")
            self.step.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.step.setFixedSize(16, 16)
            h.addWidget(self.step)
            h.addSpacing(3)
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
    """A collapsible inspector section. `extras` sit at the right of its header: a switch for the
    whole section, a menu."""

    def __init__(self, title: str, body: QWidget, expanded: bool = True, extras: list[QWidget] = ()):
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
        bar = QFrame()
        bar.setObjectName("SectionBar")
        b = QHBoxLayout(bar)
        b.setContentsMargins(0, 0, 8 if extras else 0, 0)
        b.setSpacing(6)
        b.addWidget(self.head, 1)
        for x in extras:
            b.addWidget(x)
        lay.addWidget(bar)
        lay.addWidget(body)
        self.head.toggled.connect(self._toggle)
        self._toggle(expanded)

    def _toggle(self, on: bool) -> None:
        self.head.setIcon(theme.icon("chevron-down" if on else "chevron-right", C["dim"], C["text"]))
        self.body.setVisible(on)


def form(
    rows: list[tuple[str, QWidget] | QWidget], margins=(12, 10, 12, 12), label_w: int = 92, gap: int = 7
) -> QWidget:
    """Label-left form rows, the way inspectors in NLEs line up."""
    w = QWidget()
    g = QGridLayout(w)
    g.setContentsMargins(*margins)
    g.setHorizontalSpacing(10)
    g.setVerticalSpacing(gap)
    g.setColumnMinimumWidth(0, label_w)
    g.setColumnStretch(1, 1)
    w.row_labels = {}  # each labelled row's field -> its label (show_row hides the two together)
    for i, row in enumerate(rows):
        if isinstance(row, QWidget):
            g.addWidget(row, i, 0, 1, 2)
        else:
            k, v = row
            g.addWidget(v, i, 1)
            if k:  # ("", widget): under the fields, with no label of its own
                lb = label(k, "key")
                lb.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                lb.setFixedHeight(24)
                g.addWidget(lb, i, 0, Qt.AlignmentFlag.AlignTop)
                w.row_labels[v] = lb
    return w


def show_row(form_widget: QWidget, field: QWidget, on: bool) -> None:
    """Show or hide a row of a `form`: the field and, if it has one, its label."""
    field.setVisible(on)
    if field in form_widget.row_labels:
        form_widget.row_labels[field].setVisible(on)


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


def plain_tip(text: str) -> str:
    """A tooltip that shows `text` as it is written: Qt takes one that looks like markup for markup,
    and a name is whatever was typed."""
    return f"<qt>{html.escape(text).replace(chr(10), '<br>')}</qt>" if GuiQt.mightBeRichText(text) else text


class HugLabel(QLabel):
    """One line of plain text that is as wide as its words when there is room, and shortens at its
    end when there is not: it never makes its window wider. The whole of it is in the tooltip."""

    def __init__(self, text: str = "", role: str = "value"):
        super().__init__()
        self.setProperty("role", role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._full = ""
        self.setText(text)

    def setText(self, text: str) -> None:
        self._full = text
        self.setToolTip(plain_tip(text))
        self.updateGeometry()
        self._elide()

    def text(self) -> str:
        """All of it, whatever part of it there is room to show."""
        return self._full

    def sizeHint(self) -> QSize:
        m = self.contentsMargins()
        return QSize(
            self.fontMetrics().horizontalAdvance(self._full) + m.left() + m.right() + 2,
            super().sizeHint().height(),
        )

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        room = max(1, self.contentsRect().width())
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, room))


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

    def show_message(
        self, text: str, tone: str = "error", action: tuple[str, Callable] | None = None
    ) -> None:
        set_prop(self, "tone", tone)
        color = {"error": "#f0a39c", "warning": "#f2c47c", "info": "#9cc2f0"}[tone]
        self.icon.setPixmap(
            theme.icon({"error": "alert", "warning": "alert", "info": "info"}[tone], color).pixmap(16, 16)
        )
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
    """Drop a file here, or click to browse. `dropped` gives the first file of a drop, `dropped_all`
    every one of them."""

    dropped = Signal(Path)
    dropped_all = Signal(list)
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
        self.title.setText(
            self.title.fontMetrics().elidedText(self.full_title, Qt.TextElideMode.ElideMiddle, width)
        )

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
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dropped.emit(paths[0])
            self.dropped_all.emit(paths)


class PathField(QWidget):
    """A folder or file path with a browse button. A long path shows its end, the part that tells
    two folders apart (Copies, Keys); the whole path is in the tooltip."""

    changed = Signal(Path)

    def __init__(self, caption: str, directory: bool = True, file_filter: str = "", placeholder: str = ""):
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

    def __init__(
        self, primary: QPushButton, cancel: QPushButton, extra: list[QWidget] = (), beside: list[QWidget] = ()
    ):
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
        for w in beside:  # what goes with the main action: Add to Queue
            w.setMinimumHeight(28)
            lay.addWidget(w)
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

    def show_progress(
        self, done: float, stage: str, eta: str = "", state: str = "", detail: str = ""
    ) -> None:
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

    def __init__(
        self,
        host: QWidget,
        title: str,
        text: str = "",
        buttons: list[tuple[str, Callable | None] | tuple[str, Callable | None, str]] = (),
        body: QWidget | None = None,
    ):
        """`body`: a form shown under the text. It is the caller's: when the sheet closes it goes
        back, hidden, to the parent it had."""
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
        for lb in (self.title, self.text):  # a fixed width lets a wrapped label report its full height
            lb.setFixedWidth(card.width() - 44)
        self.text.setVisible(bool(text))
        lay.addWidget(self.title)
        lay.addWidget(self.text)
        self.body, self._body_home = body, body.parentWidget() if body is not None else None
        if body is not None:
            lay.addWidget(body)
            body.show()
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
        self._covered = [
            w
            for w in win.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
            if w is not self and w.isEnabled() and not (isinstance(w, Sheet) and w.isHidden())
        ]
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
        h = self.card.heightForWidth(self.card.width())
        self.card.setFixedHeight(h if h > 0 else self.card.sizeHint().height())

    def _pressed(self, slot: Callable | None) -> None:
        self.dismiss()
        if slot is not None:
            slot()

    def dismiss(self) -> None:
        QApplication.instance().removeEventFilter(self)
        self.window().removeEventFilter(self)
        from shiboken6 import isValid

        for w in self._covered:
            if isValid(w):  # a sheet it covered may have closed meanwhile (a download that ended)
                w.setEnabled(True)
        self._covered = []
        self._give_back()
        self.close()

    def refit(self) -> None:
        """The body changed its height (a message came or went)."""
        self._fit()

    def _give_back(self) -> None:
        """The form is its owner's again, out of sight, with a number still being typed in it taken."""
        if self.body is not None:
            w = self.focusWidget()
            if isinstance(w, QAbstractSpinBox) and self.body.isAncestorOf(w):
                w.interpretText()
            self.body.hide()
            self.body.setParent(self._body_home)
            self.body = None

    def closeEvent(self, e) -> None:
        if self.body is not None or self._covered:  # closed some other way than by one of its buttons
            self.dismiss()
        super().closeEvent(e)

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


class ChoiceBox(QComboBox):
    """A setting picked from a few, each with its words: the ones it was tested with. A value is a
    number, or a few numbers that go together (a tuple). One that is none of the choices (an
    older job's, a queued one's) is shown as it is, with `other`'s words, so the page never shows
    one thing and makes another; it goes when a listed one is picked. `value()` and `setValue()`
    as a spin box has them."""

    valueChanged = Signal(object)

    def __init__(self, choices: list[tuple[object, str]], other: Callable[[object], str] = "{:g}".format):
        super().__init__()
        self._n, self._other = len(choices), other
        self._values = [v for v, _ in choices]  # kept here: Qt would hand a tuple back as a list
        for _, text in choices:
            self.addItem(text)
        self.currentIndexChanged.connect(self._picked)

    def values(self) -> list:
        """The values to pick from, and after them one that is none of those while it is shown."""
        return list(self._values)

    def value(self):
        return self._values[self.currentIndex()]

    @staticmethod
    def _same(a, b) -> bool:
        if isinstance(a, tuple) or isinstance(b, tuple):
            return (
                isinstance(a, tuple)
                and isinstance(b, tuple)
                and len(a) == len(b)
                and all(abs(x - y) < 0.005 for x, y in zip(a, b))
            )
        return abs(a - b) < 0.005

    def setValue(self, v) -> None:
        i = next((k for k, own in enumerate(self._values) if self._same(own, v)), -1)
        if i < 0:  # not one of the choices: shown as it is
            self.blockSignals(True)
            self._drop_other()
            self._values.append(v)
            self.addItem(self._other(v))
            self.blockSignals(False)
            i = self._n
        self.setCurrentIndex(i)

    def _drop_other(self) -> None:
        while self.count() > self._n:
            self.removeItem(self._n)
        del self._values[self._n :]

    def _picked(self, i: int) -> None:
        if 0 <= i < self._n and self.count() > self._n:  # a listed one again: the odd one goes
            self.blockSignals(True)
            self._drop_other()
            self.blockSignals(False)
        if i >= 0:
            self.valueChanged.emit(self.value())


class SliderBox(QWidget):
    """A slider with its number beside it, the way an editor's effect controls have: drag the
    slider, or type the number. `value()` is a whole number when `decimals` is 0."""

    valueChanged = Signal(float)

    def __init__(
        self,
        lo: float,
        hi: float,
        step: float = 1,
        suffix: str = "",
        decimals: int = 0,
        tip: str = "",
        box_w: int = 68,
    ):
        super().__init__()
        self._step, self._decimals = step, decimals
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.slider = eat_wheel(QSlider(Qt.Orientation.Horizontal))
        self.slider.setRange(round(lo / step), round(hi / step))
        self.slider.setPageStep(max(1, round((hi - lo) / step / 10)))
        self.slider.setMinimumWidth(60)
        self.box = eat_wheel(QDoubleSpinBox())
        self.box.setDecimals(decimals)
        self.box.setRange(lo, hi)
        self.box.setSingleStep(step)
        self.box.setSuffix(suffix)
        self.box.setFixedWidth(box_w)
        self.box.setKeyboardTracking(False)  # taken when it is whole: "15" on the way to "150" is nothing yet
        for w in (self.slider, self.box):
            w.setToolTip(tip)
        self.slider.valueChanged.connect(lambda n: self._set(n * self._step))
        self.box.valueChanged.connect(self._set)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.box)
        self._value = self.value()

    def value(self) -> float:
        v = round(self.box.value(), self._decimals)
        return int(v) if self._decimals == 0 else v

    def setValue(self, v: float) -> None:
        self._set(v)

    def setRange(self, lo: float, hi: float) -> None:
        for w, a, b in ((self.box, lo, hi), (self.slider, round(lo / self._step), round(hi / self._step))):
            w.blockSignals(True)
            w.setRange(a, b)
            w.blockSignals(False)
        self._set(self.box.value())

    def _set(self, v: float) -> None:
        """One value for the two controls; `valueChanged` once, and only when it changed."""
        v = min(self.box.maximum(), max(self.box.minimum(), v))
        for w, to in ((self.box, v), (self.slider, round(v / self._step))):
            if w.value() != to:
                w.blockSignals(True)
                w.setValue(to)
                w.blockSignals(False)
        if self.value() != self._value:
            self._value = self.value()
            self.valueChanged.emit(self._value)


class QualityBox(QWidget):
    """Picture quality as a slider, from smaller files on the left to a better picture on the right,
    with the name of its level beside it. `value()` is the encoder's own number (CRF: lower is
    better), which is what a job and the preferences keep."""

    valueChanged = Signal(int)

    def __init__(self):
        super().__init__()
        lo, hi = CRF_RANGE
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.slider = eat_wheel(QSlider(Qt.Orientation.Horizontal))
        self.slider.setRange(lo, hi)
        self.slider.setPageStep(4)
        self.slider.setMinimumWidth(60)
        self.slider.setToolTip("Left: smaller files. Right: a better picture and bigger files.")
        self.name = label("", "value")
        self.name.setFixedWidth(64)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.name)
        self._crf = lo - 1
        self.slider.valueChanged.connect(lambda n: self.setValue(lo + hi - n))
        self.setValue(17)

    def value(self) -> int:
        return self._crf

    def setValue(self, crf: int) -> None:
        lo, hi = CRF_RANGE
        crf = min(hi, max(lo, int(crf)))
        if crf == self._crf:
            return
        self._crf = crf
        self.slider.blockSignals(True)
        self.slider.setValue(lo + hi - crf)  # the slider runs the other way: right is better
        self.slider.blockSignals(False)
        self.name.setText(quality_name(crf))
        self.name.setToolTip(
            f"{quality_name(crf)}: the encoder's own number for it is CRF {crf} (lower is better)"
        )
        self.valueChanged.emit(crf)


class Segmented(QWidget):
    """Two or three choices side by side, one of them on: a choice seen whole, where a menu hides it."""

    currentIndexChanged = Signal(int)

    def __init__(self, choices: list[str], tips: list[str] = ()):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QPushButton] = []
        for i, text in enumerate(choices):
            b = QPushButton(text)
            b.setObjectName("Segment")
            b.setProperty("at", "first" if i == 0 else "last" if i == len(choices) - 1 else "mid")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if i < len(tips):
                b.setToolTip(tips[i])
            self.group.addButton(b, i)
            self.buttons.append(b)
            lay.addWidget(b, 1)
        self.group.idToggled.connect(lambda *_: self._outline())
        self.buttons[0].setChecked(True)
        self.group.idClicked.connect(self.currentIndexChanged.emit)

    def _outline(self) -> None:
        """Segments share the line between them (each but the first has no left line). The one that
        is on draws its own left line in the accent, and the one before it gives up its right line,
        so the outline is whole and there is still one line between them (theme.py, #Segment)."""
        on = self.group.checkedId()
        for i, b in enumerate(self.buttons):
            before = "true" if i + 1 == on else "false"
            if b.property("before_on") != before:
                b.setProperty("before_on", before)
                b.style().unpolish(b)
                b.style().polish(b)

    def currentIndex(self) -> int:
        return self.group.checkedId()

    def currentText(self) -> str:
        return self.buttons[self.currentIndex()].text() if self.currentIndex() >= 0 else ""

    def setCurrentIndex(self, i: int) -> None:
        """Light choice `i`; -1 lights none (the value is none of the choices)."""
        if i == self.currentIndex():
            return
        if i < 0:
            self.group.setExclusive(False)
            for b in self.buttons:
                b.setChecked(False)
            self.group.setExclusive(True)
        else:
            self.buttons[i].setChecked(True)
        self.currentIndexChanged.emit(i)


class Switch(QAbstractButton):
    """On or off, as a switch: for turning a whole section on, where a tick box reads as one more
    of its settings."""

    def __init__(self, tip: str = ""):
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setFixedSize(34, 18)

    def sizeHint(self) -> QSize:
        return QSize(34, 18)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on, live = self.isChecked(), self.isEnabled()
        track = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(C["accent_hi"]), 1) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["header"] if not live else C["accent"] if on else C["edge_hi"]))
        p.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        d = track.height() - 4
        x = track.right() - d - 2 if on else track.left() + 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["disabled"] if not live else C["on_accent"] if on else C["text"]))
        p.drawEllipse(QRectF(x, track.top() + 2, d, d))


class AnchorGrid(QWidget):
    """A small picture with nine spots to click: where on the picture something sits. The spot in
    use is lit; a place that is none of the nine shows as a ring where it is."""

    picked = Signal(str)

    def __init__(
        self, places: tuple[tuple[str, float, float], ...], tip: str = "", size: QSize = QSize(76, 48)
    ):
        super().__init__()
        self.places, self.tip = places, tip
        self.setToolTip(tip)
        self._at: tuple[float, float, bool] = (places[0][1], places[0][2], False)
        self._hover: str | None = None
        self.setFixedSize(size)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_spot(self, x: float, y: float, both: bool) -> None:
        self._at = (x, y, both)
        self.update()

    def currentText(self) -> str:
        x, y, _ = self._at
        return next((n for n, px, py in self.places if abs(px - x) < 5e-4 and abs(py - y) < 5e-4), "Custom")

    def pick(self, name: str) -> None:
        """Choose a place by its name, as a click on its spot does."""
        if self.isEnabled() and any(n == name for n, _, _ in self.places):
            self.picked.emit(name)

    def _inner(self) -> QRectF:
        return QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)

    def _point(self, x: float, y: float) -> QPointF:
        """Where a share of the picture is on the little one. The nine spots are spread to its
        thirds, so they are easy to hit; anything else sits where it truly is."""
        r = self._inner()
        return QPointF(r.left() + x * r.width(), r.top() + y * r.height())

    def _spot(self, name: str) -> QPointF:
        i = [n for n, _, _ in sorted(self.places, key=lambda p: (round(p[2], 3), round(p[1], 3)))].index(name)
        r = self._inner()
        return QPointF(
            r.left() + r.width() * (1 + 2 * (i % 3)) / 6, r.top() + r.height() * (1 + 2 * (i // 3)) / 6
        )

    def _name_at(self, pos) -> str:
        return min(
            (n for n, _, _ in self.places),
            key=lambda n: (self._spot(n).x() - pos.x()) ** 2 + (self._spot(n).y() - pos.y()) ** 2,
        )

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        name = self._name_at(e.position())
        if name != self._hover:
            self._hover = name
            self.setToolTip(f"{name}. {self.tip}" if self.tip else name)
            self.update()

    def leaveEvent(self, e) -> None:
        self._hover = None
        self.update()

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.Type.EnabledChange:
            self.update()
        super().changeEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.pick(self._name_at(e.position()))

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isEnabled()
        p.setPen(QColor(C["edge"]))
        p.setBrush(QColor(C["raised"] if on else C["panel"]))
        p.drawRoundedRect(self._inner(), 3, 3)
        now = self.currentText()
        for name, _, _ in self.places:
            c = self._spot(name)
            if name == now and on:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(C["accent"]))
                p.drawEllipse(c, 4.5, 4.5)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(
                    QColor(C["text"] if on and name == self._hover else C["faint"] if on else C["disabled"])
                )
                p.drawEllipse(c, 2.2, 2.2)
        x, y, both = self._at
        if now == "Custom" and on:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(C["accent"]), 1.6))
            r = self._inner().adjusted(5, 5, -5, -5)  # the ring stays whole at the picture's edge
            for px in (x, 1 - x) if both and abs(x - 0.5) > 1e-6 else (x,):
                at = self._point(px, y)
                p.drawEllipse(
                    QPointF(min(r.right(), max(r.left(), at.x())), min(r.bottom(), max(r.top(), at.y()))),
                    3.6,
                    3.6,
                )


class DurationBox(QDoubleSpinBox):
    """A length of time in seconds, shown and typed the way it is said: "5 s", "1:30", "1:00:00".
    It also takes "90", "90 s", "2 min" and "1 h"."""

    def __init__(self, lo: float, hi: float, step: float = 1.0, tip: str = ""):
        super().__init__()
        self.setDecimals(1)
        self.setRange(lo, hi)
        self.setSingleStep(step)
        self.setToolTip(tip)
        self.setKeyboardTracking(False)  # "1:30" is taken at Enter or on leaving, not at its "1"
        eat_wheel(self)

    def textFromValue(self, v: float) -> str:
        return seconds_text(v)

    def valueFromText(self, text: str) -> float:
        got = parse_seconds(text)
        return self.value() if got is None else got

    def validate(self, text: str, pos: int):
        if parse_seconds(text) is not None:
            return QValidator.State.Acceptable, text, pos
        ok = re.fullmatch(r"[\d:., a-zA-Z]*", text) is not None
        return (QValidator.State.Intermediate if ok else QValidator.State.Invalid), text, pos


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
