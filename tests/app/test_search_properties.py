"""The search's promises, for any number of jobs of one film, any verdict each job's mark gives, any
order the jobs are listed in, and any file name (which may name one of the jobs):

- the error chance is split over every job planned for reading, fixed before the first is read: each
  read is given the same `tests`, the number of jobs planned;
- the jobs are read in order until the first whose mark names someone, and only that stops the search:
  a mark that names nobody, a failed read and too little to read all go on to the next job;
- the answer does not depend on the order the jobs are listed in, nor on the file's name, as long as
  at most one job's mark names someone (the name only chooses which job is read first).

No video: the film step and each job's mark read stand in, as in test_decide.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, run, write

from sela_mark.detect import Result
from sela_mark.errors import UnreadableVideo
from selamark_app import search as S
from selamark_app.model import ByHash, Film, Problem, ProblemKind, Tried, Verdict
from selamark_app.search import decide

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded
VERDICTS = ["match", "no match", "mark not found", "not enough evidence", "fails"]


def fake_detect(verdicts: dict[str, str], calls: list):
    def detect(manifest, suspect, original, frames, epsilon, tests, force, **kw):
        name = Path(manifest).name.replace(".manifest.json", "")
        calls.append((name, tests))
        v = verdicts[name]
        if v == "fails":
            raise UnreadableVideo(Path(suspect), "a read that failed")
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
            accused=[row["name"]] if named else [],
        )

    return detect


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    verdicts=st.lists(st.sampled_from(VERDICTS), min_size=1, max_size=5),
    order=st.randoms(use_true_random=False),
    named=st.integers(-1, 4),
)
def test_the_budget_is_fixed_first_and_only_a_match_stops_the_search(
    verdicts, order, named, no_video, monkeypatch
):
    jobs = [f"job{i}" for i in range(len(verdicts))]
    by_job = dict(zip(jobs, verdicts, strict=True))
    monkeypatch.setattr(
        S,
        "_films",
        lambda loaded, *a, **kw: {id(j): Tried(j.job.manifest, j.m.job, Film.SAME, 20.0) for j in loaded},
    )
    answers = []
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        src = write(d / "Film.mp4", b"source")
        manifests = [job(d, n, src, {f"Person {n}": n.encode() * 8}) for n in jobs]
        suspect_name = f"{jobs[named]}_r001_leak.mp4" if 0 <= named < len(jobs) else "leak.mp4"
        suspect = write(d / suspect_name, b"y" * 64)
        plain = write(d / "plain" / "leak.mp4", b"y" * 64)  # the same bytes, a name that names no job
        for listing, file in (
            (manifests, suspect),
            (order.sample(manifests, len(manifests)), suspect),
            (manifests, plain),
        ):
            calls: list = []
            monkeypatch.setattr(S, "detect", fake_detect(by_job, calls))
            out = run(d, file, listing)
            read = [n for n, _ in calls]
            assert {t for _, t in calls} <= {len(jobs)}, f"every read gets the planned count: {calls}"
            assert len(set(read)) == len(read), f"no job read twice: {read}"
            first_match = next((i for i, n in enumerate(read) if by_job[n] == "match"), None)
            if first_match is None:
                assert sorted(read) == sorted(jobs), "no match: every job is read"
            else:
                assert first_match == len(read) - 1, "the search stops at the first match, and only there"
            if 0 <= named < len(jobs) and file == suspect:
                assert read[0] == jobs[named], "the job the file name names is read first"
            answers.append(out.answer)
    if verdicts.count("match") <= 1:
        assert answers[0] is answers[1] is answers[2], (
            "neither the order of the jobs nor the file's name changes the answer"
        )


GONE = Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at x.mp4.")
NOKEY = Problem(ProblemKind.MISSING_KEY, "Its key file was not found at k.json.")
rows = st.builds(
    Tried,
    st.sampled_from([Path("a.manifest.json"), Path("b.manifest.json")]),
    st.sampled_from(["jobA", "jobB"]),
    st.sampled_from([None, *Film]),
    st.sampled_from([0.0, 12.0]),
    verdict=st.sampled_from([None, *Verdict]),
    problem=st.sampled_from([None, GONE, NOKEY]),
    by_hash=st.sampled_from([None, *ByHash]),
)


@settings(max_examples=500, deadline=None)
@given(st.lists(rows, max_size=6), st.randoms(use_true_random=False))
def test_the_answer_never_depends_on_the_order_of_what_was_found(found, order):
    """decide() over any findings, in any order: the same answer. The job named as its source may
    differ only between findings of the same kind."""
    got, by = decide(tuple(found))
    again, by_again = decide(tuple(order.sample(found, len(found))))
    assert got is again, (found, got, again)
    assert (by is None) == (by_again is None)
