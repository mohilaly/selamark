"""A user's case (4 Dec): a file dropped on Trace while another job was chosen came back "mark not
found". A trace now needs only the file: it searches every job this computer knows, fastest test
first, and names the right person from the right job."""

import json
import subprocess
from pathlib import Path

import pytest
from conftest import FFMPEG, make_clip, reencode

from sela_mark.checks import checks_log
from sela_mark.embed import Settings, embed
from selamark_app.model import Answer, Film, SearchRequest, Verdict
from selamark_app.search import TRACKS, Job, known_jobs, search
from selamark_app.store import fixed_key


@pytest.fixture(scope="module")
def two_jobs(tmp_path_factory):
    """Two jobs made from the same film, as a user made two jobs of one film on 3 and 4 Dec."""
    d = tmp_path_factory.mktemp("search")
    src = make_clip(d / "Film.mp4")
    keys = d / "keys"
    a = embed(src, d / "copies", ["Name One", "Name Two"], "jobA", Settings(), keys, key=fixed_key("jobA"))
    b = embed(src, d / "copies", ["Name Three", "Name Four"], "jobB", Settings(), keys, key=fixed_key("jobB"))
    return d, src, a, b


def run(d: Path, suspect: Path, jobs, **kw):
    return search(SearchRequest(suspect, tuple(jobs), d / "cache", **kw))


def jobs_of(*manifests):
    return [Job(m) for m in manifests]


def test_an_issued_copy_of_the_other_job_is_named_with_nothing_chosen(two_jobs):
    d, src, a, b = two_jobs
    copy = d / "copies" / "jobB_r002_NameFour.mp4"
    o = run(d, copy, jobs_of(a, b))
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name Four",)
    assert o.manifest == b and o.tests == 0, "a byte-for-byte copy is found by its hash: no mark is read"
    assert [(t.job, t.verdict) for t in o.tried] == [("jobB", Verdict.EXACT), ("jobA", None)], (
        "every job's copies were compared by hash"
    )
    assert json.loads(checks_log(b).read_text(encoding="utf-8").splitlines()[-1])["verdict"] == "exact copy"


def test_a_reencoded_copy_is_named_by_its_mark_after_searching_both_jobs(two_jobs, tmp_path):
    d, src, a, b = two_jobs
    leak = reencode(
        d / "copies" / "jobB_r001_NameThree.mp4", tmp_path / "found.mp4", "-ss", "1", "-vf", "scale=480:-2"
    )
    o = run(d, leak, jobs_of(a, b))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Three",) and o.manifest == b
    assert o.tests == 2, "both jobs are the same film, so the error chance is split over both"
    assert {t.job: t.film for t in o.tried} == {"jobA": Film.SAME, "jobB": Film.SAME}
    assert o.trace.tests == 2
    record = json.loads(checks_log(b).read_text(encoding="utf-8").splitlines()[-1])
    assert record["tests"] == 2 and record["accused"] == ["Name Three"]


def test_the_name_in_the_file_name_is_tried_first(two_jobs, tmp_path):
    d, src, a, b = two_jobs
    leak = reencode(
        d / "copies" / "jobB_r001_NameThree.mp4",
        tmp_path / "jobB_r001_NameThree_web.mp4",
        "-vf",
        "scale=480:-2",
    )
    o = run(d, leak, jobs_of(a, b))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Three",)
    assert [t.job for t in o.tried if t.verdict is not None] == ["jobB"], (
        "stops at the job that names someone"
    )
    assert o.tests == 2, "but the bar was set for both jobs it planned to read"


def test_an_unmarked_reencode_of_our_film_is_ours_but_no_copy(two_jobs, tmp_path):
    d, src, a, b = two_jobs
    plain = reencode(src, tmp_path / "plain.mp4", "-vf", "scale=480:-2")
    o = run(d, plain, jobs_of(a, b))
    assert o.answer is Answer.NOT_OURS and o.trace.accused == ()
    assert [t.verdict for t in o.tried] == [Verdict.NOT_FOUND, Verdict.NOT_FOUND]


def test_the_untouched_source_is_recognised_at_once(two_jobs):
    d, src, a, b = two_jobs
    o = run(d, src, jobs_of(a, b))
    assert o.answer is Answer.NOT_OURS and o.source_file and o.tests == 0 and o.trace is None


def test_another_film_is_not_ours(two_jobs, tmp_path):
    d, src, a, b = two_jobs
    other = tmp_path / "other.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "mandelbrot=s=640x360:r=24",
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            str(other),
        ],
        check=True,
    )
    o = run(d, other, jobs_of(a, b))
    assert o.answer is Answer.OTHER_FILM and o.trace is None and o.tests == 0
    assert {t.film for t in o.tried} == {Film.OTHER}


def test_jobs_come_from_the_library_and_the_keys_folder(two_jobs):
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Library

    d, src, a, b = two_jobs
    lib = Library((entry_from_manifest(a, d / "copies"),))
    got = known_jobs(lib, d / "keys")
    assert [j.manifest for j in got] == [a, b.resolve()]


def test_no_jobs(two_jobs):
    d, src, a, b = two_jobs
    o = run(d, src, [])
    assert o.answer is Answer.NO_JOBS


def test_kept_hashes_and_tracks_change_no_verdict(two_jobs, tmp_path):
    """The search's kept hashes and tracks are exactly what detect would compute itself."""
    from sela_mark.detect import detect
    from selamark_app.search import DiskMemo

    d, src, a, b = two_jobs
    leak = reencode(d / "copies" / "jobA_r002_NameTwo.mp4", tmp_path / "leak.mp4", "-vf", "scale=480:-2")
    plain = detect(a, leak, log=lambda *_: None)
    memo = DiskMemo(tmp_path / "cache")
    first = detect(a, leak, log=lambda *_: None, memo=memo)
    kept = detect(a, leak, log=lambda *_: None, memo=memo)
    assert len(list((tmp_path / "cache" / TRACKS).iterdir())) == 2, "the original's track and the suspect's"
    for res in (first, kept):
        assert (res.verdict, res.accused, res.rows, res.presence) == (
            plain.verdict,
            plain.accused,
            plain.rows,
            plain.presence,
        )


@pytest.mark.parametrize("answer", list(Answer))
def test_every_answer_reads_as_plain_words(two_jobs, answer):
    """Each answer has a headline, a line, how sure and how found, with no placeholder left in."""
    from selamark_app.answer import tried_text, words
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Problem, ProblemKind, ScoreRow, SearchOutcome, TraceOutcome, Tried

    d, src, a, b = two_jobs
    named = answer in (Answer.EXACT, Answer.MATCH)
    trace = TraceOutcome(
        Verdict.EXACT if answer is Answer.EXACT else Verdict.MATCH,
        ("Name One",) if named else (),
        (ScoreRow("r001", "Name One", 9.0, 0.9, -11.2, named, answer is Answer.EXACT),),
        9.0,
        10,
        12,
        288,
        1.0,
        1e-6,
        2,
        {},
        1,
    )
    gone = Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at x.mp4. Relink it.")
    tried = (
        Tried(a, "jobA", Film.SAME, 12.0, None, gone if answer is Answer.NEEDS_ORIGINAL else None),
        Tried(b, "jobB", Film.OTHER),
    )
    o = SearchOutcome(answer, tried, 2, 1e-6, a, trace if named else None)
    w = words(o, entry_from_manifest(a, None), ("jobA_r001_NameOne.mp4",))
    for text in (w.headline, w.line, w.how):
        assert text and "None" not in text and "{" not in text, (answer, text)
    if answer is Answer.MATCH:
        assert (
            w.sure == "Someone who never had this copy would score this high at most 1 in 79 billion times."
        ), "10^-11.2 for 1 recipient, times the 2 jobs it could be"
    assert all(tried_text(t) for t in tried)


def test_a_job_made_with_a_filter_this_ffmpeg_lacks_names_the_filter_and_the_other_job_still_answers(
    two_jobs, tmp_path, monkeypatch
):
    """A job whose key file keeps a chain with a filter the ffmpeg in use lacks came back "Needs the
    original film: can't be read as this job's film. Relink it". With real films and the real ffmpeg:
    the filter is named, nobody is told to relink, and the other job of the film still names its person."""
    from sela_mark import video
    from selamark_app.answer import words

    d, src, a, b = two_jobs
    have = video.available_filters() - {"zscale"}  # an allowed filter this ffmpeg lacks
    monkeypatch.setattr(video, "available_filters", lambda: have)
    old = tmp_path / "keys" / "jobA.manifest.json"
    old.parent.mkdir()
    raw = json.loads(a.read_text(encoding="utf-8"))
    raw["chain"] += ",zscale=t=linear"
    old.write_text(json.dumps(raw), encoding="utf-8")
    leak = reencode(d / "copies" / "jobB_r001_NameThree.mp4", tmp_path / "found.mp4", "-vf", "scale=480:-2")

    o = run(tmp_path, leak, jobs_of(old, b))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Three",) and o.manifest == b
    stuck = next(t for t in o.tried if t.manifest == old)
    assert "zscale" in stuck.problem.message and "Relink" not in stuck.problem.message, stuck.problem.message

    o = run(tmp_path, leak, jobs_of(old))
    w = words(o, None)
    said = " ".join((w.headline, w.line, w.sure, w.how))
    assert o.answer is Answer.INCOMPLETE and "zscale" in said and "Relink" not in said, (o.answer, said)


def test_a_film_that_repeats_itself_is_read_not_ruled_out(tmp_path):
    """The 2 GB timing run (4 Dec): a re-encode of a copy of a moving test pattern came back "not
    our film". The pattern repeats every few seconds, so its activity lines up with no single
    moment, not even with itself, and not lining up with a job's film says nothing: that job's
    mark is read, and names the person."""
    src = tmp_path / "Pattern.mp4"
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=24:d=60",
            "-vf",
            "noise=alls=4:allf=t",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    job = embed(
        src,
        tmp_path / "copies",
        ["Name One", "Name Two"],
        "pattern",
        Settings(),
        tmp_path / "keys",
        key=fixed_key("pattern"),
    )
    leak = reencode(tmp_path / "copies" / "pattern_r002_NameTwo.mp4", tmp_path / "found.mp4")
    o = run(tmp_path, leak, jobs_of(job))
    assert [(t.job, t.film) for t in o.tried] == [("pattern", Film.UNKNOWN)], "could not tell, so it was read"
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",)


def test_a_film_made_into_two_jobs_is_named_with_both(two_jobs):
    """A clip of a film made into two jobs is not taken for a copy of the one job named first."""
    from selamark_app.answer import words
    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import SearchOutcome, Tried

    d, src, a, b = two_jobs
    tried = (
        Tried(a, "jobA", Film.SAME, verdict=Verdict.NOT_ENOUGH),
        Tried(b, "jobB", Film.SAME, verdict=Verdict.NOT_ENOUGH),
    )
    line = words(SearchOutcome(Answer.DAMAGED, tried, 2, 1e-6, a), entry_from_manifest(a, None)).line
    assert line.startswith("The picture matches Film.mp4, the film of jobs jobA and jobB, but too little"), (
        line
    )


def test_a_new_jobs_film_track_is_kept_while_its_copies_render(tmp_path):
    """The render keeps the source's track (made beside it, with a capped decoder) and hash, so the
    job's first search does not read the whole film again; it is the track a search would make."""
    import numpy as np

    from sela_mark.detect import activity_track
    from sela_mark.embed import Manifest
    from selamark_app import runner
    from selamark_app.model import Finished, MarkJob
    from selamark_app.search import DiskMemo

    class Q(list):
        put = list.append

    src = make_clip(tmp_path / "Film.mp4")
    q = Q()
    runner.run_render(
        MarkJob(
            src, "kept", ("Name One",), tmp_path / "copies", tmp_path / "keys", cache_dir=tmp_path / "cache"
        ),
        q,
        None,
    )
    assert isinstance(q[-1], Finished), q[-1]
    m = Manifest.load(q[-1].outcome.manifest)
    memo = DiskMemo(tmp_path / "cache")
    kept = memo.known_track(m.source_sha256, m.chain)
    assert kept is not None and np.array_equal(kept, activity_track(src, m.chain, lambda n: None))
    assert memo.known_sha256(src) == m.source_sha256


KEY = bytes(range(32))  # a fixed key: a MATCH here never rests on a lucky random key


@pytest.fixture(scope="module")
def keyed(tmp_path_factory):
    """One job made with a fixed key, and a re-encode of Name Two's copy."""
    d = tmp_path_factory.mktemp("keyed")
    src = make_clip(d / "Film.mp4")
    m = embed(src, d / "copies", ["Name One", "Name Two"], "jobK", Settings(), d / "keys", key=KEY)
    leak = reencode(d / "copies" / "jobK_r002_NameTwo.mp4", d / "leak.mp4", "-vf", "scale=480:-2")
    return d, src, m, leak


def job_from(manifest: Path, keys: Path, name: str, **changes) -> Path:
    """Another job's key file, as `manifest` but with these fields changed."""
    from sela_mark.embed import Manifest

    m = Manifest.load(manifest)
    for k, v in dict(job=name, **changes).items():
        setattr(m, k, v)
    keys.mkdir(parents=True, exist_ok=True)
    m.save(keys / f"{name}.manifest.json")
    return keys / f"{name}.manifest.json"


def test_one_broken_job_never_stops_the_search(keyed, tmp_path):
    """A job whose original could not be read stopped the whole search with an error."""
    from sela_mark.embed import sha256
    from selamark_app.answer import tried_text

    d, src, m, leak = keyed
    text = tmp_path / "notes.txt"
    text.write_text("not a film", encoding="utf-8")
    broken = job_from(m, tmp_path / "keys", "broken", source=str(text), source_sha256=sha256(text))
    o = run(tmp_path, leak, jobs_of(broken, m))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",) and o.manifest == m
    row = next(t for t in o.tried if t.job == "broken")
    assert row.problem is not None and tried_text(row) == "original can't be read", row
    assert o.tests == 1, "only the job it could read was planned"


def test_a_picture_check_that_fails_never_rules_out_a_film_whose_motion_lines_up(
    keyed, tmp_path, monkeypatch
):
    """The motion lined up but the picture check failed, and that alone said "not our film".
    Only motion that does not line up says another film; failed pictures say "could not tell"."""
    from sela_mark import film

    d, src, m, leak = keyed
    monkeypatch.setattr(film, "same_picture", lambda *a, **kw: False)
    o = run(tmp_path, leak, jobs_of(m))
    assert [t.film for t in o.tried] == [Film.UNKNOWN]
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",)


def test_a_leak_with_a_black_stretch_at_its_middle_is_still_our_film(tmp_path):
    """A dark fade at the middle of a real leak made it "Not our film"."""
    src = tmp_path / "Fade.mp4"
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360:r=24:d=20",
            "-vf",
            "drawbox=enable='between(t,8.5,11.5)':color=black:t=fill",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    m = embed(
        src, tmp_path / "copies", ["Name One", "Name Two"], "fade", Settings(), tmp_path / "keys", key=KEY
    )
    leak = reencode(
        tmp_path / "copies" / "fade_r001_NameOne.mp4", tmp_path / "leak.mp4", "-vf", "scale=480:-2"
    )
    o = run(tmp_path, leak, jobs_of(m))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name One",), (o.answer, o.tried)


def test_a_wrong_original_never_poisons_the_kept_film(keyed, tmp_path):
    """The film track was kept under the job's own source hash but made from whatever file was
    at the original path, so one wrong original made the job "not our film" for good. A wrong
    original now needs the right one; with "use originals that differ" its track is kept under its
    own hash; and the right original, relinked, finds the person.

    The job here has no saved reference, as every job made before 0.14: one that has a reference is
    read against it when the file at its original's place is another film (test_search_reference)."""
    from selamark_app.model import ProblemKind

    d, src, made, leak = keyed
    m = job_from(made, tmp_path / "keys", "jobK", reference=None)
    other = tmp_path / "Other.mp4"
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            "mandelbrot=s=640x360:r=24",
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            str(other),
        ],
        check=True,
    )
    cache = tmp_path / "cache"
    o = search(SearchRequest(leak, (Job(m, other),), cache))
    assert o.answer is Answer.NEEDS_ORIGINAL and o.manifest == m, o.answer
    assert o.tried[0].problem.kind is ProblemKind.WRONG_ORIGINAL
    o = search(SearchRequest(leak, (Job(m, other),), cache, force=True))
    assert o.tried[0].differs, "the card can say the original used is not the job's"
    o = search(SearchRequest(leak, (Job(m, src),), cache))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",), o.answer


def test_a_copy_that_became_another_jobs_source_is_still_named(keyed, tmp_path):
    """A re-encode of job K's copy, later used as the source of job B, traced as the
    source file ("it carries no one's mark") and the search stopped there. Being B's source is a
    fact about job B; job K is still searched and names whose copy it is."""
    import shutil

    from selamark_app.answer import tried_text

    d, src, m, leak = keyed
    found = shutil.copy(leak, tmp_path / "found.mp4")
    o = run(tmp_path, found, jobs_of(m))
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",), "before it is anyone's source"
    b = embed(
        found,
        tmp_path / "copies",
        ["Name Five"],
        "jobB",
        Settings(),
        tmp_path / "keys",
        key=bytes(range(1, 33)),
    )
    for order in ((m, b), (b, m)):
        o = run(tmp_path, found, jobs_of(*order))
        assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",) and o.manifest == m, (
            order,
            o.answer,
        )
        assert {t.job: tried_text(t) for t in o.tried} == {
            "jobK": "hidden mark names someone",
            "jobB": "source file",
        }, o.tried


def test_two_jobs_of_one_film_are_lined_up_once_in_a_search(two_jobs, tmp_path, monkeypatch):
    """The film step lined the file up with the same film once per job, and detect lined up time
    once per job: on a feature that is about a minute each time (measured on an Apple silicon Mac)."""
    import sela_mark.detect as dt
    from sela_mark import film

    d, src, a, b = two_jobs
    plain = reencode(src, tmp_path / "plain2.mp4", "-vf", "scale=480:-2")
    calls = {"lined_up": 0, "align": 0, "same_picture": 0}
    for mod, name in ((film, "lined_up"), (dt, "align"), (film, "same_picture")):
        real = getattr(mod, name)

        def counted(*args, real=real, name=name, **kw):
            calls[name] += 1
            return real(*args, **kw)

        monkeypatch.setattr(mod, name, counted)
    o = run(d, plain, jobs_of(a, b))
    assert o.answer is Answer.NOT_OURS and [t.verdict for t in o.tried] == [
        Verdict.NOT_FOUND,
        Verdict.NOT_FOUND,
    ]
    assert calls["lined_up"] == 1 and calls["same_picture"] == 1, calls
    assert calls["align"] == 1, "detect lines up time for the first job only"
