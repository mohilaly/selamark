import numpy as np

from sela_mark.keys import biases, codeword, log10_false_alarm_bound, score
from sela_mark.pattern import band_filter, segment_pattern

KEY = bytes(range(32))


def test_prefix_stable():
    p = biases(KEY, 300, 0.05)
    assert np.allclose(p[:100], biases(KEY, 100, 0.05))
    assert np.array_equal(codeword(KEY, "r001", p)[:100], codeword(KEY, "r001", p[:100]))


def test_innocent_scores_respect_bound():
    """Empirical false-alarm rate of innocent codewords must stay under the Chernoff bound."""
    rng = np.random.default_rng(1)
    p = biases(KEY, 200, 0.05)
    y = np.tanh(rng.normal(size=200))          # an arbitrary observation vector
    scores = np.array([score(y, codeword(KEY, f"x{i}", p), p) for i in range(20000)])
    for s in (5.0, 10.0, 15.0):
        empirical = np.mean(scores >= s)
        assert empirical <= 10 ** log10_false_alarm_bound(s, y, p) + 3e-3


def test_guilty_scores_high():
    p = biases(KEY, 200, 0.05)
    x = codeword(KEY, "r001", p)
    y = np.where(x, 0.8, -0.8)
    s = score(y, x, p)
    assert log10_false_alarm_bound(s, y, p) < -9


def test_pattern_is_band_limited_and_keyed():
    a = segment_pattern(KEY, 0, 256, 144)
    b = segment_pattern(KEY, 1, 256, 144)
    other = segment_pattern(bytes(range(1, 33)), 0, 256, 144)
    assert abs(np.corrcoef(a.ravel(), b.ravel())[0, 1]) < 0.1
    assert abs(np.corrcoef(a.ravel(), other.ravel())[0, 1]) < 0.1, "another key, another pattern"
    spec = np.abs(np.fft.rfft2(a)) ** 2
    outside = band_filter(256, 144) == 0
    assert spec[outside].sum() < 1e-6 * spec.sum()
