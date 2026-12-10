"""The queue file is data from disk, which may be damaged or changed by hand: whatever JSON it
holds, reading a job from it (`job_from_raw`) never raises, and a job it gives back is one the Mark
page could have queued, read exactly as the file says it; a job the page made comes back the same.

A queue file that raised (`"crf": 1e400`, a huge number) stopped the app from opening; one whose
names were a text gave a copy to each letter; one with "NAME ONE" beside "Name One" issued two
copies to one person.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from selamark_app.model import (
    CARD_EVERY_S,
    CARD_FADE_S,
    CARD_OPACITY,
    CARD_SHOW_S,
    CARD_SIZE,
    CARD_XY,
    CRF_RANGE,
    ENCODERS,
    JOB_RE,
    OLD_TILES,
    CardLook,
    MarkJob,
    job_from_raw,
    job_to_raw,
)

# ---------- jobs the Mark page can make ----------


def cards():
    return st.builds(
        CardLook,
        st.floats(*CARD_XY),
        st.floats(*CARD_XY),
        st.booleans(),
        st.integers(*CARD_SIZE),
        st.integers(*CARD_OPACITY),
        st.booleans(),
        st.floats(*CARD_SHOW_S),
        st.floats(*CARD_EVERY_S),
        st.floats(*CARD_FADE_S),
    ).map(CardLook.valid)


def clean(s: str) -> str:
    return " ".join(s.split())


names = st.lists(
    st.text(min_size=1, max_size=12).map(clean).filter(bool),
    min_size=1,
    max_size=6,
    unique_by=str.casefold,
)
paths = st.text(min_size=1, max_size=20).filter(lambda s: "\x00" not in s).map(Path)
optional_text = st.none() | st.text(min_size=1, max_size=20)


@st.composite
def jobs(draw):
    j = MarkJob(
        source=draw(paths),
        job=draw(st.from_regex(JOB_RE, fullmatch=True).filter(lambda s: len(s) <= 30)),
        names=tuple(draw(names)),
        copies_dir=draw(paths),
        keys_dir=draw(paths),
        visible=draw(st.booleans()),
        header=draw(optional_text),
        footer=draw(optional_text),
        card=draw(cards()),
        encoder=draw(st.sampled_from(ENCODERS)),
        crf=draw(st.integers(*CRF_RANGE)),
        parallel=draw(st.integers(1, 16)),
        alpha=draw(st.floats(0.6, 2.4)),
        seg_seconds=draw(st.floats(0.5, 4.0)),
        pre_filter=draw(optional_text),
        tiles=draw(st.integers(1, 16)),
        save_reference=draw(st.booleans()),
        audio=draw(st.booleans()),
    )
    assume(all(str(p).strip() for p in (j.source, j.copies_dir, j.keys_dir)))
    assume(j.card.valid() == j.card)
    return j


@settings(max_examples=200, deadline=None)
@given(jobs())
def test_a_job_the_page_made_comes_back_the_same_from_the_queue_file(job):
    """Rule: `job_from_raw(job_to_raw(j)) == j` for every job the Mark page can make, also through
    JSON text. Harm: a queued job renders with other settings than the person chose, or is dropped."""
    raw = json.loads(json.dumps(job_to_raw(job), ensure_ascii=False))
    assert job_from_raw(raw) == job


# ---------- any JSON in its place ----------

HUGE = st.sampled_from([10**400, -(10**400), 2**63, 2**1024, 10**20])
json_scalars = (
    st.none()
    | st.booleans()
    | st.integers()
    | HUGE
    | st.floats()  # json.loads reads NaN, Infinity and 1e400 (inf) too
    | st.text(max_size=8)
)
json_values = st.recursive(
    json_scalars,
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=6), inner, max_size=4),
    max_leaves=10,
)
FIELDS = list(job_to_raw(MarkJob(Path("a"), "j", ("A",), Path("c"), Path("k"))))
CARD_FIELDS = list(job_to_raw(MarkJob(Path("a"), "j", ("A",), Path("c"), Path("k")))["card"])


def near(field: str):
    """Values a hand could leave in this field: in and just out of range, of another kind, huge."""
    numbers = st.integers(-5, 40) | st.floats(-5, 40) | HUGE | st.floats(allow_nan=True)
    if field == "names":
        name = st.sampled_from(["Name One", "NAME ONE", " Name  One ", "", " ", "Al", "ß", "SS"])
        return st.lists(name, min_size=1, max_size=3) | name | json_values
    if field == "encoder":
        return st.sampled_from([*ENCODERS, "X264", "h265", ""]) | json_values
    if field == "job":
        return st.sampled_from(["job-1", "a b", "", "../x", "ok.job"]) | json_values
    return numbers | st.booleans() | json_values


@st.composite
def edits(draw):
    """A job's raw data with some fields taken out or changed, top level or in its card."""
    raw = job_to_raw(draw(jobs()))
    raw = json.loads(json.dumps(raw))
    for _ in range(draw(st.just(1) | st.integers(1, 4))):  # often one field alone, which may pass
        if draw(st.integers(0, 3)) == 0:
            key = draw(st.sampled_from(CARD_FIELDS))
            if not isinstance(raw.get("card"), dict):
                break
            target = raw["card"]
        else:
            key, target = draw(st.sampled_from(FIELDS) | st.sampled_from(["names", "parallel", "tiles"])), raw
        if draw(st.integers(0, 4)) == 0:
            target.pop(key, None)
        else:
            target[key] = draw(near(key))
    return raw


def same(a, b) -> bool:
    """Equal as the file says it: 2 and 2.0 are one number, but True is not 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def queueable(j: MarkJob) -> bool:
    """What the Mark page can queue, said again from its ranges."""
    c = j.card

    def num(v, lo, hi, whole=False):
        return type(v) in ((int,) if whole else (float,)) and math.isfinite(v) and lo <= v <= hi

    keys = [" ".join(n.split()).casefold() for n in j.names]
    return (
        bool(j.names)
        and all(isinstance(n, str) and n == " ".join(n.split()) and n for n in j.names)
        and len(set(keys)) == len(keys)
        and j.encoder in ENCODERS
        and isinstance(j.job, str)
        and JOB_RE.fullmatch(j.job) is not None
        and num(j.crf, *CRF_RANGE, whole=True)
        and num(j.parallel, 1, 16, whole=True)
        and num(j.tiles, 1, 16, whole=True)
        and num(j.alpha, 0.6, 2.4)
        and num(j.seg_seconds, 0.5, 4.0)
        and all(isinstance(f, bool) for f in (j.visible, j.save_reference, j.audio, c.both, c.timed))
        and num(c.x, 0, 1)
        and num(c.y, 0, 1)
        and num(c.size, *CARD_SIZE, whole=True)
        and num(c.opacity, *CARD_OPACITY, whole=True)
        and num(c.show_s, *CARD_SHOW_S)
        and num(c.every_s, *CARD_EVERY_S)
        and num(c.fade_s, *CARD_FADE_S)
        and c.valid() == c
        and all(str(p).strip() for p in (j.source, j.copies_dir, j.keys_dir))
    )


def check(raw) -> None:
    job = job_from_raw(raw)  # never raises, whatever raw is
    assert job is None or isinstance(job, MarkJob)
    if job is None:
        return
    assert queueable(job), job
    said = {"tiles": OLD_TILES, "save_reference": True, "audio": False, **raw}
    for k in ("header", "footer", "pre_filter"):
        said[k] = said[k] or None  # an empty text is no text
    got = job_to_raw(job)
    assert all(same(got[k], said[k]) for k in got), {
        k: (got[k], said[k]) for k in got if not same(got[k], said[k])
    }


@settings(max_examples=400, deadline=None)
@given(edits())
def test_a_queue_file_changed_by_hand_gives_only_a_job_the_page_could_have_queued(raw):
    """Rule: for any field changed, taken out or of another kind (huge numbers, NaN, a text for the
    names, a name twice in other case), `job_from_raw` never raises, and a job it gives is one the
    Mark page could have queued, holding exactly what the file says. Harm: an app that cannot open,
    copies for wrong or merged names, or a render with values the page never offers."""
    check(raw)


@settings(max_examples=300, deadline=None)
@given(json_values)
def test_any_json_in_a_queue_file_is_read_without_raising(raw):
    """Rule: `job_from_raw` is total over every JSON value. Harm: the app cannot open while its queue
    file holds it."""
    check(raw)


NAMES = ["Name One", "NAME ONE", "name one", " Name  One ", "", " ", "Al", "ß", "SS", "Ünal", "ÜNAL"]


@st.composite
def with_a_spelling_twice(draw):
    """Names the form accepts, then one of them again in other case or spacing."""
    given = draw(names)
    again = draw(st.sampled_from(given))
    spelt = draw(st.sampled_from([str.upper, str.lower, str.swapcase, str.casefold, lambda n: f" {n} "]))
    out = [*given]
    out.insert(draw(st.integers(0, len(out))), spelt(again))
    return out


@settings(max_examples=300, deadline=None)
@given(
    jobs(),
    with_a_spelling_twice()
    | st.lists(st.sampled_from(NAMES), max_size=4)
    | st.sampled_from(NAMES)
    | json_values,
)
def test_the_queue_file_names_are_taken_only_as_a_list_the_recipients_form_accepts(job, names):
    """Rule: a job is read with exactly the names the file lists, and only when they are a list the
    Recipients form would accept one by one (each clean, not empty, none twice in any case). Harm:
    a copy issued to each letter of a name, or two copies to one person under two spellings."""
    raw = {**json.loads(json.dumps(job_to_raw(job))), "names": names}
    keys = (
        [" ".join(n.split()).casefold() for n in names if isinstance(n, str)]
        if isinstance(names, list)
        else []
    )
    form_accepts = (
        isinstance(names, list)
        and bool(names)
        and all(isinstance(n, str) and n.strip() and n == " ".join(n.split()) for n in names)
        and len(set(keys)) == len(names)
    )
    got = job_from_raw(raw)
    assert (got is not None) == form_accepts, (names, got)
    if got is not None:
        assert got.names == tuple(names)


RANGES = {  # field: (lowest, highest, whole number), as the Mark page offers them
    "crf": (*CRF_RANGE, True),
    "parallel": (1, 16, True),
    "tiles": (1, 16, True),
    "alpha": (0.6, 2.4, False),
    "seg_seconds": (0.5, 4.0, False),
}


@settings(max_examples=300, deadline=None)
@given(
    jobs(),
    st.sampled_from(sorted(RANGES)),
    st.integers(-5, 40) | st.floats(-5, 40) | st.booleans() | HUGE | st.floats() | json_values,
)
def test_a_number_in_the_queue_file_is_taken_only_whole_and_in_range(job, field, value):
    """Rule: with one setting changed by hand, the job is read only if the value is a number (not
    true or false), finite, inside the page's range and whole where the page takes whole numbers;
    then the job holds exactly that value. Harm: a render with a quality, strength or speed the page
    never offers (rounded, or out of every tested range)."""
    raw = {**json.loads(json.dumps(job_to_raw(job))), field: value}
    lo, hi, whole = RANGES[field]
    fits = (
        type(value) in (int, float)
        and not (isinstance(value, float) and not math.isfinite(value))
        and lo <= value <= hi
        and (not whole or value == int(value))
    )
    got = job_from_raw(raw)
    assert (got is not None) == fits, (field, value, got)
    if got is not None:
        assert getattr(got, field) == value and type(getattr(got, field)) is (int if whole else float)
