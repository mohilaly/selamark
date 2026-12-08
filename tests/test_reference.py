"""The saved reference: a small copy of the film, encrypted with a key drawn from the job's own key, so a
trace can run after the original film was moved. These tests use bytes, not films: the format must
give back exactly what went in, and refuse (by name) anything changed, cut short, reordered or opened
with another job's key. Nothing unencrypted may outlive the trace that needed it."""
import io
import json
import os
import struct
import tempfile
from pathlib import Path

import pytest

from sela_mark import reference as ref
from sela_mark.embed import Manifest
from sela_mark.errors import DamagedKeyFile, ReferenceDamaged

KEY = bytes(range(32))
OTHER = bytes(range(1, 33))


def seal(data: bytes, key: bytes = KEY) -> bytes:
    out = io.BytesIO()
    ref.seal(iter([data[i:i + 300_000] for i in range(0, len(data), 300_000)] or [b""]), out, key)
    return out.getvalue()


def unseal(blob: bytes, key: bytes = KEY) -> bytes:
    return b"".join(ref.unseal(io.BytesIO(blob), key))


@pytest.mark.parametrize("size", [0, 1, ref.CHUNK - 1, ref.CHUNK, ref.CHUNK + 1, 3 * ref.CHUNK, 2 * ref.CHUNK + 12345])
def test_what_is_sealed_opens_to_the_very_same_bytes(size):
    data = os.urandom(size)
    blob = seal(data)
    assert unseal(blob) == data
    assert size < 16 or data[:64] not in blob


def test_two_seals_of_the_same_film_differ_salt_and_nonces_are_fresh():
    data = os.urandom(5000)
    a, b = seal(data), seal(data)
    assert a != b and unseal(a) == unseal(b) == data


def records(blob: bytes) -> tuple[bytes, list[bytes]]:
    head, rest = blob[:ref.HEADER_LEN], blob[ref.HEADER_LEN:]
    step = ref.NONCE + ref.CHUNK + ref.TAG
    return head, [rest[i:i + step] for i in range(0, len(rest), step)]


def test_a_flipped_byte_anywhere_fails_closed():
    blob = bytearray(seal(os.urandom(2 * ref.CHUNK + 999)))
    for at in (3, ref.HEADER_LEN - 1, ref.HEADER_LEN + 5, ref.HEADER_LEN + ref.CHUNK, len(blob) - 1):
        bad = bytearray(blob)
        bad[at] ^= 0x01
        with pytest.raises(ReferenceDamaged):
            unseal(bytes(bad))


def test_a_missing_last_chunk_fails_closed():
    head, recs = records(seal(os.urandom(3 * ref.CHUNK)))
    assert len(recs) == 3
    with pytest.raises(ReferenceDamaged):
        unseal(head + b"".join(recs[:2]))
    with pytest.raises(ReferenceDamaged):
        unseal(head + b"".join(recs[:-1]) + recs[-1][:100])      # the last cut short
    with pytest.raises(ReferenceDamaged):
        unseal(head)                                              # no chunk at all


def test_swapped_or_repeated_chunks_fail_closed():
    head, recs = records(seal(os.urandom(3 * ref.CHUNK)))
    for order in ([1, 0, 2], [0, 0, 2], [0, 1, 1, 2], [0, 2, 1]):
        with pytest.raises(ReferenceDamaged):
            unseal(head + b"".join(recs[i] for i in order))


def test_a_chunk_from_another_file_of_the_same_job_fails_closed():
    data = os.urandom(2 * ref.CHUNK)
    head_a, recs_a = records(seal(data))
    _, recs_b = records(seal(data))
    with pytest.raises(ReferenceDamaged):
        unseal(head_a + recs_a[0] + recs_b[1])


def test_another_jobs_key_cannot_open_it():
    blob = seal(os.urandom(4000))
    with pytest.raises(ReferenceDamaged, match="key"):
        unseal(blob, OTHER)


def test_a_file_that_is_not_a_reference_is_named_as_such():
    with pytest.raises(ReferenceDamaged):
        unseal(b"not a reference at all, just some bytes" * 10)


def test_the_damage_is_found_before_anything_after_it_is_given_out():
    """A reader takes a chunk only once it is proven: a damaged second chunk stops the stream before
    any of the second chunk's bytes are handed over."""
    data = os.urandom(2 * ref.CHUNK + 10)
    blob = bytearray(seal(data))
    blob[ref.HEADER_LEN + ref.NONCE + ref.CHUNK + ref.TAG + ref.NONCE + 7] ^= 0x80
    got = []
    with pytest.raises(ReferenceDamaged):
        for part in ref.unseal(io.BytesIO(bytes(blob)), KEY):
            got.append(part)
    assert b"".join(got) == data[:ref.CHUNK]


# ---------- the key file's reference field ----------

OLD_KEY_FILE = {   # a job made before the saved reference (0.13, the phone-fit engine): no "reference"
    "version": 2, "job": "oldjob", "key_hex": KEY.hex(), "source": "C:/films/somewhere/film.mov",
    "source_sha256": "ab" * 32, "width": 1920, "height": 1080, "fps": "24/1", "n_frames": 240, "seg_frames": 24,
    "n_bits": 40, "exclude": [[0.1, 0.4, 0.2, 0.2]], "settings": {"alpha": 1.2, "tiles_x": 2, "tiles_y": 2},
    "recipients": [{"id": "r001", "name": "Name One", "file": "oldjob_r001_NameOne.mp4", "sha256": "cd" * 32}],
    "scheme": Manifest.__dataclass_fields__["scheme"].default, "chain": "fps=24/1",
}

GOOD = {"file": "job.reference", "sha256": "ef" * 32, "size": 1234, "plain_sha256": "01" * 32,
        "chain": "fps=24/1", "width": 640, "height": 360}


def write_key(tmp_path, d) -> Path:
    p = tmp_path / "job.manifest.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    return p


def test_a_key_file_from_before_the_reference_loads_as_it_did(tmp_path):
    m = Manifest.load(write_key(tmp_path, OLD_KEY_FILE))
    assert m.reference is None and m.job == "oldjob" and m.recipients[0].name == "Name One"
    assert ref.status(write_key(tmp_path, OLD_KEY_FILE)) is ref.Status.NONE


def test_a_key_file_with_a_reference_loads_and_saves_it(tmp_path):
    m = Manifest.load(write_key(tmp_path, {**OLD_KEY_FILE, "reference": GOOD}))
    assert m.reference == GOOD
    out = tmp_path / "again.manifest.json"
    m.save(out)
    assert Manifest.load(out).reference == GOOD


@pytest.mark.parametrize("bad", [
    "job.reference",
    {**GOOD, "file": "../job.reference"},
    {**GOOD, "file": "sub/job.reference"},
    {**GOOD, "file": "sub\\job.reference"},
    {**GOOD, "file": ""},
    {**GOOD, "file": ".."},
    {**GOOD, "sha256": "xyz"},
    {**GOOD, "plain_sha256": 5},
    {**GOOD, "size": -1},
    {**GOOD, "size": True},
    {**GOOD, "width": 0},
    {**GOOD, "height": "360"},
    {**GOOD, "chain": 3},
    {k: v for k, v in GOOD.items() if k != "chain"},
])
def test_a_reference_field_that_is_not_well_formed_is_refused(tmp_path, bad):
    with pytest.raises(DamagedKeyFile, match="reference"):
        Manifest.load(write_key(tmp_path, {**OLD_KEY_FILE, "reference": bad}))


# ---------- opening for one trace, and nothing left behind ----------


def make_job(tmp_path, data: bytes, key: bytes = KEY) -> Path:
    """A key file whose reference holds `data` (bytes standing in for the film's small copy)."""
    keys = tmp_path / "keys"
    keys.mkdir(parents=True, exist_ok=True)
    blob = seal(data, key)
    (keys / "job.reference").write_bytes(blob)
    import hashlib
    field = {"file": "job.reference", "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob),
             "plain_sha256": hashlib.sha256(data).hexdigest(), "chain": "fps=24/1", "width": 640, "height": 360}
    p = keys / "job.manifest.json"
    p.write_text(json.dumps({**OLD_KEY_FILE, "key_hex": key.hex(), "reference": field}), encoding="utf-8")
    return p


@pytest.fixture
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def test_opened_gives_the_reference_for_one_trace_then_removes_it(tmp_path, temp_root):
    data = os.urandom(ref.CHUNK + 77)
    m = make_job(tmp_path, data)
    assert ref.status(m) is ref.Status.SAVED
    with ref.opened(m) as path:
        assert path.read_bytes() == data
        assert path.is_relative_to(temp_root)
    assert not path.exists() and list(temp_root.iterdir()) == []


def test_opened_removes_it_after_an_exception_inside(tmp_path, temp_root):
    m = make_job(tmp_path, os.urandom(1000))
    with pytest.raises(KeyError):
        with ref.opened(m) as path:
            raise KeyError("the trace failed")
    assert not path.exists() and list(temp_root.iterdir()) == []


def test_a_damaged_reference_leaves_nothing_behind_and_says_so(tmp_path, temp_root):
    m = make_job(tmp_path, os.urandom(2 * ref.CHUNK + 5))
    f = m.parent / "job.reference"
    blob = bytearray(f.read_bytes())
    blob[-3] ^= 1
    f.write_bytes(bytes(blob))
    assert ref.status(m) is ref.Status.SAVED       # a quick look: there, of the right size
    with pytest.raises(ReferenceDamaged):
        with ref.opened(m):
            pass
    assert list(temp_root.iterdir()) == []


def test_another_jobs_reference_put_in_its_place_is_refused(tmp_path, temp_root):
    mine = make_job(tmp_path / "a", os.urandom(3000))
    theirs = make_job(tmp_path / "b", os.urandom(3000), OTHER)
    (mine.parent / "job.reference").write_bytes((theirs.parent / "job.reference").read_bytes())
    with pytest.raises(ReferenceDamaged):
        with ref.opened(mine):
            pass
    assert list(temp_root.iterdir()) == []


def test_a_missing_reference_is_said_to_be_missing(tmp_path, temp_root):
    m = make_job(tmp_path, os.urandom(100))
    (m.parent / "job.reference").unlink()
    assert ref.status(m) is ref.Status.MISSING
    with pytest.raises(FileNotFoundError):
        with ref.opened(m):
            pass


def test_sweep_removes_what_a_crashed_run_left_and_keeps_a_live_one(tmp_path, temp_root):
    dead = temp_root / f"{ref.PREFIX}dead"
    dead.mkdir()
    (dead / ref.OWNER).write_text("999999999", encoding="ascii")
    (dead / "reference.mkv").write_bytes(b"film")
    no_owner = temp_root / f"{ref.PREFIX}none"
    no_owner.mkdir()
    (no_owner / "reference.mkv").write_bytes(b"film")
    os.utime(no_owner, (1e9, 1e9))                   # long ago: one opening this moment is kept
    young = temp_root / f"{ref.PREFIX}young"
    young.mkdir()
    other = temp_root / "someone-elses"
    other.mkdir()
    m = make_job(tmp_path, os.urandom(100))
    with ref.opened(m) as live:
        removed = ref.sweep()
        assert live.exists()
    assert sorted(p.name for p in removed) == sorted([dead.name, no_owner.name])
    assert not dead.exists() and not no_owner.exists() and other.exists() and young.exists()


def test_the_header_names_the_format_and_its_version():
    blob = seal(b"x")
    assert blob.startswith(ref.MAGIC)
    assert len(ref.MAGIC) + ref.SALT == ref.HEADER_LEN
    assert struct.calcsize(">QB") == 9


# ---------- making one: a small script stands in for ffmpeg ----------

FAKE = r'''
import sys, time
n, rc = int(sys.argv[1]), int(sys.argv[2])
block = bytes(range(256)) * 256                      # 64 KiB
for i in range(n):
    sys.stdout.buffer.write(block)
    sys.stdout.buffer.flush()
    sys.stderr.write(f"frame={i}\nout_time_us={(i + 1) * 100000}\nprogress=continue\n")
    sys.stderr.flush()
if rc:
    sys.stderr.write("Could not write header (incorrect codec parameters ?): Invalid argument\n")
sys.exit(rc)
'''


@pytest.fixture
def fake_encoder(tmp_path, monkeypatch):
    from fractions import Fraction

    from sela_mark import video
    from sela_mark.video import Info
    script = tmp_path / "fake_ffmpeg.py"
    script.write_text(FAKE, encoding="utf-8")
    started = []

    def use(blocks: int, rc: int = 0):
        def popen(cmd, **kw):
            import subprocess
            import sys
            started.append(cmd)
            return subprocess.Popen([sys.executable, str(script), str(blocks), str(rc)], **video._SPAWN, **kw)
        monkeypatch.setattr(video, "_popen", popen)
        monkeypatch.setattr(video, "ffmpeg_paths", lambda: ("ffmpeg", "ffprobe"))
        return Info(1920, 1080, Fraction(24), 10.0, True, "aac", False, {})
    yield use, started


def expected(blocks: int) -> bytes:
    return (bytes(range(256)) * 256) * blocks


def test_write_seals_what_the_encoder_gives_and_leaves_only_the_reference(tmp_path, temp_root, fake_encoder):
    use, started = fake_encoder
    info = use(40)                                  # 2.5 MiB: three chunks
    keys = tmp_path / "keys"
    keys.mkdir()
    heard = []
    field = ref.write(tmp_path / "film.mov", "fps=24/1", info, keys / "job.reference", KEY, heard.append)
    assert [p.name for p in keys.iterdir()] == ["job.reference"] and list(temp_root.iterdir()) == []
    blob = (keys / "job.reference").read_bytes()
    assert unseal(blob) == expected(40)
    import hashlib
    assert field == {"file": "job.reference", "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob),
                     "plain_sha256": hashlib.sha256(expected(40)).hexdigest(),
                     "chain": "setpts=PTS-STARTPTS,fps=24/1",
                     "width": 640, "height": 360}
    assert sum(heard) == pytest.approx(4.0, abs=0.11)          # seconds of film, as ffmpeg said them
    cmd = started[0]
    vf = cmd[cmd.index("-vf") + 1]
    assert vf == "fps=24/1,scale=640:360:flags=area,format=yuv420p", "the job's chain, then the working size"
    assert cmd[cmd.index("-map", cmd.index("0:v:0")) + 1] == "0:a:0?" and cmd[cmd.index("-c:a") + 1] == "copy"
    assert cmd[-3:] == ["-f", "matroska", "pipe:1"], "to a pipe, never to a file"
    assert "libx264" in cmd and cmd[cmd.index("-crf") + 1] == str(ref.CRF)


def test_an_encoder_that_fails_is_quoted_and_leaves_nothing(tmp_path, fake_encoder):
    use, _ = fake_encoder
    info = use(3, rc=1)
    with pytest.raises(ref.ReferenceFailed, match="Could not write header"):
        ref.write(tmp_path / "film.mov", "fps=24/1", info, tmp_path / "job.reference", KEY)
    assert [p.name for p in tmp_path.iterdir()] == ["fake_ffmpeg.py"]


def test_cancel_stops_the_reference_and_leaves_nothing(tmp_path, fake_encoder):
    from sela_mark.progress import Cancelled
    use, _ = fake_encoder
    info = use(400)

    class After:
        def __init__(self, n):
            self.n = n

        def is_set(self):
            self.n -= 1
            return self.n < 0
    with pytest.raises(Cancelled):
        ref.write(tmp_path / "film.mov", "fps=24/1", info, tmp_path / "job.reference", KEY, cancel=After(10))
    assert [p.name for p in tmp_path.iterdir()] == ["fake_ffmpeg.py"]


def test_a_full_drive_while_saving_it_is_named_and_leaves_nothing(tmp_path, fake_encoder, monkeypatch):
    import errno

    from sela_mark.errors import DiskFull
    use, _ = fake_encoder
    info = use(40)
    real = ref.seal

    def full(parts, out, key, between=None):
        class Out:
            def write(self, b):
                if out.tell() > ref.CHUNK:
                    raise OSError(errno.ENOSPC, "No space left on device")
                return out.write(b)

            def tell(self):
                return out.tell()
        return real(parts, Out(), key, between)
    monkeypatch.setattr(ref, "seal", full)
    with pytest.raises(DiskFull) as got:
        ref.write(tmp_path / "film.mov", "fps=24/1", info, tmp_path / "job.reference", KEY)
    assert got.value.folder == tmp_path
    assert [p.name for p in tmp_path.iterdir()] == ["fake_ffmpeg.py"]


# ---------- the job is made whatever happens to its reference ----------


def made_job(tmp_path, monkeypatch, save=True):
    """embed with the copies stood in for: the key file is published as embed publishes it."""
    import sela_mark.embed as em
    from fractions import Fraction

    from sela_mark.video import Info

    def made(source, out_dir, names, job, s, files, manifest_path, *rest):
        Manifest(**{**OLD_KEY_FILE, "job": job}, ).save(manifest_path)
        return manifest_path
    monkeypatch.setattr(em, "_embed_locked", made)
    monkeypatch.setattr(em, "probe", lambda p: Info(1920, 1080, Fraction(24), 10.0, False, None, False, {}))
    src = tmp_path / "film.mov"
    src.write_bytes(b"stands in for a film")
    heard = []
    path = em.embed(src, tmp_path / "copies", ["Name One"], "job", em.Settings(save_reference=save), tmp_path / "keys",
                    key=KEY, progress=heard.append)
    return path, heard


def test_a_full_drive_while_saving_the_reference_keeps_the_job_and_says_why(tmp_path, monkeypatch):
    import sela_mark.embed as em
    from sela_mark.errors import DiskFull

    def full(source, chain, info, out, key, tick=None, cancel=None, run_id=None, before_naming=None):
        raise DiskFull(out.parent, 3_000_000)
    monkeypatch.setattr(ref, "write", full)
    path, heard = made_job(tmp_path, monkeypatch)
    m = Manifest.load(path)
    assert m.reference is None and m.job == "job"
    said = [p.message for p in heard if p.stage == "reference" and p.message]
    assert len(said) == 1 and said[0].startswith(em.REFERENCE_NOT_SAVED) and "full" in said[0] and "3 MB" in said[0]
    assert heard[-1].done == 1.0
    assert sorted(p.name for p in (tmp_path / "keys").iterdir()) == ["job.manifest.json"]


def test_a_reference_saved_with_the_job_is_named_in_its_key_file(tmp_path, monkeypatch):
    def fake(source, chain, info, out, key, tick=None, cancel=None, run_id=None, before_naming=None):
        out.write_bytes(b"sealed")
        return {**GOOD, "file": out.name}
    monkeypatch.setattr(ref, "write", fake)
    path, heard = made_job(tmp_path, monkeypatch)
    assert Manifest.load(path).reference == {**GOOD, "file": "job.reference"}
    assert "reference" in {p.stage for p in heard}


def test_the_switch_off_makes_no_reference(tmp_path, monkeypatch):
    def fail(*a, **k):
        raise AssertionError("no reference is made")
    monkeypatch.setattr(ref, "write", fail)
    path, heard = made_job(tmp_path, monkeypatch, save=False)
    assert Manifest.load(path).reference is None
    assert "reference" not in {p.stage for p in heard}
    assert "reference" not in json.loads(path.read_text(encoding="utf-8")), "written as a job without one always was"


# ---------- the reference is of the film that was checked, and one is made at a time ----------


def old_job(tmp_path, film_bytes: bytes = b"the film the copies were made from"):
    """A job made before the reference, its film at hand: (the film, its key file)."""
    import hashlib
    film = tmp_path / "film.mov"
    film.write_bytes(film_bytes)
    keys = tmp_path / "keys"
    keys.mkdir()
    man = keys / "oldjob.manifest.json"
    Manifest(**{**OLD_KEY_FILE, "source": str(film), "source_sha256": hashlib.sha256(film_bytes).hexdigest()}).save(man)
    return film, man


def encoder_that(monkeypatch, fake_encoder, does):
    """The stand-in encoder, with `does()` run as each encode starts (while the film is being read)."""
    from sela_mark import video
    use, _ = fake_encoder
    info = use(2)
    started = video._popen

    def popen(cmd, **kw):
        does()
        return started(cmd, **kw)
    monkeypatch.setattr(video, "_popen", popen)
    monkeypatch.setattr(video, "probe", lambda p: info)


def test_make_names_the_reference_of_the_film_that_was_checked(tmp_path, monkeypatch, fake_encoder):
    film, man = old_job(tmp_path)
    encoder_that(monkeypatch, fake_encoder, lambda: None)
    field = ref.make(man)
    assert Manifest.load(man).reference == field and ref.status(man) is ref.Status.SAVED
    assert sorted(q.name for q in man.parent.iterdir()) == ["oldjob.manifest.json", "oldjob.reference"]


def test_a_film_replaced_while_its_reference_is_made_is_not_saved_as_the_jobs(tmp_path, monkeypatch, fake_encoder):
    """The film was checked by its SHA-256, then opened again to be encoded: a file put at its path
    in between was sealed as this job's reference, and would later stand in for its original."""
    from sela_mark.errors import ReferenceNotMade
    film, man = old_job(tmp_path)
    before = man.read_bytes()
    encoder_that(monkeypatch, fake_encoder, lambda: film.write_bytes(b"another film, put there by an editor"))
    with pytest.raises(ReferenceNotMade) as e:
        ref.make(man)
    assert "changed or replaced" in str(e.value)
    assert man.read_bytes() == before and [q.name for q in man.parent.iterdir()] == ["oldjob.manifest.json"]


def test_a_reference_made_again_keeps_the_one_it_had_when_the_film_changes(tmp_path, monkeypatch, fake_encoder):
    from sela_mark.errors import ReferenceNotMade
    film, man = old_job(tmp_path)
    encoder_that(monkeypatch, fake_encoder, lambda: None)
    first = ref.make(man)
    sealed = (man.parent / "oldjob.reference").read_bytes()
    words = film.read_bytes()
    encoder_that(monkeypatch, fake_encoder, lambda: film.write_bytes(words + b" and more"))
    film.write_bytes(words)
    with pytest.raises(ReferenceNotMade):
        ref.make(man, force=True)
    assert Manifest.load(man).reference == first and (man.parent / "oldjob.reference").read_bytes() == sealed


def test_a_second_window_making_the_same_reference_is_refused_and_undoes_nothing(tmp_path, monkeypatch, fake_encoder):
    """Two windows made one job's reference at once: the second put its file over the first one's,
    saw the key file had changed, and deleted the file the key file now named."""
    from sela_mark.errors import ReferenceNotMade
    film, man = old_job(tmp_path)
    refused = []

    def second_window():
        if not refused:
            refused.append(None)
            with pytest.raises(ReferenceNotMade) as e:
                ref.make(man)
            refused.append(str(e.value))
    encoder_that(monkeypatch, fake_encoder, second_window)
    field = ref.make(man)
    assert len(refused) == 2 and "another SELAMARK window" in refused[1]
    import hashlib
    sealed = man.parent / "oldjob.reference"
    assert Manifest.load(man).reference == field and hashlib.sha256(sealed.read_bytes()).hexdigest() == field["sha256"]
    assert sorted(q.name for q in man.parent.iterdir()) == ["oldjob.manifest.json", "oldjob.reference"]


def test_a_lock_left_by_a_window_that_is_gone_is_taken_over(tmp_path, monkeypatch, fake_encoder):
    import subprocess
    import sys
    film, man = old_job(tmp_path)
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    lock = man.parent / "oldjob.reference.lock"
    lock.write_text(str(gone.pid), encoding="ascii")       # what 0.14's first lock left; any leftover file
    encoder_that(monkeypatch, fake_encoder, lambda: None)
    ref.make(man)
    assert ref.status(man) is ref.Status.SAVED and not lock.exists()


def test_a_film_replaced_after_its_copies_were_made_gets_no_reference(tmp_path, monkeypatch, fake_encoder):
    """embed checks the film before it publishes the copies, then reads the film's path again for the
    reference. A file put there in between is another film: the job is made, with no reference."""
    import sela_mark.embed as em
    use, started = fake_encoder
    use(2)

    def made(source, out_dir, names, job, s, files, manifest_path, *rest):
        Manifest(**{**OLD_KEY_FILE, "job": job}).save(manifest_path)
        source.write_bytes(b"another film, put there once the copies were made")
        return manifest_path
    monkeypatch.setattr(em, "_embed_locked", made)
    monkeypatch.setattr(em, "probe", lambda q: pytest.fail("the other film is not even opened"))
    src = tmp_path / "film.mov"
    src.write_bytes(b"stands in for a film")
    heard = []
    path = em.embed(src, tmp_path / "copies", ["Name One"], "job", em.Settings(), tmp_path / "keys", key=KEY,
                    progress=heard.append)
    said = [q.message for q in heard if q.stage == "reference" and q.message]
    assert Manifest.load(path).reference is None and started == []
    assert len(said) == 1 and said[0].startswith(em.REFERENCE_NOT_SAVED) and "changed or replaced" in said[0]
    assert sorted(q.name for q in (tmp_path / "keys").iterdir()) == ["job.manifest.json"]


def test_a_killed_make_reference_leaves_nothing_for_the_next_one(tmp_path):
    """Make Reference, killed half-way, left its half-written file in the keys folder for good: no
    clean-up knew its name. The next maker of that job's reference removes it, and nothing else."""
    manifest = tmp_path / "j.manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    name = ref.file_name(manifest)
    left = tmp_path / f"{name}.0a1b2c3d.tmp"
    others = [tmp_path / f"{name}.notes.tmp", tmp_path / f"other.{name}.0a1b2c3d.tmp", tmp_path / name]
    for f in (left, *others):
        f.write_bytes(b"x")
    with ref.making(manifest):
        assert not left.exists()
    assert all(f.exists() for f in others) and manifest.exists()


def test_a_reference_made_again_keeps_the_one_it_had_when_the_key_file_cannot_be_saved(tmp_path, monkeypatch,
                                                                                       fake_encoder):
    """Make Reference Again put the new file in the old one's place and then saved the key file: a
    save that failed (a full disk, a file held open) left the key file naming a reference that was
    gone, and the job said "damaged" where it had been whole."""
    film, man = old_job(tmp_path)
    encoder_that(monkeypatch, fake_encoder, lambda: None)
    first = ref.make(man)
    sealed = (man.parent / "oldjob.reference").read_bytes()

    def full(self, path):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(Manifest, "save", full)
    with pytest.raises(OSError):
        ref.make(man)
    monkeypatch.undo()
    assert Manifest.load(man).reference == first and (man.parent / "oldjob.reference").read_bytes() == sealed
    assert ref.status(man) is ref.Status.SAVED
    assert sorted(q.name for q in man.parent.iterdir()) == ["oldjob.manifest.json", "oldjob.reference"]


def test_a_lock_file_nobody_holds_refuses_nobody(tmp_path):
    """The lock is the system's, held while its maker lives. A lock file left behind, whatever
    process number it holds (a killed maker's number can go to another program, which is alive), is
    nobody's: the next maker takes it. A maker that lives refuses a second one, in this process too."""
    import os
    from sela_mark.errors import ReferenceNotMade
    manifest = tmp_path / "j.manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    lock = tmp_path / (ref.file_name(manifest) + ".lock")
    lock.write_text(str(os.getpid()), encoding="ascii")          # a live process: this one
    with ref.making(manifest):
        with pytest.raises(ReferenceNotMade):
            with ref.making(manifest):
                pass
    assert not lock.exists()
    with ref.making(manifest):          # and it is free again
        pass


def test_a_reference_set_aside_by_a_killed_maker_is_put_back(tmp_path, monkeypatch, fake_encoder):
    """A maker killed between naming its new file and saving the key file left the key file naming
    the reference it had set aside. The next Make Reference puts that one back before it starts, so
    if it fails too, the job has the reference its key file names."""
    from sela_mark.errors import ReferenceNotMade
    film, man = old_job(tmp_path)
    encoder_that(monkeypatch, fake_encoder, lambda: None)
    first = ref.make(man)
    out = man.parent / "oldjob.reference"
    sealed = out.read_bytes()
    out.replace(out.with_name(out.name + ".prev"))               # as the killed maker left it:
    out.write_bytes(b"the new file, which no key file names")    # set aside, and its own in place
    words = film.read_bytes()
    encoder_that(monkeypatch, fake_encoder, lambda: film.write_bytes(words + b" and more"))
    with pytest.raises(ReferenceNotMade):
        ref.make(man, force=True)
    assert Manifest.load(man).reference == first and out.read_bytes() == sealed
    assert sorted(q.name for q in man.parent.iterdir()) == ["oldjob.manifest.json", "oldjob.reference"]


def test_cancel_as_the_reference_begins_says_the_job_is_made(tmp_path):
    """Cancel, pressed as the copies are published, was heard by the reference's first progress report
    outside its own handling: the run ended "cancelled" with its copies and key file already in place."""
    import threading

    from sela_mark import embed as em
    from sela_mark.progress import Meter
    stop, said = threading.Event(), []
    stop.set()
    meter = Meter({"reference": 1}, said.append, stop)
    em._save_reference(tmp_path / "film.mov", (1, 2, 3), tmp_path / "j.manifest.json", meter, stop, "0a1b2c3d")
    assert len(said) == 1 and said[0].stage == "reference"
    assert said[0].message.startswith(em.REFERENCE_NOT_SAVED) and "The copies and the key are made" in said[0].message
    assert list(tmp_path.iterdir()) == [], "and nothing was written"


def test_of_two_references_the_same_size_the_one_the_key_file_names_is_kept(tmp_path, monkeypatch, fake_encoder):
    """Two encryptions of one film are the same size. A maker killed after naming its new file and
    before saving the key file left the old one set aside; telling them apart by size threw the
    old one, which the key file names, away. They are told apart by SHA-256, and any reader of the
    job's reference settles it: no original film is needed."""
    film, man = old_job(tmp_path)
    encoder_that(monkeypatch, fake_encoder, lambda: None)
    first = ref.make(man)
    out = man.parent / "oldjob.reference"
    named, key_file = out.read_bytes(), man.read_bytes()
    second = ref.make(man)
    assert second["size"] == first["size"] and second["sha256"] != first["sha256"]
    man.write_bytes(key_file)                                   # the save that never happened
    out.with_name(out.name + ".prev").write_bytes(named)        # and what was set aside
    film.unlink()                                               # the original is gone since
    assert ref.status(man) is ref.Status.SAVED
    assert out.read_bytes() == named and Manifest.load(man).reference == first
    assert sorted(q.name for q in man.parent.iterdir()) == ["oldjob.manifest.json", "oldjob.reference"]
    out.with_name(out.name + ".prev").write_bytes(b"a leftover the key file does not name")
    ref.recover(man)
    assert out.read_bytes() == named and not out.with_name(out.name + ".prev").exists()


def test_an_opened_reference_that_cannot_be_removed_yet_stays_its_openers(tmp_path, monkeypatch):
    """A reader still holding the film (Windows) kept it from being removed; the clean-up had already
    removed the owner's mark, so the folder looked like one being opened and the next start left it."""
    import os
    monkeypatch.setattr(ref.time, "sleep", lambda s: None)
    folder = tmp_path / (ref.PREFIX + "held")
    folder.mkdir()
    (folder / ref.OWNER).write_text(str(os.getpid()), encoding="ascii")
    film = folder / "reference.mkv"
    film.write_bytes(b"the film, unencrypted")
    real = Path.unlink

    def unlink(self, *a, **k):
        if self == film and held:
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    held = [True]
    monkeypatch.setattr(Path, "unlink", unlink)
    assert not ref._remove(folder)
    assert (folder / ref.OWNER).exists(), "still marked as its opener's: the next start removes it"
    held.clear()                                # the reader lets go
    other = tmp_path / (ref.PREFIX + "next")
    other.mkdir()
    assert ref._remove(other) and not folder.exists(), "and the next clean-up takes it along"
