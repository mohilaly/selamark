"""Which copies can go (selamark_app/copies.py): the job's own, byte for byte, once its reference opens."""

import hashlib
import io

import pytest

from sela_mark.embed import Manifest, Recipient
from sela_mark.errors import ReferenceDamaged
from sela_mark.reference import seal
from selamark_app import copies

KEY = b"k" * 32


@pytest.fixture
def job(tmp_path):
    keys, out, film = tmp_path / "keys", tmp_path / "copies", b"small film"
    keys.mkdir()
    out.mkdir()
    buf = io.BytesIO()
    seal([film], buf, KEY)
    (keys / "J.reference").write_bytes(buf.getvalue())
    people = []
    for i, data in enumerate((b"copy one", b"copy two", b"copy three"), 1):
        (out / f"J_r{i:03d}.mp4").write_bytes(data)
        people.append(Recipient(f"r{i:03d}", f"N{i}", f"J_r{i:03d}.mp4", hashlib.sha256(data).hexdigest()))
    ref = dict(file="J.reference", sha256=hashlib.sha256(buf.getvalue()).hexdigest(), size=len(buf.getvalue()),
               plain_sha256=hashlib.sha256(film).hexdigest(), chain="setpts=PTS-STARTPTS,fps=24/1",
               width=640, height=360)  # fmt: skip
    m = Manifest(2, "J", KEY.hex(), "film.mp4", "a" * 64, 1280, 720, "24", 240, 24, 900, [], {}, people,
                 chain="fps=24/1", reference=ref)  # fmt: skip
    m.save(keys / "J.manifest.json")
    return keys / "J.manifest.json", out


def test_only_the_jobs_own_copies_are_found(job):
    manifest, out = job
    (out / "J_r002.mp4").write_bytes(b"edited since")
    (out / "notes.txt").write_text("mine")
    (out / "J_r003.mp4").unlink()
    got = copies.find_copies(manifest, out)
    assert [f.path.name for f in got.files] == ["J_r001.mp4"] and got.changed == ("J_r002.mp4",)
    assert not got.sound


@pytest.mark.parametrize("how", ["damaged", "gone", "none"])
def test_without_a_reference_that_opens_no_copy_is_offered(job, how):
    manifest, out = job
    ref = manifest.parent / "J.reference"
    if how == "damaged":
        ref.write_bytes(ref.read_bytes()[:-1] + b"\0")
    elif how == "gone":
        ref.unlink()
    else:
        m = Manifest.load(manifest)
        m.reference = None
        m.save(manifest)
    with pytest.raises((ReferenceDamaged, FileNotFoundError, ValueError)):
        copies.find_copies(manifest, out)


def test_a_file_changed_after_it_was_read_is_not_removed(job, monkeypatch):
    from PySide6.QtCore import QFile

    binned = []

    def bin_it(name):
        from pathlib import Path

        binned.append(Path(name).name)
        Path(name).unlink()

    monkeypatch.setattr(QFile, "moveToTrash", bin_it)
    manifest, out = job
    got = copies.find_copies(manifest, out)
    (out / "J_r002.mp4").write_bytes(b"something else")
    moved, left = copies.to_bin(got.files)
    assert [p.name for p in moved] == binned == ["J_r001.mp4", "J_r003.mp4"]
    assert [p.name for p in left] == ["J_r002.mp4"] and (out / "J_r002.mp4").read_bytes() == b"something else"
