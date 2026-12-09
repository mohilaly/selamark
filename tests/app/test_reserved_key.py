"""A hard stop while a render puts its key file in place, on a drive without hard links. The run
stages the key file under its own name (<name>.<run id>.tmp, created exclusively) and the system's
rename that never replaces takes the name in one step, so a stop at any moment leaves the run's
own files (the staged key, its locks: provably its own by the run id) or a published key. The
clean-up on stop and the one on the next launch remove only those; the same job can then be made
again; and a file someone else put at the key's name is never touched, whatever its timestamp
(on FAT two files made within two seconds have the same one).

Where a drive has no exclusive rename either, the name is reserved by creating it first: a stop
right after that leaves an empty file that proves nothing, so it is left alone, and the Mark page
and the next launch name it."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import open_sheet

from sela_mark.embed import Manifest, Settings, embed
from sela_mark.errors import WouldOverwrite
from selamark_app import runner
from selamark_app.model import Kept, MarkJob, kept_words
from selamark_app.runner import EngineProcess, kept_after_stop, render_leftovers, run_files
from test_quit import listed

RUN = "0a1b2c3d"
KEY = bytes(range(32))

# Runs in a process of its own and dies the way a hard stop kills an engine, at the key file's
# name. "take": right before the run takes the name (after it created and filled its staged key
# file). "reserved": on a drive with no exclusive rename either, right after the name was created
# and before anything was written in it. What it does before is what embed does: hold the job's two
# locks, stage the key file, publish it without hard links.
STOP = r"""
import os, sys
from pathlib import Path
import sela_mark.embed as em
keys, copies, job, run, how, where = (Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5],
                                      sys.argv[6])
name = f"{job}.manifest.json"

def no_links(src, dst):
    raise OSError(1, "Operation not permitted")
os.link = no_links                       # FAT, exFAT, some network shares

real_open = os.open
def watch_open(path, flags, *more):
    if Path(path).name == name and flags & os.O_EXCL:
        if where == "take":
            os._exit(9)                   # the hard stop, before the name is created
        fd = real_open(path, flags, *more)
        os._exit(9)                       # the hard stop, the name created and empty
    return real_open(path, flags, *more)
os.open = watch_open

if hasattr(em, "_move_no_replace"):
    real_move = em._move_no_replace
    def move(src, dst):
        if Path(dst).name == name:
            if where == "take":
                os._exit(9)               # the hard stop, before the name is taken
            return False                  # no exclusive rename on this drive
        return real_move(src, dst)
    em._move_no_replace = move

if how == "manifest":
    for lock in (keys / f"{job}.lock", copies / f".{job}.lock"):
        fd = real_open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, run.encode("ascii"))
        os.close(fd)
    m = em.Manifest(2, job, "11" * 32, "src.mp4", "0" * 64, 64, 36, "24/1", 24, 24, 4, [], {})
    m.save(keys / name, exclusive=True, claim=run.encode("ascii"))
else:                                     # the engine itself, on a film: how is the source
    em.embed(Path(how), copies, ["Name One", "Name Two"], job, em.Settings(), keys, visible=False,
             key=bytes(range(32)), run_id=run)
sys.exit(0)
"""


def stop_at_the_key_name(
    keys: Path, copies: Path, job: str, where: str = "take", how: str = "manifest"
) -> None:
    keys.mkdir(parents=True, exist_ok=True)
    copies.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(
        [sys.executable, "-c", STOP, str(keys), str(copies), job, RUN, how, where],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=600,
    )
    assert p.returncode == 9, "stopped at the key file's name"


def job_in(tmp_path, names=("Name One", "Name Two")) -> MarkJob:
    return MarkJob(Path("src.mp4"), "j", names, tmp_path / "copies", tmp_path / "keys", run_id=RUN)


def clean_up_on_stop(job: MarkJob) -> tuple[Path, ...]:
    """What the app does when it has stopped an engine hard: remove what the run left."""
    return EngineProcess(None, None, leftovers_of=render_leftovers(job))._remove_leftovers()


def same_time(path: Path, folder: Path) -> None:
    """Give `path` the newest timestamp of the other files in `folder`, as a FAT drive would show two
    files made within two seconds of each other."""
    newest = max(p.stat().st_mtime_ns for p in folder.iterdir() if p != path)
    os.utime(path, ns=(newest, newest))


# -- a stop as the run takes the name --------------------------------------------------------------


def test_a_stop_as_the_run_takes_the_key_name_leaves_only_its_own_files(tmp_path):
    job = job_in(tmp_path)
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job)
    staged = job.keys_dir / f"j.manifest.json.{RUN}.tmp"
    assert sorted(os.listdir(job.keys_dir)) == ["j.lock", staged.name], "no marker, nothing at the name"
    assert Manifest.load(staged).job == "j", "the key file, staged under the run id"
    left = list(render_leftovers(job)())
    assert set(left) == {staged, job.keys_dir / "j.lock", job.copies_dir / ".j.lock"}
    assert all(runner.owned(p, RUN) for p in left) and not any(runner.owned(p, "99aa88bb") for p in left)


def test_after_that_stop_the_clean_up_removes_them_and_the_same_job_can_be_made_again(tmp_path):
    job = job_in(tmp_path)
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job)
    assert clean_up_on_stop(job) == ()
    assert os.listdir(job.keys_dir) == [] and os.listdir(job.copies_dir) == []
    m = Manifest(2, "j", "22" * 32, "src.mp4", "0" * 64, 64, 36, "24/1", 24, 24, 4, [], {})
    m.save(job.keys_dir / "j.manifest.json", exclusive=True, claim=b"5e6f7a8b")
    assert Manifest.load(job.keys_dir / "j.manifest.json").key_hex == "22" * 32


def test_a_foreign_empty_file_with_the_same_timestamp_is_never_touched(window, make_store, tmp_path):
    """Someone's empty file sat at the key file's name; the run was stopped as it came to take the
    name, and the file has the very timestamp of the run's own files. Nothing can prove it the
    run's, so neither clean-up touches it: not on stop, not at the next launch."""
    store = make_store()
    job = job_in(tmp_path)
    job.keys_dir.mkdir(parents=True)
    foreign = job.keys_dir / "j.manifest.json"
    foreign.write_bytes(b"")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    runner.record_render(store.renders_dir, job, [gone.pid], time.time() - 60)
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job)
    same_time(foreign, job.keys_dir)
    assert not runner.owned(foreign, RUN) and foreign not in list(render_leftovers(job)())
    clean_up_on_stop(job)
    assert foreign.is_file() and foreign.read_bytes() == b""
    assert kept_after_stop(job).unproven == (foreign,), "named as a file it cannot prove its own"
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job)  # stopped again; the app died with it
    same_time(foreign, job.keys_dir)
    sheet = open_sheet(window(store))
    assert sheet is not None
    assert "j.manifest.json" not in listed(sheet).get(job.keys_dir.resolve(), [])
    sheet.buttons["Remove Them"].click()
    assert foreign.is_file() and foreign.read_bytes() == b""


@pytest.mark.parametrize(
    "foreign",
    [b"someone else's file", b"", b"99aa88bb"],
    ids=["with its own bytes", "empty", "another run's"],
)
@pytest.mark.parametrize("marker", [False, True], ids=["alone", "beside a marker named with the run id"])
def test_a_file_someone_else_put_at_the_key_name_is_never_touched(tmp_path, foreign, marker):
    """Whatever it holds and whatever lies beside it (an earlier build named a marker
    <name>.<run id>.reserving; the same timestamp proves nothing), a file at the key's name the run
    did not fill with its own id is not the run's."""
    job = job_in(tmp_path)
    keys = job.keys_dir
    keys.mkdir(parents=True)
    other = keys / "j.manifest.json"
    other.write_bytes(foreign)
    staged = keys / f"j.manifest.json.{RUN}.tmp"
    Manifest(2, "j", "11" * 32, "src.mp4", "0" * 64, 64, 36, "24/1", 24, 24, 4, [], {}).save(staged)
    if marker:
        (keys / f"j.manifest.json.{RUN}.reserving").write_bytes(RUN.encode())
    same_time(other, keys)
    assert other not in list(render_leftovers(job)())
    assert not runner.owned(other, RUN)
    clean_up_on_stop(job)
    assert other.read_bytes() == foreign and other.exists()


def test_the_engine_stopped_after_creating_its_reservation_then_the_same_job_again(media, tmp_path):
    """End to end on a film: embed killed once its staged key file (its reservation, named with the
    run id) is made, as it comes to take the name; the clean-up on stop; then the same job, same
    folders: it makes its copies and its key file."""
    job = job_in(tmp_path)
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job, how=str(media["clip"]))
    assert not (job.keys_dir / "j.manifest.json").exists()
    assert clean_up_on_stop(job) == ()
    assert os.listdir(job.keys_dir) == [] and os.listdir(job.copies_dir) == []
    out = embed(
        media["clip"],
        job.copies_dir,
        list(job.names),
        "j",
        Settings(),
        job.keys_dir,
        visible=False,
        key=KEY,
        run_id="5e6f7a8b",
    )
    assert Manifest.load(out).job == "j" and len(list(job.copies_dir.glob("j_r00*.mp4"))) == 2


def test_with_a_foreign_file_at_the_key_name_the_job_is_refused_not_overwritten(tmp_path):
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "j.manifest.json").write_bytes(b"someone else's file")
    with pytest.raises(WouldOverwrite):
        embed(
            Path("missing.mp4"),
            tmp_path / "copies",
            ["Name One"],
            "j",
            Settings(),
            keys,
            visible=False,
            key=KEY,
        )
    assert (keys / "j.manifest.json").read_bytes() == b"someone else's file"


# -- a drive with no exclusive rename either -------------------------------------------------------


def test_a_stop_right_after_reserving_the_name_leaves_it_and_says_so(tmp_path):
    """The name was created and nothing written in it yet: an empty file, which the run cannot prove
    its own. It stays; the run's own files go; the page names the empty file."""
    job = job_in(tmp_path)
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job, where="reserved")
    name = job.keys_dir / "j.manifest.json"
    assert name.is_file() and name.stat().st_size == 0
    assert not runner.owned(name, RUN) and name not in list(render_leftovers(job)())
    assert clean_up_on_stop(job) == ()
    assert sorted(os.listdir(job.keys_dir)) == ["j.manifest.json"] and os.listdir(job.copies_dir) == []
    kept = kept_after_stop(job)
    assert kept.key is None and kept.copies == () and kept.unproven == (name,)
    text, tone, _ = kept_words(kept, job.copies_dir, job.keys_dir, cancelled=True)
    assert str(name) in text and "cannot prove" in text and "No copies were kept" in text
    assert tone == "warning"


def test_the_next_launch_names_an_empty_name_it_cannot_prove_and_leaves_it(window, make_store, tmp_path):
    store = make_store()
    job = job_in(tmp_path)
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    runner.record_render(store.renders_dir, job, [gone.pid], time.time() - 60)
    stop_at_the_key_name(job.keys_dir, job.copies_dir, job.job, where="reserved")
    name = job.keys_dir / "j.manifest.json"
    sheet = open_sheet(window(store))
    assert sheet is not None
    offered = listed(sheet)
    assert sorted(offered[job.keys_dir.resolve()]) == sorted(["j.lock", f"j.manifest.json.{RUN}.tmp"])
    assert str(name.resolve()) in sheet.text.text() and "cannot prove" in sheet.text.text()
    sheet.buttons["Remove Them"].click()
    assert sorted(os.listdir(job.keys_dir)) == ["j.manifest.json"] and name.read_bytes() == b""


def test_a_reservation_holding_the_run_id_is_the_runs(tmp_path):
    """Stopped after the run id was written in the reserved name: the file says whose it is."""
    job = job_in(tmp_path)
    job.copies_dir.mkdir(parents=True)
    reservation = job.copies_dir / "j_r001_NameOne.mp4"
    reservation.write_bytes(RUN.encode())
    part = job.copies_dir / f"j_r001_NameOne.mp4.{RUN}.partial"
    part.write_bytes(b"a whole copy, not yet renamed")
    assert list(render_leftovers(job)())[:2] == [reservation, part]
    assert clean_up_on_stop(job) == ()
    assert os.listdir(job.copies_dir) == []


def test_words_for_an_empty_name_beside_kept_copies(tmp_path):
    copies, keys = tmp_path / "copies", tmp_path / "keys"
    kept = Kept(
        keys / "j.manifest.json",
        (copies / "j_r001_NameOne.mp4",),
        ("Name Two",),
        unproven=(copies / "j_r002_NameTwo.mp4",),
    )
    text, tone, _ = kept_words(kept, copies, keys, cancelled=False)
    assert "1 of 2 copies" in text and str(copies / "j_r002_NameTwo.mp4") in text and "cannot prove" in text
