"""Trace page: drop a file; selamark searches every job this computer knows and answers in one
card: who, which copy, how sure, how it was found, which jobs were searched. The evidence (the two
files side by side, the hidden mark, the evidence along the film, every recipient against the bar)
waits behind Show Evidence. Several files dropped together are traced one after another: a list
says of each who it names, and the file picked there is the one the page shows."""

from __future__ import annotations

import contextlib
import queue
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QEventLoop,
    QModelIndex,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QSystemTrayIcon,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sela_mark.checks import checks_log
from sela_mark.embed import Manifest
from sela_mark.reference import opened

from . import engine, fetch, report, theme
from .answer import (
    Words,
    and_text,
    copy_files,
    earlier_text,
    shared_text,
    short_words,
    sound_detail,
    tried_text,
    words,
)
from .driver import RunDriver
from .evidence import code_data, code_words, counted, coverage_words, naming_bar, odds_bar, standings
from .evidence_view import (
    PRINT,
    CodeLayout,
    CodeLegend,
    CodeStrip,
    EvidenceTimeline,
    Legend,
    PairViewer,
    StandingsChart,
    StandingsLayout,
    TimelineData,
    TimelineLayout,
    TraceSource,
    paint_code,
    paint_standings,
    paint_timeline,
    picture,
    reveal_picture,
)
from .model import (
    BOUND_HEAD,
    PHONE_NOTE,
    PRESENCE_FOUND,
    SEARCH_STEPS,
    Answer,
    CancelledEv,
    ClipFacts,
    Failed,
    Finished,
    IllegalTransition,
    Library,
    LibraryEntry,
    Logged,
    Phase,
    Run,
    ScoreRow,
    SearchOutcome,
    SearchRequest,
    TraceOutcome,
    Verdict,
    breaks_at_separators,
    clock_text,
    duration_text,
    odds_text,
    original_gap,
    size_text,
)
from .runner import EngineProcess, run_search
from .search import known_jobs, relink_plan
from .store import Store
from .theme import TONE, C
from .watch import VIDEO_EXTS, FolderWatch
from .widgets import (
    ActionBar,
    DropZone,
    ElidedLabel,
    EmptyState,
    FactsGrid,
    InlineMessage,
    Panel,
    Section,
    button,
    eat_wheel,
    form,
    label,
    reveal,
    shortcut,
    table_header,
    tool_button,
)

EPSILONS = (1e-4, 1e-6, 1e-8, 1e-10)
VIDEO_FILTER = f"Video files ({' '.join('*' + e for e in VIDEO_EXTS)});;All files (*)"
SAID = Qt.ItemDataRole.UserRole + 1  # a file in the list: what is said of it
SAID_TONE = Qt.ItemDataRole.UserRole + 2  # and the tone of that (a key of theme.TONE)


@dataclass(eq=False)
class Suspect:
    """One file to trace: the search made for it, and that search once it ended (None while it
    waits or is going on)."""

    facts: ClipFacts
    request: SearchRequest | None = None
    run: Run | None = None
    link: str | None = None  # the link it was fetched from
    watched: bool = False  # it landed in the watched folder


def file_words(f: Suspect, running: bool) -> tuple[str, str]:
    """What the list says of a file, and its tone."""
    if running:
        return "Tracing…", "warning"
    if f.run is None:
        return "Waiting", "neutral"
    if f.run.phase is Phase.DONE and f.run.outcome is not None:
        said, tone = short_words(f.run.outcome)
        return said, tone.value
    return ("Could not be traced", "warning") if f.run.phase is Phase.FAILED else ("Not traced", "neutral")


def traced_words(files: list[Suspect]) -> tuple[str, bool]:
    """Several files, all searched: how many, how many of them name someone, and whether any does."""
    done = [f.run.outcome for f in files if f.run is not None and f.run.phase is Phase.DONE and f.run.outcome]
    named = sum(o.answer in (Answer.EXACT, Answer.MATCH) for o in done)
    failed = sum(f.run is not None and f.run.phase is Phase.FAILED for f in files)
    left = len(files) - len(done) - failed
    return (
        f"{len(done)} {'file' if len(done) == 1 else 'files'} traced: {named} {'names' if named == 1 else 'name'} "
        "someone"
        + (f"; {failed} could not be traced" if failed else "")
        + (f"; {left} not traced" if left else "")
    ), named > 0


class ScoresModel(QAbstractTableModel):
    HEAD = ("Rank", "Recipient", "Evidence", "z", "Bits agree", BOUND_HEAD, "")

    def __init__(self):
        super().__init__()
        self.rows: tuple[ScoreRow, ...] = ()
        self.level = -6.0
        self.outcome: TraceOutcome | None = None

    def set_outcome(self, o: TraceOutcome | None) -> None:
        self.beginResetModel()
        self.rows = o.rows if o else ()
        self.level = -naming_bar(o) if o else -6.0
        self.outcome = o
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEAD)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEAD[section].upper()
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            side = Qt.AlignmentFlag.AlignRight if section in (3, 4, 5) else Qt.AlignmentFlag.AlignLeft
            return int(side | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        r = self.rows[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if r.exact:
                return [f"{index.row() + 1}", r.name, "", "", "", "byte-for-byte", "EXACT COPY"][c]
            return [
                f"{index.row() + 1}",
                r.name,
                "",
                f"{r.z:.1f}",
                f"{r.bit_agreement:.0%}",
                odds_text(counted(self.outcome, r.log10_bound)),
                "MATCH" if r.accused else "",
            ][c]
        if role == Qt.ItemDataRole.UserRole:
            return (
                1.0 if r.exact else min(1.5, max(0.0, r.log10_bound / self.level)) / 1.5,
                r.accused,
                1 / 1.5,
            )
        if role == Qt.ItemDataRole.ForegroundRole:
            if c == 6:
                return QColor(C["blue"] if r.exact else C["green"])
            if c == 0:
                return QColor(C["faint"])
            if c in (3, 4, 5):
                return QColor(C["dim"])
        if role == Qt.ItemDataRole.TextAlignmentRole and c in (3, 4, 5):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and c == 5 and not r.exact:
            return (
                "How often someone who never had this copy would score this high, at most, counted over every "
                "recipient and every job read: the figure How sure and the chart give. Before it is counted, "
                f"this recipient's own bound is 10^{r.log10_bound:.1f}."
            )
        if role == Qt.ItemDataRole.ToolTipRole and c == 2:
            return "Bar: how close this recipient's evidence comes to the bar for naming them (the tick)."
        return None


class EvidenceDelegate(QStyledItemDelegate):
    def paint(self, p: QPainter, opt, index: QModelIndex) -> None:
        super().paint(p, opt, index)
        frac, accused, tick = index.data(Qt.ItemDataRole.UserRole)
        r = QRectF(opt.rect).adjusted(8, 0, -10, 0)
        bar = QRectF(r.left(), r.center().y() - 3, r.width(), 6)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(bar, 3, 3)
        p.setBrush(QColor(C["green"] if accused else "#5a5a62"))
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(2.0, bar.width() * frac), 6), 3, 3)
        x = bar.left() + bar.width() * tick
        p.setBrush(QColor(C["text"]))
        p.drawRect(QRectF(x - 0.75, bar.top() - 3, 1.5, 12))
        p.restore()


class Meter(QWidget):
    """Mark presence against its threshold."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(14)
        self.value = 0.0

    def set_value(self, v: float) -> None:
        self.value = v
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        top = max(15.0, self.value * 1.15)
        r = QRectF(0, 4, self.width(), 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(r, 3, 3)
        found = self.value >= PRESENCE_FOUND
        p.setBrush(QColor(C["accent"] if found else "#5a5a62"))
        p.drawRoundedRect(QRectF(0, 4, max(2.0, r.width() * max(0.0, self.value) / top), 6), 3, 3)
        x = r.width() * PRESENCE_FOUND / top
        p.setBrush(QColor(C["text"]))
        p.drawRect(QRectF(x - 0.75, 0, 1.5, 14))


DETAIL_ROWS = ("Mark presence", "Hidden bits read", "Lined up", "Sound")  # shown with Details open
DETAIL_COLUMNS = (3, 4)  # z, bits agree


def dot(colour: str, filled: bool, px: int = 16) -> QPixmap:
    pm = QPixmap(px * 2, px * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QColor(colour))
    p.setBrush(QColor(colour) if filled else Qt.BrushStyle.NoBrush)
    r = px * 0.28
    p.drawEllipse(QRectF(px / 2 - r, px / 2 - r, 2 * r, 2 * r))
    p.end()
    return pm


class SuspectDelegate(QStyledItemDelegate):
    """A file in the list of suspects: its name, and under it what its search found. The dot has
    the answer's colour; the words keep to the text colours."""

    ROW = 40

    def sizeHint(self, opt, index: QModelIndex) -> QSize:
        return QSize(80, self.ROW)

    def paint(self, p: QPainter, opt, index: QModelIndex) -> None:
        r: QRect = opt.rect
        on = bool(opt.state & QStyle.StateFlag.State_Selected)
        tone = index.data(SAID_TONE) or "neutral"
        p.save()
        if on:
            p.fillRect(r, QColor(C["select"]))
        p.drawPixmap(r.left() + 6, r.top() + 4, dot(TONE[tone], tone != "neutral"))
        line = QRect(r.left() + 28, r.top() + 4, r.width() - 36, 16)
        for text, colour, font in (
            (index.data(Qt.ItemDataRole.DisplayRole), C["text"], theme.ui_font(12)),
            (
                index.data(SAID) or "",
                C["text"] if on or tone in ("positive", "info") else C["dim"],
                theme.ui_font(11),
            ),
        ):
            p.setFont(font)
            p.setPen(QColor(colour))
            p.drawText(
                line,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, line.width()),
            )
            line.translate(0, 17)
        p.restore()


class StepsView(QWidget):
    """The search while it runs: each step done, under way (saying what it is doing), or to come."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 24, 4, 0)
        lay.setSpacing(12)
        lay.addWidget(label("Searching every job on this computer", name="Headline"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnMinimumWidth(1, 110)
        grid.setColumnStretch(2, 1)
        self.rows = []
        for i, (stage, title) in enumerate(SEARCH_STEPS):
            ic, name, detail = QLabel(), label(title, "value"), label("", "hint", wrap=True)
            ic.setFixedSize(16, 16)
            grid.addWidget(ic, i, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(name, i, 1, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(detail, i, 2)
            self.rows.append((stage, ic, name, detail))
        lay.addLayout(grid)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        lay.addWidget(
            label(
                "An exact copy is found by the file's fingerprint in seconds. Otherwise its motion and "
                "picture are matched to a film, then the hidden mark is read, one job at a time. You can keep working "
                "on the other pages.",
                "hint",
                wrap=True,
            )
        )
        self.check = theme.icon("check", C["green"]).pixmap(16, 16)
        self.now, self.todo = dot(C["accent"], True), dot(C["faint"], False)

    def show_run(self, run: Run) -> None:
        stages = [s for s, *_ in self.rows]
        at = stages.index(run.stage) if run.stage in stages else 0
        for i, (stage, ic, name, detail) in enumerate(self.rows):
            ic.setPixmap(self.check if i < at else self.now if i == at else self.todo)
            name.setStyleSheet(f"color: {C['text'] if i <= at else C['faint']};")
            detail.setText(run.message if i == at else "done" if i < at else "")
        self.bar.setValue(round(run.done * 1000))


class AnswerCard(QFrame):
    """The answer, readable in one second: who (or why nobody), which copy, how sure, how it was
    found, which jobs were searched; Show Evidence opens the pictures under it, and the card then
    shrinks to one line (badge, who, how sure) so the pictures and the standings fit the window."""

    evidence_toggled = Signal(bool)
    FULL, BRIEF = (22, 18, 22, 16), (16, 8, 16, 8)  # margins, open and shrunk

    def __init__(self):
        super().__init__()
        self.setObjectName("ResultCard")
        self.lay = lay = QVBoxLayout(self)
        lay.setContentsMargins(*self.FULL)
        lay.setSpacing(6)
        self.badge = QLabel()
        self.badge.setObjectName("Badge")
        self.brief = ElidedLabel("", "value")  # the answer in one line, while the evidence is open
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.badge)
        top.addWidget(self.brief, 1)
        top.addStretch(0)
        lay.addLayout(top)
        self.body = QWidget()
        self.body.setObjectName("CardBody")
        self.body.setStyleSheet("#CardBody { background: transparent; }")  # the card's own colour shows
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        lay.addWidget(self.body)
        self.head = label("", name="AnswerHead", wrap=True)
        self.head.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(self.head)
        self.line = label("", name="Explanation", wrap=True)
        self.line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(self.line)
        self.source = label("", "hint", wrap=True)  # where the file came from: a link, the watched folder
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(self.source)
        bl.addSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        grid.setColumnMinimumWidth(0, 86)
        grid.setColumnStretch(1, 1)
        self.sure, self.how = label("", name="AnswerSure", wrap=True), label("", "value", wrap=True)
        for i, (k, v) in enumerate((("HOW SURE", self.sure), ("HOW FOUND", self.how))):
            grid.addWidget(label(k, name="PanelTitle"), i, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(v, i, 1)
        self.searched = QVBoxLayout()
        self.searched.setSpacing(2)
        grid.addWidget(label("SEARCHED", name="PanelTitle"), 2, 0, Qt.AlignmentFlag.AlignTop)
        grid.addLayout(self.searched, 2, 1)
        bl.addLayout(grid)
        self.phone = label(PHONE_NOTE, "hint", wrap=True)
        bl.addWidget(self.phone)
        self.evidence_btn = QPushButton("Show Evidence")
        self.evidence_btn.setCheckable(True)
        self.evidence_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.evidence_btn.setToolTip(
            "The two files side by side, the hidden mark, the evidence along the film and "
            "every recipient against the bar for naming"
        )
        self.evidence_btn.toggled.connect(self._toggled)
        self.relink_btn = button("Relink Original…", None, "link")
        top.addWidget(self.relink_btn)
        top.addWidget(self.evidence_btn)
        self._toggled(False)

    def _toggled(self, on: bool) -> None:
        self.evidence_btn.setText("Hide Evidence" if on else "Show Evidence")
        self.evidence_btn.setIcon(theme.icon("chevron-down" if on else "chevron-right", C["text"], C["text"]))
        self.body.setVisible(not on)
        self.brief.setVisible(on)
        self.lay.setContentsMargins(*(self.BRIEF if on else self.FULL))
        self.evidence_toggled.emit(on)

    def show_answer(self, o: SearchOutcome, w: Words, relink: str | None, source: str = "") -> None:
        col = TONE[w.tone.value]
        q = QColor(col)
        self.badge.setText(w.badge)
        self.badge.setStyleSheet(
            f"color: {col}; background: rgba({q.red()},{q.green()},{q.blue()},38);"
            f"border: 1px solid rgba({q.red()},{q.green()},{q.blue()},110);"
        )
        self.head.setText(w.headline)
        self.head.setStyleSheet(f"color: {col if o.answer in (Answer.EXACT, Answer.MATCH) else C['text']};")
        self.brief.setText(f"{w.headline}   ·   {w.sure}" if w.sure else w.headline)
        self.brief.setToolTip(w.line)
        self.line.setText(breaks_at_separators(w.line))
        self.source.setText(source)
        self.source.setVisible(bool(source))
        self.sure.setText(breaks_at_separators(w.sure))
        self.how.setText(breaks_at_separators(w.how))
        while self.searched.count():
            item = self.searched.takeAt(0)
            if item.widget():
                item.widget().hide()  # gone now: it is deleted only when the event loop next turns
                item.widget().deleteLater()
        n = len(o.tried)
        self.searched.addWidget(label(f"{n} {'job' if n == 1 else 'jobs'} on this computer", "value"))
        for t in o.tried:
            row = label(f"{t.job}   ·   {tried_text(t)}", "hint")
            if t.manifest == o.manifest:
                row.setStyleSheet(f"color: {C['text']};")
            self.searched.addWidget(row)
        self.phone.setVisible(w.phone)
        self.evidence_btn.setChecked(False)
        self.evidence_btn.setVisible(o.trace is not None)
        self.relink_btn.setVisible(relink is not None)
        self.relink_btn.setToolTip(f"Find the original film of job {relink}" if relink else "")


class FactsBox(QFrame):
    """The check's own facts: error chance and its record; under Details, how clearly the mark is
    there and what was read."""

    def __init__(self):
        super().__init__()
        self.setObjectName("EvidenceBox")
        g = QGridLayout(self)
        g.setContentsMargins(12, 8, 12, 10)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(6)
        g.setColumnMinimumWidth(0, 104)
        g.setColumnStretch(1, 1)
        g.addWidget(label("FACTS", name="PanelTitle"), 0, 0, 1, 2)
        self.vals: dict[str, QLabel] = {}
        for i, k in enumerate(
            (
                "Error chance",
                "File",
                "Mark presence",
                "Hidden bits read",
                "Lined up",
                "Sound",
                "Check recorded",
            ),
            1,
        ):
            kl = label(k, "key")
            g.addWidget(kl, i, 0, Qt.AlignmentFlag.AlignTop)
            if k == "Mark presence":
                row = QVBoxLayout()
                row.setSpacing(3)
                self.meter = Meter()
                v = label("", "value")
                row.addWidget(v)
                row.addWidget(self.meter)
                g.addLayout(row, i, 1)
            else:
                v = label("", "value", wrap=True)
                g.addWidget(v, i, 1)
            self.vals[k] = v
            self.vals[k + ":key"] = kl
        g.setRowStretch(8, 1)
        self._rows: dict[str, str | None] = {}
        self.details = False

    def set_details(self, on: bool) -> None:
        self.details = on
        self._show_rows()

    def _show_rows(self) -> None:
        for k, v in self._rows.items():
            shown = v is not None and (self.details or k not in DETAIL_ROWS)
            self.vals[k].setVisible(shown)
            self.vals[k + ":key"].setVisible(shown)
            if k == "Mark presence":
                self.meter.setVisible(shown)
            if v is not None:
                self.vals[k].setText(v)

    def show_outcome(self, o: TraceOutcome, log_name: str) -> None:
        exact = o.verdict is Verdict.EXACT
        rows = {
            "Error chance": (
                f"Set to {engine.epsilon_words(o.epsilon)} for this file{shared_text(o.tests)}: someone is "
                "named only if a person who never had their copy would score as high at most this often. "
                "How sure gives this answer's own figure."
                if o.verdict is Verdict.MATCH
                else None
            ),
            "File": "SHA-256 identical to the issued copy" if exact else None,
            "Mark presence": None if exact else f"{o.presence:.1f}   (found above {PRESENCE_FOUND:.0f})",
            "Hidden bits read": None if exact else f"{o.usable_bits:,} of {o.total_bits:,}",
            "Lined up": None if exact else f"{o.mapped_frames:,} frames, at {o.speed:.3f}× speed",
            "Sound": sound_detail(o),  # only for a job whose sound was marked
            "Check recorded": (
                f"No. {o.checks_recorded} in this job's log"
                if o.checks_recorded
                else "Not recorded: see the message above the answer"
            )
            + (f". {earlier_text(o)}" if earlier_text(o) else ""),
        }
        self.meter.set_value(o.presence)
        self.vals["Check recorded"].setToolTip(log_name)
        self._rows = rows
        self._show_rows()


def well(title: QWidget, body: QWidget, extra: QWidget | None = None) -> QFrame:
    """A dark well with a title row, as each part of the result sits in."""
    f = QFrame()
    f.setObjectName("EvidenceBox")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(0, 8, 0, 8)
    lay.setSpacing(6)
    head = QHBoxLayout()
    head.setContentsMargins(12, 0, 10, 0)
    head.addWidget(title, 1)
    if extra is not None:
        head.addWidget(extra)
    lay.addLayout(head)
    lay.addWidget(body)
    return f


class TracePage(QWidget):
    entry_changed = Signal(object)  # LibraryEntry added or relinked
    busy_changed = Signal(bool)

    def __init__(self, store: Store, library: Library):
        super().__init__()
        self.store = store
        self.library = library
        self.files: list[Suspect] = []  # the files to trace, in the order they are traced
        self.shown: Suspect | None = None  # the one in view
        self.fetch: Callable[..., None] | None = None  # brings a reference that is online (Online.fetch)
        self._running: Suspect | None = None
        self._picked = False  # a file was picked in the list: the view no longer follows the search
        self._stopping = False  # a stop was asked for: no file is started after the one going on
        self.first: Path | None = None  # a job to try first (Jobs page, Trace a File)
        self._evidence_for: SearchOutcome | None = None
        self._reference: contextlib.ExitStack | None = None  # a saved reference opened for the pictures
        self._opening: dict | None = None  # a saved reference being opened for them, on a worker thread
        self._evidence_trouble = ""  # why the pictures could not be made, the last time they were asked for
        self.driver = RunDriver(self)
        self.driver.changed.connect(self._on_run)
        self.watch = FolderWatch(store, self)
        self.watch.ready.connect(self._watched_landed)
        self.watch.changed.connect(self._show_watch)
        self.notify = self._desktop_notice  # (title, text): a watched file names someone
        self._tray: QSystemTrayIcon | None = None
        self.link_refuse_local = True  # a link is never redirected to this computer or the local network
        self._fetch: tuple[threading.Event, queue.Queue, str] | None = None
        self.fetch_timer = QTimer(self)
        self.fetch_timer.setInterval(100)
        self.fetch_timer.timeout.connect(self._fetch_poll)
        shutil.rmtree(
            self.links_dir, ignore_errors=True
        )  # files fetched last time: their answers are gone too
        self._build()
        self.set_library(library)
        self.watch.resume()
        self._show_watch()
        self._show_state()

    # ---------- layout ----------

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.drop = DropZone(
            "Drop a video to trace",
            "One file or several. SELAMARK searches every job on this computer; or click to browse",
            "search-file",
        )
        self.drop.dropped_all.connect(self.load_suspects)
        self.drop.browse.connect(self.browse_suspect)
        # A watched folder: each new video in it is traced by itself.
        self.watch_btn = tool_button(
            "Watch a Folder…",
            "folder",
            "Trace each new video that lands in a folder by itself, while SELAMARK is open",
            "flat",
            self.choose_watch_folder,
        )
        self.watch_label = ElidedLabel("", "hint")
        self.watch_there_btn = tool_button(
            "Trace What Is There",
            None,
            "Trace the videos that were in the folder before it was watched",
            "flat",
            self.trace_what_is_there,
        )
        self.watch_stop_btn = tool_button(
            "", "close", "Stop watching this folder", "flat", self.stop_watching
        )
        watch_row = QWidget()
        wr = QHBoxLayout(watch_row)
        wr.setContentsMargins(0, 0, 0, 0)
        wr.setSpacing(4)
        wr.addWidget(self.watch_btn, 0, Qt.AlignmentFlag.AlignLeft)
        wr.addWidget(self.watch_label, 1)
        wr.addWidget(self.watch_there_btn)
        wr.addWidget(self.watch_stop_btn)
        # A direct link to a video file: fetched, then traced.
        self.link_field = QLineEdit()
        self.link_field.setPlaceholderText("Or paste a link to a video file")
        self.link_field.setToolTip(
            "A direct link (http or https) to a video file: SELAMARK downloads it, then traces "
            "it. Not a page on a video site. Fetching a link shows this computer's address to "
            "that site."
        )
        self.link_field.returnPressed.connect(self.fetch_link)
        self.link_field.setFocusPolicy(
            Qt.FocusPolicy.ClickFocus
        )  # the page's keys (R, [ and ]) stay the page's
        self.fetch_btn = tool_button(
            "Fetch", "link", "Download the file at this link, then trace it", "flat", self.fetch_link
        )
        link_row = QWidget()
        lr = QHBoxLayout(link_row)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.setSpacing(4)
        lr.addWidget(self.link_field, 1)
        lr.addWidget(self.fetch_btn)
        self.fetch_words = ElidedLabel("", "hint")
        self.fetch_bar = QProgressBar()
        self.fetch_bar.setTextVisible(False)
        self.fetch_bar.setFixedHeight(6)
        self.fetch_cancel_btn = tool_button(
            "Cancel", None, "Stop the download: nothing of it is kept", "flat", self.cancel_fetch
        )
        self.fetch_row = QWidget()
        fl = QGridLayout(self.fetch_row)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setHorizontalSpacing(4)
        fl.setVerticalSpacing(2)
        fl.addWidget(self.fetch_words, 0, 0)
        fl.addWidget(self.fetch_cancel_btn, 0, 1)
        fl.addWidget(self.fetch_bar, 1, 0, 1, 2)
        fl.setColumnStretch(0, 1)
        self.fetch_row.hide()
        self.files_view = QListWidget()  # several files: each with what its search found
        self.files_view.setObjectName("SuspectList")
        self.files_view.setItemDelegate(SuspectDelegate(self.files_view))
        self.files_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files_view.currentRowChanged.connect(self._pick)
        self.files_view.hide()
        self.suspect_facts = FactsGrid(["File", "Picture", "Duration", "Size"], paths=("File",))
        self.suspect_msg = InlineMessage()
        self.jobs_note = label("", "hint", wrap=True)
        self.first_row = QWidget()
        fr = QHBoxLayout(self.first_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.setSpacing(4)
        self.first_label = ElidedLabel("", "hint")
        fr.addWidget(self.first_label, 1)
        fr.addWidget(
            tool_button(
                "", "close", "Search every job in the usual order", "flat", lambda: self.select_job(None)
            )
        )
        s_body = QWidget()
        sb = QVBoxLayout(s_body)
        sb.setContentsMargins(10, 10, 10, 8)
        sb.setSpacing(8)
        sb.addWidget(self.drop)
        sb.addWidget(watch_row)
        sb.addWidget(link_row)
        sb.addWidget(self.fetch_row)
        sb.addWidget(self.suspect_msg)
        sb.addWidget(self.files_view)
        sb.addWidget(self.suspect_facts)
        sb.addWidget(self.jobs_note)
        sb.addWidget(self.first_row)
        self.suspect_facts.set({})
        suspect_panel = Panel("Suspect File", s_body)

        self.epsilon = eat_wheel(QComboBox())
        for e in EPSILONS:
            self.epsilon.addItem(engine.epsilon_words(e), e)
        self.epsilon.setCurrentIndex(EPSILONS.index(1e-6))
        self.fps = eat_wheel(QSpinBox())
        self.fps.setRange(2, 24)
        self.fps.setValue(6)
        self.fps.setToolTip("Frames read per second of the mark. More is slower and a little stronger.")
        self.force = QCheckBox("Use originals that differ")
        self.force.setToolTip(
            "Read the mark even when a job's original is not the very file its copies were made "
            "from (a re-saved original)."
        )
        self.settings_body = form(
            [
                ("Error chance", self.epsilon),
                label(
                    "The most it may be that anyone named did not leak, for this file. 1 in a million is the "
                    "standard; lower is stricter. It is shared over every job the file could be.",
                    "hint",
                    wrap=True,
                ),
                ("Frames read", self.fps),
                self.force,
                label(
                    "Only for an original re-saved since its copies were made; the evidence may be weaker.",
                    "hint",
                    wrap=True,
                ),
            ],
            label_w=84,
        )
        self.advanced = Section("Advanced", self.settings_body, False)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        ll.addWidget(suspect_panel, 0)
        ll.addWidget(self.advanced, 0)
        ll.addStretch(1)
        left.setMinimumWidth(280)

        # centre
        self.empty = EmptyState(
            "page-trace",
            "Find whose copy a file is",
            "Drop the file on the left. SELAMARK checks it against every job on this\n"
            "computer: an exact copy first, then the same film, then the hidden mark.",
        )
        self.steps = StepsView()
        self.card = AnswerCard()
        self.card.evidence_toggled.connect(self._evidence_toggled)
        self.card.relink_btn.clicked.connect(lambda: self.relink())
        self.result_msg = InlineMessage()
        self.pair = PairViewer()
        self.pair.setMinimumHeight(230)
        self.timeline = EvidenceTimeline()
        self.timeline_title = label("", name="PanelTitle")
        self.coverage = label("", "hint")
        tl_body = QWidget()
        tb = QVBoxLayout(tl_body)
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(4)
        tb.addWidget(self.timeline)
        tb.addWidget(self.coverage)
        self.coverage.setContentsMargins(12, 0, 12, 0)
        self.legend = Legend()
        self.timeline_box = well(self.timeline_title, tl_body, self.legend)
        # The hidden code itself: the bits the shown copy was given, beside the bits read from the file.
        self.code = CodeStrip()
        self.code_title = label("", name="PanelTitle")
        self.code_words = label("", "hint", wrap=True)
        self.code_words.setContentsMargins(12, 0, 12, 0)
        code_body = QWidget()
        kb = QVBoxLayout(code_body)
        kb.setContentsMargins(0, 0, 0, 0)
        kb.setSpacing(4)
        kb.addWidget(self.code)
        kb.addWidget(self.code_words)
        self.code_legend = CodeLegend()
        self.code_box = well(self.code_title, code_body, self.code_legend)
        self.code_box.hide()  # shown with the mark: Reveal Hidden Mark opens both
        self.chart = StandingsChart()
        self.chart.picked.connect(self._show_recipient)
        self.facts = FactsBox()
        self.pair.moved.connect(lambda m: self.timeline.set_playhead(m.original))
        self.pair.moved.connect(lambda m: self.code.set_playhead(m.original))
        self.timeline.seeked.connect(self.pair.show_original)
        self.code.seeked.connect(self.pair.show_original)
        self.pair.reveal_btn.toggled.connect(
            lambda on: self.code_box.setVisible(on and self.code.data is not None)
        )
        self._shown_id: str | None = None
        self._code_named = False  # the code strip shows a copy the trace named
        self.scores = ScoresModel()
        self.table = QTableView()
        self.table.setModel(self.scores)
        self.table.setItemDelegateForColumn(2, EvidenceDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(26)
        h = table_header(self.table)
        for col, w in ((0, 52), (2, 200), (3, 60), (4, 90), (5, 140), (6, 100)):
            h.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(col, w)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.ranked_title = label("EVERY RECIPIENT AGAINST THE BAR FOR NAMING", name="PanelTitle")
        self.details = QToolButton()
        self.details.setProperty("kind", "flat")
        self.details.setText("Details")
        self.details.setCheckable(True)
        self.details.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details.setIconSize(QSize(12, 12))
        self.details.setCursor(Qt.CursorShape.PointingHandCursor)
        self.details.setToolTip(
            "The detector's own numbers: z score, share of hidden bits that agree, mark "
            "presence, bits read and how the file lined up"
        )
        self.details.toggled.connect(self._show_details)
        chart_body = QWidget()
        cbl = QVBoxLayout(chart_body)
        cbl.setContentsMargins(4, 0, 10, 0)
        cbl.setSpacing(8)
        cbl.addWidget(self.chart)
        cbl.addWidget(self.table)
        ranked_row = QWidget()
        rr = QHBoxLayout(ranked_row)
        rr.setContentsMargins(0, 0, 0, 0)
        rr.setSpacing(10)
        rr.addWidget(well(self.ranked_title, chart_body, self.details), 3)
        rr.addWidget(self.facts, 2)
        self.evidence = QWidget()
        evl = QVBoxLayout(self.evidence)
        evl.setContentsMargins(0, 0, 0, 0)
        evl.setSpacing(10)
        evl.addWidget(self.pair, 1)
        evl.addWidget(self.code_box)
        evl.addWidget(self.timeline_box)
        evl.addWidget(ranked_row)
        self._show_details(False)
        self.log = QPlainTextEdit()
        self.log.setObjectName("LogView")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setFixedHeight(120)
        self.log_section = Section("Engine log", self.log, False)

        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(12, 12, 12, 12)
        cl.setSpacing(10)
        cl.addWidget(self.empty, 1)
        cl.addWidget(self.steps)
        cl.addWidget(self.result_msg)
        cl.addWidget(self.card)
        cl.addWidget(self.evidence, 1)
        cl.addStretch(0)
        centre_body = QWidget()
        cb = QVBoxLayout(centre_body)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(0)
        self.scroll = scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        cb.addWidget(scroll, 1)
        cb.addWidget(self.log_section)
        centre = Panel("Result", centre_body)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(left)
        self.split.addWidget(centre)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([320, 1280])
        root.addWidget(self.split, 1)

        self.trace_btn = button("Trace", "primary", "page-trace", self.trace, C["on_accent"])
        self.trace_btn.setToolTip(f"Search every job for the suspect file again ({shortcut('Ctrl+T')})")
        self.cancel_btn = button("Cancel", "danger", None, self.cancel)
        self.pdf_btn = button("Export PDF Report", None, "pdf", self.export_pdf)
        self.bar = ActionBar(self.trace_btn, self.cancel_btn, [self.pdf_btn])
        root.addWidget(self.bar)

    # ---------- jobs ----------

    @property
    def opening_reference(self) -> bool:
        return self._opening is not None

    def jobs(self):
        return known_jobs(self.library, self.store.prefs().keys_dir)

    def set_library(self, lib: Library) -> None:
        self.library = lib
        self.refresh()

    def select_job(self, manifest: Path | None) -> None:
        """Try this job first (the Jobs page's Trace a File); every other job is still searched."""
        self.first = manifest
        self.refresh()

    def refresh(self) -> None:
        """Re-read what may have changed on disk: the jobs this computer knows."""
        n = len(self.jobs())
        self.jobs_note.setText(
            f"Searches the {n} {'job' if n == 1 else 'jobs'} on this computer."
            if n
            else "No jobs on this computer yet: make copies on the Mark page first, or add a job's "
            "manifest on the Jobs page."
        )
        name = self._job_name(self.first) if self.first else ""
        self.first_label.setText(f"Starting with job {name}" if name else "")
        self.first_row.setVisible(bool(name))

    def _job_name(self, manifest: Path) -> str:
        e = self.library.find(manifest)
        if e:
            return e.job
        return manifest.name.replace(".manifest.json", "") if manifest.exists() else ""

    def _entry(self, manifest: Path) -> LibraryEntry | None:
        try:
            return self.library.find(manifest) or engine.entry_from_manifest(manifest, None)
        except Exception:
            return None

    def relink(self, path: Path | None = None, manifest: Path | None = None) -> None:
        """Find a job's original film, then search again. The job is the one the answer needs; every
        other job made from the same film whose original could not be used follows it."""
        if self.driver.busy:  # the search to run again cannot start: say so, change nothing
            self.result_msg.show_message(
                "Another file is being traced. Relink the original when the search has "
                "finished, or cancel it first.",
                "info",
            )
            return
        manifest = manifest or self._needs_original()
        entry = self._entry(manifest) if manifest else None
        if entry is None:
            return
        if path is None:
            got, _ = QFileDialog.getOpenFileName(
                self,
                f"Find the original film of {entry.job}",
                self.store.last_folder("original"),
                VIDEO_FILTER,
            )
            if not got:
                return
            path = Path(got)
        self.store.save_last_folder("original", path)
        tried = self.outcome.tried if self.outcome is not None else ()
        for e in relink_plan(self.library, self.jobs(), tried, manifest, path):
            self.entry_changed.emit(e)
        self.result_msg.clear()
        self.trace()

    def _needs_original(self) -> Path | None:
        """The job whose original the last answer needs, if any."""
        o = self.outcome
        if o is None:
            return None
        if o.answer is Answer.NEEDS_ORIGINAL:
            return o.manifest
        if o.answer in (
            Answer.NOT_OURS,
            Answer.UNMARKED,
            Answer.OTHER_FILM,
            Answer.DAMAGED,
            Answer.INCOMPLETE,
        ):
            return next((t.manifest for t in o.tried if original_gap(t)), None)
        return None

    # ---------- the suspect ----------

    @property
    def suspect(self) -> ClipFacts | None:
        """The file in view."""
        return self.shown.facts if self.shown is not None else None

    def browse_suspect(self) -> None:
        got, _ = QFileDialog.getOpenFileNames(
            self, "Open the suspect file, or several", self.store.last_folder("suspect"), VIDEO_FILTER
        )
        if got:
            self.load_suspects([Path(g) for g in got])

    def load_suspect(self, path: Path) -> bool:
        """Show the file and search for it at once."""
        return self.load_suspects([path])

    def load_suspects(self, paths: list[Path]) -> bool:
        """Show these files in place of the ones that were here, and search for each at once, one
        after another. A file that cannot be opened is named and left out."""
        if self.driver.busy:
            return False
        files = self._open(paths)
        if not files:
            return False
        self.store.save_last_folder("suspect", files[0].facts.path)
        self.files, self.shown, self._picked = [], files[0], False
        with QSignalBlocker(self.files_view):
            self.files_view.clear()
        self._list(files)
        with QSignalBlocker(self.files_view):
            self.files_view.setCurrentRow(0)
        self._show_file()
        self.driver.edited()
        self.trace()
        self._show_state()
        return True

    def _watched_landed(self, paths: list[Path]) -> None:
        """Videos from the watched folder join the list. One that cannot be opened is dealt with here
        and now (it is named and left out); the others when their trace ends."""
        self.add_suspects(paths, watched=True)
        listed = {f.facts.path for f in self.files if f.watched}
        for p in paths:
            if Path(p) not in listed:
                self.watch.done(Path(p))

    def add_suspects(self, paths: list[Path], link: str | None = None, watched: bool = False) -> bool:
        """Trace these files after the ones here (a video that landed in the watched folder, a link
        fetched): they join the list and are traced in turn, at once when nothing else is."""
        files = self._open(paths)
        for f in files:
            f.link, f.watched = link, watched
        if not files:
            return False
        first = not self.files
        self._list(files)
        if first:
            self.shown = files[0]
            with QSignalBlocker(self.files_view):
                self.files_view.setCurrentRow(0)
            self._show_file()
        if not self.driver.busy:
            if not self.jobs():
                self.result_msg.show_message(
                    "There are no jobs on this computer to search yet. Make copies on the "
                    "Mark page first, or add a job's manifest on the Jobs page.",
                    "info",
                )
            else:
                self._stopping = False
                self._next()
        self._show_state()
        return True

    def _open(self, paths: list[Path]) -> list[Suspect]:
        """The files that can be opened; the others are named, and left out."""
        self.suspect_msg.clear()
        files, bad = [], []
        for path in dict.fromkeys(Path(p) for p in paths):
            try:
                files.append(Suspect(engine.clip_facts(path)))
            except Exception as e:
                bad.append((path.name, engine.explain(e).message))
        if bad:
            self.suspect_msg.show_message(
                bad[0][1]
                if len(paths) == 1
                else f"Left out, as {'it' if len(bad) == 1 else 'they'} could not be opened: "
                f"{and_text([name for name, _ in bad])}. {bad[0][1]}"
            )
        return files

    def _list(self, files: list[Suspect]) -> None:
        """Put these files at the end of the list."""
        with QSignalBlocker(self.files_view):
            for f in files:
                self.files.append(f)
                item = QListWidgetItem(f.facts.path.name)
                item.setToolTip(
                    str(f.facts.path)
                    + ("\nFrom the watched folder" if f.watched else "")
                    + (f"\nFetched from {f.link}" if f.link else "")
                )
                self.files_view.addItem(item)
                self._say(f)
        n = len(self.files)
        self.files_view.setFixedHeight(min(6, n) * SuspectDelegate.ROW + 4)
        self.files_view.setVisible(n > 1 or any(f.watched for f in self.files))
        if n > 1:
            self.drop.set_text(f"{n} files", "Drop other files to trace them instead")
        else:
            self.drop.set_text(self.files[0].facts.path.name, "Drop another file to trace it instead")

    def _show_file(self) -> None:
        f = self.suspect
        self.suspect_facts.set(
            {
                "File": f.path.name,
                "Picture": f"{f.width} × {f.height}",
                "Duration": clock_text(f.duration),
                "Size": size_text(f.size_bytes),
            }
            if f
            else {}
        )

    def _say(self, f: Suspect) -> None:
        """The list's line for this file: what its search found, or where it stands."""
        item = self.files_view.item(self.files.index(f))
        said, tone = file_words(f, f is self._running)
        item.setData(SAID, said)
        item.setData(SAID_TONE, tone)

    def _pick(self, row: int) -> None:
        """A file picked in the list comes into view, with its own answer. One that still waits has
        nothing to show: the view stays where it was."""
        f = self.files[row] if 0 <= row < len(self.files) else None
        if f is None or f is self.shown:
            return
        if f.run is None and f is not self._running:
            with QSignalBlocker(self.files_view):
                self.files_view.setCurrentRow(self.files.index(self.shown))
            return
        self._picked = True
        self._view(f)
        self._show_state()

    def _view(self, f: Suspect) -> None:
        """Put this file in view: its facts, and what its search came to if it has ended."""
        self.shown = f
        with QSignalBlocker(self.files_view):
            self.files_view.setCurrentRow(self.files.index(f))
        self._show_file()
        self.result_msg.clear()
        self.card.evidence_btn.setChecked(False)
        if f.run is not None:
            self._show_ended(f.run)

    # ---------- the search ----------

    def trace(self) -> bool:
        """Search for every file here, one after another, from the first."""
        if self.driver.busy:
            return False
        self.result_msg.clear()
        if not self.files:
            self.result_msg.show_message(
                "Choose the suspect file first: drop it on the left or click to browse."
            )
            return False
        if not self.jobs():
            self.result_msg.show_message(
                "There are no jobs on this computer to search yet. Make copies on the Mark "
                "page first, or add a job's manifest on the Jobs page.",
                "info",
            )
            return False
        for f in self.files:
            f.request, f.run = None, None
            self._say(f)
        self._picked = self._stopping = False
        self.driver.edited()  # the search that ended last no longer stands for any file here
        if self._next():
            return True
        self._show_state()  # no engine could be started for any of them: each says so
        return False

    def _next(self) -> bool:
        """Start the search of the first file that still waits. False when none does, or none could
        be started: an engine that cannot be started is that file's failure, and does not hold the
        files after it."""
        while (f := next((f for f in self.files if f.run is None), None)) is not None:
            f.request = SearchRequest(
                f.facts.path,
                self.jobs(),
                self.store.data_dir / "cache",
                self.first,
                float(self.epsilon.currentData()),
                self.fps.value(),
                self.force.isChecked(),
                self.fetch,
            )
            self._running = f
            self._say(f)
            if not self._picked:  # the view follows the search until a file is picked
                self._view(f)
            self.log.clear()
            try:
                self.driver.start(EngineProcess(run_search, f.request))
                return True
            except IllegalTransition:  # a search is still going on: a fault of this page, not of the file
                self._running = None
                self._say(f)
                raise
            except Exception as e:
                self._running = None
                f.run = Run(Phase.FAILED, problem=engine.explain(e))
                self._say(f)
                if f is self.shown:
                    self._show_ended(f.run)
        return False

    def cancel(self) -> None:
        self.driver.cancel()

    @property
    def run(self) -> Run:
        """The search of the file in view: the one that ended for it, or the one going on."""
        f = self.shown
        return f.run if f is not None and f.run is not None else self.driver.run

    @property
    def outcome(self) -> SearchOutcome | None:
        return self.run.outcome

    @property
    def result(self) -> report.Report | None:
        """The finished search of the file in view, with the job it answers from."""
        run = self.run
        if run.phase is not Phase.DONE or self.shown is None:
            return None
        o = run.outcome
        return report.Report(o, self._entry(o.manifest) if o.manifest else None, self.shown.facts)

    def _on_run(self, run: Run, ev) -> None:
        if run.phase is Phase.CANCELLING:  # Cancel, or Stop and Quit: asked of the driver itself
            self._stopping = True
        if isinstance(ev, Logged):
            self.log.appendPlainText(ev.text)
        elif isinstance(ev, (Finished, Failed, CancelledEv)):
            f, self._running = self._running, None
            if f is not None:
                f.run = run
                self._say(f)
                if f.watched and not isinstance(ev, CancelledEv):
                    # Written down as traced only with an answer or a failure of its own. One stopped
                    # (Cancel, or Stop and Quit) is traced when SELAMARK next starts.
                    self.watch.done(f.facts.path)
                elif f.watched:
                    self.watch.release(f.facts.path)
                if (
                    f.watched
                    and run.phase is Phase.DONE
                    and run.outcome is not None
                    and run.outcome.answer in (Answer.EXACT, Answer.MATCH)
                ):
                    self.notify(
                        "SELAMARK: a watched file names someone",
                        f"{f.facts.path.name} names someone. The answer is on the Trace page.",
                    )
            # Nothing is started after a stop was asked for, also when the search going on was past
            # stopping and still finished with its answer.
            if self._stopping or isinstance(ev, CancelledEv):
                self._stopping = False
                for g in self.files:
                    if g.run is None:
                        g.run = Run(Phase.CANCELLED)
                        self._say(g)
                        if g.watched:
                            self.watch.release(g.facts.path)
            if f is None or f is self.shown:
                self._show_ended(run)
            if self._next():  # its start shows the state and says the page is busy
                return
        self._show_state()
        self.busy_changed.emit(self.driver.busy)

    def _show_ended(self, run: Run) -> None:
        """What a search that ended came to, for the file in view: its answer, or why there is none."""
        if run.phase is Phase.DONE and run.outcome is not None:
            self._show_answer(run.outcome)
        elif run.phase is Phase.FAILED and run.problem is not None:
            self.result_msg.show_message(run.problem.message)
        elif run.phase is Phase.CANCELLED:
            self.result_msg.show_message("Trace cancelled.", "info")

    def _show_answer(self, o: SearchOutcome) -> None:
        job = self._entry(o.manifest) if o.manifest else None
        relink = self._needs_original()
        f = self.shown
        source = (
            f"Fetched from {f.link}"
            if f is not None and f.link
            else f"Landed in the watched folder {f.facts.path.parent}"
            if f is not None and f.watched
            else ""
        )
        self.card.show_answer(
            o, words(o, job, copy_files(o)), self._job_name(relink) if relink else None, source
        )
        self.pair.reveal_btn.setChecked(False)
        if o.warnings:
            self.result_msg.show_message(" ".join(o.warnings), "warning")
        if o.trace is not None:
            self.facts.show_outcome(o.trace, checks_log(o.manifest).name)
            self.scores.set_outcome(o.trace)

    def _evidence_toggled(self, on: bool) -> None:
        if on:
            self._prepare_evidence()
        else:
            self._put_away()
        self._show_state()

    def left(self) -> None:
        """Another page is shown: the evidence is off the screen, so it is hidden, and a saved
        reference opened for its pictures is removed (`_put_away`). Show Evidence opens it again."""
        if self.card.evidence_btn.isChecked():
            self.card.evidence_btn.setChecked(False)

    def _put_away(self) -> None:
        """The answer's pictures are off the screen. If they were drawn from the job's saved reference,
        the film lies unencrypted in a private temporary folder for them: it is removed now, not when
        another answer comes or the app closes. Shown again, the pictures open it again. One still being
        opened is given up, and removed as soon as it is open."""
        if self._opening is not None:
            self._opening["give_up"] = True
        if self._reference is None:
            return
        self.pair.set_trace(None, None, 1.0, ("", ""))
        self.timeline.set_data(None)
        self.code.set_data(None)
        self._evidence_for = None
        self._close_reference()

    def _prepare_evidence(self) -> bool:
        """The pictures of the answering job's check: frames, timeline and chart, made once. False when
        they can't be made: the page says why (`_evidence_trouble`), and they are tried again next time."""
        o = self.outcome
        if o is None or o.trace is None or o.trace.evidence is None:
            return False
        if self._evidence_for is o:
            return True
        if self._opening is not None:  # the saved reference is being opened for them already
            return False
        self._evidence_trouble = ""
        t, ev = o.trace, o.trace.evidence
        entry = self._entry(o.manifest)
        suspect = self.shown.facts
        reference = t.used_reference and not ev.exact
        try:  # the key file may have been removed or damaged since the trace
            original = entry.original_path if entry else engine.manifest_original(o.manifest)
            size, pre = engine.manifest_picture(o.manifest)
            saved = Manifest.load(o.manifest).reference if reference else None
        except Exception as e:
            return self._no_pictures(self._key_file_words(o.manifest, e))
        self._close_reference()
        if reference:  # the trace read the job's saved reference: its pictures are that, opened while shown
            if saved is None:
                return self._no_pictures("this job's key file no longer names a saved reference.")
            path = self._open_reference(o)
            if path is None:
                return False
            size, pre, original = (saved["width"], saved["height"]), None, path
        self.pair.set_trace(
            TraceSource(
                o.manifest,
                suspect.path,
                original,
                Fraction(ev.fps),
                suspect.fps,
                (suspect.width, suspect.height),
                size,
                pre,
                reference,
            ),
            ev,
            t.speed,
            (suspect.path.name, original.name),
        )
        first = t.rows[0].id if t.rows and t.rows[0].id in ev.agreement else None
        self.chart.set_rows(
            standings(t, entry.recipients if entry else ()),
            None if ev.exact else odds_bar(t),
            set(ev.agreement),
            first,
        )
        self.ranked_title.setText(
            "WHICH ISSUED COPY THIS FILE IS" if ev.exact else "EVERY RECIPIENT AGAINST THE BAR FOR NAMING"
        )
        self.legend.setVisible(not ev.exact)
        self._show_recipient(first)
        self._evidence_for = o
        return True

    def _no_pictures(self, why: str) -> bool:
        self._evidence_trouble = why
        self.result_msg.show_message(f"The pictures can't be shown: {why}")
        return False

    @staticmethod
    def _key_file_words(manifest: Path, e: BaseException) -> str:
        if isinstance(e, FileNotFoundError):
            return (
                f"this job's key file is not at {manifest}. Plug in the drive that holds it, or put it "
                "back from your backup of the keys folder."
            )
        return engine.explain(e).message

    def _open_reference(self, o: SearchOutcome) -> Path | None:
        """Decrypt the job's saved reference for the pictures: seconds for a long film, so on a worker
        thread, while the window keeps running and says so. The reference, or None: it could not be opened
        (said on the page), or it was given up meanwhile (the evidence hidden, the page left, another
        answer, the app closing), and is then removed as soon as it is open."""
        lock = threading.Lock()
        job: dict = {"done": False, "give_up": False, "abandoned": False}

        def work() -> None:
            stack = contextlib.ExitStack()
            try:
                path, error = stack.enter_context(opened(o.manifest)), None
            except BaseException as e:
                stack.close()
                stack, path, error = None, None, e
            with lock:
                job.update(done=True, stack=stack, path=path, error=error)
                if job["abandoned"] and stack is not None:
                    stack.close()

        note = "Opening the saved reference…"
        self.result_msg.show_message(note, "info")
        self.pdf_btn.setEnabled(False)
        self._opening = job
        # not a daemon: an app closed while it opens waits for it, and it removes what it opened
        threading.Thread(target=work, daemon=False, name="selamark-reference").start()
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: (job["done"] or job["give_up"]) and loop.quit())
        timer.start(25)
        loop.exec()
        timer.stop()
        self._opening = None
        if self.result_msg.text.text() == note:
            self.result_msg.clear()
        with lock:
            job["abandoned"] = not job["done"]
            given_up = job["give_up"] or self.outcome is not o
            stack = job.get("stack")
        if job["abandoned"]:
            return None
        if given_up:
            if stack is not None:
                stack.close()
            return None
        if job["error"] is not None:
            self._no_pictures(engine.explain(job["error"]).message)
            return None
        self._reference = stack
        return job["path"]

    def _show_recipient(self, rid: str | None) -> None:
        """The timeline shows how each block of the film agrees with this recipient (the strongest at first)."""
        t = self.outcome.trace
        ev = t.evidence
        self._shown_id = rid
        who = next((r.name for r in t.rows if r.id == rid), t.accused[0] if t.accused else "")
        data = TimelineData(
            ev,
            float(Fraction(ev.fps)),
            ev.agreement.get(rid) if rid else None,
            who,
            self.shown.facts.path.name,
        )
        self.timeline.set_data(data)
        self.timeline.set_playhead(self.pair.moment.original)
        self.timeline_title.setText(
            "EVIDENCE ALONG THE FILM" + (f"  ·  AGREEMENT WITH {who.upper()}" if rid and not ev.exact else "")
        )
        self.coverage.setText(coverage_words(ev) + ("" if ev.exact else f" {block_words(data)}"))
        self._show_code(rid or (t.rows[0].id if ev.exact and t.rows else None), who)

    def _show_code(self, rid: str | None, who: str) -> None:
        """The hidden code of this recipient's copy beside what was read, and that copy's mark
        beside the suspect's when the mark is revealed. An exact copy shows the copy it is."""
        t = self.outcome.trace
        given = engine.recipient_code(self.outcome.manifest, rid) if rid else None
        self.code_box.setVisible(given is not None and self.pair.reveal_btn.isChecked())
        self.pair.show_copy_of(rid if given is not None else None, who)
        if given is None:
            self.code.set_data(None)
            self._code_named = False
            return
        d = code_data(t.evidence, given, who)
        self.code.set_data(d)
        self.code.set_playhead(self.pair.moment.original)
        self.code_legend.set_read(d.read is not None)
        self.code_title.setText(f"THE HIDDEN CODE  ·  COPY MADE FOR {who.upper()}")
        self._code_named = any(r.id == rid and (r.accused or r.exact) for r in t.rows)
        self.code_words.setText(
            code_words(
                d,
                [r.bit_agreement for r in t.rows if r.id != rid and not r.exact]
                if d.read is not None
                else [],
                self._code_named,
            )
        )

    def _show_state(self) -> None:
        queue = self.driver.run  # the search going on, whichever file it is for
        run = self.run  # the search of the file in view
        busy, live = queue.busy, run.busy  # live: the file in view is the one being traced
        done = run.phase is Phase.DONE and run.outcome is not None
        self.empty.setVisible(not live and not done)
        self.steps.setVisible(live)
        self.card.setVisible(done)
        shown = done and self.card.evidence_btn.isChecked() and self._evidence_for is run.outcome
        self.evidence.setVisible(shown)
        if not done and self._opening is not None:
            self._opening["give_up"] = True
        if not done and self._evidence_for is not None:
            self.pair.set_trace(None, None, 1.0, ("", ""))
            self.timeline.set_data(None)
            self.code.set_data(None)
            self._evidence_for = None
            self._close_reference()
        if shown:
            self.table.setFixedHeight(28 + 26 * min(12, len(self.scores.rows)) + 2)
        self.trace_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(queue.phase is Phase.RUNNING)
        self.pdf_btn.setEnabled(done)
        self.card.relink_btn.setEnabled(not busy)
        for w in (self.drop, self.settings_body):
            w.setEnabled(not busy)
        if live:
            self.steps.show_run(run)
        many = len(self.files) > 1
        if queue.phase is Phase.RUNNING:
            which = (
                f"File {self.files.index(self._running) + 1} of {len(self.files)}   ·   "
                if many and self._running is not None
                else ""
            )
            self.bar.show_progress(
                queue.done,
                f"{which}{queue.message or 'Starting the engine'}   ·   {queue.done:.0%}",
                duration_text(queue.seconds_left(time.monotonic())),
            )
        elif queue.phase is Phase.CANCELLING:
            self.bar.show_progress(queue.done, "Cancelling…")
        elif many and all(
            f.run is not None for f in self.files
        ):  # each was traced, failed or was not reached
            said, named = traced_words(self.files)
            self.bar.show_progress(1, said, "", "done" if named else "")
        elif done:  # green only when a person is named; a finished search that names nobody stays plain
            named = run.outcome.answer in (Answer.EXACT, Answer.MATCH)
            self.bar.show_progress(1, "Trace finished", "", "done" if named else "")
        elif run.phase is Phase.FAILED:
            self.bar.show_progress(run.done, "Trace stopped: see the message", "", "failed")
        elif run.phase is Phase.CANCELLED:
            self.bar.show_progress(0, "Cancelled")
        elif self.suspect:
            self.bar.show_progress(0, f"Ready to trace {self.suspect.path.name}")
        else:
            self.bar.show_progress(0, "Drop a suspect file to trace it")

    def _show_details(self, on: bool) -> None:
        self.details.setIcon(theme.icon("chevron-down" if on else "chevron-right", C["dim"], C["text"]))
        for col in DETAIL_COLUMNS:
            self.table.setColumnHidden(col, not on)
        self.table.setVisible(on)
        self.facts.set_details(on)

    def tick(self) -> None:
        if self.driver.run.phase is Phase.RUNNING:
            self._show_state()

    def export_pdf(self, path: Path | None = None) -> Path | None:
        r = self.result
        if r is None:
            return None
        if self._opening is not None:  # the saved reference is being opened: the button is back once it is
            return None
        interactive = path is None
        try:
            if interactive:  # no save dialog: it can fail to appear; write, then open it
                folder = path = reports_folder(self.store)
                folder.mkdir(parents=True, exist_ok=True)
                stem = f"{r.job.job if r.job else 'search'}_trace_{r.suspect.path.stem}"
                path, n = folder / f"{stem}.pdf", 2
                while path.exists():
                    path, n = folder / f"{stem}_{n}.pdf", n + 1
            pictures = self._pictures() if self._prepare_evidence() else None
            report.write_pdf(path, replace(r, pictures=pictures))
        except OSError as e:
            self.result_msg.show_message(
                f"Could not write the report to {path}: {e.strerror or e}. Choose a "
                "folder you can write to, such as Documents, and export again."
            )
            return None
        finally:
            if not self.card.evidence_btn.isChecked():  # opened for the report's pictures only
                self._put_away()
        self.store.save_last_folder("report", path)
        without = (
            f" It was written without its pictures: {self._evidence_trouble}"
            if pictures is None and self._evidence_trouble
            else ""
        )
        self.result_msg.show_message(
            f"Report saved: {path}.{without}",
            "warning" if without else "info",
            action=("Show in Folder", lambda: reveal(path)),
        )
        if interactive:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        return path

    def _pictures(self) -> report.Pictures:
        """The check on paper: the frames in view with the mark (none for an exact copy, which rests on
        its SHA-256 alone), the timeline and the chart."""
        exact = self.outcome.trace.verdict is Verdict.EXACT
        shown = self.pair.snapshot(mark=not exact)
        d = self.timeline.data
        rows, bar, at = self.chart.standings, self.chart.bar, self.pair.moment.original
        timeline = (
            picture(
                report.PAGE_W,
                TimelineLayout.height(d) + 4,
                lambda p, rect: paint_timeline(p, rect, d, PRINT, at),
            )
            if d
            else None
        )
        chart = (
            picture(
                report.PAGE_W,
                StandingsLayout.height(len(rows)),
                lambda p, rect: paint_standings(p, rect, rows, bar, PRINT, self._shown_id),
            )
            if rows
            else None
        )
        # On paper the shown copy's own mark and code stand beside the file's only when the trace named that copy.
        k, seg = (self.code.data, self.code.at) if self._code_named else (None, None)
        code = (
            picture(
                report.PAGE_W, CodeLayout.height(k) + 4, lambda p, rect: paint_code(p, rect, k, PRINT, seg)
            )
            if k is not None
            else None
        )
        marks = shown is not None and not exact
        return report.Pictures(
            shown.suspect if shown else None,
            shown.original if shown else None,
            self.pair.left_tc.text(),
            self.pair.right_tc.text(),
            reveal_picture(shown, self.pair.right.aspect) if marks else None,
            timeline,
            chart,
            d.who if d and d.track is not None else "",
            reveal_picture(shown, self.pair.right.aspect, given=True) if marks and k is not None else None,
            code,
            self.code_words.text() if k is not None else "",
            k.who if k is not None else "",
        )

    # ---------- the watched folder, and links ----------

    @property
    def links_dir(self) -> Path:
        """Where links are fetched to: the app's own cache, emptied when the app starts."""
        return self.store.data_dir / "cache" / "links"

    def choose_watch_folder(self) -> None:
        got = QFileDialog.getExistingDirectory(
            self, "Choose a folder to watch", self.store.last_folder("watch")
        )
        if got:
            self.watch_folder(Path(got))

    def watch_folder(self, folder: Path) -> None:
        """Watch this folder: each new video in it is traced by itself once it has stopped growing.
        What is in it now is traced only on Trace What Is There."""
        self.store.save_last_folder("watch", folder)
        self.watch.start(folder)

    def stop_watching(self) -> None:
        self.watch.stop()

    def trace_what_is_there(self) -> None:
        n, arriving = self.watch.there()
        if arriving and not n:
            self.suspect_msg.show_message(
                "The videos in the watched folder not traced yet are still arriving: each "
                "is traced once it has stopped growing.",
                "info",
            )
        elif not n:
            self.suspect_msg.show_message(
                "Every video in the watched folder has been traced already.", "info"
            )

    def _show_watch(self) -> None:
        folder = self.watch.folder
        on = folder is not None
        self.watch_btn.setVisible(not on)
        for w in (self.watch_label, self.watch_there_btn, self.watch_stop_btn):
            w.setVisible(on)
        if on:
            self.watch_label.setText(
                f"Watching {folder.name or folder}"
                + ("" if self.watch.reachable else " (cannot be reached now)")
            )
            self.watch_label.setToolTip(
                f"{folder}\nEach new video in this folder is traced by itself once it has "
                "stopped growing, while SELAMARK is open."
            )

    def _desktop_notice(self, title: str, text: str) -> None:
        """A notice from the system tray, where the system has one: no window opens, nothing takes
        the focus."""
        if not (QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages()):
            return
        if self._tray is None:
            self._tray = QSystemTrayIcon(theme.app_icon(), self)
            self._tray.setToolTip("SELAMARK")
        self._tray.show()
        self._tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 15_000)

    def fetch_link(self) -> None:
        """Download the video file at the link in the field into the app's cache, then trace it."""
        url = self.link_field.text().strip()
        if not url or self._fetch is not None:
            return
        self.suspect_msg.clear()
        try:
            fetch.checked_link(url)
        except fetch.FetchError as e:
            self.suspect_msg.show_message(str(e))
            return
        cancel, q, folder, refuse = threading.Event(), queue.Queue(), self.links_dir, self.link_refuse_local

        def work() -> None:
            try:
                q.put(
                    (
                        "done",
                        fetch.fetch(
                            url,
                            folder,
                            cancel=cancel,
                            refuse_local=refuse,
                            progress=lambda n, total: q.put(("progress", n, total)),
                        ),
                    )
                )
            except fetch.FetchCancelled:
                q.put(("cancelled",))
            except fetch.FetchError as e:
                q.put(("failed", str(e)))
            except Exception as e:
                q.put(("failed", f"The link could not be fetched: {e}"))

        self._fetch = (cancel, q, url)
        self.fetch_words.setText(f"Fetching {url}")
        self.fetch_words.setToolTip(url)
        self.fetch_bar.setRange(0, 0)
        self.fetch_row.show()
        self.fetch_btn.setEnabled(False)
        self.fetch_cancel_btn.setEnabled(True)
        self.link_field.setReadOnly(True)
        threading.Thread(target=work, daemon=True, name="fetch-link").start()
        self.fetch_timer.start()

    def cancel_fetch(self) -> None:
        if self._fetch is not None:
            self._fetch[0].set()
            self.fetch_words.setText("Cancelling…")
            self.fetch_cancel_btn.setEnabled(False)

    def _fetch_poll(self) -> None:
        if self._fetch is None:
            self.fetch_timer.stop()
            return
        cancel, q, url = self._fetch
        moved, end = None, None
        while True:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                break
            if ev[0] == "progress":
                moved = ev
            else:
                end = ev
        if moved is not None and not cancel.is_set():
            _, n, total = moved
            if total:
                self.fetch_bar.setRange(0, 1000)
                self.fetch_bar.setValue(round(1000 * n / total))
            self.fetch_words.setText(
                f"Fetching   ·   {size_text(n)}" + (f" of {size_text(total)}" if total else "")
            )
        if end is None:
            return
        self._fetch = None
        self.fetch_timer.stop()
        self.fetch_row.hide()
        self.fetch_btn.setEnabled(True)
        self.link_field.setReadOnly(False)
        if end[0] == "done":
            self.link_field.clear()
            self.add_suspects([end[1]], link=url)
        elif end[0] == "cancelled":
            self.suspect_msg.show_message("Fetch cancelled: nothing of it was kept.", "info")
        else:
            self.suspect_msg.show_message(end[1])

    def _close_reference(self) -> None:
        """The saved reference opened for the pictures is removed once they no longer show it."""
        if self._reference is not None:
            stack, self._reference = self._reference, None
            stack.close()

    def shutdown(self) -> None:
        if self._opening is not None:
            self._opening["give_up"] = True
        if self._fetch is not None:
            self._fetch[0].set()
        self.watch.shutdown()
        if self._tray is not None:
            self._tray.hide()
        self.pair.shutdown()
        self._close_reference()

    def save_layout(self) -> None:
        self.store.save_layout("trace/split2", self.split.saveState())

    def restore_layout(self) -> None:
        st = self.store.layout("trace/split2")
        if st is not None:
            self.split.restoreState(st)


def block_words(d: TimelineData) -> str:
    """How long one block of the evidence lane is, in words."""
    L = TimelineLayout(d, QRectF(0, 0, 400, 10))
    s = round(L.per * d.ev.seg_frames / d.fps)
    return f"Each block is {s // 60} min." if s >= 60 and s % 60 == 0 else f"Each block is {s} s."


def reports_folder(store: Store) -> Path:
    """Where Export PDF Report writes: the last folder used, else Documents/selamark Reports."""
    last = store.settings.value("folders/report")
    if last and Path(str(last)).is_dir():
        return Path(str(last))
    docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(
        Path.home()
    )
    return Path(docs) / "SELAMARK Reports"
