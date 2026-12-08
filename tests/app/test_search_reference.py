"""The Trace page's search when a job's original film was moved: the job's saved reference stands in for it,
the answer says so, and "Needs the original" comes back only when neither is there."""
import shutil
import tempfile

import pytest
from conftest import make_clip, reencode

from sela_mark.embed import Settings, embed
from selamark_app.answer import words
from selamark_app.model import Answer, ProblemKind, SearchRequest
from selamark_app.search import Job, search, relink_plan
from selamark_app.model import Library

pytestmark = pytest.mark.slow

KEY = bytes(range(200, 232))


@pytest.fixture(scope="module")
def moved_job(tmp_path_factory):
    d = tmp_path_factory.mktemp("refsearch")
    src = make_clip(d / "Film.mp4", seconds=20)
    m = embed(src, d / "copies", ["Name One", "Name Two"], "jobR", Settings(), d / "keys", key=KEY)
    leak = reencode(d / "copies" / "jobR_r002_NameTwo.mp4", d / "leak.mp4", "-vf", "scale=480:-2")
    return d, src, m, leak


@pytest.fixture
def away(moved_job):
    d, src, m, leak = moved_job
    shutil.move(src, d / "archived.mp4")
    yield
    shutil.move(d / "archived.mp4", src)


def run(d, suspect, m, cache):
    return search(SearchRequest(suspect, (Job(m),), cache))


def test_a_job_whose_original_was_moved_is_traced_against_its_reference(moved_job, away, tmp_path, monkeypatch):
    d, src, m, leak = moved_job
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    o = run(d, leak, m, tmp_path / "cache")
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",)
    assert o.trace.used_reference and o.tried[0].reference
    w = words(o, None)
    assert ("read against the job's saved reference, because its original film was not found" in w.how), w.how
    assert list((tmp_path / "temp").iterdir()) == [], "the opened reference is removed when the search ends"
    again = run(d, leak, m, tmp_path / "cache")          # its film's track was kept: the same answer
    assert again.answer is Answer.MATCH and again.trace.accused == ("Name Two",)


def test_with_the_reference_gone_too_it_needs_the_original_as_before(moved_job, away, tmp_path):
    d, src, m, leak = moved_job
    sealed = m.parent / "jobR.reference"
    shutil.move(sealed, tmp_path / "ref")
    try:
        o = run(d, leak, m, tmp_path / "cache")
    finally:
        shutil.move(tmp_path / "ref", sealed)
    assert o.answer is Answer.NEEDS_ORIGINAL and o.trace is None
    p = o.tried[0].problem
    assert p.kind is ProblemKind.MISSING_ORIGINAL and "saved reference is not beside its key file" in p.message
    assert relink_plan(Library(()), (Job(m),), o.tried, m, d / "elsewhere.mp4"), "Relink Original is offered"


def test_a_damaged_reference_is_never_read_and_names_or_clears_nobody(moved_job, away, tmp_path):
    d, src, m, leak = moved_job
    sealed = m.parent / "jobR.reference"
    good = sealed.read_bytes()
    bad = bytearray(good)
    bad[len(bad) // 3] ^= 0x04
    sealed.write_bytes(bytes(bad))
    try:
        o = run(d, leak, m, tmp_path / "cache")
    finally:
        sealed.write_bytes(good)
    assert o.answer is Answer.NEEDS_ORIGINAL and o.trace is None
    p = o.tried[0].problem
    assert p.kind is ProblemKind.MISSING_ORIGINAL
    assert "saved reference can't be used" in p.message and "not read" in p.message, p.message


def test_with_the_original_at_hand_the_reference_is_not_used(moved_job, tmp_path):
    d, src, m, leak = moved_job
    o = run(d, leak, m, tmp_path / "cache")
    assert o.answer is Answer.MATCH and not o.trace.used_reference and not o.tried[0].reference
    assert "saved reference" not in words(o, None).how


@pytest.fixture
def replaced(moved_job):
    """The film exported again over the original: the same path, another file."""
    d, src, m, leak = moved_job
    shutil.move(src, d / "archived.mp4")
    reencode(d / "archived.mp4", src, "-vf", "hue=s=0.5")
    yield
    src.unlink()
    shutil.move(d / "archived.mp4", src)


def test_an_original_replaced_in_place_is_traced_against_the_reference(moved_job, tmp_path, request):
    """A file is where the original was, and it is not the film the copies were made from. The job's
    saved reference stands in for it, as for an original that is not found: "Needs the original"
    is for a job with neither. Also when the film's track was kept by an earlier search, so the
    file is first read whole when the mark is."""
    d, src, m, leak = moved_job
    before = run(d, leak, m, tmp_path / "kept")            # with the original at hand: its track is kept
    assert before.answer is Answer.MATCH and not before.trace.used_reference
    request.getfixturevalue("replaced")
    for cache in ("fresh", "kept"):
        o = run(d, leak, m, tmp_path / cache)
        assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",), (cache, o.answer, o.tried)
        assert o.trace.used_reference and o.tried[0].reference and o.tried[0].problem is None, cache
        assert "saved reference" in words(o, None).how


def test_an_original_replaced_in_place_with_no_reference_needs_the_original(moved_job, tmp_path, replaced):
    d, src, m, leak = moved_job
    sealed = m.parent / "jobR.reference"
    shutil.move(sealed, tmp_path / "ref")
    try:
        o = run(d, leak, m, tmp_path / "cache")
    finally:
        shutil.move(tmp_path / "ref", sealed)
    assert o.answer is Answer.NEEDS_ORIGINAL and o.trace is None


def test_a_replaced_original_and_a_damaged_reference_are_both_said(moved_job, tmp_path, replaced):
    """The card said the file "can't be read" (it was read, and is another file) and left out why
    the saved reference did not stand in."""
    d, src, m, leak = moved_job
    sealed = m.parent / "jobR.reference"
    good = sealed.read_bytes()
    bad = bytearray(good)
    bad[len(bad) // 3] ^= 0x04
    sealed.write_bytes(bytes(bad))
    try:
        o = run(d, leak, m, tmp_path / "cache")
    finally:
        sealed.write_bytes(good)
    assert o.answer is Answer.NEEDS_ORIGINAL and o.trace is None
    p = o.tried[0].problem
    assert p.kind is ProblemKind.WRONG_ORIGINAL, p
    assert "not the file the copies were made from" in p.message, p.message
    assert "saved reference can't be used" in p.message and "not read" in p.message, p.message


def test_an_original_that_cannot_be_decoded_is_traced_against_the_reference(moved_job, tmp_path, monkeypatch):
    """The original is the right file (its SHA-256 says so) and then cannot be read as film (a failing
    drive, a decoder that stops). The film step wrote the job off as needing its original before the
    reference could stand in."""
    from pathlib import Path

    from sela_mark.errors import UnreadableVideo
    from selamark_app import search as se
    d, src, m, leak = moved_job
    real = se.activity_track

    def track(path, *a, **k):
        if Path(path) == src:
            raise UnreadableVideo(path, "read error")
        return real(path, *a, **k)
    monkeypatch.setattr(se, "activity_track", track)
    o = run(d, leak, m, tmp_path / "cache")
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",), (o.answer, o.tried)
    assert o.trace.used_reference and o.tried[0].reference


def test_a_file_replaced_while_it_is_traced_gets_no_answer(moved_job, tmp_path, monkeypatch):
    """A new upload lands over a watched file after its SHA-256 was taken: the mark read is the new
    file's, and it was recorded against the first file's hash. Now no answer is given or recorded."""
    from sela_mark.checks import checks_log
    from sela_mark.errors import SuspectChanged
    from selamark_app import search as se
    d, src, m, leak = moved_job
    upload = tmp_path / "upload.mp4"
    shutil.copy(leak, upload)
    real = se.detect

    def detect(*a, **k):
        res = real(*a, **k)
        with open(upload, "ab") as f:
            f.write(b"the next upload, written over it")
        return res
    monkeypatch.setattr(se, "detect", detect)
    log = checks_log(m)
    before = log.read_bytes() if log.exists() else b""
    with pytest.raises(SuspectChanged):
        run(d, upload, m, tmp_path / "cache")
    assert (log.read_bytes() if log.exists() else b"") == before, "nothing is recorded against the first file's hash"
    import hashlib
    h = hashlib.sha256(leak.read_bytes()).hexdigest()
    kept = list((tmp_path / "cache" / se.TRACKS).glob(f"{h[:32]}_*.npy"))
    assert kept == [], "and no activity track is kept under that hash: it may be the other file's"


def test_a_file_replaced_by_one_that_is_not_our_film_gets_no_answer_either(moved_job, tmp_path, monkeypatch):
    """The check sat only where a mark had been read: a file replaced before that by another film (or a
    clip too short to read) got "not our film" under the first file's SHA-256."""
    from sela_mark.errors import SuspectChanged
    from selamark_app import search as se
    d, src, m, leak = moved_job
    upload = tmp_path / "upload.mp4"
    shutil.copy(leak, upload)
    real = se._films

    def films(*a, **k):
        out = real(*a, **k)
        with open(upload, "ab") as f:
            f.write(b"another file lands over it")
        return {i: se.replace(t, film=se.Film.OTHER) for i, t in out.items()}     # as if it were another film
    monkeypatch.setattr(se, "_films", films)
    with pytest.raises(SuspectChanged):
        run(d, upload, m, tmp_path / "cache")


def test_an_undecodable_original_and_a_damaged_reference_are_both_said(moved_job, tmp_path, monkeypatch):
    from pathlib import Path

    from sela_mark.errors import UnreadableVideo
    from selamark_app import search as se
    d, src, m, leak = moved_job
    real = se.activity_track

    def track(path, *a, **k):
        if Path(path) == src:
            raise UnreadableVideo(path, "read error")
        return real(path, *a, **k)
    monkeypatch.setattr(se, "activity_track", track)
    sealed = m.parent / "jobR.reference"
    good = sealed.read_bytes()
    bad = bytearray(good)
    bad[len(bad) // 3] ^= 0x04
    sealed.write_bytes(bytes(bad))
    try:
        o = run(d, leak, m, tmp_path / "cache")
    finally:
        sealed.write_bytes(good)
    assert o.answer is Answer.NEEDS_ORIGINAL and o.trace is None
    p = o.tried[0].problem
    assert p.kind is ProblemKind.BAD_ORIGINAL and "saved reference can't be used" in p.message, p
