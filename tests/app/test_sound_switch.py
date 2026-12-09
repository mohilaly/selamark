"""The Mark page's "Also mark the sound" switch, what a job keeps of it, and what the Jobs and
Trace pages say of a job whose sound was marked. Fake sources and engine: nothing is decoded."""

import json

from selamark_app import engine
from selamark_app.model import MarkJob, job_from_raw, job_to_raw


def test_a_job_keeps_its_sound_switch_and_an_older_one_reads_as_off(tmp_path):
    job = MarkJob(tmp_path / "f.mp4", "f", ("Name One",), tmp_path / "c", tmp_path / "k", audio=True)
    assert job_from_raw(json.loads(json.dumps(job_to_raw(job)))) == job
    older = job_to_raw(job)
    del older["audio"]  # queued by a version without the switch
    assert job_from_raw(older).audio is False
    assert job_from_raw({**job_to_raw(job), "audio": "yes"}) is None
    assert MarkJob(tmp_path / "f.mp4", "f", ("Name One",), tmp_path / "c", tmp_path / "k").audio is False


def test_the_engine_is_asked_to_mark_the_sound_only_when_the_switch_is_on(tmp_path):
    job = MarkJob(tmp_path / "f.mp4", "f", ("Name One",), tmp_path / "c", tmp_path / "k")
    assert engine.settings_for(job).audio is False
    assert engine.settings_for(MarkJob(**{**job.__dict__, "audio": True})).audio is True


# ---------- what a trace says when the sound took part ----------

from pathlib import Path  # noqa: E402

from selamark_app import report  # noqa: E402
from selamark_app.answer import sound_detail, words  # noqa: E402
from selamark_app.model import Answer, Film, ScoreRow, SearchOutcome, TraceOutcome, Tried, Verdict  # noqa: E402

M = Path("jobA.manifest.json")


def traced(**kw) -> SearchOutcome:
    rows = (ScoreRow("r001", "Name One", 9.0, 0.9, -12.0, True), ScoreRow("r002", "Name Two", 0.1, 0.5, -0.2))
    t = TraceOutcome(Verdict.MATCH, ("Name One",), rows, 9.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 1, **kw)
    return SearchOutcome(
        Answer.MATCH,
        (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH),),
        1,
        1e-6,
        M,
        t,
        suspect_sha256="ab" * 32,
    )


def test_the_answer_says_when_the_sound_took_part(qapp):
    from test_report import facts

    used = traced(sound="used", sound_bits=151, sound_bits_total=160, sound_presence=31.0)
    w = words(used, None)
    assert "Read from the picture and the sound: 151 of the sound's 160 bits." in w.how
    html = report.report_html(report.Report(used, None, facts()))
    assert (
        "Read from the picture and the sound: 151 of the sound&#x27;s 160 bits." in html
        or "Read from the picture and the sound: 151 of the sound's 160 bits." in html
    )
    assert "Sound" in html and "31.0" in html
    for o in (traced(), traced(sound="not found", sound_presence=0.4), traced(sound="no sound")):
        assert "sound" not in words(o, None).how.lower()


def test_details_say_what_came_of_the_sound():
    t = traced(sound="used", sound_bits=151, sound_bits_total=160, sound_presence=31.04).trace
    assert sound_detail(t) == "151 of 160 bits read, presence 31.0 (found above 3)"
    assert sound_detail(traced().trace) is None  # the job's sound was not marked
    assert "no sound" in sound_detail(traced(sound="no sound").trace)
    assert "not found" in sound_detail(traced(sound="not found", sound_presence=0.4).trace)
    assert "original film only" in sound_detail(traced(sound="needs original").trace)
    assert "picture alone" in sound_detail(traced(sound="not placed").trace)


def test_the_facts_show_the_sound_only_with_details_open(qapp):
    from selamark_app.trace_page import FactsBox

    box = FactsBox()
    box.show_outcome(
        traced(sound="used", sound_bits=151, sound_bits_total=160, sound_presence=31.0).trace, "log"
    )
    assert box.vals["Sound"].isHidden()
    box.set_details(True)
    assert not box.vals["Sound"].isHidden() and box.vals["Sound"].text().startswith("151 of 160 bits read")
    box.show_outcome(traced().trace, "log")
    assert box.vals["Sound"].isHidden(), "a job whose sound was not marked says nothing of it"


def test_the_jobs_page_says_whether_a_jobs_sound_was_marked(window, tmp_path):
    from test_decide import job, write

    from sela_mark.embed import Manifest, sound_settings
    from sela_mark.video import Sound
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Library

    plain = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    marked = job(tmp_path, "jobB", write(tmp_path / "Film2.mp4", b"source2"), {"Name One": b"2" * 64})
    m = Manifest.load(marked)
    m.settings["audio"] = sound_settings(Sound(2, "stereo", 48000, "aac", 0.0, 10.0, 1), 480000)
    m.save(marked)
    w = window()
    w.set_library(Library((entry_from_manifest(plain, None), entry_from_manifest(marked, None))))
    w.show_page(2)
    said = {}
    for row in (0, 1):
        w.jobs.table.selectRow(row)
        said[w.jobs.title.text()] = w.jobs.details.values["Sound"].text()
    assert said["jobA"] == "Not marked: copied as it was"
    assert said["jobB"] == "Marked too: a second hidden mark in the first sound track (AAC 256k)"


# ---------- the switch on the Mark page ----------


def shown(window):
    from PySide6.QtTest import QTest

    w = window()
    w.resize(1440, 900)
    w.show()
    QTest.qWait(30)
    return w, w.mark


def test_the_switch_comes_off_and_says_what_it_does_and_costs(window, fake_source):
    from selamark_app.mark_page import SOUND_WORDS

    w, m = shown(window)
    assert m.load_source(fake_source())
    assert not m.audio.isChecked() and m.audio.isEnabled()
    assert m.more_form.isAncestorOf(m.audio) and m.audio_note.text() == SOUND_WORDS
    for said in (
        "second hidden mark",
        "first sound track",
        "AAC",
        "digital copies",
        "recording of a speaker",
    ):
        assert said in SOUND_WORDS
    assert m.more_note.text() == "" and m.current_job().audio is False
    m.audio.setChecked(True)
    assert "sound" in m.more_note.text(), "beside More settings: what is not as it comes"
    assert m.current_job().audio is True and engine.settings_for(m.current_job()).audio is True


def test_a_film_with_no_sound_turns_the_switch_off_and_says_why(window, fake_source, monkeypatch):
    from dataclasses import replace

    w, m = shown(window)
    assert m.load_source(fake_source())
    m.audio.setChecked(True)
    real = engine.clip_facts
    monkeypatch.setattr(engine, "clip_facts", lambda p: replace(real(p), has_audio=False, audio_codec=None))
    assert m.load_source(fake_source("Silent.mp4"))
    assert not m.audio.isChecked() and not m.audio.isEnabled()
    assert "no sound" in m.audio_note.text().lower()
    assert m.current_job().audio is False and m.more_note.text() == ""


def test_a_job_put_back_on_the_page_keeps_its_switch(window, fake_source, tmp_path):
    w, m = shown(window)
    job = MarkJob(fake_source(), "f", ("Name One",), tmp_path / "c", tmp_path / "k", audio=True)
    assert m.show_job(job) and m.audio.isChecked() and m.current_job().audio is True
    assert m.show_job(MarkJob(**{**job.__dict__, "audio": False})) and not m.audio.isChecked()


def test_a_hard_stop_while_the_sound_was_marked_leaves_its_sound_files_to_clean_up(tmp_path):
    from selamark_app.runner import run_files

    copies, keys = tmp_path / "c", tmp_path / "k"
    copies.mkdir()
    keys.mkdir()
    mine = copies / "f_r001_NameOne.mp4.sound.0a1b2c3d.partial"
    other = copies / "f_r001_NameOne.mp4.sound.99999999.partial"  # another run's: never this one's
    for p in (mine, other):
        p.write_bytes(b"sound")
    got = list(run_files("f", copies, keys, ["f_r001_NameOne.mp4"], "0a1b2c3d"))
    assert mine in got and other not in got
