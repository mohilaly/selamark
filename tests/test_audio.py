"""The audio mark: a keyed noise carrier under the programme, read against the original sound."""
from __future__ import annotations

import numpy as np
import pytest
from scipy.signal import resample

from sela_mark import audio

KEY = bytes(range(32))
OTHER = bytes(range(1, 33))
RATE = 48000


def programme(seconds: float, seed: int = 1, channels: int = 2) -> np.ndarray:
    """Speech- and music-like test sound: pink noise and harmonics under a syllabic envelope."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    w = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / RATE)
    w[1:] /= np.sqrt(f[1:])
    w[0] = 0
    pink = np.fft.irfft(w, n)
    pink /= pink.std()
    t = np.arange(n) / RATE
    # an irregular envelope, so the sound can be lined up in time
    knots = rng.uniform(0.05, 1.0, int(seconds * 5) + 2)
    env = np.interp(t, np.arange(len(knots)) / 5, knots)
    tones = sum(np.sin(2 * np.pi * f0 * k * t) / k for f0 in (180, 247) for k in range(1, 10))
    x = 0.1 * env * pink + 0.02 * env * tones
    x = x / np.abs(x).max() * 0.4
    if channels == 1:
        return x
    return np.stack([x, 0.8 * x + 0.05 * pink * env], 1)


def code(key: bytes, rid: str, n: int) -> np.ndarray:
    return audio.codeword(key, rid, audio.biases(key, n))


@pytest.fixture(scope="module")
def marked():
    x = programme(8.0)
    n = audio.n_bits(len(x), RATE)
    bits = code(KEY, "r001", n)
    return x, audio.mark(x, RATE, KEY, bits), bits


def agreement(reading, bits) -> float:
    used = reading.z != 0
    return float(np.mean((reading.z[used] > 0) == bits[used]))


def test_n_bits_is_eight_a_second():
    assert audio.n_bits(RATE * 10, RATE) == 80
    assert audio.n_bits(44100 * 3 + 100, 44100) == 24


def test_marking_keeps_the_shape_and_changes_little(marked):
    x, y, _ = marked
    assert y.shape == x.shape and y.dtype == x.dtype
    d = y - x
    assert np.any(d != 0)
    # the difference sits well under the programme in every second
    for s in range(1, 7):
        w = slice(s * RATE, (s + 1) * RATE)
        assert 10 * np.log10(np.sum(d[w] ** 2) / np.sum(x[w] ** 2)) < -24


def test_round_trip_reads_every_bit(marked):
    x, y, bits = marked
    r = audio.read(y, x, RATE, KEY)
    used = r.z != 0
    assert used.sum() >= 0.9 * len(bits)
    assert agreement(r, bits) == 1.0
    assert r.presence > 20
    assert abs(r.speed - 1) < 1e-3


def test_the_true_peak_is_not_lifted_over_minus_1_dbtp():
    x = programme(6.0, seed=11)
    ceiling = 10 ** (-1 / 20)
    x = x / audio._true_peak(x) * 10 ** (-1.05 / 20)         # just under -1 dBTP
    y = audio.mark(x, RATE, KEY, code(KEY, "r001", audio.n_bits(len(x), RATE)))
    assert audio._true_peak(y) <= ceiling
    assert np.any(y != x)
    # the worst case, a mark in phase with the programme, would lift the peak: the guard stops it
    wm = 0.06 * x
    assert audio._true_peak(x + wm) > ceiling
    kept = audio._guard_peaks(x, wm, RATE)
    assert audio._true_peak(x + kept) <= ceiling
    assert np.mean(kept != 0) > 0.5                          # only around the peaks is the mark taken out
    louder = x * 10 ** (0.5 / 20)                            # already over -1 dBTP: not lifted further
    kept = audio._guard_peaks(louder, 0.06 * louder, RATE)
    assert audio._true_peak(louder + kept) <= audio._true_peak(louder) + 1e-9


def test_silence_carries_nothing():
    x = programme(6.0)
    x[2 * RATE:4 * RATE] = 0
    y = audio.mark(x, RATE, KEY, code(KEY, "r001", audio.n_bits(len(x), RATE)))
    quiet = slice(int(2.1 * RATE), int(3.9 * RATE))
    assert np.array_equal(y[quiet], x[quiet])


def test_mono_is_marked_too():
    x = programme(4.0, channels=1)
    y = audio.mark(x, RATE, KEY, code(KEY, "r001", audio.n_bits(len(x), RATE)))
    assert y.shape == x.shape and np.any(y != x)


def test_unmarked_sound_shows_no_mark(marked):
    x, _, bits = marked
    rng = np.random.default_rng(7)
    suspect = x + rng.standard_normal(x.shape) * 0.004     # an unmarked copy, slightly changed
    r = audio.read(suspect, x, RATE, KEY)
    assert r.presence < 3                                   # one-sided: only a high t means "there"
    raw = r.raw_z[r.raw_z != 0]                             # before bits with no expected signal are dropped
    assert np.std(raw) == pytest.approx(1, abs=0.35)       # z is about N(0, 1) with no mark
    assert abs(np.mean(raw)) < 0.3
    assert 0.35 < np.mean((raw > 0) == bits[r.raw_z != 0]) < 0.65
    assert r.used.sum() <= 0.25 * len(r.z)                  # no mark found, so few bits count as read


def test_another_key_reads_nothing(marked):
    x, y, _ = marked
    r = audio.read(y, x, RATE, OTHER)
    assert r.presence < 3
    other = code(OTHER, "r001", len(r.z))
    assert 0.35 < np.mean((r.raw_z > 0) == other)[()] < 0.65
    assert r.used.sum() <= 0.25 * len(r.z)


def test_bits_with_no_expected_signal_are_not_read():
    x = programme(10.0, seed=9)
    x[3 * RATE:6 * RATE] = 0                                # a pause: nothing is marked there
    bits = code(KEY, "r001", audio.n_bits(len(x), RATE))
    y = audio.mark(x, RATE, KEY, bits)
    rng = np.random.default_rng(2)
    noisy = y + rng.standard_normal(y.shape) * 0.01         # but the copy has noise in it
    r = audio.read(noisy, x, RATE, KEY)
    pause = np.arange(26, 46)                               # bits well inside the pause
    assert np.all(r.z[pause] == 0) and np.any(r.raw_z[pause] != 0)
    assert np.all(r.expected[pause] < 0.5)
    assert agreement(r, bits) > 0.95


def test_decoys_differ_from_the_carrier():
    c = audio.carrier_chips(KEY, "mark", 40, 100)
    assert np.allclose(np.abs(c), 1)
    assert np.array_equal(c, audio.carrier_chips(KEY, "mark", 40, 100))
    assert not np.allclose(c, audio.carrier_chips(KEY, 0, 40, 100))
    assert not np.allclose(c, audio.carrier_chips(OTHER, "mark", 40, 100))
    # prefix-stable: a longer draw starts with the shorter one
    assert np.array_equal(audio.carrier_chips(KEY, "mark", 40, 300)[:, :100], c)


def test_codewords_are_new_positions_of_the_code():
    p = audio.biases(KEY, 500)
    assert p.min() >= 0.05 and p.max() <= 0.95
    from sela_mark.keys import biases
    assert not np.allclose(p, biases(KEY, 500, 0.05))     # its own keyed biases, not the picture's
    a, b = audio.codeword(KEY, "r001", p), audio.codeword(KEY, "r002", p)
    assert 0.3 < np.mean(a != b) < 0.7


def test_an_excerpt_is_found_and_read(marked):
    x, y, bits = marked
    r = audio.read(y[int(2.5 * RATE):int(7.5 * RATE)], x, RATE, KEY)
    used = np.flatnonzero(r.z != 0)
    assert used.min() >= 19 and used.max() <= 61
    assert len(used) >= 36
    assert agreement(r, bits) == 1.0


@pytest.mark.parametrize("speed", [1.04, 1 / 1.04])
def test_a_speed_change_is_found_and_read(marked, speed):
    x, y, bits = marked
    fast = resample(y, int(round(len(y) / speed)), axis=0)   # played faster or slower, pitch moves with it
    r = audio.read(fast, x, RATE, KEY)
    assert abs(r.speed - speed) < 2e-3
    assert agreement(r, bits) >= 0.95
    assert r.presence > 10


def test_the_block_lags_fit_a_line_despite_outliers():
    rng = np.random.default_rng(3)
    q = np.arange(30) * RATE * 1.0
    d = -105 + 2e-5 * q + rng.normal(0, 0.3, 30)
    d[[5, 13, 17, 21, 23]] = [-143, -2712, 300, -226, 1500]     # echoes and chance peaks
    a, b = audio._fit_line(q, d, np.full(30, 8.0), RATE)
    assert a == pytest.approx(-105, abs=1) and b == pytest.approx(2e-5, abs=3e-6)


def test_a_noisy_room_excerpt_with_clock_drift_is_lined_up():
    from scipy.signal import fftconvolve
    x = programme(40.0, seed=5)
    bits = code(KEY, "r001", audio.n_bits(len(x), RATE))
    y = audio.mark(x, RATE, KEY, bits).mean(1)
    rng = np.random.default_rng(4)
    L = int(0.4 * RATE)
    h = rng.standard_normal(L) * np.exp(-6.9 * np.arange(L) / L)
    h[0] += 3
    h[40] += 2                                                # a strong early reflection
    wet = fftconvolve(y, h / np.abs(h).max())[:len(y)]
    from scipy.signal import resample_poly
    wet = resample_poly(wet, 100003, 100000)[:len(y)]           # the recorder's clock is 30 ppm off
    wet = wet + rng.standard_normal(len(wet)) * wet.std() * 10 ** (-10 / 20)   # 10 dB under
    r = audio.read(wet[int(10.37 * RATE):int(35.37 * RATE)], x, RATE, KEY)
    assert abs(r.speed - 1) < 1e-4
    assert r.offset == pytest.approx(10.37, abs=0.01)
    assert agreement(r, bits) > 0.75


def test_another_rate_is_read(marked):
    x, y, bits = marked
    from scipy.signal import resample_poly
    low = resample_poly(y.mean(1), 1, 3)                     # 16 kHz mono
    r = audio.read(low, x, RATE, KEY, suspect_rate=16000)
    assert agreement(r, bits) >= 0.97
