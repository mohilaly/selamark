"""The Trace page's watched folder: while the app is open, a video that lands in the folder is
handed to the page once it has stopped growing (its size and modified time unchanged for a few
seconds, and on Windows no other program holding it open). Each file is handed over once, and written
down as dealt with only when the page says its trace has ended (`done`): what was dealt with is kept
in the app's data with its size and modified time, so a restart does not hand it over again, and a
file changed since is new. A file handed over but still waiting its turn when the app closes is not
written down, and is handed over again at the next start. What was in the folder when watching began is not
handed over unless asked (`there`). QFileSystemWatcher says when the folder changes; a timer looks
as well, for what the watcher misses (network folders)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from .store import Store

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".ts", ".3gp")
SETTLE_S = 3.0
POLL_MS = 2000

Stat = tuple[int, int]          # size in bytes, modified time in ns


def videos(folder: Path) -> dict[Path, Stat] | None:
    """The video files in the folder itself (not its subfolders), or None when it cannot be read."""
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    out = {}
    for e in entries:
        if e.name.startswith((".", "~")) or os.path.splitext(e.name)[1].lower() not in VIDEO_EXTS:
            continue
        try:
            if e.is_file():
                st = e.stat()
                out[Path(e.path)] = (st.st_size, st.st_mtime_ns)
        except OSError:
            continue
    return out


def in_use(path: Path) -> bool:
    """Whether another program still has the file open (Windows; elsewhere this cannot be asked
    cheaply, and the file's stillness alone decides)."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)     # read, shared with nobody, existing
    if h is None or h == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() == 32                                # ERROR_SHARING_VIOLATION
    k.CloseHandle(h)
    return False


class FolderWatch(QObject):
    ready = Signal(list)            # [Path]: new files, still, handed over once
    changed = Signal()              # the folder watched, or whether it can be reached

    def __init__(self, store: Store, parent: QObject | None = None, settle_s: float = SETTLE_S,
                 poll_ms: int = POLL_MS):
        super().__init__(parent)
        self.store, self.settle_s = store, settle_s
        self.folder: Path | None = None
        self.reachable = True
        self.known: dict[str, tuple[int, int, bool]] = {}
        self.handed: dict[Path, Stat] = {}                    # handed over, its trace not ended yet
        self.set_aside: dict[Path, Stat] = {}                 # handed over and stopped before it had an answer
        self.pending: dict[Path, tuple[Stat, float]] = {}     # a new file: as last seen, and since when so
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self.scan())
        self.timer = QTimer(self)
        self.timer.setInterval(poll_ms)
        self.timer.timeout.connect(self.scan)

    def resume(self) -> None:
        """At launch: watch the folder chosen before. A file that landed while the app was closed
        is new."""
        if (folder := self.store.watch_folder()) is not None:
            self._begin(folder, before=False)

    def start(self, folder: Path) -> None:
        """Watch this folder from now on: what is in it now is not handed over unless asked."""
        self.store.save_watch_folder(folder)
        self._begin(folder, before=True)

    def stop(self) -> None:
        self.store.save_watch_folder(None)
        self.shutdown()
        self.folder = None
        self.changed.emit()

    def shutdown(self) -> None:
        self.timer.stop()
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self.pending.clear()
        self.handed.clear()
        self.set_aside.clear()

    def _begin(self, folder: Path, before: bool) -> None:
        self.shutdown()
        self.folder = folder
        self.known = self.store.watched(folder)
        if before:
            for p, (size, mtime) in (videos(folder) or {}).items():
                if not self._same(p, (size, mtime)):
                    self.known[str(p)] = (size, mtime, False)
            self.store.save_watched(folder, self.known)
        self.timer.start()
        self.scan()
        self.changed.emit()

    def _same(self, p: Path, st: Stat) -> bool:
        k = self.known.get(str(p))
        return k is not None and k[:2] == st

    def scan(self) -> None:
        if self.folder is None:
            return
        found = videos(self.folder)
        if (found is not None) != self.reachable:
            self.reachable = found is not None
            self.changed.emit()
        if found is None:                   # gone for now (a network folder): nothing is forgotten
            return
        if str(self.folder) not in self.watcher.directories():
            self.watcher.addPath(str(self.folder))
        now = time.monotonic()
        ready = []
        for p, st in found.items():
            if self._same(p, st) or p in self.handed or self.set_aside.get(p) == st:
                # Known as it is, or a version of it is being traced: one that landed over it
                # meanwhile is seen as new once that trace has ended, and traced then.
                self.pending.pop(p, None)
                continue
            seen = self.pending.get(p)
            if seen is None or seen[0] != st:
                self.pending[p] = (st, now)
            elif now - seen[1] >= self.settle_s and st[0] > 0 and not in_use(p):
                ready.append(p)
        for p in [p for p in self.pending if p not in found]:
            del self.pending[p]
        if ready:
            self._hand_over(ready, found)

    def there(self) -> tuple[int, int]:
        """Hand over every video in the folder not traced as it is now: what was there when
        watching began. Gives how many were handed over, and how many are still arriving."""
        found = videos(self.folder) if self.folder is not None else None
        if not found:
            return 0, 0
        new = [p for p, st in found.items() if not (self._same(p, st) and self.known[str(p)][2])
               and p not in self.handed]
        arriving = [p for p in new if p in self.pending or in_use(p)]
        ready = [p for p in new if p not in arriving]
        if ready:
            # Asked for: no longer "there before". Forgotten on disk now, so one still waiting its
            # turn when the app closes is new at the next start, and traced then.
            if [self.known.pop(str(p), None) for p in ready] != [None] * len(ready):
                self.store.save_watched(self.folder, self.known)
            self._hand_over(sorted(ready, key=lambda p: p.name.lower()), found)
        return len(ready), len(arriving)

    def _hand_over(self, paths: list[Path], found: dict[Path, Stat]) -> None:
        for p in paths:
            self.handed[p] = found[p]
            self.pending.pop(p, None)
            self.set_aside.pop(p, None)
        self.ready.emit(paths)

    def release(self, path: Path) -> None:
        """A file handed over was stopped before it had an answer (Cancel, or it never had its turn).
        It is not written down as traced, so the next start traces it; while the app is open that
        version is not handed over again by itself, and another version landing at its name is new."""
        st = self.handed.pop(Path(path), None)
        if st is not None:
            self.set_aside[Path(path)] = st

    def done(self, path: Path) -> None:
        """The page has dealt with a file handed over: its trace ended (with an answer, a failure or
        a Cancel), or it could not be opened at all. Only now is it written down as traced."""
        st = self.handed.pop(Path(path), None) or self.set_aside.pop(Path(path), None)
        if st is None or self.folder is None:
            return
        self.known.pop(str(path), None)                 # the newest last, as the store keeps the newest
        self.known[str(path)] = (*st, True)
        self.store.save_watched(self.folder, self.known)
