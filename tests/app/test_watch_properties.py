"""The watched folder never traces one version of a file twice: checked on the real FolderWatch over any
sequence Hypothesis makes of files landing, growing and going, scans, time passing, traces ending or
cancelled, Trace What's There, and the app closing and opening again.

The folder's contents, the clock and "is another program holding it" are stood in for (the rules
under test are FolderWatch's own); the store is a real one on disk, as a restart reads it.

Rules checked after every step, for a version (path, size, modified time):
- once its trace ended (`done`), it is never handed over again, in this run or any later one;
- by itself (a scan) a version is handed over at most once per run;
- Trace What's There never hands over one whose trace is under way or ended;
- a version still for the settle time, never handed over in this run and not there before watching
  began, is handed over by the next scan.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule
from PySide6.QtCore import QSettings

from selamark_app import watch
from selamark_app.store import Store

NAMES = ["a.mp4", "b.mov", "c.mkv"]
SETTLE = 3.0


class Clock:
    now = 1000.0

    @classmethod
    def monotonic(cls) -> float:
        return cls.now


class Watched(RuleBasedStateMachine):
    root: Path  # set by the test

    @initialize()
    def begin(self):
        run = Path(tempfile.mkdtemp(dir=self.root))
        self.folder, self.data = run / "inbox", run / "data"
        self.folder.mkdir()
        self.files: dict[Path, tuple[int, int]] = {}
        self.mtime = 1
        self.done_versions: set[tuple[Path, tuple[int, int]]] = set()
        self.before: set[tuple[Path, tuple[int, int]]] = set()
        self.wrong: list[str] = []
        self._open(first=True)

    def _open(self, first: bool):
        store = Store(QSettings(str(self.data / "settings.ini"), QSettings.Format.IniFormat), self.data)
        self.w = watch.FolderWatch(store, settle_s=SETTLE, poll_ms=10_000_000)
        self.w.timer.stop()
        self.handed_now: list[tuple[Path, tuple[int, int]]] = []  # this run, by a scan
        self.asked: list[tuple[Path, tuple[int, int]]] = []  # this run, by Trace What's There
        self.in_flight: dict[Path, tuple[int, int]] = {}
        self.cancelled: dict[Path, tuple[int, int]] = {}
        self._by_scan = True
        self.w.ready.connect(self._ready)
        if first:
            self.before = {(p, s) for p, s in self.files.items()}
            self.w.start(self.folder)
        else:
            self.w.resume()
        self.w.timer.stop()

    def _ready(self, paths):
        # A Qt slot's exception never reaches the test: what is wrong is kept and asserted below.
        for p in paths:
            v = (p, self.files[p])
            if v in self.done_versions:
                self.wrong.append(f"{v} handed over again after its trace ended")
            if self._by_scan:
                if v in self.handed_now:
                    self.wrong.append(f"{v} handed over twice by itself in one run")
                self.handed_now.append(v)
            else:
                if self.in_flight.get(p) == v[1]:
                    self.wrong.append(f"{v} asked for while its trace is under way")
                self.asked.append(v)
            self.in_flight[p] = v[1]
            self.cancelled.pop(p, None)

    # ---- the folder ----

    @rule(name=st.sampled_from(NAMES), size=st.integers(1, 3))
    def land_or_change(self, name, size):
        self.mtime += 1
        self.files[self.folder / name] = (size, self.mtime)

    @rule(name=st.sampled_from(NAMES))
    def remove(self, name):
        self.files.pop(self.folder / name, None)

    # ---- time and scans ----

    @rule(seconds=st.sampled_from([0.0, 1.0, SETTLE, 10.0]))
    def scan(self, seconds):
        Clock.now += seconds
        self._by_scan = True
        self.w.scan()

    @rule()
    def settle(self):
        """A scan, the settle time, and a scan: what lands is handed over by the second."""
        self.w.scan()
        Clock.now += SETTLE
        self.w.scan()

    @rule()
    def ask_whats_there(self):
        self._by_scan = False
        try:
            self.w.there()
        finally:
            self._by_scan = True

    # ---- the page ----

    @precondition(lambda self: self.in_flight)
    @rule(data=st.data())
    def trace_ends(self, data):
        p = data.draw(st.sampled_from(sorted(self.in_flight)))
        stat = self.in_flight.pop(p)
        self.w.done(p)
        self.done_versions.add((p, stat))

    @precondition(lambda self: self.in_flight)
    @rule(data=st.data())
    def trace_cancelled(self, data):
        p = data.draw(st.sampled_from(sorted(self.in_flight)))
        self.cancelled[p] = self.in_flight.pop(p)
        self.w.release(p)

    @rule()
    def restart(self):
        self.w.shutdown()
        self.w.deleteLater()
        self._open(first=False)

    # ---- what must always hold ----

    @invariant()
    def nothing_handed_over_wrongly(self):
        assert not getattr(self, "wrong", []), self.wrong

    @invariant()
    def a_still_new_version_is_handed_over(self):
        """After a scan that found a version still for the settle time, it is handed over unless this
        run already dealt with it or it was there before watching began."""
        if not hasattr(self, "w"):
            return
        for p, stat in self.files.items():
            seen = self.w.pending.get(p)
            if seen is not None and seen[0] == stat and Clock.now - seen[1] >= SETTLE:
                before = len(self.handed_now)
                self._by_scan = True
                self.w.scan()
                assert len(self.handed_now) == before + 1 or (p, stat) in self.done_versions, (p, stat)


def test_the_watched_folder_never_traces_one_version_twice(qapp, tmp_path, monkeypatch):
    from hypothesis.stateful import run_state_machine_as_test

    Watched.root = tmp_path
    monkeypatch.setattr(watch, "time", Clock)
    monkeypatch.setattr(watch, "in_use", lambda p: False)
    current: dict = {}

    def videos(folder):
        m = current.get("m")
        return dict(m.files) if m is not None and folder == m.folder else {}

    class Bound(Watched):
        @initialize()
        def begin(self):
            current["m"] = self
            super().begin()

    monkeypatch.setattr(watch, "videos", videos)
    run_state_machine_as_test(
        Bound, settings=settings(max_examples=250, stateful_step_count=20, deadline=None)
    )
