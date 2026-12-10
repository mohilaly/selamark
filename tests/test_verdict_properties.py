"""What a trace says, over generated readings: the verdict when nobody is named, the soft bits shown
as evidence, the shortcut for a file that is byte for byte an issued copy, and the error chance a trace
is asked to keep to. Each is reached without reading a film: detect is stopped where it would start
reading (`Reached`), and the hashes it compares are given by a stand-in memo.

The example tests are in tests/test_time_placement.py (a mark that nearly names someone),
tests/app/test_evidence.py (a bit read faintly) and the slow round trips in tests/test_roundtrip.py."""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from sela_mark import detect as dt

PRESENT = 5.0  # the presence test's bar (detect.PRESENT), written out so a change there is seen
FOUND_LOG10 = (
    -3.0
)  # a score this unlikely by chance, over all recipients, shows the mark (detect.FOUND_LOG10)
FIXTURES_ACROSS_EXAMPLES = [HealthCheck.function_scoped_fixture]  # each example writes its own key file
FINITE = st.floats(-1e6, 1e6)


@settings(max_examples=500, deadline=None)
@given(st.booleans(), FINITE, st.floats(-400, 0), st.integers(1, 10_000))
def test_nobody_is_cleared_unless_the_mark_is_shown_there(could_name, presence, best_log10, n_rec):
    """When nobody is named: "no match" (none of the recipients) only when enough was read to name
    someone and the presence test, which looks at no codeword, shows the job's mark; "mark not found"
    only when enough was read and no recipient's score comes near the bar either; else "not enough
    evidence". Harm: a file too short or too damaged to name anyone, or with its mark wiped, was
    reported as cleared ("no match"), or a marked file nearly naming someone as unmarked."""
    verdict = dt.unnamed_verdict(could_name, presence, best_log10, n_rec)
    assert verdict in ("no match", "mark not found", "not enough evidence")
    if not could_name:
        assert verdict == "not enough evidence"
    if verdict == "no match":
        assert could_name and presence >= PRESENT
    if verdict == "mark not found":
        assert could_name and presence < PRESENT and best_log10 > FOUND_LOG10 - math.log10(n_rec)
    if could_name and presence < PRESENT and best_log10 <= FOUND_LOG10 - math.log10(n_rec):
        assert verdict == "not enough evidence"


@settings(max_examples=300, deadline=None)
@given(st.booleans(), FINITE, st.floats(-400, 0), st.floats(-400, 0), st.integers(1, 10_000))
def test_a_stronger_score_never_makes_a_mark_look_absent(could_name, presence, a, b, n_rec):
    """A recipient's score further past chance never moves the verdict from "not enough evidence" (the
    mark is there, too damaged to name) to "mark not found". Harm: the clearer the trace of a marked
    copy, the surer the trace says it is unmarked."""
    weaker, stronger = max(a, b), min(a, b)
    if dt.unnamed_verdict(could_name, presence, weaker, n_rec) == "not enough evidence":
        assert dt.unnamed_verdict(could_name, presence, stronger, n_rec) == "not enough evidence"


@settings(max_examples=300, deadline=None)
@given(
    hnp.arrays(
        np.float64,
        st.integers(0, 64),
        elements=st.one_of(
            st.floats(-1, 1),
            st.floats(-0.002, 0.002),
            st.sampled_from([0.0, -0.0, 5e-324, -5e-324, 0.0004999, 0.0005]),
        ),
    )
)
def test_every_bit_read_is_shown_with_its_sign(y):
    """For any soft bits a read gives, each is shown to three decimals with the same sign, and 0 ("not
    read") only where it was 0; a bit read faintly shows as 0.001 of its sign. Harm: a bit the score used
    was shown as not read, so the evidence understated what the trace was made from."""
    shown = dt._soft_bits(y)
    assert shown.shape == y.shape
    assert np.array_equal(np.sign(shown), np.sign(y))
    assert np.all(np.abs(shown - y) <= 0.001 + 1e-12)
    assert np.allclose(shown * 1000, np.round(shown * 1000), atol=1e-6)


# ---- a file byte for byte an issued copy (B244) ----

HASHES = ["a" * 64, "b" * 64, "c" * 64]


class Reached(Exception):
    """detect went on to read the hidden mark."""


class Memo:
    """Hashes given, not computed: the original's is the key file's, the suspect's is drawn."""

    def __init__(self, original: Path, suspect_hash: str):
        self.original, self.suspect_hash = original, suspect_hash

    def sha256(self, path, tick):
        return "0" * 64 if Path(path) == self.original else self.suspect_hash

    def track(self, *a):
        raise Reached()


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("verdict")
    (d / "film.mp4").write_bytes(b"the original")
    (d / "suspect.mp4").write_bytes(b"a suspect")
    return d


_n = itertools.count()


def key_file(folder: Path, hashes: list[str]) -> Path:
    d = dict(
        version=2,
        job="j",
        key_hex="11" * 32,
        source=str(folder / "film.mp4"),
        source_sha256="0" * 64,
        width=160,
        height=90,
        fps="24/1",
        n_frames=72,
        seg_frames=24,
        n_bits=12,
        exclude=[],
        settings={"tiles_x": 2, "tiles_y": 2},
        recipients=[
            dict(id=f"r{i + 1:03d}", name=f"Name {i + 1}", file=f"j_r{i + 1:03d}.mp4", sha256=h)
            for i, h in enumerate(hashes)
        ],
        chain="fps=24/1",
    )
    path = folder / f"k{next(_n)}.manifest.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    return path


@settings(max_examples=150, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(st.lists(st.sampled_from(HASHES), min_size=1, max_size=5), st.sampled_from(HASHES))
def test_an_exact_copy_is_named_only_when_its_hash_is_one_recipients_alone(
    folder, monkeypatch, hashes, suspect
):
    """A file is named "exact copy" of a recipient's only when exactly one recipient's issued copy has
    its SHA-256; when two or more share it (older jobs), the hash names nobody and the hidden mark is
    read instead. Harm: an innocent was named with the certainty of an exact copy, for a file another
    recipient also holds."""
    monkeypatch.setattr(dt, "check_filters", lambda chain: (_ for _ in ()).throw(Reached()))
    path = key_file(folder, hashes)
    memo = Memo(folder / "film.mp4", suspect)
    holders = [i for i, h in enumerate(hashes) if h == suspect]
    if len(holders) == 1:
        res = dt.detect(path, folder / "suspect.mp4", memo=memo, log=lambda *_: None)
        assert res.verdict == "exact copy" and res.accused == [f"Name {holders[0] + 1}"]
        assert [r["id"] for r in res.rows] == [f"r{holders[0] + 1:03d}"]
    else:
        with pytest.raises(Reached):
            dt.detect(path, folder / "suspect.mp4", memo=memo, log=lambda *_: None)


# ---- the error chance a trace keeps to (B232) ----


@settings(max_examples=300, deadline=None)
@given(
    st.one_of(
        st.floats(allow_nan=True, allow_infinity=True),
        st.sampled_from([0.0, 1e-2, 1e-2 + 1e-12, 1e-6, -1e-6]),
    ),
    st.integers(-3, 10**6),
)
def test_a_trace_keeps_to_an_error_chance_of_at_most_one_in_a_hundred(folder, epsilon, tests):
    """detect takes only an error chance above 0 and at most 1 in 100, split over at least one test,
    and refuses any other before it opens the key file. Harm: an operator could raise the chance of
    naming an innocent until someone was named."""
    missing = folder / "no such key file.manifest.json"
    if 0 < epsilon <= 1e-2 and tests >= 1:
        with pytest.raises(FileNotFoundError):
            dt.detect(missing, folder / "suspect.mp4", epsilon=epsilon, tests=tests, log=lambda *_: None)
    else:
        with pytest.raises(ValueError, match=r"epsilon|tests"):
            dt.detect(missing, folder / "suspect.mp4", epsilon=epsilon, tests=tests, log=lambda *_: None)
