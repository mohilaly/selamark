"""Publishing never replaces a file: not a manifest (it holds the job's key), not a copy. A hard
link takes the name in one step; on a drive without hard links (FAT, exFAT, some shares) the
system's own rename that never replaces does (MoveFileEx without replace on Windows, renamex_np
with RENAME_EXCL on macOS, renameat2 with RENAME_NOREPLACE on Linux). The file moved in is the
run's staged file, named with its run id, so a stop at any point leaves only files that are
provably the run's, or a published one. Only where a drive offers neither is the name reserved by
creating it first; a stop in that window leaves an empty file that proves nothing, which is left
alone and named (tests/app/test_reserved_key.py)."""
import errno
import os

import pytest

import sela_mark.embed as em
from sela_mark.embed import Manifest, publish


def manifest() -> Manifest:
    return Manifest(2, "j", "00" * 32, "src.mp4", "0" * 64, 64, 36, "24/1", 24, 24, 4, [], {})


@pytest.fixture
def rename_replaces(monkeypatch):
    """os.rename replaces silently on macOS and Linux: here it does on Windows too, so nothing may
    rely on it."""
    monkeypatch.setattr(os, "rename", os.replace)


@pytest.fixture
def no_links(monkeypatch):
    def no_links(src, dst):
        raise OSError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(os, "link", no_links)


@pytest.fixture
def no_exclusive_rename(monkeypatch):
    """A drive with neither hard links nor a rename that never replaces."""
    monkeypatch.setattr(em, "_move_no_replace", lambda src, dst: False)


def test_an_exclusive_save_never_replaces_a_manifest(tmp_path, rename_replaces):
    path = tmp_path / "j.manifest.json"
    path.write_text("the job's own key", encoding="utf-8")
    with pytest.raises(FileExistsError):
        manifest().save(path, exclusive=True)
    assert path.read_text(encoding="utf-8") == "the job's own key"
    assert [p.name for p in tmp_path.iterdir()] == ["j.manifest.json"], "no staging file left"


def test_publish_moves_a_file_but_never_over_another(tmp_path, rename_replaces):
    src, dst = tmp_path / "copy.mp4.ab12cd34.partial", tmp_path / "copy.mp4"
    src.write_text("new", encoding="utf-8")
    dst.write_text("issued", encoding="utf-8")
    with pytest.raises(FileExistsError):
        publish(src, dst)
    assert (src.read_text(encoding="utf-8"), dst.read_text(encoding="utf-8")) == ("new", "issued")
    dst.unlink()
    publish(src, dst)
    assert not src.exists() and dst.read_text(encoding="utf-8") == "new"


def test_without_hard_links_publish_still_never_replaces(tmp_path, rename_replaces, no_links):
    """FAT and exFAT drives and some network shares have no hard links: the system's exclusive
    rename takes the name, and fails on a file already there."""
    src, dst = tmp_path / "a.mp4.deadbeef.partial", tmp_path / "a.mp4"
    src.write_text("new", encoding="utf-8")
    dst.write_text("issued", encoding="utf-8")
    with pytest.raises(FileExistsError):
        publish(src, dst, claim=b"deadbeef")
    assert (src.read_text(encoding="utf-8"), dst.read_text(encoding="utf-8")) == ("new", "issued")
    dst.unlink()
    publish(src, dst, claim=b"deadbeef")
    assert not src.exists() and dst.read_text(encoding="utf-8") == "new"


def test_without_hard_links_the_name_is_taken_in_one_step(tmp_path, monkeypatch, no_links):
    """No empty or placeholder file ever stands at the name: the staged file (named with the run
    id, so provably the run's) becomes the name in one step, or not at all."""
    seen, real_open = [], os.open

    def watch(path, flags, *more):
        if os.path.basename(path) == "a.mp4" and flags & os.O_EXCL:
            seen.append("created the name empty")
        return real_open(path, flags, *more)
    monkeypatch.setattr(os, "open", watch)
    src, dst = tmp_path / "a.mp4.deadbeef.partial", tmp_path / "a.mp4"
    src.write_text("the copy", encoding="utf-8")
    publish(src, dst, claim=b"deadbeef")
    assert seen == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.mp4"] and dst.read_text(encoding="utf-8") == "the copy"


def test_the_exclusive_rename_is_the_systems_own(tmp_path):
    """On this system, without patching: it moves a file, refuses a taken name, and leaves both."""
    src, dst = tmp_path / "a.deadbeef.partial", tmp_path / "a"
    src.write_bytes(b"new")
    dst.write_bytes(b"issued")
    with pytest.raises(FileExistsError):
        em._move_no_replace(src, dst)
    assert (src.read_bytes(), dst.read_bytes()) == (b"new", b"issued")
    dst.unlink()
    assert em._move_no_replace(src, dst) is True
    assert not src.exists() and dst.read_bytes() == b"new"


def test_the_staged_key_file_is_named_with_the_run_id_and_created_exclusively(tmp_path, no_links):
    """The key file is staged as <name>.<run id>.tmp, created only if no file has that name: a stop
    leaves a file that is provably the run's, and never one someone else made."""
    (tmp_path / "j.manifest.json.deadbeef.tmp").write_text("someone else's", encoding="utf-8")
    with pytest.raises(FileExistsError):
        manifest().save(tmp_path / "j.manifest.json", exclusive=True, claim=b"deadbeef")
    assert (tmp_path / "j.manifest.json.deadbeef.tmp").read_text(encoding="utf-8") == "someone else's"
    assert not (tmp_path / "j.manifest.json").exists()
    (tmp_path / "j.manifest.json.deadbeef.tmp").unlink()
    manifest().save(tmp_path / "j.manifest.json", exclusive=True, claim=b"deadbeef")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["j.manifest.json"]
    assert Manifest.load(tmp_path / "j.manifest.json").job == "j"


def test_embed_publishes_the_key_file_with_its_run_id():
    import inspect
    src = inspect.getsource(em._embed_locked)     # embed holds the locks; this makes and publishes
    assert "m.save(manifest_path, exclusive=True, claim=token.encode(\"ascii\"))" in src


# -- a drive with neither hard links nor an exclusive rename ---------------------------------------

def test_without_either_the_name_is_reserved_holding_the_run_id_until_filled(tmp_path, monkeypatch, no_links,
                                                                             no_exclusive_rename):
    """The name is created exclusively and the run id written in it before the copy is renamed over
    it: a stop after the write leaves a file that says whose it is."""
    seen, real_replace = [], os.replace

    def replace(src, dst):
        seen.append(open(dst, "rb").read())
        real_replace(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    src, dst = tmp_path / "a.mp4.deadbeef.partial", tmp_path / "a.mp4"
    src.write_text("the copy", encoding="utf-8")
    publish(src, dst, claim=b"deadbeef")
    assert seen == [b"deadbeef"] and dst.read_text(encoding="utf-8") == "the copy"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.mp4"], "no marker, nothing else"


def test_without_either_a_taken_name_is_refused(tmp_path, no_links, no_exclusive_rename):
    src, dst = tmp_path / "a.mp4.deadbeef.partial", tmp_path / "a.mp4"
    src.write_text("new", encoding="utf-8")
    dst.write_bytes(b"")
    with pytest.raises(FileExistsError):
        publish(src, dst, claim=b"deadbeef")
    assert dst.read_bytes() == b"" and src.read_text(encoding="utf-8") == "new"


def test_a_reservation_that_cannot_be_filled_is_removed(tmp_path, monkeypatch, no_links, no_exclusive_rename):
    """Writing the run id in a reserved name failed (a full drive): the name is given back, not left
    empty to block the next run of the job."""
    def full(fd, data):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(os, "write", full)
    src, dst = tmp_path / "a.mp4.deadbeef.partial", tmp_path / "a.mp4"
    src.write_text("the copy", encoding="utf-8")
    with pytest.raises(OSError):
        publish(src, dst, claim=b"deadbeef")
    assert not dst.exists() and src.read_text(encoding="utf-8") == "the copy"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.mp4.deadbeef.partial"]


def test_a_key_file_reserved_without_either_holds_the_runs_id_until_filled(tmp_path, monkeypatch, no_links,
                                                                          no_exclusive_rename):
    seen, real_replace = [], os.replace

    def replace(src, dst):
        seen.append(open(dst, "rb").read())
        real_replace(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    path = tmp_path / "j.manifest.json"
    manifest().save(path, exclusive=True, claim=b"deadbeef")
    assert seen == [b"deadbeef"]
    assert Manifest.load(path).job == "j"
