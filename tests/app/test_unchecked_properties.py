"""A search never clears a job it did not check or did not read (group UNCHECKED).

The search is run for real over any mix of jobs, each given a fate the search can meet: its key
file gone or damaged, its film another film, its original gone, a filter this ffmpeg lacks, the file
being its untouched source, or its mark read with any verdict or a failed read. The film step and
the mark read stand in (no video), so only rows the search itself produces reach `decide`.

`decide` is also checked over any rows at all, for the rules that hold there too. (Over rows the
search never produces it does not hold everything: see test_unchecked_rows_the_search_never_makes.)
"""

from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path

import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, run, write

from sela_mark.detect import Result
from sela_mark.errors import FilterUnavailable, TooShort, UnreadableVideo
from selamark_app import engine
from selamark_app import search as S
from selamark_app.answer import words
from selamark_app.model import (
    Answer,
    ByHash,
    Film,
    Problem,
    ProblemKind,
    Tried,
    Verdict,
    not_read,
    unchecked,
)
from selamark_app.search import decide

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded

READS = ["match", "no match", "mark not found", "not enough evidence", "fails", "too short"]
FATES = st.one_of(
    st.sampled_from(["no key", "damaged key", "other film", "no original", "filter", "source"]),
    st.tuples(st.sampled_from(["same", "unknown"]), st.sampled_from(READS), st.booleans()),
)  # (film, what its mark read gives, its original is gone and only a kept track lined it up)
NAMED = {Answer.EXACT, Answer.IDENTICAL, Answer.MATCH, Answer.MIXED}
SUSPECT = b"y" * 64


def fake_films(fates: dict[str, object]):
    lacks = engine.explain(FilterUnavailable(["zscale"]))
    gone = Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at x.mp4.")

    def films(loaded, *a, **kw):
        out = {}
        for j in loaded:
            fate, base = fates[j.m.job], Tried(j.job.manifest, j.m.job)
            if fate == "other film":
                out[id(j)] = Tried(j.job.manifest, j.m.job, Film.OTHER)
            elif fate == "no original":
                out[id(j)] = Tried(j.job.manifest, j.m.job, Film.NO_ORIGINAL, problem=gone)
            elif fate == "filter":
                out[id(j)] = Tried(j.job.manifest, j.m.job, Film.UNKNOWN, problem=lacks)
            else:
                film = Film.SAME if fate[0] == "same" else Film.UNKNOWN
                out[id(j)] = Tried(base.manifest, base.job, film, 20.0)
        return out

    return films


def fake_detect(fates: dict[str, object]):
    def detect(manifest, suspect, original, frames, epsilon, tests, force, **kw):
        name = Path(manifest).name.replace(".manifest.json", "")
        v = fates[name][1]
        if v == "fails":
            raise UnreadableVideo(Path(suspect), "a read that failed")
        if v == "too short":
            raise TooShort(Path(suspect))
        named = v == "match"
        row = dict(
            id="r001",
            name=f"Person {name}",
            z=8.0 if named else 1.0,
            bit_agreement=0.9,
            log10_false_alarm_bound=-12.0 if named else -0.5,
            accused=named,
        )
        return Result(
            v,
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


def searched(d: Path, fates: list[object]):
    """The search over one job per fate, as the app runs it."""
    manifests = []
    for i, fate in enumerate(fates):
        name = f"job{i}"
        src = write(d / f"Film{i}.mp4", SUSPECT if fate == "source" else f"film {i}".encode())
        m = job(d, name, src, {f"Person {name}": name.encode() * 8})
        if fate == "no key":
            m.unlink()
        elif fate == "damaged key":
            m.write_bytes(b"[]")
        elif isinstance(fate, tuple) and fate[2]:
            src.unlink()  # the original is gone; a track kept earlier lined it up
        manifests.append(m)
    return run(d, write(d / "found.mp4", SUSPECT), manifests)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(fates=st.lists(FATES, min_size=1, max_size=5))
def test_a_job_not_checked_or_not_read_never_lets_the_answer_clear_anyone(fates, no_video, monkeypatch):
    """Rule: once nothing names anyone, a job the search could not check (key file, original, a read
    that failed) or did not read keeps every clearing answer away: the answer is "needs the original"
    or "search incomplete", and the card says nobody is cleared. "Too damaged" is only ever our film,
    "our film, no mark" only a job whose picture matched and whose mark was read and not found, and
    "not our film" only when every job was another film. And the card holds what the answer holds:
    every job listed once, the file's own SHA-256, and an answer about our film names every job of
    it. Harm: a leaker cleared by a job never looked at, or an unrelated file called our damaged copy;
    a report that leaves out a job, the file's fingerprint or the other jobs of the film."""
    by_name = {f"job{i}": f for i, f in enumerate(fates)}
    monkeypatch.setattr(S, "_films", fake_films(by_name))
    monkeypatch.setattr(S, "detect", fake_detect(by_name))
    with tempfile.TemporaryDirectory() as tmp:
        o = searched(Path(tmp), fates)
        entry = engine.entry_from_manifest(o.manifest, None) if o.manifest else None
        w = words(o, entry)
    rows = o.tried
    assert sorted(t.job for t in rows) == sorted(by_name), "every job is listed, once"
    assert o.suspect_sha256 == hashlib.sha256(SUSPECT).hexdigest(), "the file's own SHA-256, read now"
    if o.answer in (Answer.DAMAGED, Answer.NOT_OURS) and not o.source_file:
        assert all(t.job in w.line for t in rows if t.film is Film.SAME), ("every job of our film", w.line)
    gap = [t for t in rows if unchecked(t) or not_read(t)]
    if o.answer not in NAMED and not o.source_file and gap:
        assert o.answer in (Answer.NEEDS_ORIGINAL, Answer.INCOMPLETE), (o.answer, rows)
    if o.answer not in NAMED and gap:
        assert re.search(r"nobody (is )?cleared", w.sure, re.IGNORECASE), (o.answer, w.sure)
    if o.answer is Answer.DAMAGED:
        assert any(t.film is Film.SAME and t.verdict is Verdict.NOT_ENOUGH for t in rows), rows
    if o.answer is Answer.NOT_OURS and not o.source_file:
        assert any(t.film is Film.SAME and t.verdict is Verdict.NOT_FOUND for t in rows), rows
    if o.answer is Answer.OTHER_FILM:
        assert all(t.film is Film.OTHER for t in rows), rows
    if any(t.verdict is Verdict.MATCH for t in rows):
        assert o.answer is Answer.MATCH, "being one job's source never hides another job's match"
    if o.answer is Answer.INCOMPLETE and any(
        t.film is Film.SAME or t.verdict is not None for t in rows if t not in gap
    ):
        assert w.line.startswith("In the "), ("lead with what the jobs it checked found", w.line)


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(reads=st.lists(st.sampled_from(["mark not found", "not enough evidence"]), min_size=2, max_size=4))
def test_an_answer_about_our_film_names_every_job_made_from_it(reads, no_video, monkeypatch):
    """Rule: when our film's picture matched in several jobs and no mark named anyone, the answer
    ("too damaged", "our film, no mark") names every one of those jobs. Harm: a clip of a film made
    into several jobs taken for a copy of the one job named."""
    fates = [("same", r, False) for r in reads]
    by_name = {f"job{i}": f for i, f in enumerate(fates)}
    monkeypatch.setattr(S, "_films", fake_films(by_name))
    monkeypatch.setattr(S, "detect", fake_detect(by_name))
    with tempfile.TemporaryDirectory() as tmp:
        o = searched(Path(tmp), fates)
        w = words(o, engine.entry_from_manifest(o.manifest, None))
    assert o.answer in (Answer.DAMAGED, Answer.NOT_OURS), o.answer
    assert all(name in w.line for name in by_name), w.line


GONE = Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at x.mp4.")
NOKEY = Problem(ProblemKind.MISSING_KEY, "Its key file was not found at k.json.")
OWN = Problem(ProblemKind.INPUT, "This job's key file is damaged.")
any_rows = st.lists(
    st.builds(
        Tried,
        st.just(Path("x.manifest.json")),
        st.sampled_from(["jobA", "jobB", "jobC"]),
        st.sampled_from([None, *Film]),
        st.sampled_from([0.0, 12.0]),
        verdict=st.sampled_from([None, *Verdict]),
        problem=st.sampled_from([None, GONE, NOKEY, OWN]),
        by_hash=st.sampled_from([None, *ByHash]),
    ),
    max_size=6,
)


@settings(max_examples=800, deadline=None)
@given(any_rows)
def test_decide_never_clears_a_job_it_could_not_check_whatever_rows_it_is_given(rows):
    """Rule, for any rows at all: with no mark found and the file no job's source, a job that could
    not be checked makes the answer "needs the original" or "search incomplete"; a job whose film
    lined up and was never read never lets "not our film" stand; "too damaged" needs our film,
    its picture confirmed. Harm: as above."""
    answer, _ = decide(tuple(rows))
    found = any(t.verdict in (Verdict.EXACT, Verdict.MATCH, Verdict.NO_MATCH) for t in rows)
    source = any(t.by_hash is ByHash.SOURCE for t in rows)
    if not found and not source and any(unchecked(t) for t in rows):
        assert answer in (Answer.NEEDS_ORIGINAL, Answer.INCOMPLETE), (rows, answer)
    if any(not_read(t) for t in rows):
        assert answer is not Answer.OTHER_FILM, rows
    if answer is Answer.DAMAGED:
        assert any(t.film is Film.SAME and t.verdict is Verdict.NOT_ENOUGH for t in rows), rows
