""" "Relink the original" only when the original is the gap (group ATTRIB).

- A failure is the original's only by the path it carries, whatever its message says.
- A filter this ffmpeg lacks is named as such, never "relink", and the search's cache (warm or cold)
  changes neither that job's finding nor how many jobs the error chance is split over.
- "Not every job could be checked" gives each such job its own way back, or counts it, and asks to
  plug in a drive exactly when some job needs one.
- A key file that cannot be opened is never "can't write".
"""

from __future__ import annotations

import errno
import tempfile
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, write

from sela_mark import film
from sela_mark.embed import Manifest
from sela_mark.errors import FilterUnavailable, NoFfmpeg, UnreadableVideo
from selamark_app import search as S
from selamark_app.answer import words
from selamark_app.model import (
    ORIGINAL_GAPS,
    Answer,
    Film,
    Problem,
    ProblemKind,
    SearchOutcome,
    SearchRequest,
    Tried,
    original_gap,
)
from selamark_app.search import decide

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded
FIXTURES = [HealthCheck.function_scoped_fixture]
ORIGINAL, SUSPECT, ELSEWHERE = Path("films/Film.mp4"), Path("found/leak.mp4"), Path("work/part.tmp")


def failure(kind: str, about: Path | None, message: str):
    """An exception of this kind, carrying `about` as its file (or none), saying `message`."""
    if kind == "unreadable":
        return UnreadableVideo(about or ELSEWHERE, message)
    if kind in ("os", "missing", "denied"):
        cls = {"os": OSError, "missing": FileNotFoundError, "denied": PermissionError}[kind]
        return cls(errno.EIO if kind == "os" else 0, message, str(about)) if about else cls(message)
    return {"runtime": RuntimeError, "value": ValueError, "cv2": cv2.error}[kind](message)


@settings(max_examples=400, deadline=None)
@given(
    kind=st.sampled_from(["unreadable", "os", "missing", "denied", "runtime", "value", "cv2"]),
    about=st.sampled_from([ORIGINAL, SUSPECT, ELSEWHERE, None]),
    says=st.sampled_from(["", "{o}", "worker 3 stopped while {o} was open", "{s}: moov atom not found"]),
)
def test_a_failure_is_the_originals_only_by_the_file_it_carries(kind, about, says):
    """Rule: a failed read is put down to the job's original (Relink offered) exactly when the
    exception carries the original's path as its file, whatever its message says; and a named engine
    failure that is not about the original (no ffmpeg, a filter it lacks) keeps its own sentence.
    Harm: "Relink the original" for a damaged suspect or a worker's crash, and the real cause hidden."""
    if kind == "unreadable" and about is None:
        about = ELSEWHERE  # it always carries a file
    j = SimpleNamespace(original=ORIGINAL)
    e = failure(kind, about, says.format(o=ORIGINAL, s=SUSPECT))
    p = S._read_problem(j, e)
    ours = (getattr(e, "path", None) or getattr(e, "filename", None)) in (ORIGINAL, str(ORIGINAL))  # carried
    assert ours == (about == ORIGINAL and kind in ("unreadable", "os", "missing", "denied"))
    assert (p.kind in ORIGINAL_GAPS) == ours, (kind, about, says, p.kind)
    assert ("Relink" in p.message) == ours, (kind, about, says, p.message)
    for named in (FilterUnavailable(["zscale"]), NoFfmpeg("ffmpeg and ffprobe not found")):
        q = S._original_problem(j, named)
        assert q.kind not in ORIGINAL_GAPS and "Relink" not in q.message, (type(named).__name__, q)


a_job = st.tuples(
    st.booleans(), st.booleans()
)  # (its chain names a filter this ffmpeg lacks, its original is there)


@settings(max_examples=30, deadline=None, suppress_health_check=FIXTURES)
@given(jobs=st.lists(a_job, min_size=1, max_size=4))
def test_a_filter_this_ffmpeg_lacks_is_named_whatever_the_cache_holds(jobs, no_video, monkeypatch):
    """Rule: a job whose chain names a filter this ffmpeg lacks says so, is never "needs the
    original", is not read and is not counted among the jobs the error chance is split over; and
    with every film's track kept from an earlier search (a warm cache) its finding, and the count,
    are what they are with none. Harm: "relink the original" for a missing filter, and the error
    chance split over a job that is never read."""
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    reads: list[str] = []
    stand_in = test_decide.stand_in_detect

    def read(manifest, *a, **kw):
        reads.append(Path(manifest).name)
        return stand_in({Path(manifest): "mark not found"})(manifest, *a, **kw)

    def check(chain):
        if "zscale" in chain:
            raise FilterUnavailable(["zscale"])

    monkeypatch.setattr(S, "check_filters", check)
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: t)
    monkeypatch.setattr(film, "look", lambda path, fps, d, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "lined_up", lambda track, seen: film.Lineup(10.0, ((1.0, 24),), 10.0))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", read)
    outs = []
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = []
        for i, (lacks, there) in enumerate(jobs):
            src = write(d / f"Film{i}.mp4", f"film {i}".encode() * 64)
            m = job(d, f"job{i}", src, {f"Person {i}": f"{i}".encode() * 64})
            raw = Manifest.load(m)
            raw.chain = f"fps=24/1,{'zscale' if lacks else 'null'}"  # zscale: missing, as `check` says
            raw.save(m)
            S.DiskMemo(d / "warm").put_track(raw.source_sha256, raw.chain, t)
            if not there:
                src.unlink()
            manifests.append(m)
        found = write(d / "found.mp4", b"x" * 64)
        for cache in ("cold", "warm"):
            reads.clear()
            o = S.search(SearchRequest(found, tuple(S.Job(m) for m in manifests), d / cache))
            outs.append((o, set(reads)))
    lacking = {f"job{i}" for i, (lacks, _) in enumerate(jobs) if lacks}
    (cold, _), (warm, _) = outs
    for o, read_now in outs:
        for t_ in o.tried:
            if t_.job in lacking:
                assert "zscale" in t_.problem.message and not original_gap(t_), t_
                assert t_.film is not Film.NO_ORIGINAL and "Relink" not in t_.problem.message, t_
                assert f"{t_.job}.manifest.json" not in read_now, "never read"
        if o.answer is Answer.NEEDS_ORIGINAL:
            assert decide(tuple(t_ for t_ in o.tried if t_.job not in lacking))[0] is Answer.NEEDS_ORIGINAL
    assert cold.tests == warm.tests, ("the count is the cache's to change", cold.tests, warm.tests)
    assert cold.tests == sum(1 for lacks, there in jobs if there and not lacks)
    rows = [{t_.job: (t_.film, t_.problem.message) for t_ in o.tried if t_.job in lacking} for o, _ in outs]
    assert rows[0] == rows[1], rows


KINDS = [
    (ProblemKind.MISSING_KEY, False),  # its drive is unplugged: plug it in
    (ProblemKind.INPUT, True),  # a damaged key file, a filter it lacks, a key file it may not read
    (ProblemKind.GENERAL, True),  # a read that failed
]


@settings(max_examples=300, deadline=None)
@given(
    gaps=st.lists(
        st.tuples(st.sampled_from(KINDS), st.sampled_from([None, Film.UNKNOWN])), min_size=1, max_size=6
    ),
    others=st.integers(0, 2),
)
def test_each_job_that_could_not_be_checked_is_told_its_own_way_back_or_counted(gaps, others):
    """Rule: when not every job could be checked, the card gives each job with a sentence of its own
    (any problem but a key file or original to bring back, whether or not its film was looked at)
    that sentence, two at most and then "And N more." for the rest; and asks to plug in a drive
    exactly when some job needs its key file back. Harm: a damaged key file told to plug in a drive,
    a third job's reason dropped, or the drive advice lost."""
    rows = tuple(
        Tried(Path(f"job{i}.manifest.json"), f"job{i}", film, problem=Problem(kind, f"Reason {i}."))
        for i, ((kind, _), film) in enumerate(gaps)
    ) + tuple(Tried(Path(f"x{i}.manifest.json"), f"x{i}", Film.OTHER) for i in range(others))
    answer, _ = decide(rows)
    assert answer is Answer.INCOMPLETE
    how = words(SearchOutcome(answer, rows, 0, 1e-6), None).how
    own = [i for i, ((_, has), _) in enumerate(gaps) if has]
    shown = [i for i in own if f"Job job{i}: Reason {i}." in how]
    assert shown == own[:2], (own, how)
    more = len(own) - 2
    assert (f"And {more} more." in how) == (more > 0), how
    assert ("plug in their drive" in how) == (len(own) < len(gaps)), how


@settings(max_examples=200, deadline=None)
@given(
    cls=st.sampled_from(
        [FileNotFoundError, PermissionError, IsADirectoryError, NotADirectoryError, OSError, TimeoutError]
    ),
    strerror=st.sampled_from(
        ["Permission denied", "Input/output error", "Is a directory", "Network is down"]
    ),
)
def test_a_key_file_that_cannot_be_opened_is_never_told_it_cannot_be_written(cls, strerror):
    """Rule: a key file that is not found says so; any other failure to open it says it could not be
    opened, with the system's reason, and never mentions writing. Harm: "choose a folder you can
    write to" for a key file this user may not read."""
    m = Path("keys/jobA.manifest.json")
    p = S._key_problem(m, cls(errno.EIO, strerror, str(m)))
    if cls is FileNotFoundError:
        assert p.kind is ProblemKind.MISSING_KEY and "not found" in p.message, p
    else:
        assert "could not be opened" in p.message and strerror in p.message, p.message
    assert "writ" not in p.message.lower(), p.message
