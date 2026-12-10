"""The render queue never makes a job twice, and a job leaves it only once its copies are made: for
any queue of jobs, each of which renders, fails, has lost its source, is stopped hard after
publishing every copy, is stopped hard after publishing one, or is cancelled, rendered and then
rendered again.

- Render Queue starts the queued jobs in order, each at most once, and none after a cancelled one;
- after each run the queue holds exactly the jobs whose copies were not made, in their order, and
  the queue on disk is the same;
- a job whose copies were made is never started again.

The engine is fake_engine's (inline, writing only what a render would publish); sources are never
decoded (as conftest's fake_source)."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import fake_engine
import numpy as np
from conftest import InlineEngine
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from PySide6.QtCore import QSettings

from selamark_app import engine, mark_page, theme, viewer
from selamark_app.main_window import MainWindow
from selamark_app.model import ClipFacts, Phase
from selamark_app.store import Store, fixed_key

# what each job does when it is rendered, and whether its copies are then made
ENDS = {
    "renders": (fake_engine.renders, True),
    "fails": (fake_engine.renders, False),  # a source named "black": the engine refuses it
    "source gone": (None, False),
    "all published, then killed": (fake_engine.publishes_then_crashes, True),
    "one published, then killed": (fake_engine.publishes_one_then_crashes, False),
    "cancelled": (fake_engine.waits, False),
}


def facts(path):
    path = Path(path)
    return ClipFacts(
        path, 1920, 1080, Fraction(24), 10.0, 240, True, "aac", False, path.stat().st_size, "fps=24/1"
    )


def expected(queue: list[str], end: dict[str, str], published: set[str]) -> tuple[list[str], set[str]]:
    """What one Render Queue starts, and which jobs it makes: in order, a job whose source is gone or
    some of whose files are already there is refused before its engine starts; a cancelled job ends
    the run."""
    started, made = [], set()
    for j in queue:
        if end[j] == "source gone" or j in published:
            continue
        started.append(j)
        if ENDS[end[j]][1]:
            made.add(j)
        if end[j] == "cancelled":
            break
    return started, made


@settings(
    max_examples=12,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(ends=st.lists(st.sampled_from(sorted(ENDS)), min_size=1, max_size=4))
def test_the_queue_never_makes_a_job_twice_and_keeps_every_job_not_made(ends, qapp, qtbot, monkeypatch):
    monkeypatch.setattr(engine, "clip_facts", facts)
    monkeypatch.setattr(
        viewer,
        "grab_frame",
        lambda path, t, size, pre=None, info=None: np.full((size[1], size[0], 3), 90, np.uint8),
    )
    monkeypatch.setattr(mark_page, "EngineProcess", InlineEngine)
    theme.apply(qapp)
    d = Path(tempfile.mkdtemp())
    store = Store(QSettings(str(d / "settings.ini"), QSettings.Format.IniFormat), d / "data", fixed_key)
    store.save_prefs(replace(store.default_prefs(), copies_dir=d / "copies", keys_dir=d / "keys"))
    w = MainWindow(store, detect_encoders=False)
    try:
        m = w.mark
        end, sources = {}, {}
        for i, e in enumerate(ends):
            src = d / "sources" / f"Film {i}{' black' if e == 'fails' else ''}.mp4"
            src.parent.mkdir(exist_ok=True)
            src.write_bytes(b"never decoded")
            assert m.load_source(src)
            m._set_rows(())
            m.add_names([f"Name {i} One", f"Name {i} Two"])
            assert m.add_to_queue(), m.rows_msg.text.text()
            end[m.queue[-1].job], sources[m.queue[-1].job] = e, src
        calls: list[str] = []

        def render(job, q, cancel, key=None):
            calls.append(job.job)
            ENDS[end[job.job]][0](job, q, cancel, key)

        monkeypatch.setattr(mark_page, "run_render", render)
        for j, e in end.items():
            if e == "source gone":
                sources[j].unlink()

        made_ever: set[str] = set()
        published: set[str] = set()  # jobs some of whose files are in place
        for _ in range(2):
            queue = [j.job for j in m.queue]
            started, made = expected(queue, end, published)
            calls.clear()
            if not m.render_queue():
                assert not queue
                continue
            while m._queue_run is not None or m.driver.busy:
                qtbot.waitUntil(
                    lambda: (
                        (m._queue_run is None and not m.driver.busy)
                        or (m.driver.run.phase is Phase.RUNNING and end[calls[-1]] == "cancelled")
                    ),
                    timeout=10_000,
                )
                if m._queue_run is not None and calls and end[calls[-1]] == "cancelled":
                    m.cancel()
                    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=10_000)
            assert calls == started, ("the jobs started, in order", calls, started)
            assert not made & made_ever, "a job whose copies were made was started again"
            made_ever |= made
            published |= {
                j for j in started if end[j] in ("all published, then killed", "one published, then killed")
            }
            left = [j for j in queue if j not in made]
            assert [j.job for j in m.queue] == left, ("the queue keeps every job not made", m.queue, left)
            assert [j.job for j in store.queue()] == left, "the queue on disk is the queue"
    finally:
        w.shutdown()
        w.deleteLater()
        shutil.rmtree(d, ignore_errors=True)
