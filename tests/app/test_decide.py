"""The search's rules, without video: jobs are key files written by hand, issued copies are a few
bytes each, and the picture is never decoded (probe, and where needed the film step and the mark
read, stand in). Each rule runs in milliseconds."""

import hashlib
import os
from fractions import Fraction
from pathlib import Path

import pytest

from sela_mark.embed import Manifest, Recipient, sha256
from sela_mark.video import Info
from selamark_app import search as S
from selamark_app.model import Answer, SearchRequest


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def job(d: Path, name: str, source: Path, copies: dict[str, bytes]) -> Path:
    """A job's key file: one issued copy per person, with exactly these bytes, made from `source`."""
    recs = []
    for i, (who, data) in enumerate(copies.items(), 1):
        f = write(d / "copies" / f"{name}_r{i:03d}_{who.replace(' ', '')}.mp4", data)
        recs.append(Recipient(f"r{i:03d}", who, f.name, hashlib.sha256(data).hexdigest()))
    m = Manifest(
        2,
        name,
        bytes(range(32)).hex(),
        str(source),
        sha256(source),
        64,
        36,
        "24/1",
        240,
        24,
        40,
        [],
        {},
        recs,
        chain="fps=24/1",
    )
    path = d / "keys" / f"{name}.manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    m.save(path)
    return path


@pytest.fixture
def no_video(monkeypatch):
    """Every file reads as a 10 s clip; nothing is decoded."""
    monkeypatch.setattr(S, "probe", lambda p: Info(64, 36, Fraction(24), 10.0, False, None, False, {}))
    monkeypatch.setattr(S, "check_filters", lambda chain: None)  # and no ffmpeg is asked for its filters


def run(d: Path, suspect: Path, manifests, **kw):
    return S.search(SearchRequest(suspect, tuple(S.Job(m) for m in manifests), d / "cache", **kw))


def test_a_file_replaced_in_place_is_hashed_again(tmp_path, no_video):
    """Hashes were kept by path, size and modified time, so another issued copy put in the
    same place with the same size and time was named as the first person's exact copy."""
    one, two = b"1" * 4096, b"2" * 4096
    src = write(tmp_path / "Film.mp4", b"source")
    m = job(tmp_path, "jobA", src, {"Name One": one, "Name Two": two})
    suspect = write(tmp_path / "found.mp4", one)
    before = suspect.stat()
    o = run(tmp_path, suspect, [m])
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name One",)

    suspect.write_bytes(two)
    os.utime(suspect, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = suspect.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    o = run(tmp_path, suspect, [m])
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name Two",), (
        "the file's bytes now, not a kept hash"
    )


def searched(o) -> dict[str, str]:
    from selamark_app.answer import tried_text

    return {t.job: tried_text(t) for t in o.tried}


def test_an_issued_copy_that_is_also_a_jobs_source_traces_the_same_in_either_order(tmp_path, no_video):
    """The first job in the list decided. Name One's copy, used as the source of another job,
    came back "the original film file" when that job came first."""
    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64, "Name Two": b"2" * 64})
    copy = tmp_path / "copies" / "jobA_r001_NameOne.mp4"
    c = job(tmp_path, "jobC", copy, {"Name Five": b"5" * 64})
    for order in ([a, c], [c, a]):
        o = run(tmp_path, copy, order)
        assert o.answer is Answer.EXACT and o.trace.accused == ("Name One",) and o.manifest == a, order
        assert searched(o) == {"jobA": "exact copy", "jobC": "source file"}


def test_dropping_the_source_lists_every_job_made_from_it(tmp_path, no_video, monkeypatch):
    """Every job made from the file says "source file"; the others are still searched: here
    another film."""
    from selamark_app.model import Film, Tried

    src, other = write(tmp_path / "Film.mp4", b"source"), write(tmp_path / "Other.mp4", b"other")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", src, {"Name Two": b"2" * 64})
    x = job(tmp_path, "jobX", other, {"Name Three": b"3" * 64})
    monkeypatch.setattr(
        S,
        "_films",
        lambda loaded, *args, **kw: {id(j): Tried(j.job.manifest, j.m.job, Film.OTHER) for j in loaded},
    )
    o = run(tmp_path, src, [a, b, x])
    assert o.answer is Answer.NOT_OURS and o.source_file and o.tests == 0
    assert searched(o) == {"jobA": "source file", "jobB": "source file", "jobX": "another film"}


def test_an_exact_copy_lists_the_other_jobs_of_its_film(tmp_path, no_video):
    src, other = write(tmp_path / "Film.mp4", b"source"), write(tmp_path / "Other.mp4", b"other")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", src, {"Name Two": b"2" * 64})
    x = job(tmp_path, "jobX", other, {"Name Three": b"3" * 64})
    o = run(tmp_path, tmp_path / "copies" / "jobB_r001_NameTwo.mp4", [a, b, x])
    assert o.answer is Answer.EXACT and o.manifest == b
    assert searched(o) == {"jobA": "same film, not this copy", "jobB": "exact copy", "jobX": "different file"}


def test_the_same_bytes_issued_to_two_people_names_nobody(tmp_path, no_video):
    """Identical bytes recorded for two people: the hash cannot tell them apart, so it says so and
    names neither, whichever job comes first."""
    from selamark_app.answer import words

    same = b"s" * 64
    a = job(
        tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": same, "Name Two": b"2" * 64}
    )
    b = job(tmp_path, "jobB", write(tmp_path / "Other.mp4", b"other"), {"Name Three": same})
    found = write(tmp_path / "found.mp4", same)
    for order in ([a, b], [b, a]):
        o = run(tmp_path, found, order)
        assert o.answer is Answer.IDENTICAL and o.trace is None, order
        assert searched(o) == {"jobA": "exact copy", "jobB": "exact copy"}
        w = words(o, None)
        assert "Name One" in w.line and "Name Three" in w.line and "Name Two" not in w.line
        assert w.sure.startswith("Nobody named")


def test_a_job_whose_key_file_is_gone_is_listed_and_clears_nobody(tmp_path, no_video, monkeypatch):
    """A job on an unplugged drive was left out without a word, so "Not our film" cleared it."""
    from selamark_app.answer import tried_text, words
    from selamark_app.model import Film, Library, LibraryEntry, ProblemKind, Tried

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    gone = tmp_path / "unplugged" / "jobB.manifest.json"
    lib = Library(
        (
            LibraryEntry(a, "jobA", "2026-12-04T10:00:00", src, ("Name One",), None),
            LibraryEntry(gone, "jobB", "2026-12-04T11:00:00", src, ("Name Two",), None),
        )
    )
    jobs = S.known_jobs(lib, tmp_path / "keys")
    assert [j.manifest for j in jobs] == [a, gone], "every library job is kept, found or not"
    monkeypatch.setattr(
        S,
        "_films",
        lambda loaded, *args, **kw: {id(j): Tried(j.job.manifest, j.m.job, Film.OTHER) for j in loaded},
    )
    o = S.search(SearchRequest(write(tmp_path / "found.mp4", b"x" * 64), jobs, tmp_path / "cache"))
    assert o.answer is Answer.INCOMPLETE, "not 'Not our film': jobB was never looked at"
    row = next(t for t in o.tried if t.job == "jobB")
    assert row.problem.kind is ProblemKind.MISSING_KEY and str(gone) in row.problem.message
    assert tried_text(row) == "key file not found"
    w = words(o, None)
    assert w.line.startswith("Not found in the 1 job it could check; 1 could not be checked: jobB"), w.line
    assert "nobody cleared" in w.sure


def test_the_answer_follows_a_fixed_order_and_never_clears_a_job_it_could_not_check():
    """Decide() for every pair of findings, both ways round: the stronger one always answers,
    and a job that could not be checked never lets "not our film", "no mark" stand."""
    from selamark_app.model import ByHash, Film, Problem, ProblemKind, Tried, Verdict
    from selamark_app.search import decide

    gone = Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at x.mp4.")
    key = Problem(ProblemKind.MISSING_KEY, "Its key file was not found at k.json.")
    m = Path("x.manifest.json")
    ladder = [
        (Answer.EXACT, Tried(m, "exact", verdict=Verdict.EXACT)),
        (Answer.MATCH, Tried(m, "match", Film.SAME, verdict=Verdict.MATCH)),
        (Answer.MIXED, Tried(m, "mixed", Film.SAME, verdict=Verdict.NO_MATCH)),
        (Answer.NOT_OURS, Tried(m, "source", by_hash=ByHash.SOURCE)),  # below any mark found
        (Answer.NEEDS_ORIGINAL, Tried(m, "blocked", Film.SAME, problem=gone)),
        (Answer.NEEDS_ORIGINAL, Tried(m, "unlooked", Film.NO_ORIGINAL, problem=gone)),
        (Answer.INCOMPLETE, Tried(m, "nokey", problem=key)),
        (Answer.DAMAGED, Tried(m, "damaged", Film.SAME, verdict=Verdict.NOT_ENOUGH)),
        (Answer.NOT_OURS, Tried(m, "clean", Film.SAME, verdict=Verdict.NOT_FOUND)),
        (Answer.UNMARKED, Tried(m, "unclear", Film.UNKNOWN, 12.0, verdict=Verdict.NOT_ENOUGH)),
        (Answer.UNMARKED, Tried(m, "unmarked", Film.UNKNOWN, verdict=Verdict.NOT_FOUND)),
        (Answer.OTHER_FILM, Tried(m, "other", Film.OTHER)),
    ]
    for i, (answer, strong) in enumerate(ladder):
        deciding = None if answer in (Answer.INCOMPLETE, Answer.OTHER_FILM) else strong  # no one job answers
        assert decide((strong,)) == (answer, deciding)
        for _, weak in ladder[i + 1 :]:
            for rows in ((strong, weak), (weak, strong)):
                got, by = decide(rows)
                assert got is answer, (rows, got)
                assert by is deciding, (rows, by)
    assert decide(()) == (Answer.NO_JOBS, None)


def test_too_little_read_is_damaged_only_for_our_film(tmp_path):
    """An unrelated clip whose motion lined up by chance (pictures not confirmed) read "not
    enough" and came back TOO DAMAGED TO TELL, "too little of the hidden mark survived": a mark it
    never showed. And a "not enough" read hid a job that was never checked."""
    from selamark_app.answer import tried_text, words
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Film, Problem, ProblemKind, SearchOutcome, Tried, Verdict
    from selamark_app.search import decide

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    unclear = Tried(m, "jobA", Film.UNKNOWN, 11.6, Verdict.NOT_ENOUGH)
    other = Tried(Path("x.manifest.json"), "jobX", Film.OTHER)
    for rows in ((unclear, other), (other, unclear)):
        answer, by = decide(rows)
        assert answer is not Answer.DAMAGED and by is unclear, (rows, answer)
        o = SearchOutcome(answer, rows, 1, 1e-6, by.manifest)
        w = words(o, entry_from_manifest(m, None))
        said = " ".join((w.badge, w.headline, w.line, w.sure, w.how))
        assert "surviv" not in said and "damaged" not in said.lower(), said
        assert w.line.startswith(
            "Its motion lines up with job jobA for 12 s, but no picture matched and too little could be read."
        ), w.line
        assert "It may be another film, or our film filmed off a screen." in w.line
        assert w.sure == "Nobody named, nobody cleared."
        assert "too little mark left" not in tried_text(unclear), tried_text(unclear)
    ours = Tried(m, "jobA", Film.SAME, 20.0, Verdict.NOT_ENOUGH)
    assert decide((ours, other)) == (Answer.DAMAGED, ours), "our film, confirmed by pictures: too damaged"
    assert tried_text(ours) == "too little mark left"
    key = Tried(Path("k.manifest.json"), "jobK", problem=Problem(ProblemKind.MISSING_KEY, "Its key file ..."))
    gone = Tried(
        Path("g.manifest.json"),
        "jobG",
        Film.NO_ORIGINAL,
        problem=Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at g.mp4."),
    )
    for read in (unclear, ours):
        for rows in ((read, key), (key, read)):
            assert decide(rows) == (Answer.INCOMPLETE, None), "an unchecked job is never hidden behind a read"
        for rows in ((read, gone), (gone, read)):
            assert decide(rows) == (Answer.NEEDS_ORIGINAL, gone)


def test_a_mark_that_names_nobody_does_not_end_the_search(tmp_path, no_video, monkeypatch):
    """The first job whose mark was there but named nobody ended the search, so a later job
    of the same film, whose mark names the person, was never read."""
    import json

    from sela_mark.checks import checks_log
    from sela_mark.detect import Result
    from selamark_app.model import Film, Tried, Verdict

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", src, {"Name Two": b"2" * 64})
    monkeypatch.setattr(
        S,
        "_films",
        lambda loaded, *args, **kw: {id(j): Tried(j.job.manifest, j.m.job, Film.SAME, 20.0) for j in loaded},
    )
    calls, names = [], {a: "no match", b: "match"}

    def detect(manifest, suspect, original, frames, epsilon, tests, force, **kw):
        calls.append((Path(manifest).name, tests))
        verdict = names[Path(manifest)]
        row = dict(
            id="r001",
            name="Name Two" if Path(manifest) == b else "Name One",
            z=8.0,
            bit_agreement=0.9,
            log10_false_alarm_bound=-12.0 if verdict == "match" else -1.0,
            accused=verdict == "match",
        )
        return Result(
            verdict,
            40,
            40,
            240,
            epsilon=epsilon,
            tests=tests,
            presence=9.0,
            rows=[row],
            accused=[row["name"]] if verdict == "match" else [],
        )

    monkeypatch.setattr(S, "detect", detect)
    found = write(tmp_path / "found.mp4", b"x" * 64)
    o = run(tmp_path, found, [a, b])
    assert calls == [("jobA.manifest.json", 2), ("jobB.manifest.json", 2)], (
        "both read, the bar split over both"
    )
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",) and o.manifest == b
    assert {t.job: t.verdict for t in o.tried} == {"jobA": Verdict.NO_MATCH, "jobB": Verdict.MATCH}
    rec = json.loads(checks_log(b).read_text(encoding="utf-8").splitlines()[-1])
    assert rec["verdict"] == "match" and rec["accused"] == ["Name Two"] and rec["tests"] == 2

    names[b] = "no match"
    o = run(tmp_path, found, [a, b])
    assert o.answer is Answer.MIXED and o.manifest == a, (
        "nobody named anywhere: the mark is ours, fits no copy"
    )


def test_several_people_named_get_the_weakest_odds_every_file_and_one_figure_each(tmp_path):
    """With two people named, the card used the strongest one's odds for both, named one file,
    and the chart showed each person's own, uncounted bound beside the card's figure."""
    import math

    from selamark_app.answer import copy_files, words, wrong_odds
    from selamark_app.engine import entry_from_manifest
    from selamark_app.evidence import odds_bar, standings
    from selamark_app.model import (
        Film,
        ScoreRow,
        SearchOutcome,
        TraceOutcome,
        Tried,
        Verdict,
        odds_sentence,
        odds_text,
    )

    names = ("Name One", "Name Two", "Name Three", "Name Four")
    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {n: n.encode() * 8 for n in names})
    rows = (
        ScoreRow("r001", "Name One", 12.0, 0.95, -18.0, True),
        ScoreRow("r002", "Name Two", 6.0, 0.8, -7.0, True),
        ScoreRow("r003", "Name Three", 0.5, 0.6, -0.5),
        ScoreRow("r004", "Name Four", -0.2, 0.5, 0.0),
    )
    trace = TraceOutcome(Verdict.MATCH, ("Name One", "Name Two"), rows, 9.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 1)
    o = SearchOutcome(Answer.MATCH, (Tried(m, "jobA", Film.SAME, verdict=Verdict.MATCH),), 1, 1e-6, m, trace)
    assert wrong_odds(o) == pytest.approx(-7 + math.log10(4)), "the weakest person named sets the odds"
    w = words(o, entry_from_manifest(m, None), copy_files(o))
    assert w.sure == odds_sentence(-7 + math.log10(4), many=True), w.sure
    assert "jobA_r001_NameOne.mp4" in w.line and "jobA_r002_NameTwo.mp4" in w.line, w.line
    shown = {s.name: s for s in standings(trace, names)}
    assert shown["Name Two"].text == odds_text(wrong_odds(o)), "the chart and the card give one figure"
    assert all(s.named == (s.strength >= odds_bar(trace)) for s in shown.values()), (
        "named exactly past the bar"
    )


def facts_of(path: Path):
    from selamark_app.model import ClipFacts

    return ClipFacts(path, 64, 36, Fraction(24), 10.0, 240, False, None, False, 64)


@pytest.mark.parametrize("answer", [Answer.NOT_OURS, Answer.UNMARKED])
def test_no_mark_found_names_nobody_and_clears_nobody(tmp_path, answer):
    """ "mark not found" read "Our film, but not one of our copies", which clears everyone, when
    the engine means only that nobody is named; a phone recording of a marked copy can end there."""
    from selamark_app import report
    from selamark_app.answer import words
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Film, SearchOutcome, Tried, Verdict

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    film = Film.SAME if answer is Answer.NOT_OURS else Film.UNKNOWN
    o = SearchOutcome(answer, (Tried(m, "jobA", film, 12.0, Verdict.NOT_FOUND),), 1, 1e-6, m)
    w = words(o, entry_from_manifest(m, None))
    assert w.badge == "NO MARK FOUND" and w.sure.startswith("Nobody named, nobody cleared"), w
    assert w.headline == (
        "Our film, no mark of ours found" if answer is Answer.NOT_OURS else "No mark of ours found"
    )
    assert w.phone, "a phone recording of a marked copy can end here: the card says so"
    html = report.report_html(
        report.Report(o, entry_from_manifest(m, None), facts_of(tmp_path / "found.mp4"))
    )
    for text in (w.badge, w.headline, "Nobody named, nobody cleared"):
        assert text in html, text
    assert "not one of our copies" not in html.lower()


def test_the_source_file_says_what_it_is(tmp_path, no_video):
    from selamark_app.answer import words

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    w = words(run(tmp_path, src, [a]), None)
    assert (w.badge, w.headline) == ("SOURCE FILE", "The original film file, not a copy")


def test_every_answer_carries_the_suspects_own_fingerprint(tmp_path, no_video):
    """The report prints the SHA-256 read in the search, whatever the answer."""
    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    for f in (src, tmp_path / "copies" / "jobA_r001_NameOne.mp4"):
        assert run(tmp_path, f, [a]).suspect_sha256 == sha256(f)
    gone = tmp_path / "unplugged" / "jobB.manifest.json"
    found = write(tmp_path / "found.mp4", b"x" * 64)
    o = S.search(SearchRequest(found, (S.Job(gone),), tmp_path / "cache"))
    assert o.answer is Answer.INCOMPLETE and o.suspect_sha256 == sha256(found)


def stand_in_detect(names: dict[Path, str], who: str = "Name One"):
    """detect() without video: each job's verdict as given; a match names `who`."""
    from sela_mark.detect import Result

    def detect(manifest, suspect, original, frames, epsilon, tests, force, **kw):
        verdict = names[Path(manifest)]
        if isinstance(verdict, BaseException):
            raise verdict
        row = dict(
            id="r001",
            name=who,
            z=8.0,
            bit_agreement=0.9,
            accused=verdict == "match",
            log10_false_alarm_bound=-12.0 if verdict == "match" else -1.0,
        )
        return Result(
            verdict,
            40,
            40,
            240,
            epsilon=epsilon,
            tests=tests,
            presence=9.0,
            rows=[row],
            accused=[who] if verdict == "match" else [],
        )

    return detect


def test_a_malformed_key_file_is_one_jobs_problem(tmp_path, no_video, monkeypatch):
    """A key file whose frame rate reads "24/0" stopped the film step for every job
    (ZeroDivisionError), so a healthy match behind it was never named."""
    import json

    import numpy as np

    from sela_mark import film
    from selamark_app.answer import tried_text

    src = write(tmp_path / "Film.mp4", b"source")
    bad = job(tmp_path, "jobBad", src, {"Name Five": b"5" * 64})
    raw = json.loads(bad.read_text(encoding="utf-8"))
    raw["fps"] = "24/0"
    bad.write_text(json.dumps(raw), encoding="utf-8")
    good = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: t)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", stand_in_detect({good: "match"}))
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [bad, good])
    assert o.answer is Answer.MATCH and o.manifest == good and o.trace.accused == ("Name One",)
    assert searched(o)["jobBad"] == "could not read its key file", searched(o)


def films_all_same(monkeypatch):
    from selamark_app.model import Film, Tried

    monkeypatch.setattr(
        S,
        "_films",
        lambda loaded, *args, **kw: {id(j): Tried(j.job.manifest, j.m.job, Film.SAME, 20.0) for j in loaded},
    )


def test_a_check_that_cannot_be_recorded_keeps_its_verdict_and_says_so(tmp_path, no_video, monkeypatch):
    """The checks log was written outside the per-job guard, so a read-only keys folder ended
    the whole search. Now the read stands, and the answer says the check was not recorded."""
    from sela_mark import checks
    from selamark_app.model import Verdict

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path / "ro", "jobB", src, {"Name Two": b"2" * 64})
    films_all_same(monkeypatch)
    monkeypatch.setattr(S, "detect", stand_in_detect({a: "mark not found", b: "match"}, "Name Two"))
    real = checks.record_check

    def record(manifest, *args, **kw):
        if Path(manifest) == b:
            raise PermissionError(13, "Permission denied", str(checks.checks_log(b)))
        return real(manifest, *args, **kw)

    monkeypatch.setattr(S, "record_check", record)
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [a, b])
    assert o.answer is Answer.MATCH and o.manifest == b and o.trace.accused == ("Name Two",)
    assert {t.job: t.verdict for t in o.tried} == {"jobA": Verdict.NOT_FOUND, "jobB": Verdict.MATCH}
    assert o.trace.checks_recorded == 0
    assert any(
        w.startswith("Could not record this check in ") and "jobB.checks.jsonl" in w for w in o.warnings
    ), o.warnings
    from selamark_app import report
    from selamark_app.engine import entry_from_manifest

    html = report.report_html(
        report.Report(o, entry_from_manifest(b, None), facts_of(tmp_path / "found.mp4"))
    )
    assert "Could not record this check in" in html, "the report says so too"
    copy = tmp_path / "ro" / "copies" / "jobB_r001_NameTwo.mp4"
    o = run(tmp_path, copy, [a, b])
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name Two",) and o.warnings, "an exact copy too"


def test_an_opencv_error_in_one_job_leaves_the_others(tmp_path, no_video, monkeypatch):
    """Cv2.error was not one of the failures kept to one job."""
    import cv2

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", src, {"Name Two": b"2" * 64})
    films_all_same(monkeypatch)
    monkeypatch.setattr(
        S, "detect", stand_in_detect({a: cv2.error("findHomography failed"), b: "match"}, "Name Two")
    )
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [a, b])
    assert o.answer is Answer.MATCH and o.manifest == b
    assert searched(o)["jobA"] == "could not be checked", searched(o)


def test_an_original_replaced_in_place_is_never_taken_for_the_jobs_film(tmp_path, no_video, monkeypatch):
    """The original's hash was kept by path, size and modified time, so another file put in its
    place with the same size and time stood for the job's film: its track was made and kept under
    the genuine digest, and its mark read. A sample of the content is now checked every search."""
    import numpy as np

    from sela_mark import film
    from selamark_app.model import ProblemKind

    src = write(tmp_path / "Film.mp4", b"genuine film " * 100)
    genuine = src.read_bytes()
    m = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    real = S.Manifest.load(m)
    S.DiskMemo(tmp_path / "cache").put_sha256(src, real.source_sha256)  # as a render keeps it
    before = src.stat()
    src.write_bytes(b"another film " * 100)
    os.utime(src, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (src.stat().st_size, src.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)

    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    read = []
    monkeypatch.setattr(S, "activity_track", lambda path, *a, **k: read.append(Path(path).read_bytes()) or t)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "match"}))
    found = write(tmp_path / "found.mp4", b"x" * 64)
    o = run(tmp_path, found, [m])
    assert o.answer is Answer.NEEDS_ORIGINAL and o.tried[0].problem.kind is ProblemKind.WRONG_ORIGINAL, (
        o.answer
    )
    assert S.DiskMemo(tmp_path / "cache").known_track(real.source_sha256, real.chain) is None, "nothing kept"
    assert read == [], "the other file's film was never read"

    src.write_bytes(genuine)
    os.utime(src, ns=(before.st_atime_ns, before.st_mtime_ns))
    o = run(tmp_path, found, [m])
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name One",), o.answer
    assert read == [genuine], "the job's own film, read once and kept"


def test_the_source_file_clears_nobody_while_a_job_was_not_checked(tmp_path, no_video):
    """The source file said "it carries no one's mark" while another job's key file could not
    be read, and that job could have issued this very file as a copy."""
    from selamark_app.answer import words

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    gone = tmp_path / "unplugged" / "jobB.manifest.json"
    o = run(tmp_path, src, [a, gone])
    assert o.answer is Answer.NOT_OURS and o.source_file
    w = words(o, None)
    assert "no one's mark" not in w.sure, w.sure
    assert "jobB" in w.sure and "key file not found" in w.sure and "nobody is cleared" in w.sure, w.sure
    w = words(run(tmp_path, src, [a]), None)
    assert w.sure == "Byte-for-byte the source file: it carries no one's mark.", (
        "every job checked: as before"
    )


def test_a_stretch_of_our_film_in_a_compilation_has_its_mark_read(tmp_path, no_video, monkeypatch):
    """A partial line-up is read, never "another film"."""
    import numpy as np

    from sela_mark import film
    from selamark_app.model import Film

    rng = np.random.default_rng(1)
    src_t = np.stack([np.abs(rng.normal(3, 2, 2400)), rng.normal(0, 1, 2400)])
    rng = np.random.default_rng(99)
    t = np.stack([np.abs(rng.normal(3, 2, 4800)), rng.normal(0, 1, 4800)])
    t[:, 2000:2192] = src_t[:, 1000:1192]
    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: src_t)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: False)
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "match"}))
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [m])
    assert [x.film for x in o.tried] == [Film.UNKNOWN] and o.answer is Answer.MATCH, (o.answer, o.tried)


def test_not_our_film_says_what_was_looked_at(tmp_path, no_video, monkeypatch):
    """ "Not our film" said the picture matched none of the films, "compared by picture", while
    only the motion over the file (or over stretches of a long one) had been compared."""
    from sela_mark import film
    from selamark_app import report
    from selamark_app.answer import words
    from selamark_app.model import Film, Tried

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    monkeypatch.setattr(
        S,
        "_films",
        lambda loaded, *args, **kw: {id(j): Tried(j.job.manifest, j.m.job, Film.OTHER) for j in loaded},
    )
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [m])
    assert o.answer is Answer.OTHER_FILM
    w = words(o, None)
    said = " ".join((w.line, w.sure, w.how))
    assert "picture matches" not in said and "Compared by picture" not in said, said
    assert w.line == "Its motion lines up with none of the films of the 1 job on this computer.", w.line
    assert "motion" in w.how and "the whole file" in w.how, w.how
    assert f"shorter than about {film.SHORTEST_S:.0f} s inside it may not be seen" in w.how, w.how
    monkeypatch.setattr(
        S, "probe", lambda p: Info(64, 36, Fraction(24), 3600.0, False, None, False, {})
    )  # an hour
    o = run(tmp_path, write(tmp_path / "long.mp4", b"y" * 64), [m])
    w = words(o, None)
    assert "10 stretches of 30 s" in w.how and "would not be seen" in w.how, w.how
    assert f"or shorter than about {film.SHORTEST_S:.0f} s inside them" in w.how, w.how
    html = report.report_html(report.Report(o, None, facts_of(tmp_path / "long.mp4")))
    assert "picture matches none" not in html.lower() and "10 stretches of 30 s" in html


def test_a_missing_original_with_a_kept_track_says_the_motion_matches(tmp_path, no_video, monkeypatch):
    """With the original gone but its track kept, the job was "same film" with no picture
    checked, and the card said "the picture matches". Only motion was compared: it says so."""
    import numpy as np

    from sela_mark import film
    from selamark_app.answer import words
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Film

    src = write(tmp_path / "Film.mp4", b"source")
    m = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    real = S.Manifest.load(m)
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    S.DiskMemo(tmp_path / "cache").put_track(real.source_sha256, real.chain, t)
    src.unlink()
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [m])
    assert o.answer is Answer.NEEDS_ORIGINAL and [x.film for x in o.tried] == [Film.UNKNOWN], o.tried
    w = words(o, entry_from_manifest(m, None))
    assert "picture matches" not in w.line and w.line.startswith("The motion matches the film of job jobA"), (
        w.line
    )


def shown_chance(text: str) -> float:
    """The chance a displayed '1 in N' stands for."""
    import re

    n = text.removeprefix("1 in ").replace(",", "")
    if any(c in "⁰¹²³⁴⁵⁶⁷⁸⁹" for c in n):
        return 10.0 ** -int(n[2:].translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")))
    words = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
    num, *unit = n.split()
    assert re.fullmatch(r"\d+", num), text
    return 1 / (int(num) * (words[unit[0]] if unit else 1))


def test_the_odds_shown_are_never_stronger_than_the_bound():
    """Odds were rounded to the nearest: 10^-15.6 showed as 1 in 10^16, 1 in 7.6 million as
    1 in 8 million, each stronger than the engine's bound."""
    import numpy as np

    from selamark_app.model import odds_text

    assert odds_text(-15.6) == "1 in 10¹⁵" and odds_text(-np.log10(7.6e6)) == "1 in 7 million"
    for log10 in np.linspace(-40, -0.31, 4000):
        assert shown_chance(odds_text(float(log10))) >= 10**log10 * (1 - 1e-9), (
            log10,
            odds_text(float(log10)),
        )


def test_card_chart_and_report_give_one_sentence_and_one_figure(tmp_path):
    """The card said "1 in 7 million chance this is wrong", which overstates what the engine
    bounds (how often someone who never had this copy would score this high, counted over the
    recipients and jobs read); the PDF table showed each person's uncounted bound. Two people
    named with unequal bounds: one sentence, one figure per person, in every place."""
    import math

    from selamark_app import report
    from selamark_app.answer import copy_files, words, wrong_odds
    from selamark_app.engine import entry_from_manifest
    from selamark_app.evidence import counted, standings
    from selamark_app.model import (
        BOUND_HEAD,
        Film,
        ScoreRow,
        SearchOutcome,
        TraceOutcome,
        Tried,
        Verdict,
        odds_sentence,
        odds_text,
    )
    from selamark_app.trace_page import ScoresModel

    m = job(
        tmp_path,
        "jobA",
        write(tmp_path / "Film.mp4", b"source"),
        {"Name One": b"1" * 64, "Name Two": b"2" * 64},
    )
    rows = (
        ScoreRow("r001", "Name One", 12.0, 0.95, -18.0, True),
        ScoreRow("r002", "Name Two", 7.0, 0.8, -7.3, True),
    )
    trace = TraceOutcome(Verdict.MATCH, ("Name One", "Name Two"), rows, 9.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 1)
    o = SearchOutcome(Answer.MATCH, (Tried(m, "jobA", Film.SAME, verdict=Verdict.MATCH),), 1, 1e-6, m, trace)
    w = words(o, entry_from_manifest(m, None), copy_files(o))
    assert wrong_odds(o) == pytest.approx(-7.3 + math.log10(2))
    assert w.sure == odds_sentence(wrong_odds(o), many=True)
    assert w.sure.startswith("Someone who never had this copy would score this high at most 1 in ")
    assert "chance this is wrong" not in w.sure
    shown = {s.name: s.text for s in standings(trace, ("Name One", "Name Two"))}
    assert shown == {r.name: odds_text(counted(trace, r.log10_bound)) for r in rows}
    assert shown["Name Two"] in w.sure, "the chart's figure for the weakest named is the card's"
    html = report.report_html(
        report.Report(o, entry_from_manifest(m, None), facts_of(tmp_path / "found.mp4"))
    )
    assert w.sure in html and BOUND_HEAD in html and ScoresModel.HEAD[5] == BOUND_HEAD
    for r in rows:
        assert f"<td class='n'>{odds_text(counted(trace, r.log10_bound))}</td>" in html, r.name
    assert f"<td class='n'>{odds_text(-7.3)}</td>" not in html, (
        "never the uncounted bound beside the counted one"
    )


def test_relink_finds_every_job_of_the_film_by_its_hash_and_a_second_pick_fixes_them_all(
    window, tmp_path, monkeypatch
):
    """Relink re-pointed only library jobs whose recorded source path was the same and whose
    original was missing. A job known only from the keys folder kept asking, and after a wrong file
    was picked first (now there, but not the film), the right one fixed only the job named."""
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import (
        Film,
        Library,
        Phase,
        Problem,
        ProblemKind,
        Run,
        SearchOutcome,
        Tried,
        Verdict,
    )

    src = write(tmp_path / "Film.mp4", b"the film")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", src, {"Name Two": b"2" * 64})
    c = job(tmp_path, "jobC", src, {"Name Three": b"3" * 64})  # in the keys folder only
    e = job(tmp_path, "jobE", src, {"Name Five": b"5" * 64})  # its own original, found and right
    d = job(tmp_path, "jobD", write(tmp_path / "Other.mp4", b"another film"), {"Name Four": b"4" * 64})
    right = write(tmp_path / "moved" / "Film.mp4", src.read_bytes())
    e_orig = write(tmp_path / "elsewhere" / "Film.mp4", src.read_bytes())
    src.unlink()
    (tmp_path / "Other.mp4").unlink()
    wrong = write(tmp_path / "wrong.mp4", b"not the film")
    w = window()
    t = w.trace
    w.set_library(
        Library(tuple(entry_from_manifest(m, None) for m in (a, b, d))).put(
            replace_original(entry_from_manifest(e, None), e_orig)
        )
    )
    monkeypatch.setattr(t, "trace", lambda: True)

    def answered(kind: ProblemKind):
        gap = Problem(kind, "the original")
        rows = tuple(
            Tried(m, n, Film.NO_ORIGINAL, problem=gap)
            for m, n in ((a, "jobA"), (b, "jobB"), (c, "jobC"), (d, "jobD"))
        )
        rows += (Tried(e, "jobE", Film.SAME, 20.0, Verdict.NOT_FOUND),)
        t.driver.run = Run(Phase.DONE, outcome=SearchOutcome(Answer.NEEDS_ORIGINAL, rows, 0, 1e-6, a))

    def originals():
        return {x.job: x.original for x in w.library.entries}

    answered(ProblemKind.MISSING_ORIGINAL)
    t.relink(wrong)
    assert originals() == {
        "jobA": wrong.resolve(),
        "jobB": wrong.resolve(),
        "jobC": wrong.resolve(),
        "jobD": None,
        "jobE": e_orig,
    }, originals()
    answered(ProblemKind.WRONG_ORIGINAL)
    t.relink(right)
    assert originals() == {
        "jobA": right.resolve(),
        "jobB": right.resolve(),
        "jobC": right.resolve(),
        "jobD": None,
        "jobE": e_orig,
    }, originals()


def replace_original(entry, original):
    from dataclasses import replace

    return replace(entry, original=original)


def test_the_facts_and_the_report_name_earlier_checks_of_the_same_file(tmp_path, no_video, monkeypatch):
    """Every check is logged, but a second check of the same file never said the first had
    been made, nor what it found with what setting."""
    from selamark_app import report
    from selamark_app.answer import earlier_text
    from selamark_app.engine import entry_from_manifest

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    films_all_same(monkeypatch)
    found = write(tmp_path / "found.mp4", b"x" * 64)
    other = write(tmp_path / "other.mp4", b"y" * 64)
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "mark not found"}))
    run(tmp_path, found, [m], epsilon=1e-4)
    run(tmp_path, other, [m])  # another file: not this one's history
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "match"}))
    o = run(tmp_path, found, [m])
    assert [r["verdict"] for r in o.trace.earlier] == ["mark not found"], o.trace.earlier
    said = earlier_text(o.trace)
    assert (
        said.startswith("This file was checked 2 times here; earlier: ")
        and "error chance 1 in 10 thousand: mark not found" in said
    ), said
    html = report.report_html(report.Report(o, entry_from_manifest(m, None), facts_of(found)))
    assert said in html and "check 3 in jobA.checks.jsonl" in html


def test_a_file_that_is_one_jobs_source_is_still_searched_in_the_others(tmp_path, no_video, monkeypatch):
    """A re-encode of job A's copy, used later as the source of job B, came back the
    source file ("it carries no one's mark") and job A was never read. The source match is a fact
    about job B; the others are still searched, and a mark that names someone answers. With no mark
    found elsewhere, the source file answers, and says nobody is cleared."""
    from selamark_app.answer import words
    from selamark_app.model import Film, Tried

    found = write(tmp_path / "found.mp4", b"a re-encode of Name One's copy")
    a = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", found, {"Name Five": b"5" * 64})
    looked = []

    def films(loaded, *args, **kw):
        looked.extend(j.m.job for j in loaded)
        return {id(j): Tried(j.job.manifest, j.m.job, Film.SAME, 12.0) for j in loaded}

    monkeypatch.setattr(S, "_films", films)
    verdicts = {a: "match"}
    monkeypatch.setattr(S, "detect", stand_in_detect(verdicts))
    for order in ([a, b], [b, a]):
        o = run(tmp_path, found, order)
        assert o.answer is Answer.MATCH and o.trace.accused == ("Name One",) and o.manifest == a, (
            order,
            o.answer,
        )
        assert searched(o) == {"jobA": "hidden mark names someone", "jobB": "source file"}
        assert o.tests == 1, "job B is not read: this file is its source"
    assert set(looked) == {"jobA"}, "job B's film is never compared with its own source"

    verdicts[a] = "mark not found"
    o = run(tmp_path, found, [a, b])
    assert o.answer is Answer.NOT_OURS and o.source_file and o.manifest == b
    w = words(o, None)
    assert "no one's mark" not in w.sure and "nobody cleared" in w.sure and "jobA" in w.sure, w.sure


def test_an_original_changed_between_its_sampled_stretches_is_never_read_against(
    tmp_path, no_video, monkeypatch
):
    """The kept hash is trusted while a sample of the file (its size and three
    stretches) still matches, so an original changed between those stretches, size and modified
    time kept, was read against and named someone. Before a mark read the original is now read
    whole, once per search; the kept track (by the job's hash) stays."""
    import numpy as np

    from sela_mark import film
    from selamark_app.model import ProblemKind

    monkeypatch.setattr(S, "SAMPLE", 16)  # a small sample, so a small file has gaps
    src = write(tmp_path / "Film.mp4", bytes(range(256)) * 8)
    genuine = src.read_bytes()
    m = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    real = S.Manifest.load(m)
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    memo = S.DiskMemo(tmp_path / "cache")  # warm: the hash and the track, as a render keeps them
    memo.put_sha256(src, real.source_sha256)
    memo.put_track(real.source_sha256, real.chain, t)
    before = src.stat()
    changed = bytearray(genuine)
    changed[100:110] = b"0123456789"  # outside the first, middle and last 16 bytes
    src.write_bytes(bytes(changed))
    os.utime(src, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert S.sample_sha256(src) == S.sample_sha256(write(tmp_path / "genuine.bin", genuine)), (
        "the sample can't see it"
    )

    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    read = []
    detect = stand_in_detect({m: "match"})
    monkeypatch.setattr(
        S, "detect", lambda manifest, *a, **kw: read.append(manifest) or detect(manifest, *a, **kw)
    )
    found = write(tmp_path / "found.mp4", b"x" * 64)
    o = run(tmp_path, found, [m])
    assert o.answer is Answer.NEEDS_ORIGINAL and o.tried[0].problem.kind is ProblemKind.WRONG_ORIGINAL, (
        o.answer
    )
    assert read == [], "no mark is read against a changed original"

    src.write_bytes(genuine)
    os.utime(src, ns=(before.st_atime_ns, before.st_mtime_ns))
    o = run(tmp_path, found, [m])
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name One",), o.answer


@pytest.mark.parametrize(
    "field, value",
    [
        ("source", None),
        ("source", ""),
        ("recipients", "r001 as id 7"),
        ("exclude", [[0.1, 0.1, 0.5]]),
        ("version", "2"),
        ("job", None),
        ("settings", {"tiles_x": None, "tiles_y": 2}),
        ("settings", {"tiles_x": 0, "tiles_y": 2}),
        ("settings", {"tiles_x": 2, "tiles_y": 2.5}),
        ("settings", {"tiles_x": True}),
        ("settings", {"ramp_frames": "x"}),
        ("settings", {"ramp_frames": -1}),
        ("settings", {"tardos_cutoff": 0.7}),
        ("settings", {"tardos_cutoff": "0.05"}),
        ("settings", {"alpha": None}),
        ("settings", {"pre_filter": 5}),
    ],
)
def test_any_damaged_key_file_field_is_one_jobs_problem(tmp_path, no_video, field, value):
    """A key file with "source": null loaded, then stopped the whole search
    (Path(None)) before a healthy job's exact copy was named. Every field is checked as the key file
    is loaded, inside the one job's boundary: the healthy exact copy still answers."""
    import json

    src = write(tmp_path / "Film.mp4", b"source")
    bad = job(tmp_path, "jobBad", src, {"Name Five": b"5" * 64})
    raw = json.loads(bad.read_text(encoding="utf-8"))
    if value == "r001 as id 7":
        raw["recipients"][0]["id"] = 7
    else:
        raw[field] = value
    bad.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="damaged"):
        Manifest.load(bad)
    good = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    o = run(tmp_path, tmp_path / "copies" / "jobA_r001_NameOne.mp4", [bad, good])
    assert o.answer is Answer.EXACT and o.manifest == good and o.trace.accused == ("Name One",), o.answer
    assert searched(o)["jobBad"] == "could not read its key file", searched(o)


def test_a_key_file_that_names_nobody_is_refused_before_any_reading(tmp_path):
    """A key file with "recipients": [] (one a render reserves before its copies are made, or one
    damaged so) is read as a key file, but a trace of it stops at once, as a damaged key file: there is
    nobody it could name, and the bound divides by how many it names."""
    import json

    from sela_mark.detect import detect
    from sela_mark.errors import DamagedKeyFile

    src = write(tmp_path / "Film.mp4", b"source")
    m = job(tmp_path, "jobE", src, {"Name One": b"1" * 64})
    raw = json.loads(m.read_text(encoding="utf-8"))
    raw["recipients"] = []
    m.write_text(json.dumps(raw), encoding="utf-8")
    Manifest.load(m)
    with pytest.raises(DamagedKeyFile, match="names nobody"):
        detect(m, tmp_path / "never-read.mp4")


def test_a_job_whose_read_fails_unexpectedly_is_that_jobs_problem_and_its_traceback_is_logged(
    tmp_path, no_video, monkeypatch
):
    """A key file with "tiles_x": null raised TypeError inside detect, which the search did not catch:
    one bad key file failed every trace. An error nobody foresaw is now that job's problem, the other
    jobs are still read, and the log keeps where it came from."""
    import numpy as np

    from sela_mark import film

    src = write(tmp_path / "Film.mp4", b"source")
    bad = job(tmp_path, "jobBad", src, {"Name Five": b"5" * 64})
    good = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: t)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)

    def bug(*a, **k):
        raise TypeError(
            "int() argument must be a string, a bytes-like object or a real number, not 'NoneType'"
        )

    detect = stand_in_detect({good: "match"})
    monkeypatch.setattr(
        S, "detect", lambda manifest, *a, **kw: bug() if Path(manifest) == bad else detect(manifest, *a, **kw)
    )
    said: list[str] = []
    o = S.search(
        SearchRequest(
            write(tmp_path / "found.mp4", b"x" * 64), (S.Job(bad), S.Job(good)), tmp_path / "cache"
        ),
        log=said.append,
    )
    assert o.answer is Answer.MATCH and o.manifest == good and o.trace.accused == ("Name One",), o.answer
    row = next(r for r in o.tried if r.job == "jobBad")
    assert row.problem is not None and "TypeError" in row.problem.detail, row
    assert any("Traceback" in line and "TypeError" in line for line in said), said


def test_a_damaged_checks_log_never_changes_a_verdict(tmp_path, no_video, monkeypatch):
    """A checks log with a byte that is not UTF-8 raised UnicodeDecodeError while the
    earlier checks were read (and counted), which threw away an exact copy's verdict. The verdict
    stands; the Facts and the report say the earlier checks could not be read."""
    from html import escape as html_escape

    from sela_mark.checks import checks_log
    from selamark_app import report
    from selamark_app.answer import earlier_text
    from selamark_app.engine import entry_from_manifest

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    checks_log(m).write_bytes(b'{"verdict": "match"}\n\xff\xfe a damaged line\n')
    o = run(tmp_path, tmp_path / "copies" / "jobA_r001_NameOne.mp4", [m])
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name One",), o.answer
    assert o.trace.checks_recorded == 3, "the check is recorded and counted"
    assert earlier_text(o.trace) == "Earlier checks of this file could not be read: the job's log is damaged."
    html = report.report_html(
        report.Report(o, entry_from_manifest(m, None), facts_of(tmp_path / "found.mp4"))
    )
    assert html_escape(earlier_text(o.trace)) in html

    films_all_same(monkeypatch)
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "match"}))
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [m])
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name One",), o.answer
    assert "could not be read" in earlier_text(o.trace)


def test_a_job_that_lined_up_with_our_film_but_was_never_read_is_never_not_our_film():
    """Decide()'s last fallback answered Not our film whenever no mark was read, even
    for a job whose film lined up (same film, or could not tell) and whose mark was never read.
    That job was not checked: Search incomplete, unless every job compared was another film."""
    from selamark_app.answer import words
    from selamark_app.model import Film, SearchOutcome, Tried
    from selamark_app.search import decide

    same = Tried(Path("a.manifest.json"), "jobA", Film.SAME, 20.0)
    unknown = Tried(Path("u.manifest.json"), "jobU", Film.UNKNOWN, 12.0)
    other = Tried(Path("x.manifest.json"), "jobX", Film.OTHER)
    for rows in ((same,), (same, other), (other, same), (unknown, other), (other, unknown)):
        assert decide(rows) == (Answer.INCOMPLETE, None), rows
    assert decide((other,)) == (Answer.OTHER_FILM, None), "every job compared was another film"
    w = words(SearchOutcome(Answer.INCOMPLETE, (other, same), 0, 1e-6), None)
    assert "jobA (same film, not read)" in w.line and "0 jobs" not in w.line, w.line


def test_a_match_says_the_error_chance_is_shared_over_the_jobs_it_could_be(tmp_path, no_video, monkeypatch):
    """A match stops at the first job that names someone, yet the card, the
    Facts and the report said the error chance was "shared over the 2 jobs read" while one of them
    was never read. It is shared over the jobs planned: the jobs the file could be."""
    from selamark_app import report
    from selamark_app.answer import shared_text, words
    from selamark_app.engine import entry_from_manifest

    src = write(tmp_path / "Film.mp4", b"source")
    a = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    b = job(tmp_path, "jobB", src, {"Name Two": b"2" * 64})
    films_all_same(monkeypatch)
    monkeypatch.setattr(S, "detect", stand_in_detect({a: "match", b: "match"}))
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [a, b])
    assert o.answer is Answer.MATCH and o.manifest == a and o.tests == 2
    assert searched(o) == {"jobA": "hidden mark names someone", "jobB": "same film, not read"}
    w = words(o, entry_from_manifest(a, None))
    html = report.report_html(
        report.Report(o, entry_from_manifest(a, None), facts_of(tmp_path / "found.mp4"))
    )
    for said in (w.how, shared_text(o.tests), html):
        assert "jobs read" not in said and "job read" not in said, said
    assert "The error chance is shared over the 2 jobs it could be." in w.how, w.how
    assert shared_text(o.tests) == ", shared over the 2 jobs it could be"
    assert shared_text(o.tests) in html


def test_an_incomplete_search_leads_with_what_the_jobs_it_checked_found(tmp_path):
    """Search incomplete said "Not found in the 1 job it could check" when that job
    was our film with too little mark left, or our film with no mark; and Needs the original for an
    unrelated job whose drive is unplugged hid that another job's picture matched. The card now
    leads with what the checked jobs found, then names the job that could not be checked. The
    answer (the order of precedence) does not change."""
    from selamark_app.answer import words
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Film, Problem, ProblemKind, SearchOutcome, Tried, Verdict
    from selamark_app.search import decide

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    key = Tried(Path("b.manifest.json"), "jobB", problem=Problem(ProblemKind.MISSING_KEY, "Its key file ..."))
    for found, said in (
        (Verdict.NOT_ENOUGH, "too little mark left"),
        (Verdict.NOT_FOUND, "same film, no mark"),
    ):
        ours = Tried(m, "jobA", Film.SAME, 20.0, found)
        assert decide((ours, key)) == (Answer.INCOMPLETE, None), "precedence stays"
        w = words(SearchOutcome(Answer.INCOMPLETE, (ours, key), 1, 1e-6), None)
        assert "Not found" not in w.headline + w.line, (w.headline, w.line)
        assert w.line.startswith(f"In the 1 job it could check: jobA ({said})."), w.line
        assert "jobB (key file not found)" in w.line and w.line.index("jobA") < w.line.index("jobB"), w.line

    gone = Tried(
        Path("g.manifest.json"),
        "jobG",
        Film.NO_ORIGINAL,
        problem=Problem(
            ProblemKind.MISSING_ORIGINAL,
            "The original video is not at g.mp4. Relink it to trace against this job.",
        ),
    )
    ours = Tried(m, "jobA", Film.SAME, 20.0, Verdict.NOT_FOUND)
    assert decide((ours, gone)) == (Answer.NEEDS_ORIGINAL, gone), "precedence stays"
    w = words(SearchOutcome(Answer.NEEDS_ORIGINAL, (ours, gone), 1, 1e-6, gone.manifest), None)
    assert w.headline == "Needs the original film"
    assert w.line.startswith(
        "In the 1 job it could check: jobA (same film, no mark). Job jobG could not be "
        "checked. The original video is not at g.mp4."
    ), w.line
    blocked = Tried(m, "jobA", Film.SAME, 20.0, problem=gone.problem)
    w = words(SearchOutcome(Answer.NEEDS_ORIGINAL, (blocked,), 0, 1e-6, m), entry_from_manifest(m, None))
    assert w.line.startswith("The picture matches the film of job jobA"), (
        "the job that needs it matched: as before"
    )


def test_earlier_checks_read_as_plain_counts_and_the_odds_never_read_one_in_one():
    """One earlier check with this one not recorded read "checked 1 times",
    and did not say this check went unrecorded; a bound just past 10^-0.3 showed "1 in 1"."""
    from selamark_app.answer import earlier_text
    from selamark_app.model import TraceOutcome, Verdict, odds_text

    one = {"date": "2026-12-04T10:00:00+04:00", "epsilon": 1e-6, "verdict": "mark not found"}
    t = TraceOutcome(Verdict.NOT_FOUND, (), (), 1.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 0, None, (one,))
    said = earlier_text(t)
    assert "1 times" not in said, said
    assert said.startswith("This check could not be recorded; this file was checked once here before: "), said
    t2 = TraceOutcome(Verdict.NOT_FOUND, (), (), 1.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 0, None, (one, one))
    assert earlier_text(t2).startswith(
        "This check could not be recorded; this file was checked 2 times here before: "
    ), earlier_text(t2)
    t3 = TraceOutcome(Verdict.NOT_FOUND, (), (), 1.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 5, None, (one,))
    assert earlier_text(t3).startswith("This file was checked 2 times here; earlier: "), earlier_text(t3)
    import math

    for bound in (-0.3001, -0.301, -math.log10(2)):
        assert odds_text(bound) == "–", (bound, odds_text(bound))
    assert odds_text(-0.302) == "1 in 2"


def test_an_excerpt_of_a_repeating_source_has_its_mark_read(tmp_path, no_video, monkeypatch):
    """The search ruled the excerpt another film. Its film is now "could not tell"
    and its mark is read; unrelated random activity is still another film."""
    import numpy as np

    from sela_mark import film
    from selamark_app.model import Film

    def track(n, seed):
        rng = np.random.default_rng(seed)
        return np.stack([np.abs(rng.normal(3, 2, n)), rng.normal(0, 1, n)])

    part = track(360, 11)
    src_t = np.concatenate([track(600, 12), part, track(600, 13), part, track(600, 14)], axis=1)
    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: src_t)
    seen = {"t": part.copy()}
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (seen["t"],)))
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "match"}))
    o = run(tmp_path, write(tmp_path / "found.mp4", b"x" * 64), [m])
    assert [x.film for x in o.tried] == [Film.UNKNOWN] and o.answer is Answer.MATCH, (o.answer, o.tried)
    seen["t"] = track(360, 99)
    o = run(tmp_path, write(tmp_path / "other.mp4", b"y" * 64), [m])
    assert [x.film for x in o.tried] == [Film.OTHER] and o.answer is Answer.OTHER_FILM, (o.answer, o.tried)


# ---- a job that cannot be checked says why, in its own words ----


def lacking_all_but_fps(monkeypatch):
    """The ffmpeg in use has only the fps filter; the real check runs against that list."""
    from sela_mark import video

    monkeypatch.setattr(video, "available_filters", lambda: frozenset({"fps"}))
    monkeypatch.setattr(S, "check_filters", video.check_filters)


def with_chain(manifest: Path, chain: str) -> Path:
    import json

    raw = json.loads(manifest.read_text(encoding="utf-8"))
    raw["chain"] = chain
    manifest.write_text(json.dumps(raw), encoding="utf-8")
    return manifest


def test_a_job_whose_chain_names_a_filter_this_ffmpeg_lacks_says_which_and_never_says_relink(
    tmp_path, no_video, monkeypatch
):
    """The film step ran the job's chain with no check: ffmpeg failed, the search blamed the original
    ("can't be read as this job's film. Relink it"), and the answer was "Needs the original film".
    The filter is now checked first and named; the other job of the film is still read."""
    import numpy as np

    from sela_mark import film
    from sela_mark.errors import UnreadableVideo
    from selamark_app.answer import words
    from selamark_app.model import Film, original_gap

    src = write(tmp_path / "Film.mp4", b"source")
    bad = with_chain(job(tmp_path, "jobOld", src, {"Name Five": b"5" * 64}), "fps=24/1,zscale=t=linear")
    good = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))

    def track(path, chain, tick, **kw):  # as ffmpeg does with a filter it lacks
        if "zscale" in chain:
            raise UnreadableVideo(path, "No such filter: 'zscale'")
        return t

    lacking_all_but_fps(monkeypatch)
    monkeypatch.setattr(S, "activity_track", track)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", stand_in_detect({good: "match"}))
    found = write(tmp_path / "found.mp4", b"x" * 64)

    o = run(tmp_path, found, [bad, good])
    assert o.answer is Answer.MATCH and o.manifest == good and o.trace.accused == ("Name One",)
    old = next(x for x in o.tried if x.job == "jobOld")
    assert "zscale" in old.problem.message and "Relink" not in old.problem.message, old.problem.message
    assert old.film is not Film.NO_ORIGINAL and not original_gap(old), "no original would fill this gap"

    o = run(tmp_path, found, [bad])
    assert o.answer is Answer.INCOMPLETE, o.answer
    w = words(o, None)
    said = " ".join((w.headline, w.line, w.sure, w.how))
    assert "zscale" in said and "Relink" not in said and "original" not in w.headline.lower(), said
    assert "plug in their drive" not in said, "no drive brings a filter back"


def test_a_filter_this_ffmpeg_lacks_is_named_when_the_jobs_film_was_read_before(
    tmp_path, no_video, monkeypatch
):
    """A job traced earlier, with an ffmpeg that had the filter, has its film's track kept. The kept
    track let the job past the filter check: its original was read whole for the mark step, the job
    counted among those the error chance is split over, and with its original gone it said Relink."""
    import numpy as np

    from sela_mark import film
    from selamark_app.answer import words
    from selamark_app.model import original_gap

    src = write(tmp_path / "Film.mp4", b"source")
    bad = with_chain(job(tmp_path, "jobOld", src, {"Name Five": b"5" * 64}), "fps=24/1,zscale=t=linear")
    good = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    made, read = [], []

    def track(path, chain, tick, **kw):
        made.append(chain)
        return t

    def detect(manifest, *a, **kw):
        read.append(Path(manifest))
        return stand_in_detect({good: "match", bad: "mark not found"})(manifest, *a, **kw)

    monkeypatch.setattr(S, "activity_track", track)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", detect)
    found = write(tmp_path / "found.mp4", b"x" * 64)
    run(tmp_path, found, [bad])  # with an ffmpeg that has the filter: its track is kept
    assert made == ["fps=24/1,zscale=t=linear"] and read == [bad]

    lacking_all_but_fps(monkeypatch)
    made.clear(), read.clear()
    o = run(tmp_path, found, [bad, good])
    old = next(x for x in o.tried if x.job == "jobOld")
    assert "zscale" in old.problem.message and not original_gap(old), old
    assert read == [good] and o.tests == 1, (
        "the job is not read, and is no test the error chance is split over"
    )
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name One",)

    src.unlink()  # its original gone too: still the filter, never Relink
    o = run(tmp_path, found, [bad])
    old = o.tried[0]
    assert "zscale" in old.problem.message and not original_gap(old), old
    w = words(o, None)
    assert o.answer is Answer.INCOMPLETE and "Relink" not in " ".join((w.headline, w.line, w.sure, w.how))


def test_each_job_that_could_not_be_checked_is_told_its_own_way_back(tmp_path, no_video, monkeypatch):
    """A damaged key file was answered with "plug in their drive"; and once one job had a sentence
    of its own, a job whose key file is on an unplugged drive was told nothing."""
    from selamark_app.answer import words

    src = write(tmp_path / "Film.mp4", b"source")
    damaged = write(tmp_path / "keys" / "jobBad.manifest.json", b"{ this is not json")
    found = write(tmp_path / "found.mp4", b"x" * 64)

    o = run(tmp_path, found, [damaged])
    assert o.answer is Answer.INCOMPLETE
    how = words(o, None).how
    assert "damaged" in how and "backup" in how and "plug in their drive" not in how, how

    away = tmp_path / "unplugged" / "jobAway.manifest.json"
    o = run(tmp_path, found, [damaged, away])
    how = words(o, None).how
    assert "backup" in how and "plug in their drive" in how, how

    more = [write(tmp_path / "keys" / f"job{i}.manifest.json", b"[]") for i in range(3)]
    o = run(tmp_path, found, more)
    how = words(o, None).how
    assert how.count("damaged") == 2 and "And 1 more." in how, how

    denied = write(tmp_path / "keys" / "jobDenied.manifest.json", b"{}")
    load = Manifest.load

    def no_reading(path):  # a key file this user may not read
        if Path(path) == denied:
            raise PermissionError(13, "Permission denied", str(path))
        return load(path)

    monkeypatch.setattr(Manifest, "load", staticmethod(no_reading))
    how = words(run(tmp_path, found, [denied]), None).how
    assert "could not be opened" in how and "Permission denied" in how and "write" not in how, how


def test_a_failure_is_the_originals_by_the_file_it_carries_never_by_its_message(tmp_path):
    """A failure whose message merely held the original's path was taken for the original's."""
    from types import SimpleNamespace

    from sela_mark.errors import FilterUnavailable, NoFfmpeg, UnreadableVideo
    from selamark_app.model import ProblemKind

    original = tmp_path / "Film.mp4"
    j = SimpleNamespace(original=original)
    elsewhere = S._read_problem(j, RuntimeError(f"worker 3 stopped while {original} was open"))
    assert elsewhere.kind is ProblemKind.GENERAL and "Relink" not in elsewhere.message, elsewhere
    ours = S._read_problem(j, UnreadableVideo(original, "moov atom not found"))
    assert ours.kind is ProblemKind.BAD_ORIGINAL and ours.path == original and "Relink" in ours.message
    suspect = S._read_problem(j, UnreadableVideo(tmp_path / "found.mp4", "moov atom not found"))
    assert suspect.kind is not ProblemKind.BAD_ORIGINAL and "found.mp4" in suspect.message, suspect
    for e in (FilterUnavailable(["zscale"]), NoFfmpeg("ffmpeg and ffprobe not found")):
        p = S._original_problem(j, e)
        assert p.kind is not ProblemKind.BAD_ORIGINAL and "Relink" not in p.message, (
            type(e).__name__,
            p.message,
        )
    assert S._original_problem(j, OSError("read error")).kind is ProblemKind.BAD_ORIGINAL, (
        "an unnamed read failure"
    )


def test_a_key_file_that_is_not_one_is_named_damaged_whatever_is_wrong_with_it(tmp_path, no_video):
    """Not JSON, not text, a missing field or one too many: each was a different built-in error
    (two of them outside ValueError), and the app said "Something went wrong"."""
    import json

    from sela_mark.errors import DamagedKeyFile
    from selamark_app.engine import explain

    src = write(tmp_path / "Film.mp4", b"source")
    good = job(tmp_path, "jobA", src, {"Name One": b"1" * 64})
    raw = json.loads(good.read_text(encoding="utf-8"))
    cases = {
        "not json": b"{ this is not json",
        "not text": b"\xff\xfe\x00key",
        "a list": b"[]",
        "no scheme name": json.dumps({**raw, "scheme": None}).encode(),
        "a scheme that is no name": json.dumps({**raw, "scheme": []}).encode(),
        "an empty scheme": json.dumps({**raw, "scheme": ""}).encode(),
        "no recipients": json.dumps({k: v for k, v in raw.items() if k != "recipients"}).encode(),
        "a field too many": json.dumps({**raw, "colour": "red"}).encode(),
    }
    for what, data in cases.items():
        bad = write(tmp_path / "keys" / "jobBad.manifest.json", data)
        with pytest.raises(DamagedKeyFile, match="damaged") as e:
            Manifest.load(bad)
        assert isinstance(e.value, ValueError) and e.value.path == bad, what
        p = explain(e.value)
        assert p.message.startswith("This job's key file is damaged") and "backup" in p.message, (
            what,
            p.message,
        )
        o = run(tmp_path, tmp_path / "copies" / "jobA_r001_NameOne.mp4", [bad, good])
        assert o.answer is Answer.EXACT and searched(o)["jobBad"] == "could not read its key file", what


def test_the_finished_bar_is_green_only_when_a_person_is_named(window, tmp_path):
    """Any finished trace turned the bar green, "not our film" and "nobody named" too. The Style
    rule keeps green for a positive trace: the bar says so only when the answer names someone."""
    from pathlib import Path

    from selamark_app.model import Film, Phase, Run, SearchOutcome, Tried, Verdict

    t = window().trace
    m = Path("j.manifest.json")
    rows = {
        Answer.MATCH: Tried(m, "j", Film.SAME, 20.0, Verdict.MATCH),
        Answer.EXACT: Tried(m, "j", verdict=Verdict.EXACT),
        Answer.NOT_OURS: Tried(m, "j", Film.SAME, 20.0, Verdict.NOT_FOUND),
        Answer.OTHER_FILM: Tried(m, "j", Film.OTHER),
        Answer.MIXED: Tried(m, "j", Film.SAME, 20.0, Verdict.NO_MATCH),
        Answer.INCOMPLETE: Tried(m, "j", Film.UNKNOWN),
    }
    for answer, row in rows.items():
        t.driver.run = Run(Phase.DONE, outcome=SearchOutcome(answer, (row,), 1, 1e-6))
        t._show_state()
        assert t.bar.stage.text() == "Trace finished"
        green = t.bar.bar.property("state") == "done"
        assert green == (answer in (Answer.MATCH, Answer.EXACT)), f"{answer.value}: green {green}"


def test_a_cache_that_cannot_be_written_never_stops_a_search(tmp_path, no_video, monkeypatch):
    """The search keeps hashes and film tracks in its cache folder. When that could not be written
    (a full drive, a file in its place), an exact copy was never named: the search stopped with
    FileExistsError; and a job's original was blamed for it ("relink it"). The cache is a help: a
    write that fails is said in the log and the search goes on."""
    import numpy as np

    from sela_mark import film

    src = write(tmp_path / "Film.mp4", b"source")
    m = job(tmp_path, "jobA", src, {"Name One": b"1" * 64, "Name Two": b"2" * 64})
    blocked = write(tmp_path / "cache_is_a_file", b"x")
    said: list[str] = []
    copy = tmp_path / "copies" / "jobA_r002_NameTwo.mp4"
    o = S.search(SearchRequest(copy, (S.Job(m),), blocked), log=said.append)
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name Two",), o.answer
    assert any("cache" in line for line in said), said

    t = np.abs(np.random.default_rng(1).normal(3, 2, (2, 240)))
    monkeypatch.setattr(S, "activity_track", lambda *a, **k: t)
    monkeypatch.setattr(film, "look", lambda path, fps, duration, tick: film.Look(fps, (0.0,), (t,)))
    monkeypatch.setattr(film, "same_picture", lambda *a, **k: True)
    monkeypatch.setattr(S, "detect", stand_in_detect({m: "match"}, "Name Two"))
    o = S.search(SearchRequest(write(tmp_path / "found.mp4", b"x" * 64), (S.Job(m),), blocked))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",), (o.answer, o.tried)
