"""Jobs page: every job made on this machine, with its copies, key and check history."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from sela_mark.checks import checks_log
from sela_mark.reference import Status, status

from . import engine, thumbs
from .driver import RunDriver
from .model import CancelledEv, Failed, Finished, Library, LibraryEntry, Phase, Progressed
from .runner import EngineProcess, run_make_reference
from .store import Store
from .theme import C
from .widgets import (
    EmptyState,
    FactsGrid,
    InlineMessage,
    Panel,
    Sheet,
    label,
    reveal,
    table_header,
    tool_button,
)


REFERENCE_WORDS = {
    Status.SAVED: "saved",
    Status.NONE: "none",
    Status.MISSING: "missing",
    Status.DAMAGED: "damaged",
}


def reference_status(e: LibraryEntry) -> Status | None:
    """Whether a job has its film's saved reference beside its key file (None: its key file can't be read)."""
    try:
        return status(e.manifest)
    except Exception:  # noqa: BLE001 - a key file that can't be read is the trace's to explain
        return None


def reference_text(s: Status | None) -> str:
    return REFERENCE_WORDS.get(s, "unknown")


class LibraryModel(QAbstractTableModel):
    HEAD = ("Made", "Job", "Source", "Recipients", "Copies folder", "Keys folder", "Checks", "Reference")

    def __init__(self, pictures: thumbs.Thumbs):
        super().__init__()
        self.entries: tuple[LibraryEntry, ...] = ()
        self.checks: list[int] = []
        self.references: list[Status | None] = []
        self.pictures = pictures
        pictures.ready.connect(self._picture_ready)

    def _picture_ready(self, path: str) -> None:
        for i, e in enumerate(self.entries):
            if str(e.original_path) == path:
                self.dataChanged.emit(self.index(i, 1), self.index(i, 1))

    def set_library(self, lib: Library) -> None:
        self.beginResetModel()
        self.entries = lib.entries
        self.checks = [e.checks_made() for e in lib.entries]
        self.references = [reference_status(e) for e in lib.entries]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEAD)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEAD[section].upper()
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            side = Qt.AlignmentFlag.AlignRight if section in (3, 6) else Qt.AlignmentFlag.AlignLeft
            return int(side | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        e = self.entries[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return [
                e.created[:16].replace("T", "  "),
                e.job,
                e.source.name,
                str(len(e.recipients)),
                str(e.copies_dir) if e.copies_dir else "unknown",
                str(e.keys_dir),
                str(self.checks[index.row()]),
                reference_text(self.references[index.row()]),
            ][c]
        if role == Qt.ItemDataRole.DecorationRole and c == 1:
            return thumbs.icon(self.pictures, e.original_path)
        if role == Qt.ItemDataRole.ToolTipRole and c == 1:
            return thumbs.tooltip(self.pictures, e.original_path, f"{e.job}\n{e.source.name}")
        if role == Qt.ItemDataRole.ToolTipRole and c in (2, 4, 5):
            return [None, None, str(e.source), None, str(e.copies_dir or ""), str(e.keys_dir)][c]
        if role == Qt.ItemDataRole.ToolTipRole and c == 7:
            return REFERENCE_TIP
        if role == Qt.ItemDataRole.ForegroundRole:
            if c == 1:
                return QColor(C["text"])
            if c == 2 and not e.original_path.exists():
                return QColor(C["red"])
            if c == 7 and self.references[index.row()] in (Status.MISSING, Status.DAMAGED):
                return QColor(C["red"])
            return QColor(C["dim"])
        if role == Qt.ItemDataRole.TextAlignmentRole and c in (3, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


REFERENCE_TIP = (
    "A small encrypted copy of the film kept with the job's key, so a trace can run after the "
    "original film is moved. Keep the keys folder as private as the film."
)


def copy_files(e: LibraryEntry) -> list[str]:
    """Each recipient's copy file name: letters of any script; a name with none gets a hashed one."""
    try:
        return [f for _, f in engine.output_names(e.job, list(e.recipients))]
    except ValueError:
        return ["–"] * len(e.recipients)


def recent_checks(e: LibraryEntry, n: int = 12) -> list[str]:
    try:
        lines = [ln for ln in checks_log(e.manifest).read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []
    out = []
    for ln in reversed(lines[-n:]):
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        who = f": {', '.join(d.get('accused') or [])}" if d.get("accused") else ""
        out.append(
            f"{str(d.get('date', ''))[:16].replace('T', ' ')}   {Path(str(d.get('suspect', ''))).name}"
            f"   ·   {d.get('verdict', '')}{who}"
        )
    return out


class JobsPage(QWidget):
    library_changed = Signal(object)  # Library
    trace_requested = Signal(object)  # LibraryEntry

    def __init__(self, store: Store, library: Library):
        super().__init__()
        self.store = store
        self.library = library
        self._build()
        self.set_library(library)

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.thumbs = thumbs.Thumbs(self.store.data_dir / "thumbs")
        self.model = LibraryModel(self.thumbs)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setIconSize(QSize(64, 36))
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        h = table_header(self.table)
        for col, w in ((0, 140), (1, 250), (2, 200), (3, 96), (4, 240), (5, 240), (6, 70), (7, 90)):
            self.table.setColumnWidth(col, w)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.table.doubleClicked.connect(lambda _: self.trace_selected())
        self.empty = EmptyState(
            "page-jobs",
            "No jobs yet",
            "Every job you render on the Mark page is listed here,\n"
            "with its copies, its key and the checks made against it.",
        )
        self.msg = InlineMessage()
        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(0)
        b.addWidget(self.table, 1)
        b.addWidget(self.empty, 1)
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(10, 6, 10, 6)
        wl.addWidget(self.msg)
        b.addWidget(wrap)
        self.reveal_btn = tool_button(
            "Reveal Copies", "reveal", "Show the copies in Explorer or Finder", "tool", self.reveal_copies
        )
        self.trace_btn = tool_button(
            "Trace a File",
            "page-trace",
            "Trace a suspect file, trying this job first: every other job on this computer is still searched",
            "tool",
            self.trace_selected,
        )
        self.keys_btn = tool_button(
            "Open Keys Folder",
            "key",
            "Show the private folder that holds this job's key",
            "tool",
            self.open_keys,
        )
        self.add_btn = tool_button(
            "Add from Manifest",
            "add",
            "Add a job made elsewhere or by the command line",
            "tool",
            self.add_manifest,
        )
        self.make_ref_btn = tool_button("Make Reference", "add", "", "tool", self.make_reference)
        self.ref_driver = RunDriver(self)
        self.ref_driver.changed.connect(self._ref_changed)
        self._ref_job: LibraryEntry | None = None
        self.remove_btn = tool_button(
            "Remove from Library",
            "remove",
            "Forget this job here. Its copies and key are not deleted.",
            "tool",
            self.remove_selected,
        )
        self.panel = Panel(
            "Jobs",
            body,
            [
                self.reveal_btn,
                self.trace_btn,
                self.keys_btn,
                self.make_ref_btn,
                self.add_btn,
                self.remove_btn,
            ],
        )

        self.title = label("", name="DetailTitle", wrap=True)
        self.details = FactsGrid(
            ["Made", "Source", "Copies", "Keys", "Reference", "Sound"],
            label_w=60,
            paths=("Source", "Copies", "Keys"),
        )
        self.names = QListWidget()
        self.names.setAlternatingRowColors(True)
        self.names.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # keep the end: r003_dbb132d6.mp4
        self.names.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history = QListWidget()
        self.history.setAlternatingRowColors(True)
        self.history.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # keep the date and the verdict
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        det = QWidget()
        d = QVBoxLayout(det)
        d.setContentsMargins(0, 0, 0, 0)
        d.setSpacing(0)
        head = QWidget()
        hl = QVBoxLayout(head)
        hl.setContentsMargins(12, 12, 12, 0)
        hl.addWidget(self.title)
        d.addWidget(head)
        d.addWidget(self.details)
        self.names_panel = Panel("Recipients", self.names)
        self.history_panel = Panel("Checks", self.history)
        d.addWidget(self.names_panel, 1)
        d.addWidget(self.history_panel, 1)
        self.detail_panel = Panel("Job Details", det)
        self.detail_panel.setMinimumWidth(320)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.panel)
        self.split.addWidget(self.detail_panel)
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([1100, 380])
        root.addWidget(self.split, 1)

    def set_library(self, lib: Library) -> None:
        keep = self.selected()
        self.library = lib
        self.model.set_library(lib)
        has = bool(lib.entries)
        self.table.setVisible(has)
        self.empty.setVisible(not has)
        self.panel.set_count(len(lib.entries) or None)
        rows = [i for i, e in enumerate(lib.entries) if keep and e.manifest == keep.manifest]
        if has:
            self.table.selectRow(rows[0] if rows else 0)
        self._selected()

    def selected(self) -> LibraryEntry | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return (
            self.library.entries[rows[0].row()]
            if rows and rows[0].row() < len(self.library.entries)
            else None
        )

    def _selected(self) -> None:
        e = self.selected()
        for b in (self.reveal_btn, self.trace_btn, self.keys_btn, self.remove_btn):
            b.setEnabled(e is not None)
        self.names.clear()
        self.history.clear()
        self.names_panel.setVisible(e is not None)
        self.history_panel.setVisible(e is not None)
        self._say_reference(e)
        if e is None:
            self.title.setText("No job selected")
            self.details.set({})
            return
        self.title.setText(e.job)
        src = str(e.original_path) + ("" if e.original_path.exists() else "   (not found)")
        self.details.set(
            {
                "Made": e.created[:16].replace("T", "  "),
                "Source": src,
                "Copies": str(e.copies_dir) if e.copies_dir else "unknown",
                "Keys": str(e.keys_dir),
                "Reference": reference_text(reference_status(e)),
                "Sound": engine.sound_words(e.manifest),
            }
        )
        self.details.values["Reference"].setToolTip(REFERENCE_TIP)
        for i, (n, f) in enumerate(zip(e.recipients, copy_files(e)), 1):
            item = QListWidgetItem(f"{i:03d}   {n}   ·   {f}")
            item.setToolTip(f"Copy for {n}\n{f}")
            self.names.addItem(item)
        self.names_panel.set_count(len(e.recipients))
        checks = recent_checks(e)
        for text in checks or ["No checks yet."]:
            item = QListWidgetItem(text)
            item.setToolTip(text)
            self.history.addItem(item)
        self.history_panel.set_count(e.checks_made() or None)

    # ---------- Make Reference: an older job's film, read once ----------

    def _say_reference(self, e: LibraryEntry | None) -> None:
        """Make Reference is offered for a job without a reference (or whose reference is gone) whose
        original film is at hand; while one is made, the button cancels it."""
        busy = self.ref_driver.busy
        self.make_ref_btn.setText("Cancel Reference" if busy else "Make Reference")
        if busy:
            self.make_ref_btn.setEnabled(self.ref_driver.run.phase is Phase.RUNNING)
            self.make_ref_btn.setToolTip(f"Stop making the reference of {self._ref_job.job}")
            return
        s = reference_status(e) if e is not None else None
        here = e is not None and e.original_path.exists()
        self.make_ref_btn.setEnabled(
            e is not None and s in (Status.NONE, Status.MISSING, Status.DAMAGED) and here
        )
        self.make_ref_btn.setToolTip(
            ""
            if e is None
            else "This job already has its saved reference."
            if s is Status.SAVED
            else "Its key file can't be read."
            if s is None
            else f"Needs the original film, which is not at {e.original_path}. Relink it on the Trace page first."
            if not here
            else "Read the original film once and save a small encrypted reference of it with the job's key, so a "
            "trace can run after the film is moved. The key file is updated safely."
        )

    def make_reference(self) -> None:
        if self.ref_driver.busy:
            self.ref_driver.cancel()
            return
        e = self.selected()
        if e is None or not self.make_ref_btn.isEnabled():
            return
        self._ref_job = e
        try:
            self.ref_driver.start(EngineProcess(run_make_reference, (e.manifest, e.original)))
        except Exception as ex:  # noqa: BLE001
            self.msg.show_message(f"Can't make the reference: {engine.explain(ex).message}")
            self._ref_job = None

    def _ref_changed(self, run, ev) -> None:
        job = self._ref_job.job if self._ref_job else ""
        if isinstance(ev, Progressed) or (run.phase is Phase.RUNNING and ev is None):
            self.msg.show_message(
                f"Making the reference of {job}: reading its film once, {run.done:.0%}. It can be cancelled.",
                "info",
            )
        elif isinstance(ev, Finished):
            self.msg.show_message(
                f"The reference of {job} is saved beside its key: a trace can now run after its "
                "original film is moved.",
                "info",
            )
        elif isinstance(ev, Failed):
            self.msg.show_message(
                f"The reference of {job} could not be made: {ev.problem.message} Its key file was "
                "not changed."
            )
        elif isinstance(ev, CancelledEv):
            self.msg.show_message(
                f"Making the reference of {job} was cancelled. Its key file was not changed.", "info"
            )
        if not self.ref_driver.busy:
            self._ref_job = None
            self.model.set_library(self.library)
            self._reselect()
        else:
            self._say_reference(self.selected())

    def _reselect(self) -> None:
        """The table was refilled: the same row stays selected, and its details are said again."""
        if self.library.entries:
            rows = self.table.selectionModel().selectedRows()
            self.table.selectRow(rows[0].row() if rows else 0)
        self._selected()

    def reveal_copies(self) -> None:
        e = self.selected()
        if not e:
            return
        if e.copies_dir is None:
            self.msg.show_message(
                "This job was added from its manifest, so its copies folder is unknown.", "info"
            )
            return
        if not e.copies_dir.exists():
            self.msg.show_message(
                f"The copies folder is gone: {e.copies_dir}. It may have been moved or renamed."
            )
            return
        reveal(e.copies_dir)

    def open_keys(self) -> None:
        e = self.selected()
        if e:
            reveal(e.manifest)

    def trace_selected(self) -> None:
        e = self.selected()
        if e:
            self.trace_requested.emit(e)

    def add_manifest(self, path: Path | None = None, copies_dir: Path | None = None) -> LibraryEntry | None:
        if path is None:
            got, _ = QFileDialog.getOpenFileName(
                self,
                "Add a job from its manifest",
                self.store.last_folder("manifest"),
                "SELAMARK manifest (*.manifest.json)",
            )
            if not got:
                return None
            path = Path(got)
        self.store.save_last_folder("manifest", path)
        try:
            entry = engine.entry_from_manifest(path, copies_dir)
        except Exception as e:  # noqa: BLE001
            self.msg.show_message(f"Can't add that job: {engine.explain(e).message}")
            return None
        self.library_changed.emit(self.library.put(entry))
        self.msg.show_message(f"Added “{entry.job}” to the library.", "info")
        return entry

    def remove_selected(self) -> None:
        e = self.selected()
        if not e:
            return
        in_keys = e.manifest.parent.resolve() == Path(self.store.prefs().keys_dir).expanduser().resolve()
        searched = (
            " Trace still searches this job while its key file stays in the keys folder."
            if in_keys
            else " Trace no longer searches it."
        )
        Sheet(
            self,
            f"Remove “{e.job}” from the library?",
            f"Its copies and its key stay where they are: nothing is deleted.{searched} You can add it back any "
            f"time from {e.manifest.name}.",
            [("Cancel", None), ("Remove from Library", lambda: self._remove(e))],
        )

    def _remove(self, e: LibraryEntry) -> None:
        self.library_changed.emit(self.library.drop(e.manifest))
        self.msg.show_message(
            f"Removed “{e.job}” from the library. Its copies and key were not touched: "
            f"add it back any time from {e.manifest.name}.",
            "info",
        )

    def refresh(self) -> None:
        self.set_library(self.library)

    def save_layout(self) -> None:
        self.store.save_layout("jobs/split", self.split.saveState())
        self.store.save_layout("jobs/table", self.table.horizontalHeader().saveState())

    def restore_layout(self) -> None:
        st = self.store.layout("jobs/split")
        if st is not None:
            self.split.restoreState(st)
        st = self.store.layout("jobs/table")
        if st is not None:
            self.table.horizontalHeader().restoreState(st)
