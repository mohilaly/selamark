"""Mark page: source, viewer, inspector, recipients and the render bar."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import replace
from datetime import date, datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLineEdit, QScrollArea, QSpinBox, QSplitter,
                               QStyledItemDelegate, QStyleOptionViewItem, QTableView, QVBoxLayout, QWidget)

from sela_mark.embed import Settings
from sela_mark.errors import NoFfmpeg
from sela_mark.video import available_filters

from . import engine, thumbs
from .driver import RunDriver
from .model import (CARD_EVERY_S, CARD_FADE_S, CARD_MEET, CARD_OPACITY, CARD_PLACES, CARD_SHOW_S, CARD_SIZE, CARD_XY,
                    ENCODER_LABEL, ENCODER_NAME, STAGE_WORDS, CancelledEv, CardLook, ClipFacts, Failed, Finished, Kept,
                    LibraryEntry, MarkJob, Phase, Preferences, ProblemKind, Progressed, RecipientRow, RenderEstimate,
                    RenderOutcome, RowStatus, Run, add_names, clock_text, duration_text, estimate_render,
                    folder_problem, job_problems, kept_words, parse_names, remove, rename, rows_after, rows_for_progress,
                    pre_filter_problem, size_text, span_text, suggest_job, unproven_words)
from .runner import EngineProcess, kept_after_stop, record_render, render_leftovers, run_render
from .store import Store
from .theme import C
from .viewer import Viewer
from .widgets import (REMOVE_KEY, ActionBar, DropZone, EmptyState, FactsGrid, InlineMessage, Panel, PathField,
                      Section, Sheet, button, eat_wheel, form, label, reveal, set_prop, shortcut, table_header,
                      tool_button)

VIDEO_FILTER = "Video files (*.mp4 *.mov *.mxf *.mkv *.avi *.m4v *.webm *.mpg *.ts);;All files (*)"
STATUS_COLOR = {RowStatus.READY: C["dim"], RowStatus.QUEUED: C["faint"], RowStatus.ENCODING: C["accent"],
                RowStatus.CHECKING: C["accent"], RowStatus.DONE: C["green"], RowStatus.FAILED: C["red"],
                RowStatus.CANCELLED: C["faint"]}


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


def facts_text(f: ClipFacts) -> dict[str, str]:
    return {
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
        self.copies: tuple[Path, ...] = ()     # the finished copies, once a render is done
        self.editable = True
        self.pictures = pictures
        pictures.ready.connect(self._picture_ready)

    def set_rows(self, rows: tuple[RecipientRow, ...], files: list[str], copies: tuple[Path, ...] = ()) -> None:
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
                self.dataChanged.emit(self.index(i, 2), self.index(i, 2))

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
        if role == Qt.ItemDataRole.ToolTipRole and col == 1:
            return "Double-click to rename"
        if role == Qt.ItemDataRole.DecorationRole and col == 2 and index.row() < len(self.copies):
            return thumbs.icon(self.pictures, self.copies[index.row()])
        if role == Qt.ItemDataRole.ToolTipRole and col == 2 and index.row() < len(self.copies):
            return thumbs.tooltip(self.pictures, self.copies[index.row()],
                                  f"Copy for {r.name}\n{self.files[index.row()]}")
        if role == Qt.ItemDataRole.ToolTipRole and col == 2 and index.row() < len(self.files):
            return f"Copy for {r.name}\n{self.files[index.row()]}"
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
    """Status text with a thin progress line while a copy is being made."""

    def paint(self, p: QPainter, opt: QStyleOptionViewItem, index: QModelIndex) -> None:
        super().paint(p, opt, index)
        status = index.siblingAtColumn(3).data()
        if status not in (RowStatus.ENCODING.value, RowStatus.CHECKING.value):
            return
        prog = float(index.data(Qt.ItemDataRole.UserRole) or 0)
        r = QRectF(opt.rect).adjusted(78, 0, -10, 0)
        bar = QRectF(r.left(), r.center().y() - 2, r.width(), 4)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(bar, 2, 2)
        p.setBrush(QColor(C["accent"]))
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * prog, 4), 2, 2)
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


class MarkPage(QWidget):
    job_made = Signal(object)              # LibraryEntry
    card_default_saved = Signal(object)    # Preferences: this card is what new jobs start with
    busy_changed = Signal(bool)

    def __init__(self, store: Store, prefs: Preferences):
        super().__init__()
        self.store, self.prefs = store, prefs
        self.facts: ClipFacts | None = None
        self.rows: tuple[RecipientRow, ...] = ()
        self.job: MarkJob | None = None
        self._record: Path | None = None    # the running render's record (runner.record_render)
        self._stop_bar: str | None = None   # what the bar says after a hard stop that kept copies
        self._auto_job = ""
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

        self.drop = DropZone("Drop a source video", f"or click to browse ({shortcut('Ctrl+O')})")
        self.drop.dropped.connect(self.load_source)
        self.drop.browse.connect(self.browse_source)
        self.facts_grid = FactsGrid(["File", "Folder", "Picture", "Frame rate", "Duration", "Scan", "Audio", "Size"],
                                    paths=("File", "Folder"))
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
        self.source_panel = Panel("Source", src_body, [tool_button("", "folder", f"Open source ({shortcut('Ctrl+O')})", "tool",
                                                                   self.browse_source)])
        self.source_panel.setMinimumWidth(230)

        self.viewer = Viewer()
        self.viewer.card_changed.connect(self._select_row_named)
        self.viewer.card_moved.connect(self._card_dragged)

        self.inspector = self._build_inspector()

        self.top = QSplitter(Qt.Orientation.Horizontal)
        self.top.setChildrenCollapsible(False)
        self.top.addWidget(self.source_panel)
        self.top.addWidget(self.viewer)
        self.top.addWidget(self.inspector)
        self.top.setStretchFactor(0, 0)
        self.top.setStretchFactor(1, 1)
        self.top.setStretchFactor(2, 0)
        self.top.setSizes([280, 900, 330])

        self.recipients = self._build_recipients()

        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.top)
        self.split.addWidget(self.recipients)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setSizes([620, 300])
        root.addWidget(self.split, 1)

        self.render_btn = button("Render All", "primary", "render", self.render, C["on_accent"])
        self.render_btn.setToolTip(f"Make one marked copy per recipient ({shortcut('Ctrl+R')})")
        self.cancel_btn = button("Cancel", "danger", None, self.cancel)
        self.reveal_btn = button("Reveal Copies", None, "reveal", self.reveal_copies)
        self.bar = ActionBar(self.render_btn, self.cancel_btn, [self.reveal_btn])
        root.addWidget(self.bar)

    def _build_inspector(self) -> QWidget:
        self.visible = QCheckBox("Show the recipient's name on the picture")
        self.header = QLineEdit()
        self.header.setPlaceholderText("Small line above the name (optional)")
        self.footer = QLineEdit()
        self.footer.setPlaceholderText("Bottom line; {name} becomes the name")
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

        def row(*widgets) -> QWidget:
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            for x in widgets:
                lay.addWidget(x, 1)
            return w
        self.card_place = eat_wheel(QComboBox())
        self.card_place.addItems([n for n, _, _ in CARD_PLACES] + ["Custom"])
        self.card_place.setToolTip("Where the name sits. You can also drag the name in the viewer.")
        self.card_place.activated.connect(self._place_picked)
        percent = (CARD_XY[0] * 100, CARD_XY[1] * 100)
        self.card_x = spin(StepBox(), percent, 1, " %", 1, "The name's centre, from the left edge")
        self.card_y = spin(QDoubleSpinBox(), percent, 1, " %", 1, "The name's centre, from the top edge")
        self.card_both = QCheckBox("Also on the opposite side")
        self.card_both.setToolTip("A second name, mirrored on the other side of the picture")
        self.card_both.toggled.connect(self._look_edited)
        self.card_size = spin(QSpinBox(), CARD_SIZE, 5, " %", tip="Every line of the card. At 100% the name is "
                                                                   "11% of the picture's height.")
        self.card_opacity = spin(QSpinBox(), CARD_OPACITY, 1, " %", tip="How solid the name is. The header and "
                                                                         "footer stay a little stronger.")
        self.card_when = eat_wheel(QComboBox())
        self.card_when.addItems(["All the time", "Now and then"])
        self.card_when.setToolTip("Whether the card stays on the picture or comes and goes")
        self.card_when.currentIndexChanged.connect(self._look_edited)
        self.card_show = spin(QDoubleSpinBox(), CARD_SHOW_S, 1, " s", 1, "How long the card stays each time")
        self.card_every = spin(QDoubleSpinBox(), CARD_EVERY_S, 5, " s", 1, "How often it comes: the card shows at "
                                                                           "the start of every stretch this long")
        self.card_fade = spin(QDoubleSpinBox(), CARD_FADE_S, 0.5, " s", 1, "How long it takes to fade in, and to "
                                                                           "fade out. 0 cuts.")
        self.card_when_note = label("", "hint", wrap=True)
        self.card_default_btn = button("Save as Default", None, None, self._save_card_default)
        self.card_default_btn.setToolTip("New jobs start with this card: its lines, look and timing")
        self.card_reset_btn = button("Reset", None, None, self._reset_card)
        self.card_reset_btn.setToolTip("Back to the look SELAMARK comes with: a name on each side, all the time")
        self.card_widgets = [self.header, self.footer, self.card_place, self.card_x, self.card_y, self.card_both,
                             self.card_size, self.card_opacity, self.card_when, self.card_show, self.card_every,
                             self.card_fade, self.card_default_btn, self.card_reset_btn]
        self._look = CardLook()
        vis = form([self.visible, ("Header", self.header), ("Footer", self.footer),
                    ("Position", self.card_place), ("Across, down", row(self.card_x, self.card_y)), self.card_both,
                    ("Size", self.card_size), ("Opacity", self.card_opacity),
                    ("Show", self.card_when), ("For", self.card_show), ("Every", self.card_every),
                    ("Fade", self.card_fade), self.card_when_note,
                    row(self.card_default_btn, self.card_reset_btn),
                    label("The same card is drawn on every copy, with each recipient's own name. Drag the name "
                          "in the viewer to place it. The hidden mark is on every frame, whatever the card does.",
                          "hint", wrap=True)])

        self.alpha = eat_wheel(QDoubleSpinBox())
        self.alpha.setRange(0.6, 2.4)
        self.alpha.setSingleStep(0.1)
        self.alpha.setDecimals(1)
        self.alpha.setSuffix("  grey levels")
        self.alpha.valueChanged.connect(self._edited)
        self.seg = eat_wheel(QDoubleSpinBox())
        self.seg.setRange(0.5, 4.0)
        self.seg.setSingleStep(0.5)
        self.seg.setDecimals(1)
        self.seg.setSuffix("  s")
        self.seg.valueChanged.connect(self._edited)
        self.pre_filter = QLineEdit()
        self.pre_filter.setPlaceholderText("e.g. delogo=x=1:y=238:w=262:h=40")
        self.pre_filter.editingFinished.connect(self._pre_filter_changed)
        self.pre_filter_msg = InlineMessage()
        mark = form([label("A hidden fingerprint, different for every recipient, is added to the whole "
                           "picture. In the bench it survives re-encoding, scaling and cropping. Phone "
                           "recording of a screen is tested on simulated recordings only: a real camera "
                           "recording may come back “mark not found”.", "hint", wrap=True),
                     ("Strength", self.alpha), ("Segment", self.seg), ("Pre-filter", self.pre_filter),
                     self.pre_filter_msg,
                     label("Defaults are the tested settings (1.2 grey levels, 1 s). Change them only "
                           "if you know why.", "hint", wrap=True)])

        self.job_name = QLineEdit()
        self.job_name.setPlaceholderText("Short name: letters, digits, _ . -")
        self.job_name.textChanged.connect(self._job_changed)
        self.copies = PathField("Copies folder", placeholder="Where the copies go")
        self.copies.changed.connect(lambda _: self._folders_changed())
        self.keys = PathField("Keys folder", placeholder="Private folder for the secret key")
        self.keys.changed.connect(lambda _: self._folders_changed())
        keys_row = QWidget()
        kr = QVBoxLayout(keys_row)
        kr.setContentsMargins(0, 0, 0, 0)
        kr.setSpacing(4)
        kr.addWidget(self.keys)
        tag_row = QHBoxLayout()
        tag_row.setSpacing(6)
        tag = label("PRIVATE", "private")
        tag_row.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
        tag_row.addWidget(label("Holds the secret key. Never share it.", "hint", wrap=True), 1,
                          Qt.AlignmentFlag.AlignTop)
        kr.addLayout(tag_row)
        self.encoder = eat_wheel(QComboBox())
        self.encoder.currentIndexChanged.connect(self._edited)
        self.crf = eat_wheel(QSpinBox())
        self.crf.setRange(10, 30)
        self.crf.valueChanged.connect(self._edited)
        self.crf.setToolTip("Lower is higher quality and bigger files. 17 looks the same as the source.")
        self.parallel = eat_wheel(QSpinBox())
        self.parallel.setRange(1, 16)
        self.parallel.valueChanged.connect(self._edited)
        self.parallel.setToolTip("How many copies are encoded together from one read of the source")
        self.folder_msg = InlineMessage()
        out = form([("Job name", self.job_name), ("Copies", self.copies), ("Keys", keys_row), self.folder_msg,
                    ("Encoder", self.encoder), ("Quality", self.crf), ("Parallel", self.parallel)])

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sections = [Section("Output", out), Section("Visible watermark", vis), Section("Forensic mark", mark, False)]
        for s in self.sections:
            lay.addWidget(s)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        panel = Panel("Inspector", scroll)
        panel.setMinimumWidth(300)
        self.inspector_body = body
        return panel

    def _build_recipients(self) -> QWidget:
        self.add_input = QLineEdit()
        self.add_input.setPlaceholderText("Type a name and press Enter")
        self.add_input.setFixedWidth(260)
        self.add_input.returnPressed.connect(self.add_from_input)
        self.add_btn = tool_button("Add", "add", "Add the typed name", "tool", self.add_from_input)
        paste = shortcut(QKeySequence.StandardKey.Paste)
        self.paste_btn = tool_button("Paste List", "paste", f"Add one name per line from the clipboard ({paste})",
                                     "tool", self.paste_names)
        self.import_btn = tool_button("Import", "import", "Add names from a CSV or TXT file", "tool",
                                      self.import_names)
        self.remove_btn = tool_button("Remove", "remove", f"Remove the selected recipients ({shortcut(REMOVE_KEY)})",
                                      "tool", self.remove_selected)
        self.thumbs = thumbs.Thumbs(self.store.data_dir / "thumbs")
        self.model = RecipientsModel(self.thumbs)
        self.model.rename_requested.connect(self.rename_row)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(3, StatusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                   QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setWordWrap(False)
        h = table_header(self.table)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(2, 300)
        self.table.setColumnWidth(3, 190)
        self.table.setIconSize(QSize(48, 27))
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        for key in (QKeySequence.StandardKey.Delete, QKeySequence(Qt.Key.Key_Backspace)):   # a Mac's delete key
            QShortcut(key, self.table, self.remove_selected, context=Qt.ShortcutContext.WidgetShortcut)
        self.empty = EmptyState("page-jobs", "No recipients yet",
                                f"Type a name above and press Enter, paste a list ({paste}),\n"
                                "or import a CSV or TXT file. Each recipient gets their own copy.")
        self.rows_msg = InlineMessage()

        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(0)
        b.addWidget(self.table, 1)
        b.addWidget(self.empty, 1)
        msg_wrap = QWidget()
        mw = QVBoxLayout(msg_wrap)
        mw.setContentsMargins(10, 6, 10, 6)
        mw.addWidget(self.rows_msg)
        self.msg_wrap = msg_wrap
        b.addWidget(msg_wrap)
        panel = Panel("Recipients", body, [self.add_input, self.add_btn, self.paste_btn, self.import_btn,
                                          self.remove_btn])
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
            self.alpha.setValue(1.2)
            self.seg.setValue(1.0)
        self.set_encoders([p.encoder] if first else [self.encoder.itemData(i) for i in range(self.encoder.count())],
                          p.encoder)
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
            self._edited()

    # ---------- source ----------

    def browse_source(self) -> None:
        got, _ = QFileDialog.getOpenFileName(self, "Open source video", self.store.last_folder("source"), VIDEO_FILTER)
        if got:
            self.load_source(Path(got))

    def load_source(self, path: Path) -> bool:
        if self.driver.busy:
            return False
        self.source_msg.clear()
        try:
            facts = engine.clip_facts(path)
        except Exception as e:      # noqa: BLE001 - any unreadable file is a message, not a crash
            self.source_msg.show_message(engine.explain(e).message)
            return False
        self.store.save_last_folder("source", path)
        self.facts = facts
        self.facts_grid.set(facts_text(facts))
        self.drop.set_text(facts.path.name, "Drop another video to replace it")
        self.viewer.load(facts, self.pre_filter.text().strip() or None)
        self._card_settings_changed()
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
            self._set_rows(self.rows, "The clipboard has no names. Copy a column of names (one per line) first.")
            return
        self.add_names(names)

    def import_names(self, path: Path | None = None) -> None:
        if path is None:
            got, _ = QFileDialog.getOpenFileName(self, "Import recipients", self.store.last_folder("names"),
                                                 "Name lists (*.csv *.txt);;All files (*)")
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
            self._set_rows(self.rows, f"{path.name} has no names in it. Put one name per line, or names in the "
                                      "first column of a CSV.")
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
            files = [f for _, f in engine.output_names(self.job_name.text().strip(), self._names())] if self.rows else []
        except ValueError:
            files = ["–"] * len(self.rows)
        done = self.outcome is not None and self.rows and all(r.status is RowStatus.DONE for r in self.rows)
        self.model.set_rows(self.rows, files, self.outcome.copies if done else ())
        self.table.verticalHeader().setDefaultSectionSize(34 if done else 24)
        has = bool(self.rows)
        self.table.setVisible(has)
        self.empty.setVisible(not has)
        self.recipients_panel.set_count(len(self.rows) or None)
        self._refresh_bar(self.driver.run)

    # ---------- inspector ----------

    def preview_settings(self) -> Settings:
        return Settings(header=self.header.text().strip() or None, footer=self.footer.text().strip() or None,
                        **self._look.settings())

    # The card's look: `_look` holds it; the controls show it and change it.

    def look(self) -> CardLook:
        return self._look

    def set_look(self, look: CardLook) -> None:
        """Show `look` in the controls and on the viewer's card."""
        self._look = look = look.valid()
        boxes = (self.card_place, self.card_x, self.card_y, self.card_both, self.card_size, self.card_opacity,
                 self.card_when, self.card_show, self.card_every, self.card_fade)
        for w in boxes:
            w.blockSignals(True)
        self.card_place.setCurrentText(look.place)
        self.card_x.setValue(look.x * 100)
        self.card_y.setValue(look.y * 100)
        self.card_both.setChecked(look.both)
        self.card_size.setValue(look.size)
        self.card_opacity.setValue(look.opacity)
        self.card_when.setCurrentIndex(1 if look.timed else 0)
        self.card_show.setValue(look.show_s)
        self.card_every.setValue(look.every_s)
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
        self.set_look(CardLook(x, y, self.card_both.isChecked(), self.card_size.value(), self.card_opacity.value(),
                               self.card_when.currentIndex() == 1, self.card_show.value(), self.card_every.value(),
                               self.card_fade.value()))

    def _place_picked(self, i: int) -> None:
        if i < len(CARD_PLACES):
            _, x, y = CARD_PLACES[i]
            self.set_look(replace(self._look, x=x, y=y))
        else:
            self.card_place.setCurrentText(self._look.place)      # "Custom" is where a drag or a typed spot leaves it

    def _card_dragged(self, x: float, y: float) -> None:
        if not self.driver.busy:        # the copies being made have the card they started with
            self.set_look(replace(self._look, x=x, y=y))

    def _reset_card(self) -> None:
        self.set_look(CardLook())

    def _save_card_default(self) -> None:
        """New jobs start with this card. The main window keeps the preferences and stores them."""
        self.card_default_saved.emit(replace(self.prefs, visible=self.visible.isChecked(),
                                             header=self.header.text().strip(), footer=self.footer.text().strip(),
                                             card=self._look))
        self.card_when_note.setText("Saved: new jobs start with this card.")

    def _edited(self) -> None:
        self.driver.edited()
        self._refresh_bar(self.driver.run)

    def _card_settings_changed(self) -> None:
        on, look = self.visible.isChecked(), self._look
        for w in self.card_widgets:
            w.setEnabled(on)
        for w in (self.card_show, self.card_every, self.card_fade):
            w.setEnabled(on and look.timed)
        self.card_when_note.setText(
            f"On the picture for {look.show_s:g} s at the start of every {look.every_s:g} s"
            + (f", fading in and out over {look.fade_s:g} s" if look.fade_s else "")
            + ". Play the viewer to see it come and go." if look.timed else "")
        self.viewer.set_card_settings(self.preview_settings(), on)
        self._edited()

    def _pre_filter_problem(self) -> str | None:
        """A Pre-filter naming filters the bundled ffmpeg lacks, said when it is entered."""
        try:
            have = available_filters()
        except (OSError, NoFfmpeg, subprocess.SubprocessError):
            have = None             # no ffmpeg to ask: the render says so itself
        return pre_filter_problem(self.pre_filter.text(), have)

    def _pre_filter_changed(self) -> None:
        why = self._pre_filter_problem()
        set_prop(self.pre_filter, "invalid", bool(why))
        if why:
            self.pre_filter_msg.show_message(why)
        else:
            self.pre_filter_msg.clear()
            self.viewer.set_pre_filter(self.pre_filter.text().strip() or None)
        self._edited()

    def _job_changed(self) -> None:
        self._refresh_rows()
        self._edited()

    def _folders_changed(self) -> None:
        self._edited()
        c, k = self.copies.path(), self.keys.path()
        why = folder_problem(c, k) if c and k else None
        set_prop(self.keys.edit, "invalid", bool(why))
        if why:
            self.folder_msg.show_message(why)
        else:
            self.folder_msg.clear()

    # ---------- render ----------

    def current_job(self) -> MarkJob:
        return MarkJob(source=self.facts.path, job=self.job_name.text().strip(), names=tuple(self._names()),
                       copies_dir=self.copies.path(), keys_dir=self.keys.path(), visible=self.visible.isChecked(),
                       header=self.header.text().strip() or None, footer=self.footer.text().strip() or None,
                       card=self._look,
                       encoder=self.encoder.currentData() or "x264", crf=self.crf.value(),
                       parallel=self.parallel.value(), alpha=round(self.alpha.value(), 2),
                       seg_seconds=round(self.seg.value(), 2), pre_filter=self.pre_filter.text().strip() or None,
                       cache_dir=self.store.data_dir / "cache")

    def render(self) -> bool:
        if self.driver.busy:
            return False
        problems = job_problems(self.facts is not None, self.job_name.text().strip(), self.rows, self.copies.path(),
                                self.keys.path())
        if why := self._pre_filter_problem():
            problems.append(why)
        if problems:
            self._set_rows(self.rows, problems[0])
            return False
        job = self.current_job()
        clash = [p for p in engine.expected_outputs(job) if p.exists()]
        if clash:
            self._set_rows(self.rows, f"Job “{job.job}” already has copies or a key here ({clash[0].name}). "
                                      "Give the job a new name, or choose other folders.")
            return False
        est = self._estimate()
        free = free_space(job.copies_dir)
        if free is not None and free < est.space_needed:
            self._set_rows(self.rows, f"Not enough free space for these copies: they need about "
                                      f"{size_text(est.space_needed)} (estimate, with room to spare), and the drive "
                                      f"holding {job.copies_dir} has {size_text(free)} free. Free up space there, "
                                      "or choose another copies folder.")
            return False
        if est.long:
            f, n = self.facts, len(job.names)
            Sheet(self, "This is a long render",
                  f"Making {n} {'copy' if n == 1 else 'copies'} of this {clock_text(f.duration)} source at "
                  f"{f.width}×{f.height} takes {span_text(est.seconds)} and needs about {size_text(est.bytes)} "
                  f"of disk (estimates). The finished copies appear in {job.copies_dir} when all are done.",
                  [("Cancel", None), ("Render", lambda: self._start(job))])
            return False
        return self._start(job)

    def _start(self, job: MarkJob) -> bool:
        if self.driver.busy:
            return False
        self.job = job
        self._stop_bar = None       # what the bar says after a hard stop that kept copies
        self._set_rows(rows_after(self.rows, Phase.IDLE))
        self.viewer.pause()
        target = run_render if self.store.job_key is None else partial(run_render, key=self.store.job_key(job.job))
        started = time.time()
        proc = EngineProcess(target, job, leftovers_of=render_leftovers(job))
        self.driver.start(proc)
        try:        # what to clean up if the app dies with the render; a clean end removes it
            self._record = record_render(self.store.renders_dir, job, (os.getpid(), proc.pid), started)
        except OSError:
            self._record = None
        return True

    def _estimate(self) -> RenderEstimate:
        return estimate_render(self.facts, len(self.rows), self.encoder.currentData() or "x264", self.crf.value())

    def _preflight(self) -> str:
        enc = self.encoder.currentData() or "x264"
        return (f"H.264 MP4 ({ENCODER_NAME.get(enc, enc)})   ·   about {size_text(self._estimate().bytes)} in total "
                "(estimate)   ·   finished copies appear when all are done")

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
            self.rows_msg.show_message(f"{n} {'copy' if n == 1 else 'copies'} ready in {self.job.copies_dir}. "
                                       f"The key is in {self.job.keys_dir}: keep it private.", "info")
            self._sync_msg_wrap()
            self.job_made.emit(LibraryEntry(ev.outcome.manifest.resolve(), self.job.job,
                                            datetime.now().astimezone().isoformat(timespec="seconds"),
                                            self.job.source.resolve(), self.job.names, self.job.copies_dir.resolve()))
        elif isinstance(ev, (Failed, CancelledEv)) and (kept := self._kept_after(ev)) is not None and kept.anything:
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
                self.rows_msg.show_message("Render cancelled, but some partial files could not be removed yet: "
                                           f"{ev.leftovers[0]}. Delete them once nothing is using them."
                                           + unproven_words(empty), "warning",
                                           ("Show", lambda: reveal(ev.leftovers[0])))
            elif empty:
                self.rows_msg.show_message("Render cancelled. No copies were kept." + unproven_words(empty), "warning",
                                           ("Show", lambda: reveal(empty[0])))
            else:
                self.rows_msg.show_message("Render cancelled. No copies were kept.", "info")
            self._sync_msg_wrap()
        if isinstance(ev, (Finished, Failed, CancelledEv)) and self._record is not None:
            self._record.unlink(missing_ok=True)
            self._record = None
        self._refresh_bar(run)
        self.busy_changed.emit(run.busy)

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
        self.rows = tuple(replace(r, status=RowStatus.DONE if r.name in made else stopped,
                                  progress=1.0 if r.name in made else 0.0) for r in self.rows)
        self._refresh_rows()
        text, tone, self._stop_bar = kept_words(kept, self.job.copies_dir, self.job.keys_dir, cancelled)
        if ev.leftovers:
            text += (f" Some of its partial files could not be removed yet: {ev.leftovers[0]}. Delete them once "
                     "nothing is using them.")
        shown = kept.copies[0] if kept.copies else kept.key
        self.rows_msg.show_message(text, tone, ("Show", lambda: reveal(shown)))
        self._sync_msg_wrap()
        if kept.complete:       # a finished job, as after any render that ends normally
            self.job_made.emit(LibraryEntry(kept.key.resolve(), self.job.job,
                                            datetime.now().astimezone().isoformat(timespec="seconds"),
                                            self.job.source.resolve(), self.job.names, self.job.copies_dir.resolve()))

    def _show_problem(self, p, leftovers: tuple[Path, ...] = (), unproven: tuple[Path, ...] = ()) -> None:
        text, action = p.message, None
        if leftovers:
            text += (f" Some of its partial files could not be removed yet: {leftovers[0]}. Delete them once "
                     "nothing is using them.")
            action = ("Show", lambda: reveal(leftovers[0]))
        if unproven:
            text += unproven_words(unproven)
            action = action or ("Show", lambda: reveal(unproven[0]))
        if p.kind is ProblemKind.LOCKED and p.path:
            action = ("Show Lock File", lambda: reveal(p.path))
        elif p.kind is ProblemKind.NAME_TOO_LONG and p.text in self._names():
            i = self._names().index(p.text)         # only this name failed: the others are ready to go again
            self.rows = tuple(RecipientRow(r.name, RowStatus.FAILED if j == i else RowStatus.READY)
                              for j, r in enumerate(self.rows))
            self._refresh_rows()
            self.table.selectRow(i)
        elif p.kind is ProblemKind.KEYS_FOLDER:
            action = ("Choose Keys Folder", self.keys.choose)
        self.rows_msg.show_message(text, "error", action)
        self._sync_msg_wrap()

    def _refresh_bar(self, run: Run) -> None:
        busy = run.busy
        self.render_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(run.phase is Phase.RUNNING)
        self.model.editable = not busy
        self.reveal_btn.setVisible(run.phase is Phase.DONE)
        for w in (self.add_input, self.add_btn, self.paste_btn, self.import_btn, self.remove_btn, self.drop,
                  self.inspector_body):
            w.setEnabled(not busy)
        n = len(self.rows)
        if run.phase is Phase.RUNNING:
            words = STAGE_WORDS.get(run.stage, "Starting the engine")
            self.bar.show_progress(run.done, f"{words}   ·   {run.done:.0%}", duration_text(run.seconds_left(time.monotonic())))
        elif run.phase is Phase.CANCELLING:
            self.bar.show_progress(run.done, "Cancelling: removing partial copies…")
        elif run.phase is Phase.DONE:
            self.bar.show_progress(1, f"{n} {'copy' if n == 1 else 'copies'} made", "", "done")
        elif run.phase is Phase.FAILED:
            self.bar.show_progress(run.done, self._stop_bar or "Render stopped: see the message above", "", "failed")
        elif run.phase is Phase.CANCELLED:
            self.bar.show_progress(0, self._stop_bar or ("Cancelled. No copies were kept." if not run.leftovers
                                                         else "Cancelled."))
        elif self.facts and n:
            self.bar.show_progress(0, f"Ready to make {n} {'copy' if n == 1 else 'copies'}", "", "", self._preflight())
        else:
            self.bar.show_progress(0, "Open a source and add recipients to render")

    def tick(self) -> None:
        if self.driver.run.phase is Phase.RUNNING:
            self._refresh_bar(self.driver.run)

    # ---------- layout memory ----------

    def save_layout(self) -> None:
        self.store.save_layout("mark/top", self.top.saveState())
        self.store.save_layout("mark/split", self.split.saveState())

    def restore_layout(self) -> None:
        for key, sp in (("mark/top", self.top), ("mark/split", self.split)):
            st = self.store.layout(key)
            if st is not None:
                sp.restoreState(st)
