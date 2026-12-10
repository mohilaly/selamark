"""Publishing and the job lock, over generated sequences. A folder is worked by a machine that stages
files and publishes them (or saves a key file exclusively) under a few names, on a drive with hard
links, on one without (where the system's rename that never replaces takes the name), and on one with
neither (where the name is reserved first). Two runs of embed are started one inside the other, with any
job names and folders. os.rename replaces here as it does on macOS and Linux, so nothing may rely on it.

The example tests are in tests/test_publish.py, tests/app/test_reserved_key.py and tests/test_roundtrip.py."""

from __future__ import annotations

import errno
import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

import sela_mark.embed as em
from sela_mark.embed import Manifest, Settings, embed, publish
from sela_mark.errors import JobLocked

NAMES = ["j.manifest.json", "j_r001_NameOne.mp4", "j_r002_NameTwo.mp4"]
DRIVES = ["hard links", "no hard links", "neither"]
RUN = b"0badf00d"


def no_links(src, dst):
    raise OSError(errno.EPERM, "Operation not permitted")


class Folder(RuleBasedStateMachine):
    """A copies or keys folder; what it should hold is kept beside it."""

    def __init__(self):
        super().__init__()
        self.mp = pytest.MonkeyPatch()
        self.mp.setattr(os, "rename", os.replace)  # as on macOS and Linux: a plain rename replaces
        self.tmp = tempfile.TemporaryDirectory(prefix="selamark-publish-")
        self.dir = Path(self.tmp.name)
        self.held: dict[str, bytes] = {}
        self.n = 0

    def drive(self, kind: str) -> None:
        self.mp.undo()
        self.mp.setattr(os, "rename", os.replace)
        if kind != "hard links":
            self.mp.setattr(os, "link", no_links)
        if kind == "neither":
            self.mp.setattr(em, "_move_no_replace", lambda src, dst: False)

    def stage(self, data: bytes) -> Path:
        self.n += 1
        src = self.dir / f"staged{self.n}.{RUN.decode()}.partial"
        src.write_bytes(data)
        return src

    @rule(name=st.sampled_from(NAMES), data=st.binary(max_size=40), kind=st.sampled_from(DRIVES))
    def publish(self, name, data, kind):
        self.drive(kind)
        src = self.stage(data)
        if name in self.held:
            with pytest.raises(FileExistsError):
                publish(src, self.dir / name, RUN)
            assert src.read_bytes() == data, "the staged file is still the run's to remove"
            src.unlink()
        else:
            publish(src, self.dir / name, RUN)
            assert not src.exists()
            self.held[name] = data

    @rule(kind=st.sampled_from(DRIVES), job=st.sampled_from(["j", "k"]))
    def save_key_file(self, kind, job):
        self.drive(kind)
        m = Manifest(2, job, "11" * 32, "film.mp4", "0" * 64, 64, 36, "24/1", 24, 24, 4, [], {})
        name = f"{job}.manifest.json"
        if name in self.held:
            with pytest.raises(FileExistsError):
                m.save(self.dir / name, exclusive=True, claim=RUN)
        else:
            m.save(self.dir / name, exclusive=True, claim=RUN)
            self.held[name] = (self.dir / name).read_bytes()
            assert Manifest.load(self.dir / name).job == job

    @rule(name=st.sampled_from(NAMES), data=st.binary(max_size=10))
    def someone_else_puts_a_file_there(self, name, data):
        """Another program's file, maybe empty, at a name the run may want."""
        if name not in self.held:
            (self.dir / name).write_bytes(data)
            self.held[name] = data

    @invariant()
    def nothing_is_replaced_and_nothing_is_left(self):
        assert {p.name: p.read_bytes() for p in self.dir.iterdir()} == self.held

    def teardown(self):
        self.mp.undo()
        self.tmp.cleanup()


Folder.TestCase.settings = settings(max_examples=60, stateful_step_count=12, deadline=None)


class TestPublishingNeverReplacesAFile(Folder.TestCase):
    """For any sequence of publishes, exclusive key-file saves and files others put there, on any kind of
    drive: a name already taken is never replaced (FileExistsError instead, the staged file left as it
    was), a free name gets exactly the staged file, and nothing else is left in the folder. Harm: a racing
    run or a re-run replaced a key file or a copy already sent, so it could no longer be traced."""


# ---- one run of a job at a time (B245, B253) ----

FIXTURES_ACROSS_EXAMPLES = [HealthCheck.function_scoped_fixture]  # each example works in its own folders
RUN_A, RUN_B = "0000000a", "0000000b"


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(
    st.tuples(
        st.sampled_from(["j", "k"]), st.sampled_from(["keys1", "keys2"]), st.sampled_from(["out1", "out2"])
    ),
    st.tuples(
        st.sampled_from(["j", "k"]), st.sampled_from(["keys1", "keys2"]), st.sampled_from(["out1", "out2"])
    ),
)
def test_a_job_runs_once_at_a_time_whichever_folder_it_shares(tmp_path_factory, monkeypatch, first, second):
    """While one run of a job holds its locks, another run of that job stops (JobLocked) before any
    work if it shares the keys folder or the copies folder, and leaves the first run's locks as they
    were; runs of other jobs, or in other folders, go on. Each lock holds its run's id, and none is left
    when the runs end. Harm: two runs of one job both published, and the first run's copies were left
    without their key."""
    root = tmp_path_factory.mktemp("lock")
    seen: dict = {}

    def locks(job, keys, out):
        return [root / keys / f"{job}.lock", root / out / f".{job}.lock"]

    def inside(source, out_dir, names, job, s, files, manifest_path, *rest):
        if "inner" in seen:
            return manifest_path
        seen["inner"] = None
        seen["locks"] = {str(p): p.read_text() for p in locks(*first)}
        try:
            embed(
                root / "film.mp4",
                root / second[2],
                ["B"],
                second[0],
                s,
                root / second[1],
                visible=False,
                run_id=RUN_B,
            )
        except JobLocked:
            seen["inner"] = "locked"
        else:
            seen["inner"] = "ran"
        seen["after"] = {str(p): p.exists() and p.read_text() for p in locks(*first)}
        return manifest_path

    monkeypatch.setattr(em, "_embed_locked", inside)
    s = Settings(save_reference=False)
    embed(
        root / "film.mp4", root / first[2], ["A"], first[0], s, root / first[1], visible=False, run_id=RUN_A
    )
    clash = first[0] == second[0] and (first[1] == second[1] or first[2] == second[2])
    assert seen["inner"] == ("locked" if clash else "ran")
    assert seen["locks"] == {str(p): RUN_A for p in locks(*first)}
    assert seen["after"] == seen["locks"], "the second run left the first run's locks alone"
    assert not list(root.rglob("*.lock"))
