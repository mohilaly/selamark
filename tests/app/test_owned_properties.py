"""Clean-up removes or offers only files a render run proves its own (group OWNED).

Every name a render writes (each copy, its marked sound, the key file, the staged reference, the
locks), and the staged names of this run and of other runs, are filled with any mix of: nothing,
this run's id, another run's id, the id with something around it, a published file, a key file of
this job or of another. A run's id is its 8 hex digits; anything else proves nothing.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
from test_decide import job, write

from sela_mark.embed import output_names
from selamark_app.model import MarkJob
from selamark_app.runner import interrupted_renders, kept_after_stop, owned, record_render, run_files

RUN, OTHER = "deadbeef", "12345678"
NAMES = ("Name One", "Name Two")
CONTENTS = st.sampled_from(
    [
        None,  # no file
        b"",
        RUN.encode(),
        RUN.encode() + b"\n",
        b" " + RUN.encode(),
        OTHER.encode(),
        RUN.encode() + b"0",  # holds the id, and more
        b"x" + RUN.encode(),
        RUN[:4].encode(),
        b"a published copy, encoded and checked",
    ]
)


def proven(p: Path, run: str) -> bool:
    """The rule, said independently: named with the run's id (and there), or a small file holding
    exactly the id; and the id is a run's id."""
    if not (len(run) == 8 and all(c in "0123456789abcdef" for c in run)):
        return False
    if p.name.endswith((f".{run}.partial", f".{run}.tmp")):
        return p.exists()
    if not p.is_file():
        return False
    data = p.read_bytes()
    return 0 < len(data) <= 64 and data.strip() == run.encode()


def names(copies: Path, keys: Path, job_name: str) -> list[Path]:
    """Every name a render of `job_name` writes, as published and as staged by this run and another."""
    files = [f for _, f in output_names(job_name, list(NAMES))]
    out = []
    for base, staged in [(copies / f, "partial") for f in files] + [
        (copies / f"{f}.sound", "partial") for f in files
    ]:
        out += [
            base,
            base.with_name(f"{base.name}.{RUN}.{staged}"),
            base.with_name(f"{base.name}.{OTHER}.{staged}"),
        ]
    key = keys / f"{job_name}.manifest.json"
    out += [key, key.with_name(f"{key.name}.{RUN}.tmp"), key.with_name(f"{key.name}.{OTHER}.tmp")]
    out += [keys / f"{job_name}.reference.{RUN}.tmp", keys / f"{job_name}.reference.{OTHER}.tmp"]
    return [*out, keys / f"{job_name}.lock", copies / f".{job_name}.lock"]


@settings(max_examples=300, deadline=None)
@given(
    content=CONTENTS.filter(lambda c: c is not None),
    which=st.sampled_from(["plain", "partial", "tmp", "other partial", "dir"]),
    run=st.sampled_from([RUN, OTHER, "", "beef", RUN.upper(), RUN + "0", None, 12345678]),
)
def test_a_file_is_a_runs_own_only_by_its_id(content, which, run):
    """Rule: `owned(file, run)` holds only for a file named with the run's id (`.<id>.partial`,
    `.<id>.tmp`) or a file of 1 to 64 bytes holding exactly the id, and only for an id of 8 hex
    digits; never an empty file, a file that merely contains the id, a published copy, or another
    run's file. Harm: clean-up removes someone's published copy, key file or lock."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "job_r001_NameOne.mp4"
        p = {
            "plain": base,
            "partial": base.with_name(f"{base.name}.{RUN}.partial"),
            "tmp": base.with_name(f"{base.name}.{RUN}.tmp"),
            "other partial": base.with_name(f"{base.name}.{OTHER}.partial"),
            "dir": base,
        }[which]
        if which == "dir":
            p.mkdir()
        else:
            p.write_bytes(content)
        got = owned(p, run)
        want = isinstance(run, str) and proven(p, run)
        assert got == want, (p.name, content, run, got)


@settings(max_examples=150, deadline=None)
@given(
    fill=st.lists(CONTENTS, min_size=19, max_size=19),
    changed=st.sets(st.integers(0, 18)),
    taken=st.integers(0, 3),
)
def test_a_runs_clean_up_hands_over_exactly_its_own_files_each_proved_as_it_is_handed(fill, changed, taken):
    """Rule: `run_files` hands over every file at a render's names that the run proves its own, and
    nothing else; each is proved at the moment it is handed over, so a file that changed hands after
    the listing began (another run took the lock, a copy was published) is never handed over.
    Harm: a stop or crash clean-up deletes another run's lock or partial, or a published copy."""
    with tempfile.TemporaryDirectory() as tmp:
        copies, keys = Path(tmp) / "copies", Path(tmp) / "keys"
        copies.mkdir(), keys.mkdir()
        all_names = names(copies, keys, "jobA")
        assert len(all_names) == len(fill)
        for p, c in zip(all_names, fill, strict=True):
            if c is not None:
                p.write_bytes(c)
        files = [f for _, f in output_names("jobA", list(NAMES))]
        want = {p for p in all_names if OTHER not in p.name and proven(p, RUN)}  # at this run's names
        it = run_files("jobA", copies, keys, files, RUN)
        first = [p for _, p in zip(range(taken), it, strict=False)]  # stops after `taken`
        assert all(p in want for p in first), first
        for i in changed:  # meanwhile another run takes these names (a name made with an id stays its)
            p = all_names[i]
            if p not in first and f".{RUN}." not in p.name:
                p.write_bytes(OTHER.encode())
        rest = list(it)
        for p in rest:
            assert proven(p, RUN), ("handed over after it changed hands", p.name)
        got = first + rest
        assert len(got) == len(set(got)), got
        still = {p for p in want if p not in first and proven(p, RUN)}
        assert set(rest) == still, sorted(x.name for x in set(rest) ^ still)


@settings(max_examples=150, deadline=None)
@given(
    copies_fill=st.lists(CONTENTS, min_size=2, max_size=2),
    key_fill=st.sampled_from(["none", "empty", "run id", "garbage", "this job", "another job"]),
)
def test_after_a_stop_only_a_published_copy_or_this_jobs_key_file_is_reported_kept(copies_fill, key_fill):
    """Rule: after a hard stop a copy is reported kept only when a non-empty file at its name is not
    the run's own reservation, and the key file only when it loads as this job's key file; the rest
    are missing, and an empty file at a name is named as unproven, never removed. Harm: "your key
    file was kept" for a name reserved and never filled, so the job cannot be traced."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        mj = MarkJob(d / "Film.mp4", "jobA", NAMES, d / "copies", d / "keys", run_id=RUN)
        mj.copies_dir.mkdir(), mj.keys_dir.mkdir()
        key = mj.keys_dir / "jobA.manifest.json"
        src = write(d / "Film.mp4", b"source")
        if key_fill in ("this job", "another job"):
            made = job(d / "made", "jobA" if key_fill == "this job" else "jobB", src, {"Name One": b"1" * 64})
            shutil.copyfile(made, key)
        elif key_fill != "none":
            key.write_bytes({"empty": b"", "run id": RUN.encode(), "garbage": b"{ not json"}[key_fill])
        paths = [mj.copies_dir / f for _, f in output_names("jobA", list(NAMES))]
        for p, c in zip(paths, copies_fill, strict=True):
            if c is not None:
                p.write_bytes(c)
        k = kept_after_stop(mj)
    assert (k.key is not None) == (key_fill == "this job"), (key_fill, k.key)
    want = [p for p, c in zip(paths, copies_fill, strict=True) if c and c.strip() != RUN.encode()]
    assert list(k.copies) == want, (copies_fill, k.copies)
    assert set(k.missing) == {n for n, p in zip(NAMES, paths, strict=True) if p not in want}
    unproven = {p for p, c in zip(paths, copies_fill, strict=True) if c == b""}
    assert unproven <= set(k.unproven) and (key in k.unproven) == (key_fill == "empty")


a_record = st.tuples(
    st.sampled_from(["jobA", "jobB"]),
    st.sampled_from(["one", "two"]),  # which copies folder
    st.booleans(),  # still running
)


@settings(max_examples=100, deadline=None)
@given(records=st.lists(a_record, min_size=1, max_size=4))
def test_at_launch_only_dead_renders_files_are_offered_each_by_its_own_run(records):
    """Rule: the launch clean-up offers files only from renders whose processes are all gone, and
    none from a job and folder a running render shares; each file offered is that dead run's own
    (by its run id). Harm: a render still running has its partial copies and locks deleted."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        renders = d / "renders"
        runs = []
        for i, (name, where, live) in enumerate(records):
            run = f"{i + 1:08x}"
            mj = MarkJob(d / "Film.mp4", name, NAMES, d / where / "copies", d / where / "keys", run_id=run)
            mj.copies_dir.mkdir(parents=True, exist_ok=True), mj.keys_dir.mkdir(parents=True, exist_ok=True)
            for _, f in output_names(name, list(NAMES)):
                (mj.copies_dir / f"{f}.{run}.partial").write_bytes(b"half a copy")
            record_render(renders, mj, [os.getpid()] if live else [], 0.0)
            runs.append((mj, live))
        files, done, _ = interrupted_renders(renders)
        busy = {(mj.job, mj.copies_dir.resolve()) for mj, live in runs if live}
        dead = {
            mj.run_id: mj for mj, live in runs if not live and (mj.job, mj.copies_dir.resolve()) not in busy
        }
        for p, run in files:
            assert run in dead and owned(p, run), (p, run)
            assert p.parent == dead[run].copies_dir.resolve() or p.parent == dead[run].keys_dir.resolve()
        offered = {p for p, _ in files}
        for run, mj in dead.items():
            for _, f in output_names(mj.job, list(NAMES)):
                assert (mj.copies_dir / f"{f}.{run}.partial").resolve() in offered, "a dead run's own file"
        assert len(done) == sum(not live for _, live in runs) - sum(
            1 for mj, live in runs if not live and (mj.job, mj.copies_dir.resolve()) in busy
        )
