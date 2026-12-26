"""Mark page, in the order of work: the film and who gets a copy, the preview, the copy's settings,
and the render bar."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QScrollArea,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from sela_mark.embed import Settings
from sela_mark.errors import NoFfmpeg
from sela_mark.video import available_filters

from . import engine, theme, thumbs
from .driver import RunDriver
from .model import (
    ADVANCED_WORDS,
    CARD_FADE_S,
    CARD_MEET,
    CARD_OFF_S,
    CARD_OPACITY,
    CARD_PLACES,
    CARD_SHOW_S,
    CARD_SIZE,
    CARD_XY,
    ENCODER_LABEL,
    ENCODER_NAME,
    MARK_PATTERNS,
    MARK_STRENGTHS,
    MARK_TESTED,
    PATTERN_HINT,
    REFERENCE_NOTE,
    STAGE_WORDS,
    TESTED_TIP,
    CancelledEv,
    CardLook,
    ClipFacts,
    Failed,
    Finished,
    Kept,
    LibraryEntry,
    MarkJob,
    Phase,
    Preferences,
    ProblemKind,
    Progressed,
    RecipientRow,
    RenderEstimate,
    RenderOutcome,
    RowStatus,
    Run,
    add_names,
    clock_text,
    duration_text,
    estimate_render,
    folder_problem,
    job_problems,
    kept_words,
    mark_bench,
    mark_choice,
    mark_tested,
    mark_words,
    parse_names,
    pattern_name,
    pattern_text,
    pre_filter_problem,
    quality_line,
    quality_words,
    remove,
    rename,
    rows_after,
    rows_for_progress,
    size_text,
    span_text,
    suggest_job,
    unproven_words,
)
from .runner import EngineProcess, kept_after_stop, record_render, render_leftovers, run_render
from .store import Store
from .theme import C
from .viewer import Viewer
from .widgets import (
    REMOVE_KEY,
    ActionBar,
    AnchorGrid,
    ChoiceBox,
    DropZone,
    DurationBox,
    ElidedLabel,
    EmptyState,
    FactsGrid,
    HugLabel,
    InlineMessage,
    Panel,
    PathField,
    QualityBox,
    Section,
    Segmented,
    Sheet,
    SliderBox,
    Switch,
    button,
    eat_wheel,
    form,
    label,
    plain_tip,
    reveal,
    set_prop,
    shortcut,
    show_row,
    table_header,
    tool_button,
)

# A section's form in the right panel: its margins, the gap between rows, the width of its labels.
# The panel is 320 px at its narrowest: every row must fit in what the labels leave.
FORM = dict(
    margins=(12, 8, 12, 10), gap=5, label_w=68
)  # gap 5: every row of the three sections fits 1440 by 900 with the Mac's fonts too
LEFT_MIN_W = 300  # the left column: its two rows of buttons must fit
# What "Also mark the sound" does and costs, as tested (bench/audio_bench_results.md, tests/test_sound.py).
SOUND_WORDS = (
    "A second hidden mark in the first sound track, so a copy can also be named by its sound. That track is "
    "re-encoded as AAC. Tested on digital copies, not yet on a recording of a speaker."
)
VIDEO_FILTER = "Video files (*.mp4 *.mov *.mxf *.mkv *.avi *.m4v *.webm *.mpg *.ts);;All files (*)"
STATUS_COLOR = {
    RowStatus.READY: C["dim"],
    RowStatus.QUEUED: C["faint"],
    RowStatus.ENCODING: C["accent"],
    RowStatus.CHECKING: C["accent"],
    RowStatus.DONE: C["green"],
    RowStatus.FAILED: C["red"],
    RowStatus.CANCELLED: C["faint"],
}


def read_text_file(path: Path) -> str:
    """Name lists come from Excel and Notepad in many encodings; try the likely ones."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1256", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def free_space(folder: Path) -> int | None:
    """Free bytes on the drive that holds `folder` (which may not exist yet), or None if unknown."""
    for p in (folder, *folder.parents):
        if p.exists():
            try:
                return shutil.disk_usage(p).free
            except OSError:
                return None
    return None


HDR = {"smpte2084": "PQ", "arib-std-b67": "HLG"}  # ffprobe's names of the HDR transfers


def facts_notes(f: ClipFacts) -> list[str]:
    """What the copies will not keep of this film, in plain words (none for most films). How copies
    are made is not changed by it: an 8-bit H.264 picture, the film's colour tags, its first sound track."""
    notes = []
    if f.transfer in HDR:
        notes.append(
            f"This film is HDR ({HDR[f.transfer]}). The copies are made 8-bit and keep its HDR tags, "
            "so smooth gradients can show steps the master does not have."
        )
    if f.sound_tracks > 1:
        notes.append(f"This film has {f.sound_tracks} sound tracks. The copies keep only the first.")
    return notes


def facts_text(f: ClipFacts) -> dict[str, str]:
    notes = facts_notes(f)
    return ({"Note": " ".join(notes)} if notes else {}) | {
        "File": f.path.name,
        "Folder": str(f.path.parent),
        "Picture": f"{f.width} × {f.height}" + (f", shown {f.aspect:.2f}:1" if f.sar != 1 else ""),
        "Frame rate": f"{float(f.fps):.3f}".rstrip("0").rstrip(".") + " fps",
        "Duration": f"{clock_text(f.duration)}  ({f.frames:,} frames)",
        "Scan": "Interlaced (will be deinterlaced)" if f.interlaced else "Progressive",
        "Audio": (f.audio_codec or "yes").upper() if f.has_audio else "None",
        "Size": size_text(f.size_bytes),
    }


class RecipientsModel(QAbstractTableModel):
    HEAD = ("#", "Recipient", "Copy file", "Status")
    rename_requested = Signal(int, str)

    def __init__(self, pictures: thumbs.Thumbs):
        super().__init__()
        self.rows: tuple[RecipientRow, ...] = ()
        self.files: list[str] = []
        self.copies: tuple[Path, ...] = ()  # the finished copies, once a render is done
        self.editable = True
        self.pictures = pictures
        pictures.ready.connect(self._picture_ready)

    def set_rows(
        self, rows: tuple[RecipientRow, ...], files: list[str], copies: tuple[Path, ...] = ()
    ) -> None:
        if len(rows) != len(self.rows):
            self.beginResetModel()
            self.rows, self.files, self.copies = rows, files, copies
            self.endResetModel()
        else:
            self.rows, self.files, self.copies = rows, files, copies
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, len(self.HEAD) - 1))

    def _picture_ready(self, path: str) -> None:
        for i, c in enumerate(self.copies):
            if str(c) == path:
                self.dataChanged.emit(self.index(i, 1), self.index(i, 2))

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEAD)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEAD[section].upper()
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        r = self.rows[index.row()]
        col = index.column()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if col == 0:
                return f"{index.row() + 1:03d}"
            if col == 1:
                return r.name
            if col == 2:
                return self.files[index.row()] if index.row() < len(self.files) else "–"
            return r.status.value
        if role == Qt.ItemDataRole.ForegroundRole:
            if col in (0, 2):
                return QColor(C["faint"] if col == 0 else C["dim"])
            if col == 3:
                return QColor(STATUS_COLOR[r.status])
        if role == Qt.ItemDataRole.UserRole:
            return r.progress
        if role == Qt.ItemDataRole.DecorationRole and col == 1 and index.row() < len(self.copies):
            return thumbs.icon(self.pictures, self.copies[index.row()])
        if role == Qt.ItemDataRole.ToolTipRole:  # every cell of a row names its copy's file
            rename = "\nDouble-click the name to rename" if col == 1 and self.editable else ""
            if index.row() < len(self.files):
                text = f"Copy for {r.name}\n{self.files[index.row()]}{rename}"
                if index.row() < len(self.copies):  # with its picture, once that is made
                    tip = thumbs.tooltip(self.pictures, self.copies[index.row()], text)
                    return tip if tip != text else plain_tip(text)
                return plain_tip(text)
            return rename.strip() or None
        return None

    def flags(self, index: QModelIndex):
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == 1 and self.editable:
            f |= Qt.ItemFlag.ItemIsEditable
        return f

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if role == Qt.ItemDataRole.EditRole and index.column() == 1:
            self.rename_requested.emit(index.row(), str(value))
            return True
        return False


class StatusDelegate(QStyledItemDelegate):
    """Status text with a thin progress line under it while a copy is being made."""

    def paint(self, p: QPainter, opt: QStyleOptionViewItem, index: QModelIndex) -> None:
        super().paint(p, opt, index)
        status = index.siblingAtColumn(3).data()
        if status not in (RowStatus.ENCODING.value, RowStatus.CHECKING.value):
            return
        prog = float(index.data(Qt.ItemDataRole.UserRole) or 0)
        r = QRectF(opt.rect).adjusted(6, 0, -8, 0)
        bar = QRectF(r.left(), r.bottom() - 4, r.width(), 3)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(bar, 2, 2)
        p.setBrush(QColor(C["accent"]))
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * prog, 3), 2, 2)
        p.restore()


class StepBox(QDoubleSpinBox):
    """A number box that knows when its value comes from its arrows (or Up, Down, the wheel) and
    not from typing: `stepping` is true while a step is applied."""

    stepping = False

    def stepBy(self, steps: int) -> None:
        self.stepping = True
        try:
            super().stepBy(steps)
        finally:
            self.stepping = False


@dataclass
class QueueRun:
    """The queue being made: what is left of it, and how each job has gone so far."""

    pending: list[MarkJob]
    total: int
    index: int = 0
    current: MarkJob | None = None
    stopping: bool = False  # Cancel (or Stop and Quit) was asked for: no further job is started
    made: list[MarkJob] = field(default_factory=list)
    failed: list[tuple[MarkJob, str]] = field(default_factory=list)


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


class MarkPage(QWidget):
    job_made = Signal(object)  # LibraryEntry
    card_default_saved = Signal(object)  # Preferences: this card is what new jobs start with
    queue_changed = Signal(int)  # how many jobs wait in the queue
    busy_changed = Signal(bool)

    def __init__(self, store: Store, prefs: Preferences):
        super().__init__()
        self.store, self.prefs = store, prefs
        self.facts: ClipFacts | None = None
        self.rows: tuple[RecipientRow, ...] = ()
        self.job: MarkJob | None = None
        self._record: Path | None = None  # the running render's record (runner.record_render)
        self._stop_bar: str | None = None  # what the bar says after a hard stop that kept copies
        self._auto_job = ""
        self.queue: list[MarkJob] = store.queue()  # jobs set up and waiting to be made (Add to Queue)
        self._queue_run: QueueRun | None = None  # while the queue is being made
        self._queue_shown = -1  # the count `queue_changed` last gave
        self._made_anyway = False  # the run was stopped hard, but its copies and key are all there
        self.driver = RunDriver(self)
        self.driver.changed.connect(self._on_run)
        self._build()
        self.apply_prefs(prefs, first=True)
        self._refresh_rows()
        self._refresh_bar(self.driver.run)

    # ---------- layout ----------

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.drop = DropZone("Drop the film here", f"or click to browse ({shortcut('Ctrl+O')})")
        self.drop.dropped.connect(self.load_source)
        self.drop.browse.connect(self.browse_source)
        self.facts_grid = FactsGrid(
            ["File", "Folder", "Picture", "Duration", "Size"], paths=("File", "Folder")
        )
        self.source_msg = InlineMessage()
        src_body = QWidget()
        sb = QVBoxLayout(src_body)
        sb.setContentsMargins(10, 10, 10, 10)
        sb.setSpacing(8)
        sb.addWidget(self.drop)
        sb.addWidget(self.source_msg)
        sb.addWidget(self.facts_grid)
        sb.addStretch(1)
        self.facts_grid.set({})
        self.source_panel = Panel(
            "Film",
            src_body,
            [tool_button("", "folder", f"Open the film ({shortcut('Ctrl+O')})", "tool", self.browse_source)],
            step=1,
        )

        self.viewer = Viewer()
        self.viewer.card_changed.connect(self._select_row_named)
        self.viewer.card_moved.connect(self._card_dragged)

        self.inspector = self._build_inspector()
        self.recipients = self._build_recipients()

        # The page reads in the order of work. On the left, the film and under it the people who
        # get a copy; the preview between, for the whole height; on the right what every copy
        # shows and where it goes. The bar under them makes the copies.
        self.left = QSplitter(Qt.Orientation.Vertical)
        self.left.setChildrenCollapsible(False)
        self.left.addWidget(self.source_panel)
        self.left.addWidget(self.recipients)
        self.left.setStretchFactor(0, 0)
        self.left.setStretchFactor(1, 1)
        self.left.setSizes([290, 520])
        self.left.setMinimumWidth(LEFT_MIN_W)

        self.main = QSplitter(Qt.Orientation.Horizontal)
        self.main.setChildrenCollapsible(False)
        self.main.addWidget(self.left)
        self.main.addWidget(self.viewer)
        self.main.addWidget(self.inspector)
        self.main.setStretchFactor(0, 0)
        self.main.setStretchFactor(1, 1)
        self.main.setStretchFactor(2, 0)
        self.main.setSizes([320, 770, 350])
        root.addWidget(self.main, 1)

        # What the page has to say about the job (what is missing, what was made, what went wrong):
        # across the whole width, just above the bar that acts on it.
        self.rows_msg = InlineMessage()
        self.rows_msg.close_btn.clicked.connect(
            self._sync_msg_wrap
        )  # closed by its own button: no empty strip
        self.msg_wrap = QFrame()
        self.msg_wrap.setObjectName("JobMessage")
        mw = QVBoxLayout(self.msg_wrap)
        mw.setContentsMargins(10, 6, 10, 6)
        mw.addWidget(self.rows_msg)
        self.msg_wrap.hide()
        root.addWidget(self.msg_wrap)

        self.render_btn = button("Render Copies", "primary", "render", self.render, C["on_accent"])
        self.cancel_btn = button("Cancel", "danger", None, self.cancel)
        self.reveal_btn = button("Reveal Copies", None, "reveal", self.reveal_copies)
        self.queue_btn = button("Add to Queue", None, "queue-add", self.add_to_queue)
        self.queue_btn.setToolTip(
            "Keep this job for later and set up the next one. Render Queue makes them one "
            f"after another ({shortcut('Ctrl+Shift+R')})"
        )
        self.queue_view_btn = button("", "flat", "queue", self.show_queue)
        self.queue_view_btn.setToolTip("The jobs in the queue: take one out, or clear them")
        self.bar = ActionBar(
            self.render_btn, self.cancel_btn, [self.queue_view_btn, self.reveal_btn], beside=[self.queue_btn]
        )
        root.addWidget(self.bar)

    def _build_inspector(self) -> QWidget:
        """What every copy shows and where it goes, with every section open and nothing to scroll
        for: what a first job needs is in sight, and an expert's settings are one click away (an
        exact position, More settings, Advanced)."""
        self.visible = Switch("Show the recipient's name on the picture")
        self.header = QLineEdit()
        self.header.setPlaceholderText("Small line above the name (optional)")
        self.footer = QLineEdit()
        self.footer.setPlaceholderText("Bottom line (optional)")
        self.footer.setToolTip(
            "A line under the name, the same on every copy. Write {name} in it where the "
            "recipient's name should come again."
        )
        self.header.setToolTip("A small line above the name, the same on every copy")
        for w in (self.header, self.footer):
            w.textChanged.connect(self._card_settings_changed)
        self.visible.toggled.connect(self._card_settings_changed)

        def spin(box, lo_hi, step, suffix, decimals=None, tip=""):
            box = eat_wheel(box)
            box.setRange(*lo_hi)
            box.setSingleStep(step)
            box.setSuffix(suffix)
            if decimals is not None:
                box.setDecimals(decimals)
            box.setToolTip(tip)
            box.valueChanged.connect(self._look_edited)
            return box

        def row(*widgets, spacing: int = 6) -> QWidget:
            """Widgets side by side; one given as (widget, stretch[, alignment]) takes that share."""
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(spacing)
            for x in widgets:
                lay.addWidget(*x) if isinstance(x, tuple) else lay.addWidget(x)
            return w

        # Position: nine spots on a small picture. The name can also be dragged in the preview;
        # its exact spot, as two numbers, is there for whoever asks for it.
        self.card_place = AnchorGrid(
            CARD_PLACES, "Click a spot to put the name there. You can also drag the name in the preview."
        )
        self.card_place.picked.connect(self._place_picked)
        percent = (CARD_XY[0] * 100, CARD_XY[1] * 100)
        self.card_x = spin(StepBox(), percent, 1, " %", 1, "The name's centre, from the left edge")
        self.card_y = spin(QDoubleSpinBox(), percent, 1, " %", 1, "The name's centre, from the top edge")
        self.card_both = QCheckBox("On both sides")
        self.card_both.setToolTip("A second name, mirrored on the opposite side of the picture")
        self.card_both.toggled.connect(self._look_edited)
        self.fine_btn = button("Exact position", "link")
        self.fine_btn.setCheckable(True)
        self.fine_btn.setToolTip("Type where the name's centre is, across and down the picture")
        self.fine_btn.toggled.connect(self._card_settings_changed)
        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(3)
        sl.addWidget(self.card_both)
        sl.addWidget(self.fine_btn)
        place = row((self.card_place, 0, Qt.AlignmentFlag.AlignVCenter), (side, 1), spacing=10)
        for box in (self.card_x, self.card_y):
            box.setMinimumWidth(60)
        self.card_fine = row(label("X", "key"), (self.card_x, 1), label("Y", "key"), (self.card_y, 1))
        self.card_fine.setToolTip(
            "The name's centre: X from the left edge, Y from the top, in percent of the picture"
        )
        self.card_size = SliderBox(
            *CARD_SIZE,
            1,
            " %",
            tip="Every line of the card. At 100% the name is 11% of the picture's height.",
        )
        self.card_opacity = SliderBox(
            *CARD_OPACITY,
            1,
            " %",
            tip="How solid the name is. The header and the footer are a little stronger.",
        )
        self.card_when = Segmented(
            ["All the time", "Now and then"],
            [
                "The name is on the picture from the first frame to the last",
                "The name comes and goes: on for a while, off for a while, again and again. "
                "Play the preview to see it.",
            ],
        )
        self.card_when.currentIndexChanged.connect(self._look_edited)
        self.card_show = DurationBox(
            *CARD_SHOW_S, tip="How long the name stays on the picture each time. Type 5, 1:30 or 2 min."
        )
        self.card_off = DurationBox(*CARD_OFF_S, tip="How long the name stays away before it comes back")
        for box in (self.card_show, self.card_off):
            box.setMinimumWidth(60)
        self.card_times = row((self.card_show, 1), label("off for", "key"), (self.card_off, 1))
        self.card_fade = SliderBox(
            *CARD_FADE_S, 0.1, " s", 1, "How long it takes to fade in, and to fade out. 0 cuts."
        )
        for w in (self.card_size, self.card_opacity, self.card_show, self.card_off, self.card_fade):
            w.valueChanged.connect(self._look_edited)
        self.card_default_act = QAction("Save as Default", self)
        self.card_default_act.setToolTip("New jobs start with this: its lines, look and timing")
        self.card_default_act.triggered.connect(self._save_card_default)
        self.card_reset_act = QAction("Reset", self)
        self.card_reset_act.setToolTip(
            "Back to the look Underprint comes with: a name on each side, all the time"
        )
        self.card_reset_act.triggered.connect(self._reset_card)
        self.card_menu_btn = tool_button(
            "", "more", "Save this look as the default for new jobs, or reset it", "tool", self._card_menu
        )
        self.card_widgets = [
            self.header,
            self.footer,
            self.card_place,
            self.card_x,
            self.card_y,
            self.card_both,
            self.fine_btn,
            self.card_size,
            self.card_opacity,
            self.card_when,
            self.card_show,
            self.card_off,
            self.card_fade,
        ]
        self._look = CardLook()
        self.card_form = vis = form(
            [
                label("On every copy, with the recipient's own name:", "hint", wrap=True),
                ("Header", self.header),
                ("Footer", self.footer),
                ("Position", place),
                ("Exact", self.card_fine),
                ("Size", self.card_size),
                ("Opacity", self.card_opacity),
                ("Show", self.card_when),
                ("On for", self.card_times),
                ("Fade", self.card_fade),
            ],
            **FORM,
        )

        self.job_name = QLineEdit()
        self.job_name.setPlaceholderText("Short name: letters, digits, _ . -")
        self.job_name.textChanged.connect(self._job_changed)
        self.copies = PathField("Copies folder", placeholder="Where the copies go")
        self.copies.changed.connect(lambda _: self._folders_changed())
        self.keys = PathField("Keys folder", placeholder="Private folder for the secret key")
        self.keys.changed.connect(lambda _: self._folders_changed())
        self.encoder = eat_wheel(QComboBox())
        self.encoder.currentIndexChanged.connect(self._output_changed)
        self.crf = QualityBox()
        self.crf.valueChanged.connect(self._output_changed)
        self.quality_note = ElidedLabel("", "hint")
        # How many copies are made at once decides how long the job takes: on the page, in sight.
        self.parallel = SliderBox(
            1,
            16,
            1,
            " copies",
            box_w=84,
            tip="How many copies are made at the same time, from one read of the film. More "
            "is faster, until the computer has no more to give.",
        )
        self.parallel.valueChanged.connect(self._output_changed)
        self.folder_msg = InlineMessage()
        # The sound: a second hidden mark, off as a job comes (it changes the film's sound).
        self.audio = Switch("Also mark the sound")
        self.audio.toggled.connect(self._sound_changed)
        self.audio_note = label(SOUND_WORDS, "hint", wrap=True)
        self.more_btn = button("More settings…", "link", None, self._show_more)
        self.more_btn.setToolTip("Where the secret key is kept, and the encoder")
        self.more_note = HugLabel("", "hint")  # what More settings holds now; both in the section's header
        self.save_form = out = form(
            [
                ("Job name", self.job_name),
                ("Save to", self.copies),
                self.folder_msg,
                ("Quality", self.crf),
                self.quality_note,
                ("At once", self.parallel),
            ],
            **FORM,
        )
        private = row(
            (label("PRIVATE", "private"), 0, Qt.AlignmentFlag.AlignTop),
            (
                label(
                    "This folder holds the secret key that names whose copy leaked. Never share it, and "
                    "never send it with the copies.",
                    "hint",
                    wrap=True,
                ),
                1,
            ),
        )
        self.keys_msg = InlineMessage()
        self.keys_msg.close_btn.clicked.connect(self._refit_sheet)
        self.save_reference = Switch("Save a small reference of the film with the key")
        self.save_reference.setChecked(True)
        self.save_reference.toggled.connect(self._output_changed)
        self.more_form = form(
            [
                ("Key folder", self.keys),
                ("", self.keys_msg),
                ("", private),
                (
                    "Reference",
                    row(
                        self.save_reference,
                        (label("Save a small reference of the film with the key", wrap=True), 1),
                        spacing=8,
                    ),
                ),
                ("", label(REFERENCE_NOTE, "hint", wrap=True)),
                ("Encoder", self.encoder),
                (
                    "",
                    label(
                        "What turns the film into each copy. The one picked for you is the fastest this computer "
                        "has.",
                        "hint",
                        wrap=True,
                    ),
                ),
                ("Sound", row(self.audio, (label("Also mark the sound"), 1), spacing=8)),
                ("", self.audio_note),
            ],
            (0, 6, 0, 2),
        )

        # The hidden mark: one choice of three, said in plain words, with what its tests showed.
        # The page offers only settings that were put through the attack bench: the three
        # strengths here, and in Advanced how often the pattern changes. A job from elsewhere (the
        # queue, an older version) may hold another number: it is shown as it is, as not tested.
        self.strength = Segmented(
            [name for _, name, _ in MARK_STRENGTHS],
            [f"{a:g} grey levels of 255" for a, _, _ in MARK_STRENGTHS],
        )
        self.strength.currentIndexChanged.connect(self._strength_picked)
        self.mark_tag = label("", "tag")
        self.mark_note = label("", "hint", wrap=True)
        self._alpha = MARK_TESTED[0]  # the strength, in grey levels: a choice's, or a job's own
        # The pattern: how often it changes and into how many parts the picture is cut, picked together.
        self.pattern = eat_wheel(
            ChoiceBox(
                [((seg, n), pattern_text(seg, n)) for seg, n, _ in MARK_PATTERNS],
                lambda v: f"{pattern_text(*v)} (not offered)",
            )
        )
        self.pattern.valueChanged.connect(self._mark_changed)
        self.pre_filter = QLineEdit()
        self.pre_filter.setPlaceholderText("e.g. delogo=x=1:y=238:w=262:h=40")
        self.pre_filter.editingFinished.connect(self._pre_filter_changed)
        self.pre_filter_msg = InlineMessage()  # on the page; `filter_msg` says it beside the field
        self.filter_msg = InlineMessage()
        self.filter_msg.close_btn.clicked.connect(self._refit_sheet)
        self._sheet: Sheet | None = None  # More settings or Advanced, while one is open
        self.adv_btn = button("Advanced…", "link", None, self._show_advanced)
        self.adv_btn.setToolTip("The hidden mark's pattern, and a filter to run on the film first")
        self.adv_note = ElidedLabel("", "hint")  # what in Advanced is not as it comes
        mark = form(
            [
                label(
                    "A hidden fingerprint, different in every copy: it is how the Trace page can tell "
                    "whose copy leaked.",
                    "hint",
                    wrap=True,
                ),
                self.strength,
                row(self.mark_tag, (self.adv_note, 1), self.adv_btn, spacing=8),
                self.mark_note,
                self.pre_filter_msg,
            ],
            **FORM,
        )
        self.adv_form = form(
            [
                ("Pattern", self.pattern),
                ("", label(PATTERN_HINT, "hint", wrap=True)),
                ("Pre-filter", self.pre_filter),
                ("", self.filter_msg),
                (
                    "",
                    label(
                        "For experts: an ffmpeg filter run on the film before it is marked, such as one that "
                        "removes a logo.",
                        "hint",
                        wrap=True,
                    ),
                ),
            ],
            (0, 6, 0, 2),
        )
        for f in (self.more_form, self.adv_form):  # shown in a sheet when asked for; the page's till then
            f.setParent(self)
            f.hide()

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sections = [
            Section("Name on the picture", vis, extras=[self.visible, self.card_menu_btn]),
            Section("Save", out, extras=[self.more_note, self.more_btn]),
            Section("Hidden mark", mark),
        ]
        for s in self.sections:
            lay.addWidget(s)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        # The settings are ready as they come: said in the header, where it takes no height.
        self.settings_hint = HugLabel("Ready to use as they are", "hint")
        self.settings_hint.setToolTip("Nothing here has to be changed before the first copies are made.")
        panel = Panel("Copy settings", scroll, tools=[self.settings_hint], step=3)
        panel.setMinimumWidth(320)
        self.inspector_body, self.inspector_scroll = body, scroll
        return panel

    def _build_recipients(self) -> QWidget:
        """The people who get a copy: the one place a name is typed. A name to add, then what can be
        done to the list, each with its own picture: paste many, import a file, remove."""
        self.add_input = QLineEdit()
        self.add_input.setObjectName("AddName")
        self.add_input.setPlaceholderText("Type a name and press Enter")
        self.add_input.addAction(theme.icon("user-add", C["dim"]), QLineEdit.ActionPosition.LeadingPosition)
        self.add_input.setMinimumWidth(120)
        self.add_input.returnPressed.connect(self.add_from_input)
        self._name_waiting = False
        self.add_input.textChanged.connect(self._name_typed)
        paste = shortcut(QKeySequence.StandardKey.Paste)

        def tool(text, icon_name, tip, slot, kind="bar"):
            b = button(text, kind, icon_name, slot, C["red"] if kind == "bar-danger" else C["text"])
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            return b

        self.add_btn = tool("Add", "add", "Add the typed name", self.add_from_input, "bar-accent")
        self.add_btn.setIcon(theme.icon("add", C["accent"], C["accent_hi"]))
        self.paste_btn = tool(
            "Paste List", "paste", f"Add one name per line from the clipboard ({paste})", self.paste_names
        )
        self.import_btn = tool(
            "Import File", "import", "Add names from a CSV or TXT file", lambda: self.import_names()
        )
        self.remove_btn = tool(
            "",
            "trash",
            f"Remove the selected names ({shortcut(REMOVE_KEY)})",
            self.remove_selected,
            "bar-danger",
        )
        self.thumbs = thumbs.Thumbs(self.store.data_dir / "thumbs")
        self.model = RecipientsModel(self.thumbs)
        self.model.rename_requested.connect(self.rename_row)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(3, StatusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        h = table_header(self.table)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(3, 92)
        self.table.setColumnHidden(2, True)  # a narrow list: each row's tooltip names its file
        self.table.setIconSize(QSize(48, 27))
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        for key in (
            QKeySequence.StandardKey.Delete,
            QKeySequence(Qt.Key.Key_Backspace),
        ):  # a Mac's delete key
            QShortcut(key, self.table, self.remove_selected, context=Qt.ShortcutContext.WidgetShortcut)
        self.empty = EmptyState(
            "users",
            "No one yet",
            "Type a name above and press Enter,\n"
            f"paste a list ({paste}),\n"
            "or import a CSV or TXT file.\n"
            "Each person gets their own copy.",
        )

        tools = QFrame()
        tools.setObjectName("ToolRow")
        t = QVBoxLayout(tools)
        t.setContentsMargins(10, 8, 10, 8)
        t.setSpacing(6)
        first, second = QHBoxLayout(), QHBoxLayout()
        for lay in (first, second):
            lay.setSpacing(6)
            t.addLayout(lay)
        first.addWidget(self.add_input, 1)
        first.addWidget(self.add_btn)
        second.addWidget(self.paste_btn)
        second.addWidget(self.import_btn)
        second.addStretch(1)
        second.addWidget(self.remove_btn)

        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(0)
        self.names_hint = label(
            "Click a name to see that person's copy. Double-click to rename.", "hint", wrap=True
        )
        self.names_hint.setContentsMargins(10, 5, 10, 5)
        b.addWidget(tools)
        b.addWidget(self.names_hint)
        b.addWidget(self.table, 1)
        b.addWidget(self.empty, 1)
        panel = Panel("Who gets a copy", body, step=2)
        self.recipients_panel = panel
        return panel

    # ---------- preferences ----------

    def apply_prefs(self, p: Preferences, first: bool = False) -> None:
        old = self.prefs
        self.prefs = p
        if first or self.copies.path() in (None, old.copies_dir):
            self.copies.set_path(p.copies_dir)
        if first or self.keys.path() in (None, old.keys_dir):
            self.keys.set_path(p.keys_dir)
        if first:
            self.visible.setChecked(p.visible)
            self.header.setText(p.header)
            self.footer.setText(p.footer)
            self.header.home(False)
            self.footer.home(False)
            self.set_look(p.card)
            self.crf.setValue(p.crf)
            self.parallel.setValue(p.parallel)
            self._alpha = MARK_TESTED[0]
            self.pattern.setValue(MARK_TESTED[1:])
            self._mark_changed()
            self._output_changed()
        self.set_encoders(
            [p.encoder] if first else [self.encoder.itemData(i) for i in range(self.encoder.count())],
            p.encoder,
        )
        self._folders_changed()

    def set_encoders(self, names: list[str], preferred: str | None = None) -> None:
        before = self.encoder.currentData()
        current = preferred or before
        self.encoder.blockSignals(True)
        self.encoder.clear()
        for n in names:
            self.encoder.addItem(ENCODER_LABEL.get(n, n), n)
        i = self.encoder.findData(current)
        self.encoder.setCurrentIndex(max(0, i))
        self.encoder.blockSignals(False)
        if self.encoder.currentData() != before:
            self._output_changed()

    # ---------- source ----------

    def browse_source(self) -> None:
        got, _ = QFileDialog.getOpenFileName(
            self, "Open source video", self.store.last_folder("source"), VIDEO_FILTER
        )
        if got:
            self.load_source(Path(got))

    def load_source(self, path: Path) -> bool:
        if self.driver.busy:
            return False
        self.source_msg.clear()
        try:
            facts = engine.clip_facts(path)
        except Exception as e:
            self.source_msg.show_message(engine.explain(e).message)
            return False
        self.store.save_last_folder("source", path)
        self.facts = facts
        said = facts_text(facts)
        self.facts_grid.set(
            {
                **said,
                "Picture": f"{said['Picture']} · {said['Frame rate']}"
                + (", interlaced" if facts.interlaced else ""),
            }
        )
        self.facts_grid.setToolTip("\n".join(f"{k}: {v}" for k, v in said.items()))
        if notes := facts_notes(facts):
            self.source_msg.show_message(" ".join(notes), "warning")
        self.drop.set_text(facts.path.name, "Drop another video to replace it")
        self.viewer.load(facts, self.pre_filter.text().strip() or None)
        self._sound_for(facts.has_audio)
        self._card_settings_changed()
        self._output_changed()
        if not self.job_name.text() or self.job_name.text() == self._auto_job:
            self._auto_job = suggest_job(path, date.today().strftime("%Y%m%d"))
            self.job_name.setText(self._auto_job)
        self._edited()
        self._refresh_rows()
        return True

    # ---------- recipients ----------

    def _names(self) -> list[str]:
        return [r.name for r in self.rows]

    def _set_rows(self, rows: tuple[RecipientRow, ...], message: str = "") -> None:
        """New rows, and the message about them. A changed roster is an edit, applied first so
        that returning a finished run to Ready does not wipe this message."""
        edited = [r.name for r in rows] != self._names()
        self.rows = rows
        if edited:
            self._edited()
        self._refresh_rows()
        if message:
            self.rows_msg.show_message(message, "warning" if "Skipped" in message else "error")
        else:
            self.rows_msg.clear()
        self._sync_msg_wrap()

    def _sync_msg_wrap(self) -> None:
        self.msg_wrap.setVisible(not self.rows_msg.isHidden())

    def add_names(self, names: list[str]) -> None:
        if self.driver.busy:
            return
        before = len(self.rows)
        ch = add_names(self.rows, names)
        self._set_rows(ch.rows, ch.message)
        self.viewer.set_recipients(self._names())
        if len(self.rows) > before:
            self.table.scrollToBottom()

    def add_from_input(self) -> None:
        text = self.add_input.text()
        before = len(self.rows)
        self.add_names([text])
        if len(self.rows) > before:
            self.add_input.clear()
            self.viewer.show_recipient(self.rows[-1].name)

    def paste_names(self) -> None:
        names = parse_names(QGuiApplication.clipboard().text())
        if not names:
            self._set_rows(
                self.rows, "The clipboard has no names. Copy a column of names (one per line) first."
            )
            return
        self.add_names(names)

    def import_names(self, path: Path | None = None) -> None:
        if path is None:
            got, _ = QFileDialog.getOpenFileName(
                self,
                "Import recipients",
                self.store.last_folder("names"),
                "Name lists (*.csv *.txt);;All files (*)",
            )
            if not got:
                return
            path = Path(got)
        self.store.save_last_folder("names", path)
        try:
            names = parse_names(read_text_file(path), csv_like=path.suffix.lower() == ".csv")
        except OSError as e:
            self._set_rows(self.rows, f"Can't read {path.name}: {e.strerror or e}.")
            return
        if not names:
            self._set_rows(
                self.rows,
                f"{path.name} has no names in it. Put one name per line, or names in the "
                "first column of a CSV.",
            )
            return
        self.add_names(names)

    def rename_row(self, i: int, name: str) -> None:
        if self.driver.busy:
            return
        ch = rename(self.rows, i, name)
        self._set_rows(ch.rows, ch.message)
        self.viewer.set_recipients(self._names())
        if not ch.refused:
            self.viewer.show_recipient(self.rows[i].name)

    def remove_selected(self) -> None:
        if self.driver.busy:
            return
        picked = {ix.row() for ix in self.table.selectionModel().selectedRows()}
        if not picked:
            self._set_rows(self.rows, "Select the recipients to remove first.")
            return
        self._set_rows(remove(self.rows, picked))
        self.viewer.set_recipients(self._names())

    def _selection_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self.remove_btn.setEnabled(bool(rows) and not self.driver.busy)
        if rows:
            self.viewer.show_recipient(self.rows[rows[0].row()].name)

    def _select_row_named(self, name: str) -> None:
        names = self._names()
        if name in names:
            i = names.index(name)
            sel = self.table.selectionModel().selectedRows()
            if not sel or sel[0].row() != i:
                self.table.selectRow(i)

    def _refresh_rows(self) -> None:
        try:
            files = (
                [f for _, f in engine.output_names(self.job_name.text().strip(), self._names())]
                if self.rows
                else []
            )
        except ValueError:
            files = ["–"] * len(self.rows)
        done = self.outcome is not None and self.rows and all(r.status is RowStatus.DONE for r in self.rows)
        self.model.set_rows(self.rows, files, self.outcome.copies if done else ())
        self.table.verticalHeader().setDefaultSectionSize(34 if done else 24)
        has = bool(self.rows)
        self.table.setVisible(has)
        self.names_hint.setVisible(has)
        self.empty.setVisible(not has)
        self.recipients_panel.set_count(len(self.rows) or None)
        self._refresh_bar(self.driver.run)

    # ---------- inspector ----------

    def preview_settings(self) -> Settings:
        return Settings(
            header=self.header.text().strip() or None,
            footer=self.footer.text().strip() or None,
            **self._look.settings(),
        )

    # The card's look: `_look` holds it; the controls show it and change it.

    def look(self) -> CardLook:
        return self._look

    def set_look(self, look: CardLook) -> None:
        """Show `look` in the controls and on the viewer's card."""
        self._look = look = look.valid()
        boxes = (
            self.card_x,
            self.card_y,
            self.card_both,
            self.card_size,
            self.card_opacity,
            self.card_when,
            self.card_show,
            self.card_off,
            self.card_fade,
        )
        for w in boxes:
            w.blockSignals(True)
        self.card_place.set_spot(look.x, look.y, look.both)
        self.card_x.setValue(look.x * 100)
        self.card_y.setValue(look.y * 100)
        self.card_both.setChecked(look.both)
        self.card_size.setValue(look.size)
        self.card_opacity.setValue(look.opacity)
        self.card_when.setCurrentIndex(1 if look.timed else 0)
        self.card_show.setValue(look.show_s)
        self.card_off.setValue(look.every_s - look.show_s)
        self.card_fade.setValue(look.fade_s)
        for w in boxes:
            w.blockSignals(False)
        self._card_settings_changed()

    def _look_edited(self) -> None:
        """A control changed: the look is what the controls say. Across and down count only when
        they were the ones typed in, so a named place keeps its exact spot."""
        look, typed = self._look, self.sender()
        x = round(self.card_x.value() / 100, 4) if typed is self.card_x else look.x
        if self.card_x.stepping and look.both and look.x == 0.5 and 0 < round(abs(x - 0.5), 6) < CARD_MEET:
            # An arrow out of the middle with a name opposite: to the nearest spot with room for
            # the two (a step short of it would only come back to the middle). A typed spot this
            # near the middle is the middle, like any other.
            x = 0.5 - CARD_MEET if x < 0.5 else 0.5 + CARD_MEET
        y = round(self.card_y.value() / 100, 4) if typed is self.card_y else look.y
        show = round(self.card_show.value(), 1)
        self.set_look(
            CardLook(
                x,
                y,
                self.card_both.isChecked(),
                self.card_size.value(),
                self.card_opacity.value(),
                self.card_when.currentIndex() == 1,
                show,
                round(show + self.card_off.value(), 1),
                self.card_fade.value(),
            )
        )

    def _place_picked(self, name: str) -> None:
        _, x, y = next(p for p in CARD_PLACES if p[0] == name)
        self.set_look(replace(self._look, x=x, y=y))

    def _card_dragged(self, x: float, y: float) -> None:
        if not self.driver.busy:  # the copies being made have the card they started with
            self.set_look(replace(self._look, x=x, y=y))

    def _reset_card(self) -> None:
        self.set_look(CardLook())

    def _save_card_default(self) -> None:
        """New jobs start with this card. The main window keeps the preferences and stores them."""
        self.card_default_saved.emit(
            replace(
                self.prefs,
                visible=self.visible.isChecked(),
                header=self.header.text().strip(),
                footer=self.footer.text().strip(),
                card=self._look,
            )
        )
        self.rows_msg.show_message(
            "Saved: new jobs start with this name on the picture (its lines, look and timing).", "info"
        )
        self._sync_msg_wrap()

    def _card_menu(self) -> QMenu:
        """Save as Default and Reset, at the little button in the section's header."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction(self.card_default_act)
        menu.addAction(self.card_reset_act)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.card_menu_btn.mapToGlobal(QPoint(0, self.card_menu_btn.height())))
        return menu

    def _edited(self) -> None:
        self.driver.edited()
        self._refresh_bar(self.driver.run)

    def _card_settings_changed(self) -> None:
        on, look = self.visible.isChecked(), self._look
        for w in self.card_widgets:
            w.setEnabled(on)
        exact = self.fine_btn.isChecked()
        self.fine_btn.setText("Hide exact position" if exact else "Exact position")
        for w, shown in (
            (self.card_fine, exact),
            (self.card_x, exact),
            (self.card_y, exact),
            (self.card_times, look.timed),
            (self.card_show, look.timed),
            (self.card_off, look.timed),
            (self.card_fade, look.timed),
        ):  # only a card that comes and goes has times
            show_row(self.card_form, w, shown)
        self.viewer.set_card_settings(self.preview_settings(), on)
        self._edited()

    # ---------- the hidden mark ----------

    def _strength_picked(self, i: int) -> None:
        if i >= 0:
            self._alpha = MARK_STRENGTHS[i][0]
            self._mark_changed()

    def _mark_changed(self) -> None:
        """The hidden mark's settings changed: light the choice they are, and say what they mean
        and whether that was tested."""
        a, (seg, tiles) = round(self._alpha, 2), self.pattern.value()
        i, tested, bench = mark_choice(a), mark_tested(a, seg, tiles), mark_bench(a, seg, tiles)
        self.strength.blockSignals(True)
        self.strength.setCurrentIndex(i)
        self.strength.blockSignals(False)
        # Tested: benched, and every case passed. A setting that failed a case says so, and which.
        self.mark_tag.setText("TESTED" if tested else "NOT TESTED" if bench is None else "FAILED A TEST")
        self.mark_tag.setToolTip(TESTED_TIP if tested else bench or "No test was run with these settings")
        set_prop(self.mark_tag, "state", "" if tested else "off")
        self.mark_note.setText(mark_words(a, seg, tiles))
        own = (
            ([f"strength {a:g}"] if i < 0 else [])
            + (
                [f"{pattern_name(seg, tiles) or pattern_text(seg, tiles)} pattern"]
                if (seg, tiles) != MARK_TESTED[1:]
                else []
            )
            + (["a pre-filter"] if self.pre_filter.text().strip() else [])
        )
        self.adv_note.setText(f"changed: {', '.join(own)}" if own else "")
        self._edited()

    def _show_more(self) -> Sheet:
        return self._open(Sheet(self, "More settings", "", [("Done", None)], body=self.more_form))

    def _show_advanced(self) -> Sheet:
        return self._open(
            Sheet(self, "Hidden mark: advanced", ADVANCED_WORDS, [("Done", None)], body=self.adv_form)
        )

    def _open(self, sheet: Sheet) -> Sheet:
        self._sheet = sheet
        # A sheet is deleted a moment after it closes: by then another may be the open one.
        sheet.destroyed.connect(lambda: self._sheet is sheet and setattr(self, "_sheet", None))
        return sheet

    def _say_in_sheet(self, msg: InlineMessage, why: str | None) -> None:
        """What is wrong with a field a sheet holds, beside the field; the sheet makes room for it."""
        if why:
            msg.show_message(why)
        else:
            msg.clear()
        self._refit_sheet()

    def _refit_sheet(self) -> None:
        """The open sheet takes the height its form asks for: now, and again once the form's layout
        has heard of a message that came or went (it hears of one that went a moment later)."""
        if self._sheet is not None:
            self._sheet.refit()
            QTimer.singleShot(0, lambda: self._sheet is not None and self._sheet.refit())

    def _pre_filter_problem(self) -> str | None:
        """A Pre-filter naming filters the bundled ffmpeg lacks, said when it is entered."""
        try:
            have = available_filters()
        except (OSError, NoFfmpeg, subprocess.SubprocessError):
            have = None  # no ffmpeg to ask: the render says so itself
        return pre_filter_problem(self.pre_filter.text(), have)

    def _pre_filter_changed(self) -> None:
        why = self._pre_filter_problem()
        set_prop(self.pre_filter, "invalid", bool(why))
        self._say_in_sheet(self.filter_msg, why)
        if why:
            self.pre_filter_msg.show_message(f"{why} (The Pre-filter is in Advanced.)")
        else:
            self.pre_filter_msg.clear()
            self.viewer.set_pre_filter(self.pre_filter.text().strip() or None)
        self._mark_changed()

    def _output_changed(self) -> None:
        """Encoder, quality or how many at once changed: say what the quality means here, and what
        More settings holds."""
        self.parallel.box.setSuffix(" copy" if self.parallel.value() == 1 else " copies")
        crf, enc = self.crf.value(), self.encoder.currentData() or "x264"
        each = (
            f" · about {size_text(estimate_render(self.facts, 1, enc, crf).bytes)} a copy"
            if self.facts
            else ""
        )
        self.quality_note.setText(quality_line(crf) + each)
        self.quality_note.setToolTip(quality_words(crf) + (" The size is an estimate." if each else ""))
        self._say_more()
        self._edited()

    def _say_more(self) -> None:
        """Beside More settings: what in it is not as it comes (as the preferences have it)."""
        p, enc = self.prefs, self.encoder.currentData() or "x264"
        own = (
            (["the key folder"] if self.keys.path() != p.keys_dir else [])
            + (["no reference"] if not self.save_reference.isChecked() else [])
            + ([ENCODER_NAME.get(enc, enc)] if enc != p.encoder else [])
            + (["sound marked"] if self.audio.isChecked() else [])
        )
        self.more_note.setText(f"changed: {', '.join(own)}" if own else "")

    def _job_changed(self) -> None:
        self._refresh_rows()
        self._edited()

    def _sound_changed(self) -> None:
        self._say_more()
        self._edited()

    def _sound_for(self, has_sound: bool) -> None:
        """A film with no sound: the switch is off and says why."""
        if not has_sound:
            self.audio.setChecked(False)
        self.audio.setEnabled(has_sound)
        self.audio_note.setText(
            SOUND_WORDS if has_sound else "This film has no sound, so there is none to mark."
        )

    def _folders_changed(self) -> None:
        self._edited()
        c, k = self.copies.path(), self.keys.path()
        why = folder_problem(c, k) if c and k else None
        set_prop(self.keys.edit, "invalid", bool(why))
        self._say_in_sheet(self.keys_msg, why)
        if why:
            self.folder_msg.show_message(f"{why} (The key folder is in More settings.)")
        else:
            self.folder_msg.clear()
        self._say_more()

    # ---------- render ----------

    def current_job(self) -> MarkJob:
        return MarkJob(
            source=self.facts.path,
            job=self.job_name.text().strip(),
            names=tuple(self._names()),
            copies_dir=self.copies.path(),
            keys_dir=self.keys.path(),
            visible=self.visible.isChecked(),
            header=self.header.text().strip() or None,
            footer=self.footer.text().strip() or None,
            card=self._look,
            encoder=self.encoder.currentData() or "x264",
            crf=self.crf.value(),
            parallel=self.parallel.value(),
            alpha=round(self._alpha, 2),
            seg_seconds=self.pattern.value()[0],
            tiles=self.pattern.value()[1],
            pre_filter=self.pre_filter.text().strip() or None,
            save_reference=self.save_reference.isChecked(),
            cache_dir=self.store.data_dir / "cache",
            audio=self.audio.isChecked() and bool(self.facts and self.facts.has_audio),
        )

    def _take_typing(self) -> None:
        """A number is taken when its box is left or Enter is pressed. A shortcut (Ctrl+R) leaves
        no box: take what is being typed first, so the job is the one on the screen."""
        w = self.focusWidget()  # the page's own: it is known in a window that is not the active one too
        if isinstance(w, QAbstractSpinBox):
            w.interpretText()

    def _name_typed(self, text: str) -> None:
        """A name in the box is someone to make a copy for: the bar and its buttons say so."""
        waiting = bool(text.strip())
        if waiting != self._name_waiting:
            self._name_waiting = waiting
            self._refresh_bar(self.driver.run)

    def _take_name(self) -> bool:
        """A name typed and not yet added is one of the job's: add it. False if the list would not
        take it (the message says so, and why): the job waits, so nobody is left out unseen."""
        if not self.add_input.text().strip():
            return True
        self.add_from_input()
        if not self.add_input.text().strip():
            return True
        why = "" if self.rows_msg.isHidden() else self.rows_msg.text.text()
        self._set_rows(self.rows, f"The name still in the box was not added. {why}".strip())
        return False

    def _job_ready(self) -> MarkJob | None:
        """The job this page holds, if it can be made now; else None, with why under the recipients."""
        self._take_typing()
        if not self._take_name():
            return None
        problems = job_problems(
            self.facts is not None,
            self.job_name.text().strip(),
            self.rows,
            self.copies.path(),
            self.keys.path(),
        )
        if why := self._pre_filter_problem():
            problems.append(why)
        if problems:
            self._set_rows(self.rows, problems[0])
            return None
        job = self.current_job()
        clash = [p for p in engine.expected_outputs(job) if p.exists()]
        if clash:
            self._set_rows(
                self.rows,
                f"Job “{job.job}” already has copies or a key here ({clash[0].name}). "
                "Give the job a new name, or choose other folders.",
            )
            return None
        est = self._estimate()
        free = free_space(job.copies_dir)
        if free is not None and free < est.space_needed:
            self._set_rows(
                self.rows,
                f"Not enough free space for these copies: they need about "
                f"{size_text(est.space_needed)} (estimate, with room to spare), and the drive "
                f"holding {job.copies_dir} has {size_text(free)} free. Free up space there, "
                "or choose another copies folder.",
            )
            return None
        return job

    def render(self) -> bool:
        """Render All: this page's job, now. With jobs in the queue the same button is Render Queue."""
        if self.driver.busy:
            return False
        if self.queue:
            return self.render_queue()
        job = self._job_ready()
        if job is None:
            return False
        est = self._estimate()
        if est.long:
            f, n = self.facts, len(job.names)
            Sheet(
                self,
                "This is a long render",
                f"Making {n} {'copy' if n == 1 else 'copies'} of this {clock_text(f.duration)} source at "
                f"{f.width}×{f.height} takes {span_text(est.seconds)} and needs about {size_text(est.bytes)} "
                f"of disk (estimates). The finished copies appear in {job.copies_dir} when all are done.",
                [("Cancel", None), ("Render", lambda: self._start(job))],
            )
            return False
        return self._start(job)

    def _start(self, job: MarkJob) -> bool:
        if self.driver.busy:
            return False
        self.job = job
        self._stop_bar = None  # what the bar says after a hard stop that kept copies
        self._made_anyway = False
        self._set_rows(rows_after(self.rows, Phase.IDLE))
        self.viewer.pause()
        target = (
            run_render if self.store.job_key is None else partial(run_render, key=self.store.job_key(job.job))
        )
        started = time.time()
        proc = EngineProcess(target, job, leftovers_of=render_leftovers(job))
        self.driver.start(proc)
        try:  # what to clean up if the app dies with the render; a clean end removes it
            self._record = record_render(self.store.renders_dir, job, (os.getpid(), proc.pid), started)
        except OSError:
            self._record = None
        return True

    # ---------- the queue ----------
    # A job set up on this page can be kept for later (Add to Queue) and the next one set up in
    # its place. Render Queue makes them in order: each is shown on the page as it is made, the
    # way a single render is. The queue is kept between launches (store.save_queue); a job leaves
    # it when its copies are made, so one that failed or was cancelled is still there.

    def _page_job(self) -> MarkJob | None:
        """The job set up on the page and not yet made, checked for nothing; None while it lacks a
        part, and None for a job the page shows after making it (or failing to)."""
        if self.driver.run.phase is not Phase.IDLE:
            return None
        if self.facts is None or not self.rows or not self.copies.path() or not self.keys.path():
            return None
        return self.current_job()

    def add_to_queue(self) -> bool:
        if self.driver.busy:
            return False
        job = self._job_ready()
        if job is None:
            return False
        mine = set(engine.expected_outputs(job))
        for q in self.queue:
            if mine & set(engine.expected_outputs(q)):
                self._set_rows(
                    self.rows,
                    f"A job named “{q.job}” with these folders is already in the queue. Give "
                    "this one another name, or take that one out (the queue's button, right).",
                )
                return False
        self.queue.append(job)
        self.store.save_queue(self.queue)
        self.rows_msg.show_message(
            f"“{job.job}” is in the queue ({count(len(job.names), 'copy', 'copies')}). Set up the next job: open "
            "another source, or change the job name and the recipients. Render Queue makes them one after another.",
            "info",
        )
        self._sync_msg_wrap()
        self._refresh_bar(self.driver.run)
        return True

    def render_queue(self, page_too: bool | None = None) -> bool:
        """Make every job in the queue, in order. `page_too`: whether the job on the page, if it
        is not queued, joins them first (None asks)."""
        if self.driver.busy or not self.queue:
            return False
        self._take_typing()
        typed = self.add_input.text().strip()
        if typed and page_too is not False:
            if self.driver.run.phase is Phase.IDLE and self.facts is not None:
                self._take_name()  # one the list will not take holds the page's own job, not the queue
            else:  # the page holds no job this name could be part of: say so, drop nothing
                self._set_rows(
                    self.rows,
                    f"“{typed}” is still in the box and in none of the queued jobs. Clear "
                    "the box, or put the name in a job of its own, then render the queue.",
                )
                return False
        page = self._page_job()
        if page is not None and page not in self.queue and page_too is None:
            Sheet(
                self,
                "The job on this page is not in the queue",
                f"The queue has {count(len(self.queue), 'job')}. “{page.job}” "
                f"({count(len(page.names), 'copy', 'copies')}), set up on this page, is not one of them. The "
                "page shows each queued job as it is made, so what is set up here now will be replaced.",
                [
                    ("Cancel", None),
                    ("Render the Queue Only", lambda: self.render_queue(False)),
                    ("Add It and Render", lambda: self.render_queue(True)),
                ],
            )
            return False
        if page_too and page is not None and page not in self.queue and not self.add_to_queue():
            return False
        self._queue_run = QueueRun(list(self.queue), len(self.queue))
        self._queue_next()
        return True

    def stop_queue(self) -> None:
        """No further queued job is started (the window is closing). The jobs stay in the queue."""
        self._queue_run = None

    def _queue_next(self) -> None:
        run = self._queue_run
        if run is None or self.driver.busy:
            return
        while run.pending and not run.stopping:
            run.current, run.index = run.pending.pop(0), run.index + 1
            try:
                why = self._queue_start(run.current)
            except Exception as e:
                why = f"It could not be prepared ({e})."
            if why is None:
                return
            run.failed.append((run.current, why))
        self._queue_finish(cancelled=run.stopping)

    def _queue_start(self, job: MarkJob) -> str | None:
        """Show a queued job on the page and start making it; or say why it cannot be started. It
        is checked again as a job rendered from the page is (its Pre-filter, its names' files, room
        on the drive): things may have changed since it was queued, the jobs before it among them."""
        if not job.source.exists():
            return f"Its source is not there any more ({job.source})."
        if not self.show_job(job):
            return self.source_msg.text.text() or "Its source cannot be read."
        ready = self._job_ready()
        if ready is None:
            return self.rows_msg.text.text()
        if ready != job:
            return (
                "It cannot be put on the page as it was queued. Take it out of the queue and set it up again."
            )
        return None if self._start(job) else "The engine did not start."

    def show_job(self, job: MarkJob) -> bool:
        """Put a job on the page: its source, recipients and every setting. False if its source
        cannot be read (the Film panel says why)."""
        if not self.load_source(job.source):
            return False
        self.add_input.clear()  # a name typed for the job that was here is not this one's
        self._auto_job = ""
        self.job_name.setText(job.job)
        self.copies.set_path(job.copies_dir)
        self.keys.set_path(job.keys_dir)
        self._folders_changed()
        self.visible.setChecked(job.visible)
        self.header.setText(job.header or "")
        self.footer.setText(job.footer or "")
        self.set_look(job.card)
        if self.encoder.findData(job.encoder) < 0:  # not found on this computer (yet): the render says so
            self.encoder.addItem(ENCODER_LABEL.get(job.encoder, job.encoder), job.encoder)
        self.encoder.setCurrentIndex(self.encoder.findData(job.encoder))
        self.crf.setValue(job.crf)
        self.parallel.setValue(job.parallel)
        self.save_reference.setChecked(job.save_reference)
        self._alpha = job.alpha
        self.pattern.setValue((round(job.seg_seconds, 2), job.tiles))
        self._mark_changed()
        self.pre_filter.setText(job.pre_filter or "")
        self._pre_filter_changed()
        self.audio.setChecked(job.audio and self.audio.isEnabled())
        self._set_rows(tuple(RecipientRow(n) for n in job.names))
        self.viewer.set_recipients(list(job.names))
        return True

    def _queue_job_ended(self, ev) -> None:
        """The job in hand ended. It leaves the queue if its copies are made: it finished, or it
        was stopped hard with every copy and its key in place. A stop that was asked for holds
        whatever the job ended as: a render in its last step may finish though Cancel came."""
        run = self._queue_run
        if isinstance(ev, Finished) or self._made_anyway:
            run.made.append(run.current)
            self.queue = [q for q in self.queue if q != run.current]
            self.store.save_queue(self.queue)
        elif isinstance(ev, Failed):
            run.failed.append((run.current, ev.problem.message))
        if run.stopping or isinstance(ev, CancelledEv):
            self._queue_finish(cancelled=True)
        else:
            QTimer.singleShot(0, self._queue_next)

    def _queue_finish(self, cancelled: bool = False) -> None:
        run, self._queue_run = self._queue_run, None
        made, left = count(len(run.made), "job"), count(len(self.queue), "job")
        if cancelled:
            text, tone = (
                (
                    f"Queue stopped: {made} made. "
                    + (
                        f"{left} still in the queue, starting with “{self.queue[0].job}”. Render Queue goes "
                        "on from there."
                        if self.queue
                        else "Nothing is left in the queue."
                    )
                ),
                "warning",
            )
        elif run.failed:
            text, tone = (
                (
                    f"Queue finished: {len(run.made)} of {count(run.total, 'job')} made. Still in the queue: "
                    + " ".join(f"“{j.job}”: {why}" for j, why in run.failed)
                ),
                "warning",
            )
        else:
            text, tone = (
                (
                    f"Queue finished: {made} made. Each job's copies are in its copies folder, and its key "
                    "in its keys folder: keep the keys private."
                ),
                "info",
            )
        self.rows_msg.show_message(text, tone)
        self._sync_msg_wrap()
        self._refresh_bar(self.driver.run)

    def show_queue(self) -> QMenu:
        """The queue as a menu at its button: each job with Edit and Remove, and Clear."""
        menu = QMenu(self)
        head = menu.addAction(f"{count(len(self.queue), 'job')} in the queue, made in this order")
        head.setEnabled(False)
        for i, job in enumerate(self.queue):
            sub = menu.addMenu(
                f"{i + 1}.   {job.job}   ·   {count(len(job.names), 'copy', 'copies')}   ·   "
                f"{job.source.name}"
            )
            sub.addAction("Edit (take it out of the queue)", partial(self.edit_queued, job))
            sub.addAction("Remove from the Queue", partial(self.remove_queued, job))
        menu.addSeparator()
        menu.addAction("Clear the Queue", self.clear_queue)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.queue_view_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))
        return menu

    def remove_queued(self, job: MarkJob) -> None:
        if not self.driver.busy:
            self.queue = [q for q in self.queue if q != job]
            self.store.save_queue(self.queue)
            self._refresh_bar(self.driver.run)

    def edit_queued(self, job: MarkJob) -> None:
        """Back onto the page, to change it and queue it again."""
        if not self.driver.busy and self.show_job(job):
            self.remove_queued(job)
            self.rows_msg.show_message(
                f"“{job.job}” is out of the queue and on this page. Change it, then Add to "
                "Queue again" + ("." if self.queue else ", or render it now."),
                "info",
            )
            self._sync_msg_wrap()

    def clear_queue(self) -> None:
        if not self.driver.busy:
            self.queue = []
            self.store.save_queue(self.queue)
            self._refresh_bar(self.driver.run)

    def _estimate(self) -> RenderEstimate:
        return estimate_render(
            self.facts, len(self.rows), self.encoder.currentData() or "x264", self.crf.value()
        )

    def _preflight(self) -> str:
        enc = self.encoder.currentData() or "x264"
        return (
            f"H.264 MP4 ({ENCODER_NAME.get(enc, enc)})   ·   about {size_text(self._estimate().bytes)} in total "
            "(estimate)   ·   finished copies appear when all are done"
        )

    def cancel(self) -> None:
        self.driver.cancel()

    @property
    def outcome(self) -> RenderOutcome | None:
        return self.driver.run.outcome

    def reveal_copies(self) -> None:
        if self.outcome and self.outcome.copies:
            reveal(self.outcome.copies[0])
        elif self.copies.path():
            reveal(self.copies.path())

    def _on_run(self, run: Run, ev) -> None:
        if run.phase is Phase.CANCELLING and self._queue_run is not None:
            self._queue_run.stopping = True  # however this job ends, the queue goes no further
        if run.phase is Phase.IDLE:
            self.rows = rows_after(self.rows, Phase.IDLE)
            self._refresh_rows()
            self.rows_msg.clear()
            self._sync_msg_wrap()
        elif isinstance(ev, Progressed):
            self.rows = rows_for_progress(self.rows, ev)
            self._refresh_rows()
        elif isinstance(ev, Finished):
            self.rows = rows_after(self.rows, Phase.DONE)
            self._refresh_rows()
            n = len(ev.outcome.copies)
            note = ev.outcome.reference_note
            self.rows_msg.show_message(
                f"{n} {'copy' if n == 1 else 'copies'} ready in {self.job.copies_dir}. "
                f"The key is in {self.job.keys_dir}: keep it private." + (f" {note}" if note else ""),
                "warning" if note else "info",
            )
            self._sync_msg_wrap()
            self.job_made.emit(
                LibraryEntry(
                    ev.outcome.manifest.resolve(),
                    self.job.job,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                    self.job.source.resolve(),
                    self.job.names,
                    self.job.copies_dir.resolve(),
                )
            )
        elif (
            isinstance(ev, (Failed, CancelledEv))
            and (kept := self._kept_after(ev)) is not None
            and kept.anything
        ):
            self._show_kept(kept, ev)
        elif isinstance(ev, Failed):
            self.rows = rows_after(self.rows, Phase.FAILED)
            self._refresh_rows()
            self._show_problem(ev.problem, ev.leftovers, kept.unproven if kept else ())
        elif isinstance(ev, CancelledEv):
            self.rows = rows_after(self.rows, Phase.CANCELLED)
            self._refresh_rows()
            empty = kept.unproven if kept else ()
            if ev.leftovers:
                self.rows_msg.show_message(
                    "Render cancelled, but some partial files could not be removed yet: "
                    f"{ev.leftovers[0]}. Delete them once nothing is using them." + unproven_words(empty),
                    "warning",
                    ("Show", lambda: reveal(ev.leftovers[0])),
                )
            elif empty:
                self.rows_msg.show_message(
                    "Render cancelled. No copies were kept." + unproven_words(empty),
                    "warning",
                    ("Show", lambda: reveal(empty[0])),
                )
            else:
                self.rows_msg.show_message("Render cancelled. No copies were kept.", "info")
            self._sync_msg_wrap()
        if isinstance(ev, (Finished, Failed, CancelledEv)) and self._record is not None:
            self._record.unlink(missing_ok=True)
            self._record = None
        self._refresh_bar(run)
        self.busy_changed.emit(run.busy)
        if self._queue_run is not None and isinstance(ev, (Finished, Failed, CancelledEv)):
            self._queue_job_ended(ev)

    def _kept_after(self, ev) -> Kept | None:
        """After a hard stop (killed after Cancel, or crashed: the engine had no last word), what
        the run had already published, and the empty files at its names it cannot prove its own. An
        engine that stops on its own removes all it made, so there is nothing to find then."""
        if isinstance(ev, Failed) and ev.problem.kind is not ProblemKind.ENGINE_CRASHED:
            return None
        try:
            return kept_after_stop(self.job)
        except OSError:
            return None

    def _show_kept(self, kept: Kept, ev) -> None:
        cancelled = isinstance(ev, CancelledEv)
        made = set(self.job.names) - set(kept.missing)
        stopped = RowStatus.CANCELLED if cancelled else RowStatus.FAILED
        self.rows = tuple(
            replace(
                r,
                status=RowStatus.DONE if r.name in made else stopped,
                progress=1.0 if r.name in made else 0.0,
            )
            for r in self.rows
        )
        self._refresh_rows()
        text, tone, self._stop_bar = kept_words(kept, self.job.copies_dir, self.job.keys_dir, cancelled)
        if ev.leftovers:
            text += (
                f" Some of its partial files could not be removed yet: {ev.leftovers[0]}. Delete them once "
                "nothing is using them."
            )
        shown = kept.copies[0] if kept.copies else kept.key
        self.rows_msg.show_message(text, tone, ("Show", lambda: reveal(shown)))
        self._sync_msg_wrap()
        self._made_anyway = kept.complete
        if kept.complete:  # a finished job, as after any render that ends normally
            self.job_made.emit(
                LibraryEntry(
                    kept.key.resolve(),
                    self.job.job,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                    self.job.source.resolve(),
                    self.job.names,
                    self.job.copies_dir.resolve(),
                )
            )

    def _show_problem(self, p, leftovers: tuple[Path, ...] = (), unproven: tuple[Path, ...] = ()) -> None:
        text, action = p.message, None
        if leftovers:
            text += (
                f" Some of its partial files could not be removed yet: {leftovers[0]}. Delete them once "
                "nothing is using them."
            )
            action = ("Show", lambda: reveal(leftovers[0]))
        if unproven:
            text += unproven_words(unproven)
            action = action or ("Show", lambda: reveal(unproven[0]))
        if p.kind is ProblemKind.LOCKED and p.path:
            action = ("Show Lock File", lambda: reveal(p.path))
        elif p.kind is ProblemKind.NAME_TOO_LONG and p.text in self._names():
            i = self._names().index(p.text)  # only this name failed: the others are ready to go again
            self.rows = tuple(
                RecipientRow(r.name, RowStatus.FAILED if j == i else RowStatus.READY)
                for j, r in enumerate(self.rows)
            )
            self._refresh_rows()
            self.table.selectRow(i)
        elif p.kind is ProblemKind.KEYS_FOLDER:
            action = ("Choose Keys Folder", self.keys.choose)
        self.rows_msg.show_message(text, "error", action)
        self._sync_msg_wrap()

    def _refresh_bar(self, run: Run) -> None:
        busy = run.busy
        queued, making = len(self.queue), self._queue_run
        typed = bool(self.add_input.text().strip())  # a name not yet added: Render adds it
        some = bool(
            self.facts and (self.rows or typed)
        )  # a film and someone to get a copy: something to make
        self.render_btn.setEnabled(not busy and (some or bool(queued)))
        n = len(self.rows)
        self.render_btn.setText(
            f"Render Queue ({queued})"
            if queued
            else f"Render {count(n, 'Copy', 'Copies')}"
            if n
            else "Render Copies"
        )
        self.render_btn.setToolTip(
            f"Make every job in the queue, one after another ({shortcut('Ctrl+R')})"
            if queued
            else f"Make one marked copy per recipient ({shortcut('Ctrl+R')})"
        )
        self.queue_btn.setEnabled(not busy and some)
        self.queue_view_btn.setVisible(bool(queued))
        self.queue_view_btn.setEnabled(not busy)
        self.queue_view_btn.setText(f"Queue: {queued}")
        if queued != self._queue_shown:
            self._queue_shown = queued
            self.queue_changed.emit(queued)
        self.cancel_btn.setEnabled(run.phase is Phase.RUNNING)
        self.model.editable = not busy
        self.reveal_btn.setVisible(run.phase is Phase.DONE)
        for w in (
            self.add_input,
            self.add_btn,
            self.paste_btn,
            self.import_btn,
            self.drop,
            self.inspector_body,
        ):
            w.setEnabled(not busy)
        self.remove_btn.setEnabled(not busy and bool(self.table.selectionModel().selectedRows()))
        if run.phase is Phase.RUNNING:
            words = STAGE_WORDS.get(run.stage, "Starting the engine")
            if making is not None:
                words = f"Job {making.index} of {making.total}   ·   {making.current.job}   ·   {words}"
            self.bar.show_progress(
                run.done, f"{words}   ·   {run.done:.0%}", duration_text(run.seconds_left(time.monotonic()))
            )
        elif run.phase is Phase.CANCELLING:
            self.bar.show_progress(run.done, "Cancelling: removing partial copies…")
        elif run.phase is Phase.DONE:
            self.bar.show_progress(1, f"{n} {'copy' if n == 1 else 'copies'} made", "", "done")
        elif run.phase is Phase.FAILED:
            self.bar.show_progress(
                run.done, self._stop_bar or "Render stopped: see the message above", "", "failed"
            )
        elif run.phase is Phase.CANCELLED:
            self.bar.show_progress(
                0,
                self._stop_bar or ("Cancelled. No copies were kept." if not run.leftovers else "Cancelled."),
            )
        elif queued:
            copies = sum(len(q.names) for q in self.queue)
            page = self._page_job()
            self.bar.show_progress(
                0,
                f"{count(queued, 'job')} in the queue   ·   {count(copies, 'copy', 'copies')}",
                "",
                "",
                "Render Queue makes them one after another"
                + (
                    "   ·   the job on this page is not in the queue"
                    if page is not None and page not in self.queue
                    else ""
                ),
            )
        elif self.facts and n:
            self.bar.show_progress(
                0, f"Ready to make {n} {'copy' if n == 1 else 'copies'}", "", "", self._preflight()
            )
        elif self.facts and typed:
            self.bar.show_progress(0, "Press Enter to add the name (Render adds it too)")
        elif self.facts:  # the one next thing to do, and where it is
            self.bar.show_progress(0, "Next: add who gets a copy (2, on the left)")
        else:
            self.bar.show_progress(0, ("Next" if n else "Start here") + ": open the film (1, top left)")

    def tick(self) -> None:
        if self.driver.run.phase is Phase.RUNNING:
            self._refresh_bar(self.driver.run)

    # ---------- layout memory ----------

    # The keys end in 3 since the people who get a copy moved under the film (0.11.0): sizes
    # stored for the panels as they were would be given to the wrong ones.
    LAYOUT = (("mark/left3", "left"), ("mark/main3", "main"))

    def save_layout(self) -> None:
        for key, name in self.LAYOUT:
            self.store.save_layout(key, getattr(self, name).saveState())

    def restore_layout(self) -> None:
        for key, sp in ((key, getattr(self, name)) for key, name in self.LAYOUT):
            st = self.store.layout(key)
            if st is not None:
                sp.restoreState(st)
