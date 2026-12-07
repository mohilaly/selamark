"""Small pictures of video files: a poster for each job, a frame of each finished copy.

Made on a worker thread with the engine's `grab_frame` and kept on disk (JPEG, named by the file's
path, size and time), so a picture made once comes back at once, also after a restart.
"""
from __future__ import annotations

import hashlib
import html
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap

from sela_mark.video import grab_frame, probe

from .viewer import to_qimage

WIDTH = 320                 # big enough to read a name card on hover; table cells show it smaller
AT = 0.12                   # how far into the file the picture is taken


class Thumbs(QObject):
    ready = Signal(str)                     # the path whose picture is ready

    def __init__(self, folder: Path):
        super().__init__()
        self.folder = folder
        self._cv = threading.Condition()
        self._todo: list[Path] = []
        self._made: dict[str, QImage | None] = {}
        self._stop = False
        threading.Thread(target=self._loop, daemon=True, name="selamark-thumbs").start()

    def file(self, path: Path) -> Path | None:
        """Where the picture of `path` is kept, or None if the file is gone."""
        try:
            st = path.stat()
        except OSError:
            return None
        key = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}|{WIDTH}|{AT}".encode()).hexdigest()
        return self.folder / f"{key[:24]}.jpg"

    def get(self, path: Path) -> QImage | None:
        """The picture if it is made; otherwise None, and it is made (`ready` says when)."""
        k = str(path)
        with self._cv:
            if k in self._made:
                return self._made[k]
            if path not in self._todo:
                self._todo.append(path)
                self._cv.notify()
        return None

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._todo and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                path = self._todo[0]
            img = self._make(path)
            with self._cv:
                self._made[str(path)] = img
                self._todo.remove(path)
            try:
                self.ready.emit(str(path))
            except RuntimeError:        # the page closed meanwhile
                return

    def _make(self, path: Path) -> QImage | None:
        out = self.file(path)
        if out is None:
            return None
        if out.exists():
            img = QImage(str(out))
            if not img.isNull():
                return img
        try:
            info = probe(path)
            h = max(2, round(WIDTH * info.height / max(1, info.width) / 2) * 2)
            img = to_qimage(grab_frame(path, info.duration * AT, (WIDTH, h), info=info))
        except Exception:       # noqa: BLE001 - a missing picture is not an error worth a word
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        img.save(str(out), "JPG", 88)
        return img


def icon(t: Thumbs, path: Path) -> QIcon | None:
    """The picture as an icon the table draws at its own icon size (None until it is made)."""
    img = t.get(path)
    return QIcon(QPixmap.fromImage(img)) if img is not None else None


def tooltip(t: Thumbs, path: Path, text: str) -> str:
    """Rich tooltip: the picture at full size above `text`, once it is made."""
    f = t.file(path)
    if f is None or not f.exists():
        return text
    return f"<img src='{f.as_uri()}' width='{WIDTH}'><br>{html.escape(text).replace(chr(10), '<br>')}"
