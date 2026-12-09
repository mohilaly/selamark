"""App tests run offscreen: no window ever appears."""

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import queue  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
from dataclasses import replace  # noqa: E402
from fractions import Fraction  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QMessageBox, QWidget  # noqa: E402

import fake_engine  # noqa: E402
from selamark_app import engine, mark_page, theme, viewer  # noqa: E402
from selamark_app.main_window import MainWindow  # noqa: E402
from selamark_app.model import ClipFacts  # noqa: E402
from selamark_app.runner import through_last_word  # noqa: E402
from selamark_app.store import Store, fixed_key  # noqa: E402

FFMPEG = ["ffmpeg", "-v", "error", "-y"]

# The fast lane (pytest -m "not slow") leaves out every test that makes films with ffmpeg,
# renders copies or traces. Tests in these files all do; elsewhere a test is slow when it uses
# a fixture that makes films, or when it is marked so itself.
SLOW_FILES = {"test_search.py", "test_journey.py", "test_trace_result.py", "test_trace_visual.py"}
SLOW_FIXTURES = {"media", "two_jobs"}


def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.path.name in SLOW_FILES or SLOW_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.slow)


def make_clip(path: Path, seconds: int = 12, source: str = "testsrc2", size: str = "640x360") -> Path:
    video = (
        f"{source}=s={size}:r=24:d={seconds}"
        if source == "testsrc2"
        else f"color=c=black:s={size}:r=24:d={seconds}"
    )
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            video,
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


def reencode(src: Path, out: Path, *args: str) -> Path:
    subprocess.run(
        FFMPEG + ["-i", str(src), *args, "-c:v", "libx264", "-b:v", "400k", "-an", str(out)], check=True
    )
    return out


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    return dict(
        clip=make_clip(d / "Screener Clip.mp4"),
        long=make_clip(d / "long.mp4", seconds=40),
        black=make_clip(d / "black.mp4", source="black"),
        dir=d,
    )


@pytest.fixture
def make_store(tmp_path):
    def make(name: str = "state") -> Store:
        root = tmp_path / name
        store = Store(
            QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat), root / "data", fixed_key
        )
        if not (root / "settings.ini").exists():
            store.save_prefs(
                replace(store.default_prefs(), copies_dir=tmp_path / "copies", keys_dir=tmp_path / "keys")
            )
        return store

    return make


@pytest.fixture
def window(qapp, make_store):
    theme.apply(qapp)
    made = []

    def make(store: Store | None = None) -> MainWindow:
        w = MainWindow(store or make_store(), detect_encoders=False)
        w.resize(1600, 1000)
        w.show()
        made.append(w)
        return w

    yield make
    for w in made:
        w.shutdown()
        w.deleteLater()


@pytest.fixture
def fake_source(tmp_path, monkeypatch):
    """Sources the Mark page takes without decoding anything: each is a 10 s 1920x1080 24 fps clip
    to the page, and every frame a grey picture. make(name) puts one in place."""

    def facts(path):
        path = Path(path)
        return ClipFacts(
            path, 1920, 1080, Fraction(24), 10.0, 240, True, "aac", False, path.stat().st_size, "fps=24/1"
        )

    monkeypatch.setattr(engine, "clip_facts", facts)
    monkeypatch.setattr(
        viewer,
        "grab_frame",
        lambda path, t, size, pre=None, info=None: np.full((size[1], size[0], 3), 90, np.uint8),
    )

    def make(name: str = "Fake Clip.mp4") -> Path:
        path = tmp_path / "sources" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"never decoded")
        return path

    return make


class InlineEngine:
    """The surface of runner.EngineProcess, with its target run on a thread of this process: for
    tests of what the window shows, where spawning a real engine would only cost time."""

    def __init__(self, target, request, leftovers_of=lambda: [], grace_s: float = 0.0):
        self.target, self.request, self.pid = target, request, os.getpid()
        self._q, self._cancel, self._done = queue.Queue(), threading.Event(), False

    def start(self) -> None:
        threading.Thread(target=self.target, args=(self.request, self._q, self._cancel), daemon=True).start()

    @property
    def done(self) -> bool:
        return self._done

    def cancel(self, now=None) -> None:
        self._cancel.set()

    def poll(self, now=None):
        events = []
        while True:
            try:
                events.append(self._q.get_nowait())
            except queue.Empty:
                break
        if (last := through_last_word(events)) is not None:
            self._done = True
            return last
        return events

    def kill_now(self):
        self._cancel.set()
        self._done = True
        return ()


@pytest.fixture
def fake_render(monkeypatch):
    """Renders on the Mark page end as fake_engine.renders says, at once and in this process."""
    monkeypatch.setattr(mark_page, "EngineProcess", InlineEngine)
    monkeypatch.setattr(mark_page, "run_render", fake_engine.renders)


def wait_idle(qtbot, page, timeout_s: int = 180) -> None:
    qtbot.waitUntil(lambda: not page.driver.busy, timeout=timeout_s * 1000)


@pytest.fixture(autouse=True)
def no_native_message_boxes(monkeypatch):
    """Questions and notices are in-app sheets. A native QMessageBox would also wait forever offscreen."""

    def refuse(*args, **kwargs):
        raise AssertionError("a native QMessageBox was opened")

    for name in ("question", "about", "information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(refuse))


def open_sheet(w: QWidget):
    """The in-app sheet showing over this window, if any."""
    shown = [s for s in w.findChildren(QWidget, "Sheet") if s.isVisible()]
    return shown[-1] if shown else None
