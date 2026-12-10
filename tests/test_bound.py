"""The false-accusation bound, checked against the exact tail it promises to bound.

`keys.log10_false_alarm_bound(s, y, p)` claims: for a codeword x drawn bit by bit with P(x_i) = p_i,
independently of the evidence y, P(score(y, x, p) >= s) <= 10**bound. For a code of up to 8 bits the
tail is summed over every one of the 2**n codewords, so each property below is checked exactly, with
no sampling error, for any evidence and biases Hypothesis draws. `docs/INVARIANTS.md` gives the proof.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from sela_mark.keys import biases, codeword, log10_false_alarm_bound, score

CUTOFF = 0.05  # the code's own (Settings.tardos_cutoff)


@st.composite
def evidence(draw, max_bits: int = 8):
    n = draw(st.integers(1, max_bits))
    y = np.array(draw(st.lists(st.floats(-1, 1), min_size=n, max_size=n)))
    p = np.array(draw(st.lists(st.floats(CUTOFF, 1 - CUTOFF), min_size=n, max_size=n)))
    return y, p


def exact_tail(y: np.ndarray, p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Every codeword's score and its probability, over all 2**n codewords."""
    xs = np.array(list(itertools.product([False, True], repeat=len(p))))
    scores = np.array([score(y, x, p) for x in xs])
    probs = np.prod(np.where(xs, p, 1 - p), axis=1)
    return scores, probs


@settings(max_examples=80, deadline=None)
@given(evidence())
def test_the_bound_is_never_below_the_exact_chance(ev):
    """At every score an innocent codeword can reach, the chance of reaching it is within the bound."""
    y, p = ev
    scores, probs = exact_tail(y, p)
    for s in np.unique(scores):
        tail = probs[scores >= s - 1e-12].sum()
        assert math.log10(tail) <= log10_false_alarm_bound(float(s), y, p) + 1e-9


@settings(max_examples=80, deadline=None)
@given(evidence(), st.floats(-5, 1))
def test_naming_below_the_bar_happens_at_most_that_often(ev, log10_bar):
    """The rule the detector uses, "named when the bound is at most the bar", names an innocent
    with chance at most 10**bar, whatever the evidence."""
    y, p = ev
    scores, probs = exact_tail(y, p)
    named = np.array([log10_false_alarm_bound(float(s), y, p) <= log10_bar for s in scores])
    assert probs[named].sum() <= 10**log10_bar * (1 + 1e-9)


@settings(max_examples=100, deadline=None)
@given(evidence(max_bits=64), st.floats(-20, 20), st.floats(-20, 20))
def test_a_higher_score_never_has_a_weaker_bound(ev, s1, s2):
    y, p = ev
    lo, hi = sorted((s1, s2))
    assert log10_false_alarm_bound(hi, y, p) <= log10_false_alarm_bound(lo, y, p) + 1e-9
    assert log10_false_alarm_bound(lo, y, p) <= 0.0


@settings(max_examples=50, deadline=None)
@given(st.binary(min_size=32, max_size=32), st.integers(1, 2000))
def test_codeword_bits_are_one_with_their_bias(key, n):
    """Biases lie in [cutoff, 1 - cutoff], and are a prefix of a longer draw; a codeword is too."""
    p = biases(key, n, CUTOFF)
    assert ((p >= CUTOFF - 1e-12) & (p <= 1 - CUTOFF + 1e-12)).all()
    longer = biases(key, n + 7, CUTOFF)
    assert np.array_equal(longer[:n], p)
    assert np.array_equal(codeword(key, "r001", longer)[:n], codeword(key, "r001", p))


def test_codeword_bits_follow_their_biases():
    """Over many recipients each bit is 1 about p_i of the time (the bound's premise)."""
    key = bytes(range(32))
    p = biases(key, 200, CUTOFF)
    ones = np.mean([codeword(key, f"r{i:04d}", p) for i in range(4000)], axis=0)
    # 4000 draws: a standard error of at most 0.008; 5 of them over 200 bits.
    assert np.abs(ones - p).max() < 0.04


def test_on_a_full_size_code_innocents_reach_the_bar_no_more_often_than_it_says():
    """2,000 bits, soft evidence like a trace's (tanh of a scaled score, some bits unread), 200,000
    innocent codewords: the share whose bound reaches a bar of 1 in 100 or 1 in 1,000 is no more
    than the bar (with a binomial margin of 4 standard deviations). The bound falls as the score
    rises, so the scores that reach a bar are those above one threshold, found by bisection."""
    rng = np.random.default_rng(7)
    key = bytes(range(32))
    p = biases(key, 2000, CUTOFF)
    z = rng.normal(0, 1, 2000) + 0.3 * rng.choice([-1, 1], 2000)
    z[rng.random(2000) < 0.2] = 0  # unread bits
    y = np.tanh(z / max(np.median(np.abs(z[z != 0])), 1e-3))
    draws = 200_000
    a, b = np.sqrt((1 - p) / p), np.sqrt(p / (1 - p))
    scores = np.concatenate(
        [
            np.where(rng.random((10_000, 2000), dtype=np.float32) < p, a, -b).astype(np.float32) @ y
            for _ in range(draws // 10_000)
        ]
    )  # 10,000 codewords at a time: about 80 MB
    for bar in (-2.0, -3.0):
        lo, hi = 0.0, float(np.abs(y).sum() * a.max())
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if log10_false_alarm_bound(mid, y, p) <= bar else (mid, hi)
        share = float(np.mean(scores >= hi))
        allowed = 10**bar + 4 * math.sqrt(10**bar / draws)
        assert share <= allowed, (bar, share)
