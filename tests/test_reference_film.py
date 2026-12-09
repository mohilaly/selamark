"""The saved reference on real films: made with the job, read by a trace when the original film was moved,
and never a reason to name or clear anyone when it is damaged or gone."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest

import sela_mark.embed as em
from sela_mark import reference as ref
from sela_mark.detect import WORK_W, detect, mark_given, mark_residual
from sela_mark.embed import Manifest, Settings, embed
from sela_mark.errors import ReferenceDamaged
from sela_mark.video import probe, read_luma, source_chain, working_size

from test_roundtrip import KEY, make_clip

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def job(tmp_path_factory):
    d = tmp_path_factory.mktemp("ref")
    src = d / "film" / "src.mp4"
    src.parent.mkdir()
    make_clip(src, size="1280x720", seconds=40)
    with_sound = d / "film" / "film.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:d=40",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-shortest",
            str(with_sound),
        ],
        check=True,
    )
    man = embed(
        with_sound, d / "out", ["One", "Two", "Three"], "rf", Settings(), d / "keys", visible=False, key=KEY
    )
    leak = d / "leak.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "5",
            "-i",
            str(d / "out" / "rf_r002_Two.mp4"),
            "-vf",
            "scale=480:-2",
            "-c:v",
            "libx264",
            "-b:v",
            "300k",
            "-an",
            str(leak),
        ],
        check=True,
    )
    return d, man, with_sound, leak


@pytest.fixture
def moved(job):
    """The original film moved away for one test, then put back."""
    d, man, film, leak = job
    away = d / "away.mp4"
    shutil.move(film, away)
    yield
    shutil.move(away, film)


def test_a_job_made_now_carries_its_reference_beside_the_key_file(job):
    d, man, film, _ = job
    m = Manifest.load(man)
    assert m.reference is not None and m.reference["file"] == "rf.reference"
    assert sorted(p.name for p in (d / "keys").iterdir() if not p.name.endswith(".checks.jsonl")) == [
        "rf.manifest.json",
        "rf.reference",
    ]
    assert ref.status(man) is ref.Status.SAVED
    assert (m.reference["width"], m.reference["height"]) == working_size(probe(film), WORK_W) == (640, 360)
    with ref.opened(man) as plain:
        info = probe(plain)
        assert (info.width, info.height) == (640, 360) and info.audio_codec == "aac", (
            "the first sound track, copied"
        )
        frames = sum(1 for _ in read_luma(plain, m.reference["chain"], (640, 360)))
        assert frames == m.n_frames, "the reference holds every frame the copies were made from"
        # The reference is the original as the detector reads it, frame for frame, give or take H.264 at
        # CRF 20 (this test clip carries noise that changes every frame: about 3 grey levels of it are lost).
        o = [f.astype(np.int16) for f, _ in zip(read_luma(film, m.chain, (640, 360)), range(48))]
        r = [
            f.astype(np.int16) for f, _ in zip(read_luma(plain, m.reference["chain"], (640, 360)), range(48))
        ]
        same = [float(np.abs(a - b).mean()) for a, b in zip(o, r)]
        next_one = [float(np.abs(a - b).mean()) for a, b in zip(o, r[1:])]
        assert max(same) < 4.0 and min(next_one) > 5 * max(same), (same, next_one)


def test_a_reencoded_leak_is_named_with_the_original_moved_away(job, moved, tmp_path, monkeypatch):
    d, man, film, leak = job
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    said = []
    res = detect(man, leak, log=said.append)
    assert res.verdict == "match" and res.accused == ["Two"]
    assert res.used_reference and any("saved reference" in s for s in said)
    assert list(tmp_path.iterdir()) == [], "nothing unencrypted is left after the trace"
    j, o = res.evidence.samples[0]
    assert mark_residual(man, leak, None, j, o) is not None
    assert mark_given(man, None, o, "r002") is not None
    assert list(tmp_path.iterdir()) == []


def test_the_trace_against_the_reference_scores_close_to_the_original(job, moved):
    d, man, film, leak = job
    with_ref = detect(man, leak, log=lambda *_: None)
    shutil.copy(d / "away.mp4", d / "copy-of-original.mp4")
    with_original = detect(man, leak, d / "copy-of-original.mp4", log=lambda *_: None)
    z = lambda r: next(x["z"] for x in r.rows if x["id"] == "r002")
    assert not with_original.used_reference and with_original.accused == ["Two"]
    assert z(with_ref) >= 0.9 * z(with_original), (z(with_ref), z(with_original))


def test_with_the_reference_gone_too_the_trace_needs_the_original_as_before(job, moved):
    d, man, film, leak = job
    sealed = d / "keys" / "rf.reference"
    shutil.move(sealed, d / "ref-away")
    try:
        assert ref.status(man) is ref.Status.MISSING
        with pytest.raises(FileNotFoundError):
            detect(man, leak, log=lambda *_: None)
    finally:
        shutil.move(d / "ref-away", sealed)


def test_a_damaged_reference_names_and_clears_nobody(job, moved, tmp_path, monkeypatch):
    d, man, film, leak = job
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    sealed = d / "keys" / "rf.reference"
    good = sealed.read_bytes()
    bad = bytearray(good)
    bad[len(bad) // 2] ^= 0x10
    sealed.write_bytes(bytes(bad))
    try:
        with pytest.raises(ReferenceDamaged):
            detect(man, leak, log=lambda *_: None)
    finally:
        sealed.write_bytes(good)
    assert list(tmp_path.iterdir()) == []


def test_an_old_key_file_without_a_reference_loads_and_traces_as_before(job, tmp_path):
    d, man, film, leak = job
    old = json.loads(man.read_text(encoding="utf-8"))
    del old["reference"]
    old_man = tmp_path / "old.manifest.json"
    old_man.write_text(json.dumps(old), encoding="utf-8")
    res = detect(old_man, leak, log=lambda *_: None)
    assert res.verdict == "match" and res.accused == ["Two"] and not res.used_reference


def test_make_reference_for_an_old_job_then_trace_without_its_original(job, tmp_path, monkeypatch):
    d, man, film, leak = job
    keys = tmp_path / "keys"
    keys.mkdir()
    old = json.loads(man.read_text(encoding="utf-8"))
    del old["reference"]
    old["source"] = str(tmp_path / "film.mp4")
    shutil.copy(film, tmp_path / "film.mp4")
    old_man = keys / "old.manifest.json"
    old_man.write_text(json.dumps(old, indent=2), encoding="utf-8")
    assert ref.status(old_man) is ref.Status.NONE
    heard = []
    field = ref.make(old_man, progress=heard.append)
    assert ref.status(old_man) is ref.Status.SAVED and field["file"] == "old.reference"
    again = json.loads(old_man.read_text(encoding="utf-8"))
    assert again.pop("reference") == field and again == old, "only the reference was added to the key file"
    assert sorted(p.name for p in keys.iterdir()) == ["old.manifest.json", "old.reference"]
    assert {p.stage for p in heard} >= {"hash", "reference"} and heard[-1].done == 1.0
    (tmp_path / "film.mp4").unlink()
    res = detect(old_man, leak, log=lambda *_: None)
    assert res.used_reference and res.accused == ["Two"]


def test_the_switch_off_makes_no_reference(job, tmp_path):
    d, man, film, leak = job
    out = embed(
        film,
        tmp_path / "out",
        ["One"],
        "noref",
        Settings(save_reference=False),
        tmp_path / "keys",
        visible=False,
        key=bytes(range(50, 82)),
    )
    assert Manifest.load(out).reference is None
    assert sorted(p.name for p in (tmp_path / "keys").iterdir()) == ["noref.manifest.json"]
