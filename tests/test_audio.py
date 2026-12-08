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


# ---------- a film's sound, a stretch at a time ----------

def mark_streamed(x: np.ndarray, bits_by_id: dict, chunk: int, feed: int) -> dict:
    """Mark `x` for several recipients as embed does: the sound handed over `feed` samples at a
    time, the per-film work done once per stretch, only the signs per recipient."""
    m = audio.Marker(RATE, KEY, 1 if x.ndim == 1 else x.shape[1], chunk=chunk)
    got = {rid: [] for rid in bits_by_id}
    for i in range(0, len(x), feed):
        for stretch in m.push(x[i:i + feed]):
            for rid, bits in bits_by_id.items():
                got[rid].append(stretch.signed(bits))
    for stretch in m.close():
        for rid, bits in bits_by_id.items():
            got[rid].append(stretch.signed(bits))
    return {rid: (np.concatenate(parts) if parts else np.zeros((0, m.channels))).reshape(x.shape)
            for rid, parts in got.items()}


def test_a_long_sound_marked_a_stretch_at_a_time_is_the_whole_sound_marked():
    x = programme(9.0, seed=21)
    n = audio.n_bits(len(x), RATE)
    bits = {rid: code(KEY, rid, n) for rid in ("r001", "r002")}
    for chunk, feed in ((1 << 16, 7777), (1 << 17, 48000), (1 << 22, len(x))):
        got = mark_streamed(x, bits, chunk, feed)
        for rid, b in bits.items():
            whole = audio.mark(x, RATE, KEY, b)
            assert got[rid].shape == x.shape
            assert np.max(np.abs(got[rid] - whole)) < 1e-9, (chunk, feed, rid)
    assert not np.allclose(got["r001"], got["r002"])


def test_the_sign_work_is_the_mark():
    """One film-wide carrier split by even and odd bits, signed per recipient, is the mark."""
    x = programme(5.0, seed=22)
    n = audio.n_bits(len(x), RATE)
    b = code(KEY, "r003", n)
    y = mark_streamed(x, {"r003": b}, 1 << 16, len(x))["r003"]
    r = audio.read(y, x, RATE, KEY)
    assert agreement(r, b) == 1.0 and r.used.sum() >= 0.9 * n


def test_five_one_marks_left_right_and_centre_only():
    rng = np.random.default_rng(5)
    st = programme(6.0, seed=23)
    six = np.stack([st[:, 0], st[:, 1], 0.7 * st[:, 0] + 0.3 * st[:, 1],          # FL FR FC
                    0.5 * rng.standard_normal(len(st)) * 0.05,                     # LFE
                    0.4 * st[:, 1], 0.4 * st[:, 0]], 1)                            # surrounds
    b = code(KEY, "r001", audio.n_bits(len(six), RATE))
    y = mark_streamed(six, {"r001": b}, 1 << 16, 30000)["r001"]
    assert all(np.any(y[:, c] != six[:, c]) for c in (0, 1, 2))
    assert all(np.array_equal(y[:, c], six[:, c]) for c in (3, 4, 5))
    r = audio.read(y, six, RATE, KEY)
    assert agreement(r, b) == 1.0


def test_a_short_sound_and_silence_stream_too():
    x = np.zeros((3000, 2))
    y = mark_streamed(x, {"r001": code(KEY, "r001", 1)}, 1 << 16, 1000)["r001"]
    assert np.array_equal(y, x)
    assert mark_streamed(np.zeros((0, 2)), {"r001": code(KEY, "r001", 0)}, 1 << 16, 1000)["r001"].shape == (0, 2)


def test_a_read_in_pieces_gives_the_bits_of_the_whole_read(marked):
    """A suspect read a stretch at a time against only the original's sound around it (as the trace
    reads a film) gives the bits the proof's whole-signal read gives."""
    x = programme(30.0, seed=24)
    n = audio.n_bits(len(x), RATE)
    bits = code(KEY, "r002", n)
    y = audio.mark(x, RATE, KEY, bits)
    lo, hi = int(4.1 * RATE), int(27.9 * RATE)
    suspect = y[lo:hi] + np.random.default_rng(3).standard_normal((hi - lo, 2)) * 0.002
    whole = audio.read(suspect, x, RATE, KEY)
    hop = audio.hop(RATE)
    pieces = []
    for a in range(0, hi - lo, 8 * RATE):                          # 8 s of suspect at a time
        b = min(hi - lo, a + 8 * RATE)
        o0 = (lo + a - 3 * RATE) // hop * hop                       # the original 3 s either side, on the frame grid
        o1 = lo + b + 3 * RATE
        pieces.append((suspect[a:b], x[o0:o1], o0, (lo + a - o0) / RATE))
    chunked = audio.read_pieces(pieces, RATE, KEY, n)
    both = (whole.z != 0) & (chunked.z != 0)
    assert both.sum() >= 0.95 * max((whole.z != 0).sum(), (chunked.z != 0).sum())
    assert np.array_equal(whole.z[both] > 0, chunked.z[both] > 0)
    assert agreement(chunked, bits) == 1.0 and agreement(whole, bits) == 1.0
    assert chunked.presence > 20 and chunked.info["pieces"] == len(pieces)


def test_a_piece_that_does_not_line_up_shows_no_mark():
    """Sound from somewhere else: the presence test (no codeword) says no mark; the trace then
    takes no bits from it (`detect`)."""
    x = programme(20.0, seed=25)
    n = audio.n_bits(len(x), RATE)
    other = programme(8.0, seed=26)
    r = audio.read_pieces([(other, x, 0, 5.0)], RATE, KEY, n)
    assert r.presence < 3
