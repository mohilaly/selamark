"""One job's trouble stays that job's (group ISOLATE).

Each search here is run twice and the two compared: once with the trouble (a job's mark read or
film step failing with any exception, the search's cache failing to write on any schedule, a checks
log holding any bytes or refusing to be written), once without it. No video: the film step's reads
and each job's mark read stand in, as in test_decide.
"""

from __future__ import annotations

import itertools
import tempfile
from pathlib import Path

import cv2
import numpy as np
import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, run, write

from sela_mark import checks, film
from sela_mark.detect import Result
from sela_mark.errors import UnreadableVideo
from selamark_app import search as S
from selamark_app.model import Answer, Film, Tried, unchecked

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded
FIXTURES = [HealthCheck.function_scoped_fixture]

VERDICTS = ["match", "no match", "mark not found", "not enough evidence"]
FAULTS = [
    lambda p: TypeError("int() argument must be a real number, not 'NoneType'"),
    lambda p: KeyError("tiles_x"),
    lambda p: ZeroDivisionError("division by zero"),
    lambda p: IndexError("index 3 is out of bounds"),
    lambda p: AttributeError("'NoneType' object has no attribute 'shape'"),
    lambda p: RuntimeError("worker stopped"),
    lambda p: OSError(5, "Input/output error"),
    lambda p: ValueError("bad value"),
    lambda p: cv2.error("findHomography failed"),
    lambda p: UnreadableVideo(p, "moov atom not found"),
]
LINED_UP = film.Lineup(10.0, ((1.0, 24),), run=10.0)  # all of the 10 s seen lines up
FILM_FAULTS = FAULTS[5:]  # the failures a film step is promised to keep to its job (search.FAILURES)


def detect_by_job(fates: dict[str, object], calls: list | None = None):
    """detect() without video: each job's verdict, or its fault raised."""

    def detect(manifest, suspect, original, frames, epsilon, tests, force, **kw):
        name = Path(manifest).name.replace(".manifest.json", "")
        if calls is not None:
            calls.append(name)
        fate = fates[name]
        if not isinstance(fate, str):
            raise fate(Path(suspect))
        named = fate == "match"
        row = dict(
            id="r001",
            name=f"Person {name}",
            z=8.0 if named else 1.0,
            bit_agreement=0.9,
            log10_false_alarm_bound=-12.0 if named else -0.5,
            accused=named,
        )
        return Result(
            fate,
            40,
            40,
            240,
            epsilon=epsilon,
            tests=tests,
            presence=9.0,
            rows=[row],
            accused=[row["name"]] * named,
        )

    return detect


def same_film(loaded, *a, **kw):
    return {id(j): Tried(j.job.manifest, j.m.job, Film.SAME, 20.0) for j in loaded}


def rows_of(o) -> dict[str, tuple]:
    return {t.job: (t.film, t.verdict, t.problem.kind if t.problem else None) for t in o.tried}


def said(o) -> tuple:
    return o.answer, o.trace.accused if o.trace else (), o.manifest


def jobs_in(d: Path, n: int, films: bool = False) -> list[Path]:
    """`n` jobs; each its own film when `films`, else all one film."""
    out = []
    for i in range(n):
        src = write(d / f"Film{i if films else ''}.mp4", f"film {i if films else ''}".encode() * 64)
        out.append(job(d, f"job{i}", src, {f"Person job{i}": f"job{i}".encode() * 8}))
    return out


@settings(max_examples=45, deadline=None, suppress_health_check=FIXTURES)
@given(fates=st.lists(st.one_of(st.sampled_from(VERDICTS), st.sampled_from(FAULTS)), min_size=2, max_size=5))
def test_a_fault_in_one_jobs_mark_read_is_that_jobs_alone(fates, no_video, monkeypatch):
    """Rule: whatever exception one job's mark read raises (cv2.error and faults nobody foresaw
    included), the search still answers; that job says it could not be checked, and every other
    job's finding, and any person named, is what it is without that job. Harm: one damaged key file
    or one bad read stops every trace, and the leaker named by another job is never named."""
    by_name = {f"job{i}": f for i, f in enumerate(fates)}
    healthy = [n for n, f in by_name.items() if isinstance(f, str)]
    calls: list[str] = []
    monkeypatch.setattr(S, "_films", same_film)
    monkeypatch.setattr(S, "detect", detect_by_job(by_name, calls))
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = jobs_in(d, len(fates))
        found = write(d / "found.mp4", b"y" * 64)
        o = run(d, found, manifests)
        read = set(calls)
        alone = run(d, found, [m for m, n in zip(manifests, by_name, strict=True) if n in healthy])
    got, want = rows_of(o), rows_of(alone)
    assert {n: got[n] for n in healthy} == want, "every other job's finding is its own"
    for t in o.tried:
        if not isinstance(by_name[t.job], str) and t.job in read:
            assert t.verdict is None and t.problem is not None, ("the faulty job is not checked", t)
    if alone.answer in (Answer.MATCH, Answer.MIXED):
        assert said(o) == said(alone), "the person named does not depend on another job's fault"
    elif any(unchecked(t) for t in o.tried):
        assert o.answer is Answer.INCOMPLETE, o.answer


@settings(max_examples=30, deadline=None, suppress_health_check=FIXTURES)
@given(
    fates=st.lists(st.one_of(st.sampled_from(VERDICTS), st.sampled_from(FILM_FAULTS)), min_size=2, max_size=4)
)
def test_a_failure_in_one_jobs_film_step_is_that_jobs_alone(fates, no_video, monkeypatch):
    """Rule: a job whose film cannot be read in the film step (ffmpeg stopped, a read error, an
    OpenCV error) is that job's problem only: every other job is compared and read as without it.
    Harm: one job's unreadable original stops the search, or blames the others."""
    by_name = {f"job{i}": f for i, f in enumerate(fates)}
    healthy = [n for n, f in by_name.items() if isinstance(f, str)]
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    films = {}

    def track(path, chain, tick, **kw):
        fault = films.get(Path(path).name)
        if fault is not None:
            raise fault(Path(path))
        return t

    monkeypatch.setattr(S, "activity_track", track)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "lined_up", lambda track, seen: LINED_UP)
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(
        S, "detect", detect_by_job({n: f if isinstance(f, str) else "match" for n, f in by_name.items()})
    )
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = jobs_in(d, len(fates), films=True)
        films.update({f"Film{n[3:]}.mp4": f for n, f in by_name.items() if not isinstance(f, str)})
        found = write(d / "found.mp4", b"y" * 64)
        o = run(d, found, manifests)
        alone = S.search(
            S.SearchRequest(
                found,
                tuple(S.Job(m) for m, n in zip(manifests, by_name, strict=True) if n in healthy),
                d / "cache-alone",
            )
        )
    got, want = rows_of(o), rows_of(alone)
    assert {n: got[n] for n in healthy} == want, "every other job's finding is its own"
    for n, f in by_name.items():
        if not isinstance(f, str):
            assert got[n][1] is None and got[n][2] is not None, ("the job whose film failed", got[n])
    if alone.answer in (Answer.MATCH, Answer.MIXED):
        assert said(o) == said(alone)


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES)
@given(
    fates=st.lists(st.sampled_from(VERDICTS), min_size=1, max_size=3),
    exact=st.booleans(),
    fails=st.lists(st.booleans(), min_size=1, max_size=8),
    error=st.sampled_from([OSError(28, "No space left on device"), FileExistsError(17, "File exists")]),
)
def test_a_cache_that_cannot_be_written_never_changes_the_answer(
    fates, exact, fails, error, no_video, monkeypatch
):
    """Rule: for any pattern of failing writes to the search's cache (a full drive, a file where its
    folder should be), the answer, the person named and every job's finding are those of a search
    with a working cache. Harm: an exact copy never named, or "relink the original" for a full
    drive."""
    by_name = {f"job{i}": f for i, f in enumerate(fates)}
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: t)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "lined_up", lambda track, seen: LINED_UP)
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", detect_by_job(by_name))
    real, schedule = S._write, itertools.cycle(fails)

    def write_or_fail(path, data):
        if next(schedule):
            raise error
        real(path, data)

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = jobs_in(d, len(fates), films=True)
        found = d / "copies" / "job0_r001_Personjob0.mp4" if exact else write(d / "found.mp4", b"y" * 64)
        working = S.search(S.SearchRequest(found, tuple(S.Job(m) for m in manifests), d / "cache-a"))
        monkeypatch.setattr(S, "_write", write_or_fail)
        failing = S.search(S.SearchRequest(found, tuple(S.Job(m) for m in manifests), d / "cache-b"))
    assert said(failing) == said(working) and rows_of(failing) == rows_of(working), (
        rows_of(failing),
        rows_of(working),
    )


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES)
@given(
    fates=st.lists(
        st.tuples(st.sampled_from(VERDICTS), st.one_of(st.none(), st.binary(max_size=40)), st.booleans()),
        min_size=1,
        max_size=3,
    ),  # (verdict, the bytes its checks log holds, its log refuses to be written)
    exact=st.booleans(),
)
def test_a_checks_log_that_cannot_be_read_or_written_never_changes_a_verdict(
    fates, exact, no_video, monkeypatch
):
    """Rule: whatever a job's checks log holds (any bytes, not text, not JSON) and whether or not it
    can be written, every verdict, the answer and the person named are those with a sound log; a
    check that could not be recorded is said, for that job only. Harm: a read-only keys folder or one
    damaged byte in a log throws away an exact copy or a match."""
    by_name = {f"job{i}": v for i, (v, _, _) in enumerate(fates)}
    monkeypatch.setattr(S, "_films", same_film)
    monkeypatch.setattr(S, "detect", detect_by_job(by_name))
    real = checks.record_check
    refused: set[Path] = set()

    def record(manifest, *a, **kw):
        if Path(manifest) in refused:
            raise PermissionError(13, "Permission denied", str(checks.checks_log(Path(manifest))))
        return real(manifest, *a, **kw)

    monkeypatch.setattr(S, "record_check", record)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = jobs_in(d, len(fates))
        found = d / "copies" / "job0_r001_Personjob0.mp4" if exact else write(d / "found.mp4", b"y" * 64)
        sound = run(d, found, manifests)
        for m, (_, log, deny) in zip(manifests, fates, strict=True):
            if log is not None:
                checks.checks_log(m).write_bytes(log)
            if deny:
                refused.add(m)
        troubled = run(d, found, manifests)
    assert said(troubled) == said(sound) and rows_of(troubled) == rows_of(sound)
    told = {m for m in manifests if any(str(checks.checks_log(m)) in w for w in troubled.warnings)}
    readers = (
        {troubled.manifest}
        if troubled.answer is Answer.EXACT
        else {t.manifest for t in troubled.tried if t.verdict is not None}
    )
    assert told == readers & refused, ("said for each job read whose log refused, and only those", told)
