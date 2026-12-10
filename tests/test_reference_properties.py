"""The saved reference's plain copy never outlives what it was opened for: checked over any
interleaving of references opened (several at once, as a search over several jobs holds them), each
ending well, with an error or with a cancel; references that do not open (damaged, another job's);
what other runs left in the temporary folder (a live run's, a killed run's, one being opened this
moment, one left long ago); a reader that holds its file for a while (Windows); and sweeps.

After every step:
- an opened reference's folder exists while its block is open, and is gone once the block has
  ended, unless its file was held (then this process names it and the next start's sweep removes it);
- a reference that does not open leaves nothing;
- a sweep removes every folder a run that is gone left (its owner dead, or no owner and old), and
  never one a live run holds, one being opened this moment, or one of this process.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule
from test_reference import KEY, OTHER, make_job

from sela_mark import reference as ref
from sela_mark.errors import ReferenceDamaged

DEAD_PID = 999_999_999  # no such process
LONG_AGO = 1e9  # an mtime well over the minute a folder being opened is given


class Opened(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.base = Path(tempfile.mkdtemp())
        self.root = self.base / "temp"
        self.root.mkdir()
        self.held: set[str] = set()  # folders whose file a reader still holds
        self.jobs = {
            "good": make_job(self.base / "good", os.urandom(ref.CHUNK + 5)),
            "damaged": make_job(self.base / "damaged", os.urandom(2 * ref.CHUNK + 5)),
            "another job's": make_job(self.base / "mine", os.urandom(3000)),
        }
        f = self.jobs["damaged"].parent / "job.reference"
        blob = bytearray(f.read_bytes())
        blob[-3] ^= 1
        f.write_bytes(bytes(blob))
        theirs = make_job(self.base / "theirs", os.urandom(3000), OTHER)
        (self.jobs["another job's"].parent / "job.reference").write_bytes(
            (theirs.parent / "job.reference").read_bytes()
        )
        assert KEY != OTHER
        self.open: list[tuple[contextlib.ExitStack, Path]] = []
        self.stuck: set[Path] = set()  # ours, ended, but held when it was removed
        self.left: dict[Path, str] = {}  # what other runs left: folder -> "live", "dead", "young", "old"
        self.n = 0
        # last, once nothing above can fail: teardown puts these back
        self._tempdir, tempfile.tempdir = tempfile.tempdir, str(self.root)
        self._rmtree, self._sleep = ref.shutil.rmtree, ref.time.sleep
        ref.shutil.rmtree = self.rmtree
        ref.time.sleep = lambda s: None

    def rmtree(self, path, ignore_errors=False):
        if Path(path).name in self.held:
            return  # Windows: a file still open is not removed (ignore_errors swallows it)
        self._rmtree(path, ignore_errors=ignore_errors)

    def teardown(self):
        for stack, _ in self.open:
            stack.close()
        ref.shutil.rmtree, ref.time.sleep = self._rmtree, self._sleep
        tempfile.tempdir = self._tempdir
        shutil.rmtree(self.base, ignore_errors=True)

    def folders(self) -> set[Path]:
        return {p for p in self.root.iterdir() if p.name.startswith(ref.PREFIX)}

    # ---- this process ----

    @rule()
    def open_the_reference(self):
        stack = contextlib.ExitStack()
        path = stack.enter_context(ref.opened(self.jobs["good"]))
        assert path.read_bytes(), "the plain copy is there to read"
        self.open.append((stack, path.parent))

    @rule(job=st.sampled_from(["damaged", "another job's"]))
    def a_reference_that_does_not_open(self, job):
        before = self.folders()
        try:
            with ref.opened(self.jobs[job]):
                raise AssertionError("a damaged reference opened")
        except ReferenceDamaged:
            pass
        assert self.folders() <= before, "a reference that did not open left its folder"

    @precondition(lambda self: self.open)
    @rule(
        which=st.integers(0, 3),
        how=st.sampled_from(["well", "with an error", "with a cancel"]),
        held=st.booleans(),
    )
    def the_trace_ends(self, which, how, held):
        stack, folder = self.open.pop(which % len(self.open))
        if held:
            self.held.add(folder.name)
        if how == "well":
            stack.close()
        else:
            e = KeyError("the trace failed") if how == "with an error" else KeyboardInterrupt()
            assert not stack.__exit__(type(e), e, None), "the error goes on up"
        if held:
            self.stuck.add(folder)

    @rule()
    def the_reader_lets_go(self):
        self.held.clear()

    # ---- other runs ----

    @rule(kind=st.sampled_from(["live", "dead", "young", "old"]))
    def another_run_left_one(self, kind):
        self.n += 1
        folder = self.root / f"{ref.PREFIX}other{self.n}"
        folder.mkdir()
        (folder / "reference.mkv").write_bytes(b"a film")
        if kind in ("live", "dead"):
            pid = os.getppid() if kind == "live" else DEAD_PID
            (folder / ref.OWNER).write_text(str(pid), encoding="ascii")
        if kind == "old":
            os.utime(folder, (LONG_AGO, LONG_AGO))
        self.left[folder] = kind
        self.sweep()  # at once too: a folder being opened this moment is swept before a minute passes

    @rule()
    def a_minute_passes(self):
        for folder, kind in self.left.items():
            if kind == "young" and folder.exists():
                os.utime(folder, (LONG_AGO, LONG_AGO))
                self.left[folder] = "old"

    @rule()
    def sweep(self):
        there = self.folders()
        removed = set(ref.sweep())
        for folder, kind in self.left.items():
            if folder not in there:
                continue
            gone = kind in ("dead", "old")
            assert folder.exists() != gone, (kind, folder.name, "removed" if not folder.exists() else "kept")
            assert (folder in removed) == gone
        for _, folder in self.open:
            assert folder.exists() and folder not in removed, "a sweep removed a reference still open"
        for folder in self.stuck:
            assert folder not in removed, "a sweep removed one of this process"

    # ---- what must always hold ----

    @invariant()
    def only_what_is_open_or_held_is_there(self):
        if not hasattr(self, "root"):
            return
        mine = self.folders() - set(self.left)
        expected = {f for _, f in self.open} | {f for f in self.stuck if f.exists()}
        assert mine == expected, (sorted(p.name for p in mine), sorted(p.name for p in expected))


def test_the_plain_reference_never_outlives_what_it_was_opened_for():
    from hypothesis.stateful import run_state_machine_as_test

    run_state_machine_as_test(
        Opened, settings=settings(max_examples=80, stateful_step_count=20, deadline=None)
    )
