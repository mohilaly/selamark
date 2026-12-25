"""Which of a job's copies can go. A trace never opens a copy: it needs the job's key file and its film,
or the film's saved reference. So copies may be removed once the reference is proven to open, and only
files that are, byte for byte, the copies the job made. Plain Python: it runs in the engine's process."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sela_mark.embed import Manifest, sha256
from sela_mark.progress import CancelToken, check
from sela_mark.reference import opened


@dataclass(frozen=True)
class Checked:
    path: Path
    size: int
    mtime_ns: int

    def same(self) -> bool:
        """Whether it is still the file that was read."""
        try:
            st = self.path.stat()
        except OSError:
            return False
        return (st.st_size, st.st_mtime_ns) == (self.size, self.mtime_ns)


@dataclass(frozen=True)
class CopiesFound:
    files: tuple[Checked, ...]  # the job's own copies, each proven by its SHA-256
    changed: tuple[str, ...]  # files at a copy's name that are not that copy: left alone
    sound: bool  # the job's sound is marked too, which only the original film can read


def find_copies(
    manifest: Path,
    copies_dir: Path,
    tick: Callable[[float], None] = lambda done: None,
    cancel: CancelToken | None = None,
) -> CopiesFound:
    """Prove the job can be traced without its copies (its reference opens whole: ReferenceDamaged,
    FileNotFoundError or ValueError otherwise), then which files are its copies."""
    m = Manifest.load(manifest)
    with opened(manifest):
        check(cancel)
    names = [(r, Path(copies_dir) / r.file) for r in m.recipients if Path(r.file).name == r.file]
    there = [(r, p, p.stat()) for r, p in names if p.is_file()]
    total, done = max(1, sum(st.st_size for *_, st in there)), 0.0
    files, changed = [], []

    def read(n: float) -> None:
        nonlocal done
        check(cancel)
        done += n
        tick(min(1.0, done / total))

    for r, p, st in there:
        ours = sha256(p, read) == r.sha256 and r.sha256 != m.source_sha256
        one = Checked(p, st.st_size, st.st_mtime_ns)
        if ours and one.same():
            files.append(one)
        else:
            changed.append(p.name)
    return CopiesFound(tuple(files), tuple(changed), m.sound is not None)


def to_bin(files: tuple[Checked, ...]) -> tuple[list[Path], list[Path]]:
    """Move the files to the Recycle Bin or Trash: (moved, left). One changed since it was read stays."""
    from PySide6.QtCore import QFile

    moved, left = [], []
    for f in files:
        if f.same():
            QFile.moveToTrash(str(f.path))
        (left if f.path.exists() else moved).append(f.path)
    return moved, left
