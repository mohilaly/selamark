"""What the app remembers between launches: preferences, panel sizes and last folders in
QSettings (org SELA, app selamark); the job library and any files a stopped render could not
remove, as JSON in the app's data folder."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime, timezone
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, QStandardPaths

from .model import Library, MarkJob, Preferences, default_copies_dir, job_from_raw, job_to_raw


def fixed_key(job: str) -> bytes:
    """A secret key that is the same every run, one per job, for tests and the self-test only: a
    trace of their renders then names the same person every time. The date a suggested job name
    ends with is left out, so a test's keys do not change from day to day."""
    return hashlib.sha256(b"selamark fixed test key " + re.sub(r"_\d{8}$", "", job).encode()).digest()


class Store:
    def __init__(self, settings: QSettings, data_dir: Path, job_key: Callable[[str], bytes] | None = None):
        self.settings, self.data_dir = settings, data_dir
        self.job_key = job_key  # None: every render draws a fresh key (the app); tests pass fixed_key

    @staticmethod
    def default() -> Store:
        data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
        return Store(QSettings("SELA", "selamark"), data)

    @property
    def library_path(self) -> Path:
        return self.data_dir / "library.json"

    def default_prefs(self) -> Preferences:
        return Preferences(copies_dir=default_copies_dir(Path.home()), keys_dir=self.data_dir / "keys")

    def prefs(self) -> Preferences:
        s = self.settings
        s.beginGroup("prefs")
        raw = {k: s.value(k) for k in s.childKeys()}
        s.endGroup()
        return Preferences.from_raw(raw, self.default_prefs())

    def save_prefs(self, p: Preferences) -> None:
        s = self.settings
        s.beginGroup("prefs")
        for k, v in p.to_raw().items():
            s.setValue(k, v)
        s.endGroup()
        s.sync()

    def library(self) -> Library:
        try:
            return Library.loads(self.library_path.read_text(encoding="utf-8"))
        except OSError:
            return Library()

    def save_library(self, lib: Library) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.library_path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(lib.dumps(), encoding="utf-8")
        os.replace(tmp, self.library_path)

    @property
    def queue_path(self) -> Path:
        return self.data_dir / "queue.json"

    def queue(self) -> list[MarkJob]:
        """The jobs waiting to be made (Mark page, Add to Queue), in order. A file that cannot be
        read, or an entry that is no job, is left out."""
        try:
            items = json.loads(self.queue_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        jobs = [job_from_raw(i, self.data_dir / "cache") for i in items] if isinstance(items, list) else []
        return [j for j in jobs if j is not None]

    def save_queue(self, jobs: list[MarkJob]) -> None:
        if not jobs:
            self.queue_path.unlink(missing_ok=True)
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.queue_path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps([job_to_raw(j) for j in jobs], ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, self.queue_path)

    @property
    def renders_dir(self) -> Path:
        """Records of the renders running now (runner.record_render)."""
        return self.data_dir / "renders"

    @property
    def leftovers_path(self) -> Path:
        return self.data_dir / "leftovers.json"

    def leftovers(self) -> list[tuple[Path, str]]:
        """Files a stopped render left, to name on the next launch, each with the run id that proves
        it that render's (`runner.owned`). A list from before run ids (bare paths) proves nothing."""
        try:
            items = json.loads(self.leftovers_path.read_text(encoding="utf-8"))
            return [
                (Path(i["path"]), i["run"])
                for i in items
                if isinstance(i, dict) and isinstance(i.get("path"), str) and isinstance(i.get("run"), str)
            ]
        except (OSError, ValueError, TypeError):
            return []

    def save_leftovers(self, items: list[tuple[Path, str]]) -> None:
        if not items:
            self.leftovers_path.unlink(missing_ok=True)
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        unique = list(dict.fromkeys((str(p), run) for p, run in items))
        self.leftovers_path.write_text(
            json.dumps([dict(path=p, run=run) for p, run in unique], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def last_update_check(self) -> datetime | None:
        """When the app last asked GitHub for a release on launch (UTC), if it ever did."""
        v = self.settings.value("updates/last_check")
        try:
            t = datetime.fromisoformat(str(v)) if v else None
        except ValueError:
            return None
        return t if t is None or t.tzinfo else t.replace(tzinfo=UTC)

    def save_last_update_check(self, when: datetime) -> None:
        self.settings.setValue("updates/last_check", when.astimezone(UTC).isoformat())
        self.settings.sync()

    def used_before(self) -> bool:
        """Whether Underprint has saved any setting here: not a first install. Only its own: on macOS the
        native settings also answer with the system's global preferences (AppleLocale, ...) unless
        their fallback is off."""
        s = self.settings
        fallbacks = s.fallbacksEnabled()
        s.setFallbacksEnabled(False)
        try:
            return bool(s.allKeys())
        finally:
            s.setFallbacksEnabled(fallbacks)

    def last_seen_version(self) -> str | None:
        """The newest version of Underprint that has opened with these settings (What's new)."""
        v = self.settings.value("whats_new/last_seen")
        return str(v) if v else None

    def save_last_seen_version(self, version: str) -> None:
        self.settings.setValue("whats_new/last_seen", version)
        self.settings.sync()

    def watch_folder(self) -> Path | None:
        """The folder the Trace page watches (None: none)."""
        v = self.settings.value("watch/folder")
        return Path(str(v)) if v else None

    def save_watch_folder(self, folder: Path | None) -> None:
        if folder is None:
            self.settings.remove("watch/folder")
        else:
            self.settings.setValue("watch/folder", str(folder))
        self.settings.sync()

    @property
    def watched_path(self) -> Path:
        return self.data_dir / "watched.json"

    def watched(self, folder: Path) -> dict[str, tuple[int, int, bool]]:
        """The watched folder's files Underprint knows: path -> (size, modified time in ns, traced).
        A file not traced was there when watching began. Kept for one folder: another's is empty."""
        try:
            raw = json.loads(self.watched_path.read_text(encoding="utf-8"))
            if raw.get("folder") != str(folder):
                return {}
            return {p: (int(s), int(m), bool(t)) for p, (s, m, t) in raw["files"].items()}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {}

    def save_watched(self, folder: Path, files: dict[str, tuple[int, int, bool]], keep: int = 20_000) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        kept = dict(list(files.items())[-keep:])  # the newest, should the folder ever hold so many
        tmp = self.watched_path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps(
                dict(folder=str(folder), files={p: list(v) for p, v in kept.items()}), ensure_ascii=False
            ),
            encoding="utf-8",
        )
        os.replace(tmp, self.watched_path)

    def layout(self, key: str) -> QByteArray | None:
        v = self.settings.value(f"layout/{key}")
        return v if isinstance(v, QByteArray) else None

    def save_layout(self, key: str, state: QByteArray) -> None:
        self.settings.setValue(f"layout/{key}", state)

    def last_folder(self, key: str) -> str:
        v = self.settings.value(f"folders/{key}")
        return str(v) if v and Path(str(v)).exists() else str(Path.home())

    def save_last_folder(self, key: str, path: Path) -> None:
        self.settings.setValue(f"folders/{key}", str(path if path.is_dir() else path.parent))
