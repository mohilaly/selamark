"""Two things a copy does not keep of its film, said when the film is chosen: an HDR master (PQ or HLG)
is made into 8-bit copies (still tagged HDR), and only the first of several sound tracks is kept.
Nothing about how copies are made changes."""

import subprocess
from dataclasses import replace
from fractions import Fraction

import pytest

from selamark_app import engine
from selamark_app.mark_page import facts_notes, facts_text
from selamark_app.model import ClipFacts


def facts(tmp_path, **kw) -> ClipFacts:
    f = ClipFacts(
        tmp_path / "Film.mov", 3840, 2160, Fraction(24), 10.0, 240, True, "pcm_s24le", False, 1, "fps=24/1"
    )
    return replace(f, **kw)


@pytest.mark.parametrize("transfer, name", [("smpte2084", "PQ"), ("arib-std-b67", "HLG")])
def test_an_hdr_master_says_its_copies_are_8_bit(tmp_path, transfer, name):
    (note,) = facts_notes(facts(tmp_path, transfer=transfer))
    assert f"HDR ({name})" in note and "8-bit" in note, note
    assert note in facts_text(facts(tmp_path, transfer=transfer)).values()


def test_several_sound_tracks_say_only_the_first_is_kept(tmp_path):
    (note,) = facts_notes(facts(tmp_path, sound_tracks=3))
    assert "3 sound tracks" in note and "only the first" in note, note


def test_an_ordinary_film_has_nothing_to_say(tmp_path):
    assert facts_notes(facts(tmp_path, transfer="bt709", sound_tracks=1)) == []
    assert facts_notes(facts(tmp_path)) == []


def test_the_mark_page_shows_them_when_the_film_is_chosen(window, fake_source, monkeypatch):
    def hdr(path):
        return facts(path.parent, path=path, transfer="smpte2084", sound_tracks=2)

    w = window()
    m = w.mark
    src = fake_source("HDR Master.mov")
    monkeypatch.setattr(engine, "clip_facts", hdr)
    assert m.load_source(src)
    said = m.source_msg.text.text()
    assert not m.source_msg.isHidden() and "HDR (PQ)" in said and "2 sound tracks" in said, said
    monkeypatch.setattr(engine, "clip_facts", lambda p: facts(p.parent, path=p))
    assert m.load_source(src)
    assert m.source_msg.isHidden()


@pytest.mark.slow
def test_probe_counts_the_sound_tracks(tmp_path):
    from sela_mark.video import ffmpeg_paths, probe

    out = tmp_path / "two.mkv"
    subprocess.run(
        [
            ffmpeg_paths()[0],
            *("-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=1"),
            *("-f", "lavfi", "-i", "sine=d=1", "-f", "lavfi", "-i", "sine=f=880:d=1"),
            *("-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", str(out)),
        ],
        check=True,
    )
    assert probe(out).sound_tracks == 2
