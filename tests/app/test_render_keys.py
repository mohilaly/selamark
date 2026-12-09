"""A render in the app draws a fresh secret key. Tests and the self-test give each job a fixed one,
so a trace of a test render names the same person every run: a random key on a 12 s clip is
sometimes too weak to name anyone."""

from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QSettings

from selamark_app import mark_page, runner
from selamark_app.model import MarkJob
from selamark_app.store import Store, fixed_key


class Queue(list):
    put = list.append


def test_the_app_draws_a_fresh_key_for_every_job(tmp_path):
    assert Store(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), tmp_path).job_key is None


def test_a_fixed_key_is_one_per_job_and_the_same_every_day():
    assert (
        fixed_key("Screener_Clip_20261204")
        == fixed_key("Screener_Clip_20270101")
        != fixed_key("Other_20261204")
    )
    assert fixed_key("edit_a") != fixed_key("edit_b") and len(fixed_key("edit_a")) == 32


def test_the_engine_is_given_the_key(monkeypatch):
    got = {}
    monkeypatch.setattr(runner, "embed", lambda *a, **kw: got.update(kw) or "keys/k.manifest.json")
    monkeypatch.setattr(runner, "keep_awake", nullcontext)
    job = MarkJob(Path("src.mp4"), "k", ("Name One",), Path("copies"), Path("keys"))
    runner.run_render(job, Queue(), None, key=b"k" * 32)
    assert got["key"] == b"k" * 32
    runner.run_render(job, Queue(), None)
    assert got["key"] is None


def test_a_test_render_uses_its_stores_fixed_key(window, fake_source, fake_render, monkeypatch):
    started = []
    real = mark_page.EngineProcess
    monkeypatch.setattr(
        mark_page, "EngineProcess", lambda target, *a, **kw: started.append(target) or real(target, *a, **kw)
    )
    m = window().mark
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    m.job_name.setText("keyed")
    assert m.render()
    assert started[0].keywords == {"key": fixed_key("keyed")}
