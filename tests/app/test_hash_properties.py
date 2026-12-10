"""An exact-copy or same-film decision rests on the files' bytes now, never on a kept hash alone
(group HASH).

Files are replaced in place by others of the same size with the same modified time, as a copy put
where another was, or an original overwritten, leaves them; the content sample that guards a kept
hash is made small (`SAMPLE`), so a change between its stretches is one it cannot see.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

import numpy as np
import pytest
import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, run, write

from sela_mark import film
from sela_mark.embed import Manifest
from selamark_app import search as S
from selamark_app.model import Answer

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded
FIXTURES = [HealthCheck.function_scoped_fixture]
SAMPLE = 16  # bytes of each sampled stretch: the first, middle and last 16 of a 512-byte file
BASE = bytes(range(256)) * 2


def unlike(i: int, where: int = 100) -> bytes:
    """BASE with ten bytes at `where` made this file's own (100: between the sampled stretches)."""
    b = bytearray(BASE)
    b[where : where + 10] = bytes([i + 1]) * 10
    return bytes(b)


def put(path: Path, data: bytes, ns: int = 1_700_000_000_000_000_000) -> None:
    """Write `data` at `path` and give it the same modified time as every other version."""
    path.write_bytes(data)
    os.utime(path, ns=(ns, ns))


@settings(max_examples=30, deadline=None, suppress_health_check=FIXTURES)
@given(sequence=st.lists(st.integers(0, 2), min_size=2, max_size=5))
def test_the_person_named_from_a_files_hash_is_the_one_whose_bytes_are_there_now(
    sequence, no_video, monkeypatch
):
    """Rule: whatever was traced at a path before, an exact copy names the person whose issued copy
    the file's bytes are now, also when another copy of the same size was put in its place with the
    same modified time. Harm: Name Two's copy named as Name One's, from a hash kept for the path."""
    monkeypatch.setattr(S, "SAMPLE", SAMPLE)
    people = ["Name One", "Name Two", "Name Three"]
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        m = job(d, "jobA", write(d / "Film.mp4", b"source"), {p: unlike(i) for i, p in enumerate(people)})
        found = d / "found.mp4"
        for i in sequence:
            put(found, unlike(i))
            o = run(d, found, [m])
            assert o.answer is Answer.EXACT and o.trace.accused == (people[i],), (
                sequence,
                i,
                o.trace.accused,
            )


@settings(max_examples=300, deadline=None, suppress_health_check=FIXTURES)  # monkeypatch: SAMPLE only
@given(
    first=st.binary(min_size=1, max_size=80),
    edits=st.lists(st.tuples(st.integers(0, 79), st.integers(0, 255)), max_size=4),
)
def test_a_kept_hash_is_trusted_only_while_the_files_sample_is_the_one_kept_with_it(
    first, edits, monkeypatch
):
    """Rule: `known_sha256` gives the hash kept for a file only while the file's size and sampled
    stretches are those kept with it; another file in its place (same size, same modified time)
    whose sample differs is read again. Harm: another film at the original's place taken for the
    job's film, its track kept under the genuine hash."""
    monkeypatch.setattr(S, "SAMPLE", 8)
    after = bytearray(first)
    for at, value in edits:
        after[at % len(after)] = value
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        f = d / "Film.mp4"
        put(f, first)
        h = hashlib.sha256(first).hexdigest()
        S.DiskMemo(d / "cache").put_sha256(f, h)
        before = S.sample_sha256(f)
        put(f, bytes(after))
        known = S.DiskMemo(d / "cache").known_sha256(f)
        same_sample = S.sample_sha256(f) == before
    assert known == (h if same_sample else None), (first, bytes(after), known)


def read_and_keep(change: str, kept: str, force: bool, monkeypatch) -> None:
    """One search of a copy against a job whose original was kept (`kept`) and then changed in place
    (`change`); the rules of the tests below, checked."""
    monkeypatch.setattr(S, "SAMPLE", SAMPLE)
    made: dict[int, tuple] = {}  # id of each track made -> (it, kept alive; its file's SHA-256)

    def track(path, chain, tick, **kw):
        t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
        made[id(t)] = (t, hashlib.sha256(Path(path).read_bytes()).hexdigest())
        return t

    kept_under: list[tuple[str, str]] = []
    put_track = S.DiskMemo.put_track

    def keep(self, sha, chain, t):
        kept_under.append((sha, made[id(t)][1] if id(t) in made else sha))
        put_track(self, sha, chain, t)

    reads: list[str] = []
    detect = test_decide.stand_in_detect

    def read(manifest, suspect, original, *a, **kw):
        reads.append(hashlib.sha256(Path(original).read_bytes()).hexdigest())
        return detect({Path(manifest): "match"})(manifest, suspect, original, *a, **kw)

    monkeypatch.setattr(S, "activity_track", track)
    monkeypatch.setattr(S.DiskMemo, "put_track", keep)
    monkeypatch.setattr(
        film, "look", lambda path, fps, d, tick: film.Look(fps, (0.0,), (track(path, "", None),))
    )
    monkeypatch.setattr(film, "lined_up", lambda t, seen: film.Lineup(10.0, ((1.0, 24),), 10.0))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", read)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        src = d / "Film.mp4"
        put(src, BASE)
        m = job(d, "jobA", src, {"Name One": b"1" * 64})
        real = Manifest.load(m)
        memo = S.DiskMemo(d / "cache")  # as a render keeps them
        if kept != "nothing":
            memo.put_sha256(src, real.source_sha256)
        if kept == "its hash and track":
            S.DiskMemo.put_track(memo, real.source_sha256, real.chain, track(src, real.chain, None))
        kept_under.clear()
        if change != "none":
            put(src, unlike(7, 100 if change == "between the samples" else 0))
        now = hashlib.sha256(src.read_bytes()).hexdigest()
        o = run(d, write(d / "found.mp4", b"x" * 64), [m], force=force)
    differs = now != real.source_sha256
    for sha in reads:
        assert sha == now, "read against the file as it is now"
        assert not differs or (force and o.tried[0].differs), (
            "a changed original is never read against",
            change,
        )
    if differs and not force:
        assert reads == [] and o.answer is Answer.NEEDS_ORIGINAL, (change, kept, o.answer)
    for under, actual in kept_under:
        assert under == actual, ("a track kept under another file's hash", change, kept, force)


@settings(max_examples=40, deadline=None, suppress_health_check=FIXTURES)
@given(
    change=st.sampled_from(["none", "between the samples", "in a sample"]),
    kept=st.sampled_from(["nothing", "its hash", "its hash and track"]),
    force=st.booleans(),
)
def test_no_mark_is_read_and_no_track_kept_but_against_the_files_own_hash(
    change, kept, force, no_video, monkeypatch
):
    """Rule: a mark is read against an original only once this search read it whole and its SHA-256
    is the job's (or, with "use originals that differ", it is read and said to differ); a film track
    is kept only under the hash of the file it was made from. Harm: a changed original read against
    and someone named; a wrong original's track kept under the job's hash, wrong for every later
    search. (One case fails today: the test below.)"""
    if (change, kept) == ("between the samples", "its hash"):
        return  # test_a_track_is_never_made_from_an_original_changed_between_its_samples
    read_and_keep(change, kept, force, monkeypatch)


@pytest.mark.xfail(
    strict=True,
    reason="search._films trusts a kept hash whose sample still matches and keeps the track made from the "
    "changed file under the job's hash (the mark read, which hashes the file whole, refuses it)",
)
@pytest.mark.parametrize("force", [False, True])
def test_a_track_is_never_made_from_an_original_changed_between_its_samples(force, no_video, monkeypatch):
    """The original's hash is kept (as a render keeps it), no track yet; then the original is changed
    between its sampled stretches, its size and modified time kept. The film step takes the kept hash,
    makes the track from the changed file and keeps it under the job's hash: a later search lines the
    copies up against another film's motion."""
    read_and_keep("between the samples", "its hash", force, monkeypatch)
