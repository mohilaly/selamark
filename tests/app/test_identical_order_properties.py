"""The exact-copy step names nobody from a hash two people share, and neither the order of the jobs
nor the job asked for first changes the answer or the person named (groups IDENTICAL and ORDER).

Jobs, copies and sources are drawn from a few byte strings, so a suspect can be one person's copy,
several people's (in one job or across jobs), a job's source, or a copy that became another job's
source. The suspect is hashed for real; the film step stands in ("another film" for every job), so
only the hash decides. The engine's own shortcut (`detect`) is checked the same way.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

import pytest
import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, write

from sela_mark import detect as D
from sela_mark.embed import Manifest
from selamark_app import search as S
from selamark_app.model import Answer, ByHash, Film, SearchRequest, Tried, Verdict

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded

POOL = [bytes([65 + i]) * 64 for i in range(4)]  # every file is one of these
PEOPLE = ["Name One", "Name Two", "Name Three", "Name Four"]
a_job = st.tuples(
    st.integers(0, 1),  # its source: two films, so jobs often share one
    # its copies: never film 0's bytes (a file only ever a source), film 1's may be (a copy that became
    # another job's source)
    st.dictionaries(st.sampled_from(PEOPLE), st.integers(1, 3), min_size=1, max_size=3),
)


def other_film(loaded, *a, **kw):
    return {id(j): Tried(j.job.manifest, j.m.job, Film.OTHER) for j in loaded}


def make(d: Path, jobs) -> list[Path]:
    out = []
    for i, (src, copies) in enumerate(jobs):
        source = write(d / "films" / f"film{src}.mp4", POOL[src])
        out.append(job(d / f"j{i}", f"job{i}", source, {who: POOL[k] for who, k in copies.items()}))
    return out


@settings(max_examples=90, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    jobs=st.lists(a_job, min_size=1, max_size=4),
    suspect=st.sampled_from([0, 1, 1, 2, 3]),  # 1 most: a copy that is also a source
    order=st.randoms(use_true_random=False),
    first=st.integers(-1, 3),
)
def test_the_hash_names_one_person_or_nobody_and_never_by_the_order_of_the_jobs(
    jobs, suspect, order, first, no_video, monkeypatch
):
    """Rule: a file whose bytes were issued to two or more people names none of them (IDENTICAL, all
    of them listed); to one person, names exactly that person; and the answer and the person named
    are the same for any order of the jobs and any job asked for first. Every job whose source the
    file is says "source file"; beside an exact copy, every other job of the copy's film says "same
    film". Harm: one of two people holding the same file named; an issued copy that later became
    another job's source cleared as "the original film file" when that job came first."""
    monkeypatch.setattr(S, "_films", other_film)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = make(d, jobs)
        found = write(d / "found.mp4", POOL[suspect])
        shuffled = order.sample(manifests, len(manifests))
        firsts = (None, manifests[first] if 0 <= first < len(manifests) else None)
        outs = [
            S.search(SearchRequest(found, tuple(S.Job(m) for m in listing), d / "cache", first=pick))
            for listing, pick in ((manifests, firsts[0]), (shuffled, firsts[1]))
        ]
        sources = {m: Manifest.load(m).source_sha256 for m in manifests}
    holders = {who for _, copies in jobs for who, k in copies.items() if k == suspect}
    h = hashlib.sha256(POOL[suspect]).hexdigest()
    for o in outs:
        assert o.suspect_sha256 == h, "every answer carries the file's own SHA-256"
        assert sorted(t.manifest for t in o.tried) == sorted(manifests), "every job listed, once"
        accused = set(o.trace.accused) if o.trace else set()
        if len(holders) > 1:
            assert o.answer is Answer.IDENTICAL and o.trace is None and not accused, (o.answer, accused)
            assert {p for _, p, _ in o.same_bytes} == holders, "every holder listed"
        elif holders:
            assert o.answer is Answer.EXACT and accused == holders, (o.answer, accused, holders)
        else:
            assert o.answer not in (Answer.EXACT, Answer.IDENTICAL) and not accused, o.answer
        rows = {t.manifest: t for t in o.tried}
        hit_film = sources.get(o.manifest) if o.answer is Answer.EXACT else None
        for m, sha in sources.items():
            t = rows[m]
            if t.verdict is Verdict.EXACT:
                continue
            want = ByHash.SOURCE if sha == h else ByHash.SAME_SOURCE if hit_film and sha == hit_film else None
            assert t.by_hash is want, (t.job, t.by_hash, want)
    a, b = outs
    assert (a.answer, a.trace and a.trace.accused, a.source_file) == (
        b.answer,
        b.trace and b.trace.accused,
        b.source_file,
    ), "the order of the jobs never changes the answer or the person named"
    assert sorted(a.same_bytes) == sorted(b.same_bytes)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    films=st.lists(st.integers(0, 1), min_size=2, max_size=4),
    hit=st.integers(0, 3),
    order=st.randoms(use_true_random=False),
)
def test_beside_an_exact_copy_every_other_job_of_its_film_says_same_film(
    films, hit, order, no_video, monkeypatch
):
    """Rule: when the file is one job's issued copy, every other job made from the same film says
    "same film, not this copy", and every job of another film "different file", in any order of the
    jobs. Harm: the other jobs of the film look unrelated to the copy."""
    hit %= len(films)
    monkeypatch.setattr(S, "_films", other_film)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = []
        for i, f in enumerate(films):
            source = write(d / "films" / f"film{f}.mp4", POOL[f])
            manifests.append(job(d / f"j{i}", f"job{i}", source, {f"Person {i}": f"copy {i}".encode() * 8}))
        found = write(d / "found.mp4", f"copy {hit}".encode() * 8)
        listing = order.sample(manifests, len(manifests))
        o = S.search(SearchRequest(found, tuple(S.Job(m) for m in listing), d / "cache"))
    assert o.answer is Answer.EXACT and o.manifest == manifests[hit], o.answer
    for i, m in enumerate(manifests):
        t = next(t for t in o.tried if t.manifest == m)
        if i != hit:
            want = ByHash.SAME_SOURCE if films[i] == films[hit] else None
            assert t.by_hash is want, (i, films, hit, t.by_hash)


class ReadsTheMark(Exception):
    """detect went on to read the hidden mark."""


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    copies=st.dictionaries(st.sampled_from(PEOPLE), st.integers(0, 3), min_size=1, max_size=4),
    k=st.integers(0, 3),
)
def test_the_engine_says_exact_copy_only_for_a_hash_one_person_holds(copies, k, monkeypatch):
    """Rule (engine): `detect` answers "exact copy" only when exactly one recipient's recorded hash
    is the file's; with two or more it reads the hidden mark, which alone may name. Harm: an innocent
    named with byte-for-byte certainty because an older job recorded one file for two people."""

    def stop(chain):
        raise ReadsTheMark()

    monkeypatch.setattr(D, "check_filters", stop)  # the first step of reading the mark
    holders = [who for who, i in copies.items() if i == k]
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        src = write(d / "Film.mp4", b"source")
        m = job(d, "jobA", src, {who: POOL[i] for who, i in copies.items()})
        found = write(d / "found.mp4", POOL[k])
        if len(holders) == 1:
            res = D.detect(m, found, src, log=lambda s: None)
            assert res.verdict == "exact copy" and res.accused == holders, (res.verdict, res.accused)
        else:
            with pytest.raises(ReadsTheMark):
                D.detect(m, found, src, log=lambda s: None)
