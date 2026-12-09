"""The command line's detect read the job's saved reference only when the original was not where the
key file says. When a file is there but is not the job's film (OriginalDiffers) or can't be read to its
end (UnreadableVideo about it), the app's search reads the reference instead; the command line stopped.
It now does as the app does (without --force: --force reads the file that differs, as before)."""

import contextlib
import json

import pytest

from sela_mark import cli
from sela_mark.detect import Result
from sela_mark.errors import OriginalDiffers, UnreadableVideo

REFERENCE = {
    "file": "j.reference",
    "sha256": "ef" * 32,
    "size": 6,
    "plain_sha256": "01" * 32,
    "chain": "setpts=PTS-STARTPTS,fps=24/1",
    "width": 640,
    "height": 360,
}


def key_file(tmp_path, reference=True):
    film = tmp_path / "Film.mp4"
    film.write_bytes(b"another film now")
    d = dict(
        version=2,
        job="j",
        key_hex="11" * 32,
        source=str(film),
        source_sha256="0" * 64,
        width=640,
        height=360,
        fps="24/1",
        n_frames=240,
        seg_frames=24,
        n_bits=40,
        exclude=[],
        settings={},
        recipients=[dict(id="r001", name="Name One", file="a.mp4", sha256="1" * 64)],
        chain="fps=24/1",
    )
    if reference:
        d["reference"] = REFERENCE
    path = tmp_path / "j.manifest.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    return path, film


def stand_ins(monkeypatch, tmp_path, first: Exception):
    calls = []

    def detect(manifest, suspect, original, *a, reference=None, **kw):
        calls.append(reference)
        if reference is None:
            raise first
        return Result("match", 30, 40, 240, accused=["Name One"], used_reference=True)

    @contextlib.contextmanager
    def opened(manifest):
        yield tmp_path / "plain.mkv"

    monkeypatch.setattr(cli, "detect", detect)
    monkeypatch.setattr("sela_mark.reference.opened", opened)
    monkeypatch.setattr(cli, "record_check", lambda *a, **k: ({}, 1))
    return calls


@pytest.mark.parametrize("why", ["differs", "unreadable"])
def test_a_file_at_the_originals_place_that_cannot_be_used_reads_the_saved_reference(
    tmp_path, monkeypatch, capsys, why
):
    man, film = key_file(tmp_path)
    first = OriginalDiffers() if why == "differs" else UnreadableVideo(film, "moov atom not found")
    calls = stand_ins(monkeypatch, tmp_path, first)
    assert cli.main(["detect", str(man), str(tmp_path / "leak.mp4")]) == 0
    assert calls == [None, tmp_path / "plain.mkv"]
    said = capsys.readouterr().out
    assert "reading the job's saved reference instead" in said and "Name One" in said, said


def test_with_force_a_file_that_differs_is_not_replaced_by_the_reference(tmp_path, monkeypatch):
    man, _film = key_file(tmp_path)
    calls = stand_ins(monkeypatch, tmp_path, OriginalDiffers())
    with pytest.raises(OriginalDiffers):
        cli.main(["detect", str(man), str(tmp_path / "leak.mp4"), "--force"])
    assert calls == [None]


def test_without_a_reference_or_with_another_file_unreadable_it_stops_as_before(tmp_path, monkeypatch):
    man, _film = key_file(tmp_path, reference=False)
    calls = stand_ins(monkeypatch, tmp_path, OriginalDiffers())
    with pytest.raises(OriginalDiffers):
        cli.main(["detect", str(man), str(tmp_path / "leak.mp4")])
    man, _film = key_file(tmp_path)
    calls = stand_ins(monkeypatch, tmp_path, UnreadableVideo(tmp_path / "leak.mp4", "cut short"))
    with pytest.raises(UnreadableVideo):
        cli.main(["detect", str(man), str(tmp_path / "leak.mp4")])
    assert calls == [None]
