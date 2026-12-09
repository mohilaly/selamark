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


def test_a_job_whose_original_was_moved_is_traced_against_its_reference(
    moved_job, away, tmp_path, monkeypatch
):
    d, src, m, leak = moved_job
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    o = run(d, leak, m, tmp_path / "cache")
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",)
    assert o.trace.used_reference and o.tried[0].reference
    w = words(o, None)
    assert "read against the job's saved reference, because its original film was not found" in w.how, w.how
    assert list((tmp_path / "temp").iterdir()) == [], "the opened reference is removed when the search ends"
    again = run(d, leak, m, tmp_path / "cache")  # its film's track was kept: the same answer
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
    assert (
        p.kind is ProblemKind.MISSING_ORIGINAL and "saved reference is not beside its key file" in p.message
    )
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
    before = run(d, leak, m, tmp_path / "kept")  # with the original at hand: its track is kept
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
