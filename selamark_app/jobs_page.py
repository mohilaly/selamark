"""Jobs page: every job made on this machine, with its copies, key and check history."""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sela_mark.checks import checks_log
from sela_mark.reference import Status, status

from . import engine, thumbs
from .copies import CopiesFound, to_bin
from .driver import RunDriver
from .model import CancelledEv, Failed, Finished, Library, LibraryEntry, Phase, Progressed, size_text
from .online import Online
from .runner import EngineProcess, run_find_copies, run_make_reference
from .store import Store
from .theme import C
from .vault import Saved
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
    except Exception:
        return None


def reference_text(s: Status | None) -> str:
    return REFERENCE_WORDS.get(s, "unknown")


class LibraryModel(QAbstractTableModel):
    HEAD = (
        "Made",
        "Job",
        "Source",
        "Recipients",
        "Copies folder",
        "Keys folder",
        "Checks",
        "Reference",
        "Online",
    )

    def __init__(self, pictures: thumbs.Thumbs):
        super().__init__()
        self.entries: tuple[LibraryEntry, ...] = ()
        self.checks: list[int] = []
        self.references: list[Status | None] = []
        self.saved: Callable[[Path], Saved | None] = lambda manifest: None  # Online.saved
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

    def _reference(self, row: int) -> str:
        """A reference that is not here (or an old one) but online is as good as here: a trace brings it."""
        s = self.references[row]
        there = (
            s in (Status.MISSING, Status.DAMAGED) and self.saved(self.entries[row].manifest) is Saved.COMPLETE
        )
        return "online" if there else reference_text(s)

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
                self._reference(index.row()),
                online_text(self.saved(e.manifest)),
            ][c]
        if role == Qt.ItemDataRole.DecorationRole and c == 1:
            return thumbs.icon(self.pictures, e.original_path)
        if role == Qt.ItemDataRole.ToolTipRole and c == 1:
            return thumbs.tooltip(self.pictures, e.original_path, f"{e.job}\n{e.source.name}")
        if role == Qt.ItemDataRole.ToolTipRole and c in (2, 4, 5):
            return [None, None, str(e.source), None, str(e.copies_dir or ""), str(e.keys_dir)][c]
        if role == Qt.ItemDataRole.ToolTipRole and c == 7:
            return REFERENCE_TIP
        if role == Qt.ItemDataRole.ToolTipRole and c == 8:
            return ONLINE_TIPS[self.saved(e.manifest)]
        if role == Qt.ItemDataRole.ForegroundRole:
            if c == 1:
                return QColor(C["text"])
            away = self._reference(index.row()) == "online"  # made on another computer: nothing is amiss
            if c == 2 and not e.original_path.exists() and not away:
                return QColor(C["red"])
            if c == 7 and self.references[index.row()] in (Status.MISSING, Status.DAMAGED) and not away:
                return QColor(C["red"])
            return QColor(C["dim"])
        if role == Qt.ItemDataRole.TextAlignmentRole and c in (3, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


ONLINE_TIPS = {
    None: "Sign in with Online… to keep your jobs online, encrypted, and trace from any computer.",
    Saved.COMPLETE: "Online: a leak can be traced from any computer you sign in on, without the copies.",
    Saved.KEY_ONLY: "Its key is online. It has no saved reference, so a trace needs its original film.",
    Saved.NOT_YET: "Not online yet.",
}


def online_text(s: Saved | None) -> str:
    return s.value if s is not None else "–"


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
    checks = []
    for ln in lines:
        with contextlib.suppress(ValueError):
            d = json.loads(ln)
            if isinstance(d, dict):
                checks.append(d)
    checks.sort(key=lambda d: str(d.get("date", "")))  # those of another computer come in later
    out = []
    for d in reversed(checks[-n:]):
        who = f": {', '.join(d.get('accused') or [])}" if d.get("accused") else ""
        out.append(
            f"{str(d.get('date', ''))[:16].replace('T', ' ')}   {Path(str(d.get('suspect', ''))).name}"
            f"   ·   {d.get('verdict', '')}{who}"
        )
    return out


class JobsPage(QWidget):
    library_changed = Signal(object)  # Library
    trace_requested = Signal(object)  # LibraryEntry
    online_requested = Signal()

    def __init__(self, store: Store, library: Library):
        super().__init__()
        self.store = store
        self.library = library
        self._online: Online | None = None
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
        for col, w in ((0, 140), (1, 250), (2, 200), (3, 96), (4, 240), (5, 240), (6, 70), (7, 90), (8, 80)):
            self.table.setColumnWidth(col, w)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        h.moveSection(8, 2)  # Online: beside the job's name, always in sight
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
        self._build_buttons()
        self.panel = Panel(
            "Jobs",
            body,
            [
                self.reveal_btn,
                self.trace_btn,
                self.keys_btn,
                self.make_ref_btn,
                self.copies_btn,
                self.add_btn,
                self.remove_btn,
                self.online_btn,
            ],
        )

        self.panel.header.installEventFilter(self)

        self.title = label("", name="DetailTitle", wrap=True)
        self.details = FactsGrid(
            ["Made", "Source", "Copies", "Keys", "Reference", "Online", "Sound"],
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

    def _build_buttons(self) -> None:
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
        self.copies_btn = tool_button("Remove Copies", "trash", "", "tool", self.remove_copies)
        self.copies_driver = RunDriver(self)
        self.copies_driver.changed.connect(self._copies_ran)
        self._copies_job: LibraryEntry | None = None
        self.online_btn = tool_button(
            "Online…",
            "online",
            "Keep your jobs online, encrypted, and trace from any computer",
            "tool",
            self.online_requested.emit,
        )
        self.remove_btn = tool_button(
            "Remove from Library",
            "remove",
            "Forget this job here. Its copies and key are not deleted.",
            "tool",
            self.remove_selected,
        )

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
        self._say_copies(e)
        if e is None:
            self.title.setText("No job selected")
            self.details.set({})
            return
        self.title.setText(e.job)
        saved = self.model.saved(e.manifest)
        reference = self.model._reference(self.library.entries.index(e))
        src = str(e.original_path) + ("" if e.original_path.exists() else "   (not on this computer)")
        self.details.set(
            {
                "Made": e.created[:16].replace("T", "  "),
                "Source": src,
                "Copies": str(e.copies_dir) if e.copies_dir else "unknown",
                "Keys": str(e.keys_dir),
                "Reference": reference,
                "Online": "not signed in" if saved is None else online_text(saved),
                "Sound": engine.sound_words(e.manifest),
            }
        )
        self.details.values["Reference"].setToolTip(REFERENCE_TIP)
        self.details.values["Online"].setToolTip(ONLINE_TIPS[saved])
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
        except Exception as ex:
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
            self.set_library(self.library)
        else:
            self._say_reference(self.selected())

    # ---------- jobs online, and the copies nothing needs any more ----------

    @property
    def online(self) -> Online | None:
        return self._online

    @online.setter
    def online(self, o: Online) -> None:
        self._online = o
        self.model.saved = o.saved

    def online_changed(self) -> None:
        self.set_library(self.library)

    def _say_copies(self, e: LibraryEntry | None) -> None:
        busy = self.copies_driver.busy
        self.copies_btn.setText("Stop Checking" if busy else "Remove Copies")
        self.copies_btn.setEnabled(
            busy or (e is not None and e.copies_dir is not None and e.copies_dir.exists())
        )
        self.copies_btn.setToolTip(
            "Stop checking the copies"
            if busy
            else "Free the space of copies you have sent: a trace needs the job's key and reference, never the "
            "copies. Each file is checked first to be this job's own copy."
        )

    def remove_copies(self) -> None:
        if self.copies_driver.busy:
            self.copies_driver.cancel()
            return
        e = self.selected()
        if e is None or e.copies_dir is None:
            return
        if self.model.saved(e.manifest) in (Saved.NOT_YET, Saved.KEY_ONLY):
            self.msg.show_message(
                f"{e.job} is not online yet with its reference, so its copies were left. "
                + (self._online.trouble or "Try again when its Online column says online.")
            )
            return
        self._copies_job = e
        try:
            self.copies_driver.start(EngineProcess(run_find_copies, (e.manifest, e.copies_dir)))
        except Exception as ex:
            self.msg.show_message(f"Can't check the copies: {engine.explain(ex).message}")

    def _copies_ran(self, run, ev) -> None:
        e = self._copies_job
        if isinstance(ev, Progressed) or (run.phase is Phase.RUNNING and ev is None):
            self.msg.show_message(
                f"Checking the copies of {e.job}: {run.done:.0%}. Nothing is removed yet.", "info"
            )
        elif isinstance(ev, Finished):
            self.msg.clear()
            self._ask_remove(e, ev.outcome)
        elif isinstance(ev, Failed):
            self.msg.show_message(
                f"The copies of {e.job} were not removed: its saved reference could not be proven, and a trace "
                f"may need it. {ev.problem.message}"
            )
        elif isinstance(ev, CancelledEv):
            self.msg.clear()
        if not self.copies_driver.busy or ev is None:
            self._say_copies(self.selected())

    def _ask_remove(self, e: LibraryEntry, found: CopiesFound) -> None:
        n = len(found.files)
        changed = (
            f" {len(found.changed)} at a copy's name but not the copy that was made: left alone."
            if found.changed
            else ""
        )
        if not n:
            self.msg.show_message(f"No copy of {e.job} is in {e.copies_dir}.{changed}", "info")
            return
        what = "1 copy" if n == 1 else f"{n} copies"
        bin_ = "Trash" if sys.platform == "darwin" else "Recycle Bin"
        where = (
            "The job is online, so a leak can still be traced from any computer you sign in on."
            if self.model.saved(e.manifest) is Saved.COMPLETE
            else "A leak can still be traced with the job's key and reference, which are only on this computer: "
            "back up the keys folder, or sign in with Online…."
        )
        sound = (
            " Keep the original film: this job's sound is marked too, and only the original can read that mark."
            if found.sound
            else ""
        )
        Sheet(
            self,
            f"Remove {what} of “{e.job}”, {size_text(sum(f.size for f in found.files))}?",
            f"{where} To send one again you would have to make a new job.{sound}{changed} They go to the {bin_}: "
            "empty it to free the space. A file too large for it may be deleted at once.",
            [("Cancel", None), ("Remove Copies", lambda: self._remove_files(e, found), "danger")],
        )

    def _remove_files(self, e: LibraryEntry, found: CopiesFound) -> None:
        moved, left = to_bin(found.files)
        done = f"{len(moved)} {'copy' if len(moved) == 1 else 'copies'} of {e.job} removed."
        if left:
            self.msg.show_message(
                f"{done} Could not remove {left[0]}: it is in use, changed, or on a drive with no bin."
            )
        else:
            self.msg.show_message(done, "info")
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
        except Exception as e:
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
        self.store.save_layout("jobs/table-9", self.table.horizontalHeader().saveState())

    def eventFilter(self, w, e) -> bool:
        if w is self.panel.header and e.type() == QEvent.Type.Resize:
            self._fit_tools()
        return super().eventFilter(w, e)

    def _fit_tools(self) -> None:
        """In a narrow window the least used tools show their icon alone, with their name as the tip,
        rather than every name cut short."""
        tools = [
            t
            for i in range(self.panel.tools.count())
            if isinstance(t := self.panel.tools.itemAt(i).widget(), QToolButton)
        ]
        style = Qt.ToolButtonStyle
        for t in tools:
            t.setToolButtonStyle(style.ToolButtonTextBesideIcon)
        room = self.panel.header.width() - 90  # the title and its count
        for t in (self.reveal_btn, self.keys_btn, self.add_btn, self.remove_btn):
            if sum(x.sizeHint().width() + 4 for x in tools) <= room:
                break
            t.setToolButtonStyle(style.ToolButtonIconOnly)

    def restore_layout(self) -> None:
        st = self.store.layout("jobs/split")
        if st is not None:
            self.split.restoreState(st)
        st = self.store.layout("jobs/table-9")  # nine columns
        if st is not None:
            self.table.horizontalHeader().restoreState(st)
