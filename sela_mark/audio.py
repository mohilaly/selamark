"""The audio mark: a keyed noise carrier hidden under the programme, read against the original.

Marking. The sound is cut into short overlapping frames (about 43 ms, half overlapping) and
each frame into bands about 23 Hz wide. In 0.5 to 4 kHz every cell gets a keyed carrier of unit
size and random phase, scaled to sit LEVEL_DB under the programme's own level in that cell (the
programme's magnitude, smoothed over 5 bands). So silence carries nothing and a loud cell
carries more. The carrier's sign is the recipient's bit: 8 bits a second, a bit every 125 ms. The
same carrier and sign go into left, right and centre, each shaped by its own channel.

Reading is not blind: it needs the original sound. The suspect is lined up with the original
(speed and offset from the sound's loudness envelope, then the offset to a fraction of a sample
by cross-correlation), the path from the original to the suspect is estimated as one long
filter (Welch cross-spectrum: a codec, a speaker, a room, a microphone), the programme as it
would sound after that path is subtracted, and what remains is correlated with the carrier sent
through the same path. Each bit gets a correlation and its noise scale, from the data; their
ratio z is about N(0, 1) when the bit carries no mark. The same is done for decoy carriers that
were never embedded: the presence t compares the real carrier's evidence with theirs.

The bits are positions of the job's Tardos code with their own keyed biases and codewords
(labels "audio/bias" and "audio/code"), so they can be scored with the picture's bits in one
score and one bound (`keys.score`, `keys.log10_false_alarm_bound`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import uniform_filter
from scipy.signal import csd, fftconvolve, istft, resample, resample_poly, sosfiltfilt, butter, stft, welch

from .keys import uniform

BITS_PER_SECOND = 8
BAND = (500.0, 4000.0)           # Hz, where the carrier lives
LEVEL_DB = -25.0                 # carrier level under the programme, per cell
FRAME_48K = 2048                 # frame length at 48 kHz (scaled with the rate)
N_DECOYS = 8
CUTOFF = 0.05                    # Tardos bias cut-off, as the picture's default
TRUE_PEAK_CEILING_DB = -1.0      # marking never lifts the true peak above this (or above the original's)
CHUNK = 256                      # frames per keyed draw of the carrier
SPEEDS = np.round(np.arange(0.95, 1.0501, 0.002), 4)
MIN_FRAMES = 3                   # a bit is read only when at least this many of its frames are in the suspect
MIN_EXPECTED = 0.5               # ... and when the z it is expected to give is at least this


# ---------- keyed draws ----------

def biases(key: bytes, n_bits: int, cutoff: float = CUTOFF) -> np.ndarray:
    """Tardos bias per audio bit, arcsine distributed on [cutoff, 1 - cutoff]. Prefix-stable."""
    t = np.arcsin(np.sqrt(cutoff))
    return np.sin(t + uniform(key, n_bits, "audio", "bias") * (np.pi / 2 - 2 * t)) ** 2


def codeword(key: bytes, recipient_id: str, p: np.ndarray) -> np.ndarray:
    """A recipient's audio codeword: bit i is True with probability p[i]."""
    return uniform(key, len(p), "audio", "code", recipient_id) < p


def carrier_chips(key: bytes, which: object, n_bins: int, n_frames: int) -> np.ndarray:
    """Unit complex chips (bins, frames) of the real carrier (`which` = "mark") or decoy i.
    Drawn in chunks of CHUNK frames, so a longer draw starts with the shorter one."""
    out = np.empty((n_bins, n_frames), np.complex128)
    for c in range(0, n_frames, CHUNK):
        m = min(CHUNK, n_frames - c)
        u = uniform(key, n_bins * CHUNK, "audio", "carrier", which, c // CHUNK)
        out[:, c:c + m] = np.exp(2j * np.pi * u.reshape(CHUNK, n_bins).T[:, :m])
    return out


# ---------- frames ----------

def n_bits(n_samples: int, rate: int) -> int:
    """Audio bits a sound of n_samples carries: one per 125 ms begun and completed."""
    return int(n_samples * BITS_PER_SECOND // rate)


def _frame(rate: int) -> tuple[int, int]:
    n = 2 * max(64, round(FRAME_48K * rate / 48000 / 2))
    return n, n // 2


def _stft(x: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
    n, hop = _frame(rate)
    f, _, X = stft(x, rate, "hann", n, n - hop, boundary="zeros", padded=True)
    return f, X


def _istft(X: np.ndarray, rate: int, length: int) -> np.ndarray:
    n, hop = _frame(rate)
    _, x = istft(X, rate, "hann", n, n - hop, boundary=True)
    out = np.zeros(length)
    m = min(length, len(x))
    out[:m] = x[:m]
    return out


def _band(f: np.ndarray) -> slice:
    idx = np.flatnonzero((f >= BAND[0]) & (f <= BAND[1]))
    return slice(int(idx[0]), int(idx[-1]) + 1)


def frame_bits(n_frames: int, rate: int) -> np.ndarray:
    """The bit each frame carries (frame k is centred on sample k * hop)."""
    _, hop = _frame(rate)
    return (np.arange(n_frames) * hop * BITS_PER_SECOND) // rate


def _shape(X: np.ndarray) -> np.ndarray:
    """The carrier's size per cell: the programme's magnitude smoothed over 5 bands, and over
    3 frames only where that is smaller (no mark before an onset, none in silence)."""
    a = np.abs(X)
    s = np.minimum(uniform_filter(a, size=(5, 3), mode="constant"),
                   uniform_filter(a, size=(5, 1), mode="constant"))
    s[s < 1e-9 * max(float(a.max()), 1e-30)] = 0.0       # the filter's round-off in silence: nothing
    return s


def _marked_channels(n_channels: int) -> list[int]:
    """Left, right and centre: mono 0; stereo 0, 1; 5.1 and wider 0, 1, 2 (FL, FR, FC)."""
    return list(range(min(n_channels, 3)))


def _carrier(x: np.ndarray, rate: int, key: bytes, which: object) -> tuple[np.ndarray, slice, tuple]:
    """STFT-domain carrier of one channel, unmodulated, in the band only: (cells, band slice, STFT shape)."""
    f, X = _stft(x, rate)
    b = _band(f)
    P = 10 ** (LEVEL_DB / 20) * _shape(X)[b] * carrier_chips(key, which, b.stop - b.start, X.shape[1])
    return P, b, X.shape


# ---------- marking ----------

def _true_peak(x: np.ndarray) -> float:
    """Peak of the 4x oversampled signal (the true-peak meter's idea), linear."""
    if x.size == 0:
        return 0.0
    return float(np.abs(resample_poly(x, 4, 1, axis=0)).max())


def mark(samples: np.ndarray, rate: int, key: bytes, bits: np.ndarray) -> np.ndarray:
    """The sound with a recipient's bits hidden in it: same shape, dtype and sample count.

    `samples` is (n,) or (n, channels), floats in [-1, 1]; `bits` the recipient's audio codeword
    (True = 1), one per 125 ms from the start (frames past its end carry nothing)."""
    x = np.asarray(samples)
    two = x.reshape(len(x), -1).astype(np.float64)
    out = two.copy()
    bits = np.asarray(bits, bool)
    wm = np.zeros_like(two)
    for ch in _marked_channels(two.shape[1]):
        P, b, shape = _carrier(two[:, ch], rate, key, "mark")
        fb = frame_bits(shape[1], rate)
        sign = np.zeros(shape[1])
        ok = fb < len(bits)
        sign[ok] = np.where(bits[fb[ok]], 1.0, -1.0)
        full = np.zeros(shape, np.complex128)
        full[b] = P * sign[None, :]
        wm[:, ch] = _istft(full, rate, len(two))
    wm = _guard_peaks(two, wm, rate)
    out += wm
    return out.reshape(x.shape).astype(x.dtype, copy=False)


def _guard_peaks(x: np.ndarray, wm: np.ndarray, rate: int, block: int = 512) -> np.ndarray:
    """Silence the mark where it would lift the true peak above max(-1 dBTP, the original's)."""
    ceiling = max(10 ** (TRUE_PEAK_CEILING_DB / 20), _true_peak(x))
    n = len(x)
    nb = -(-n // block)
    gain = np.ones(nb)
    for _ in range(4):
        g = np.repeat(gain, block)[:n]
        g = np.convolve(g, np.hanning(block) / np.hanning(block).sum(), "same")   # smooth hand-overs
        y = x + wm * g[:, None]
        over = np.abs(resample_poly(y, 4, 1, axis=0)).max(1) > ceiling
        if not over.any():
            return wm * g[:, None]
        hit = np.unique(np.flatnonzero(over) // 4 // block)
        for d in (-1, 0, 1):
            gain[np.clip(hit + d, 0, nb - 1)] = 0.0
    return wm * np.convolve(np.repeat(gain, block)[:n], np.hanning(block) / np.hanning(block).sum(), "same")[:, None]


# ---------- lining up ----------

def _mono(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, np.float64)
    return x if x.ndim == 1 else x.mean(1)


_ENV_RATE = 200                  # envelope frames a second


def envelope(x: np.ndarray, rate: int) -> np.ndarray:
    """Log loudness in 0.3 to 4 kHz, 200 frames a second, with its 1 s average removed."""
    hop = rate // _ENV_RATE
    n = len(x) // hop
    if n < 4:
        return np.zeros(max(n, 0))
    f, _, X = stft(x[:n * hop], rate, "hann", 4 * hop, 3 * hop, boundary="zeros", padded=True)
    sel = (f >= 300) & (f <= 4000)
    e = np.log(np.sum(np.abs(X[sel]) ** 2, 0)[:n] + 1e-12)
    e -= uniform_filter(e, size=_ENV_RATE, mode="nearest")
    return e


def _ncc(orig: np.ndarray, sus: np.ndarray) -> tuple[np.ndarray, int]:
    """Normalised cross-correlation of sus against orig for every lag where they overlap by
    at least half the shorter; returns (values, lag of values[0])."""
    lo_, ls = len(orig), len(sus)
    if ls < 8 or lo_ < 8:
        return np.zeros(1), 0
    c = fftconvolve(orig, sus[::-1], "full")            # index i <-> lag i - (ls - 1)
    lags = np.arange(len(c)) - (ls - 1)
    c2o = np.concatenate([[0.0], np.cumsum(orig ** 2)])
    a = np.clip(lags, 0, lo_)
    bnd = np.clip(lags + ls, 0, lo_)
    eo = c2o[bnd] - c2o[a]
    s0 = np.clip(-lags, 0, ls)                          # first suspect sample inside
    s1 = np.clip(lo_ - lags, 0, ls)
    es = np.cumsum(sus ** 2)
    es = np.concatenate([[0.0], es])
    ess = es[s1] - es[s0]
    overlap = s1 - s0
    v = c / np.sqrt(eo * ess + 1e-12)
    v[overlap < min(lo_, ls) // 2] = 0.0
    return v, int(lags[0])


def coarse_candidates(suspect: np.ndarray, original: np.ndarray, rate: int,
                      offset: float | None = None) -> list[tuple[float, float, float]]:
    """Candidate (speed, offset s, peak), best first, from the loudness envelopes: suspect time t plays original time
    offset + speed * t. `offset`, when known (from the picture), limits the search to +-2 s."""
    eo, es = envelope(original, rate), envelope(suspect, rate)

    def best(speed: float):
        m = int(len(es) * speed)
        if m < 8:
            return -1.0, 0.0
        r = np.interp(np.arange(m) / speed, np.arange(len(es)), es)
        v, l0 = _ncc(eo, r)
        lags = np.arange(len(v)) + l0
        if offset is not None:
            v = np.where(np.abs(lags / _ENV_RATE - offset) <= 2.0, v, 0.0)
        i = int(np.argmax(v))
        return float(v[i]), lags[i] / _ENV_RATE

    tried = {float(s): best(float(s)) for s in SPEEDS}
    s0 = max(tried, key=lambda s: tried[s][0])
    for s in np.round(np.arange(s0 - 0.002, s0 + 0.00201, 0.0002), 5):
        tried[float(s)] = best(float(s))
    ranked = sorted(tried, key=lambda s: -tried[s][0])
    s1 = ranked[0]
    if tried[1.0][0] >= 0.97 * tried[s1][0]:            # x1.0 unless another speed is clearly better
        s1 = 1.0
    picks = [s1]                                        # then the next best, each 3e-4 apart, and x1.0
    for s in ranked:
        if len(picks) >= 4:
            break
        if all(abs(s - t) >= 3e-4 for t in picks):
            picks.append(s)
    if 1.0 not in picks:
        picks.append(1.0)
    return [(s, tried[s][1], tried[s][0]) for s in picks]


def coarse_align(suspect: np.ndarray, original: np.ndarray, rate: int,
                 offset: float | None = None) -> tuple[float, float, float]:
    """(speed, offset s, peak) of the best envelope lineup: see `coarse_candidates`."""
    return coarse_candidates(suspect, original, rate, offset)[0]


def _bandpass(x: np.ndarray, rate: int) -> np.ndarray:
    sos = butter(4, [300, min(4000, 0.45 * rate)], "bandpass", fs=rate, output="sos")
    return sosfiltfilt(sos, x)


def fine_lags(sus: np.ndarray, orig: np.ndarray, rate: int, offset: int,
              block_s: float = 1.0, search_s: float = 0.06) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per 1 s block of the suspect at q: the lag d (fractional samples) with suspect[q] ~
    orig[q + offset + d], by phase-transform cross-correlation in 0.3 to 4 kHz.
    Returns (block starts, lags, peak sharpness)."""
    L, W = int(block_s * rate), int(search_s * rate)
    sb, ob = _bandpass(sus, rate), _bandpass(orig, rate)
    nfft = 1 << int(math.ceil(math.log2(L + 2 * W)))
    f = np.fft.rfftfreq(nfft, 1 / rate)
    keep = (f >= 300) & (f <= 4000)
    qs, ds, ps = [], [], []
    for q in range(0, len(sus) - L + 1, L):
        o0 = q + offset - W
        if o0 < 0 or o0 + L + 2 * W > len(orig):
            continue
        a, b = sb[q:q + L], ob[o0:o0 + L + 2 * W]
        if np.std(a) < 1e-7 or np.std(b) < 1e-7:
            continue
        G = np.fft.rfft(b, nfft) * np.conj(np.fft.rfft(a, nfft))
        G = np.where(keep, G / (np.abs(G) + 1e-12), 0)
        r = np.fft.irfft(G, nfft)[:2 * W + 1]
        i = int(np.argmax(r))
        if 0 < i < 2 * W:
            y0, y1, y2 = r[i - 1], r[i], r[i + 1]
            den = y0 - 2 * y1 + y2
            frac = 0.5 * (y0 - y2) / den if den < 0 else 0.0
        else:
            frac = 0.0
        qs.append(q)
        ds.append(i + frac - W)
        ps.append(r[i] / (np.median(np.abs(r)) + 1e-12))
    return np.array(qs, float), np.array(ds, float), np.array(ps, float)


def _fit_line(q: np.ndarray, d: np.ndarray, w: np.ndarray, rate: int) -> tuple[float, float] | None:
    """Robust straight line d = a + b q through the block lags: Theil-Sen (the median of the
    pairwise slopes, so echoes and chance peaks in up to a quarter of the blocks do not pull it),
    then a weighted least-squares refit on the blocks within 0.25 ms of it."""
    ok = w > 4.0
    if ok.sum() < 2:
        return None
    qo, do = q[ok], d[ok]
    i, j = np.triu_indices(len(qo), 1)
    dq = qo[j] - qo[i]
    b = float(np.median((do[j] - do[i])[dq > 0] / dq[dq > 0])) if np.any(dq > 0) else 0.0
    a = float(np.median(do - b * qo))
    inl = ok & (np.abs(d - (a + b * q)) < 0.00025 * rate)
    if inl.sum() >= 3 and np.ptp(q[inl]) > 0:
        b, a = (float(v) for v in np.polyfit(q[inl], d[inl], 1, w=np.sqrt(w[inl])))
    return a, b


def _line_quality(q, d, w, line, rate) -> float:
    """How well a lineup holds: the summed sharpness of the blocks within 0.25 ms of its line."""
    if line is None:
        return 0.0
    a, b = line
    return float(np.sum(w[(w > 4.0) & (np.abs(d - (a + b * q)) < 0.00025 * rate)]))


def _stretch(x: np.ndarray, factor: float) -> np.ndarray:
    """x played `factor` times slower (longer by that factor), band-limited, ends padded."""
    if abs(factor - 1) < 1e-9:
        return x.copy()
    pad = 4096
    xp = np.concatenate([np.zeros(pad), x, np.zeros(pad)])
    y = resample(xp, int(round(len(xp) * factor)))
    p2 = int(round(pad * factor))
    return y[p2:p2 + int(round(len(x) * factor))]


@dataclass
class Lineup:
    """Where the suspect sits on the original's time line."""
    speed: float                 # suspect plays the original this many times faster
    offset: float                # original time (s) at the suspect's start
    mode: str                    # "resampled" (pitch moved with speed) or "tempo" (pitch kept)
    aligned: np.ndarray          # the suspect on the original's sample grid (zeros outside)
    lo: int                      # covered original samples [lo, hi)
    hi: int
    frames: np.ndarray | None = None   # tempo mode: suspect STFT frames on the original's frame grid
    okf: np.ndarray | None = None      # tempo mode: which of those frames were found


# ---------- reading ----------

@dataclass
class AudioReading:
    """Per audio bit: correlation `corr`, its noise scale `scale`, and z = corr / scale (0 = not
    read; + means bit 1; a bit expected to give under MIN_EXPECTED is not read). `decoy_z` holds the same for the decoy carriers; `presence` is the
    paired t of the real carrier's evidence energy against theirs (about 0 when no audio mark
    of this key is there)."""
    z: np.ndarray
    corr: np.ndarray
    scale: np.ndarray
    decoy_z: np.ndarray
    presence: float
    speed: float
    offset: float
    mode: str
    fit: float                    # residual programme energy / suspect energy in the band
    info: dict = field(default_factory=dict)
    expected: np.ndarray | None = None   # per bit: the z a carried bit is expected to give here
    raw_z: np.ndarray | None = None      # z before bits expected under MIN_EXPECTED are dropped

    @property
    def used(self) -> np.ndarray:
        return self.z != 0


def soft(z: np.ndarray) -> np.ndarray:
    """Soft bits in [-1, 1] as the picture's: tanh(z / kappa), kappa the median |z| of read bits."""
    used = z != 0
    kappa = max(float(np.median(np.abs(z[used]))) if used.any() else 1.0, 1e-3)
    return np.tanh(z / kappa)


def _bit_stats(Res: np.ndarray, Ts: list[np.ndarray], fb: np.ndarray, ok: np.ndarray,
               nb: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Per bit and carrier: z, whitened correlation, its noise scale; and per bit the real
    carrier's own whitened energy (the correlation a fully carried bit would give)."""
    v = uniform_filter(np.abs(Res) ** 2, size=(5, 9), mode="nearest") + 1e-30
    rv = np.abs(Res) ** 2 / v ** 2
    sel = ok & (fb < nb)
    counts = np.bincount(fb[sel], minlength=nb)[:nb]
    corr = np.zeros((len(Ts), nb))
    var = np.zeros((len(Ts), nb))
    for i, T in enumerate(Ts):
        num = np.sum(np.real(Res * np.conj(T)) / v, 0)
        vv = np.sum(rv * np.abs(T) ** 2, 0) / 2
        corr[i] = np.bincount(fb[sel], weights=num[sel], minlength=nb)[:nb]
        var[i] = np.bincount(fb[sel], weights=vv[sel], minlength=nb)[:nb]
    own = np.sum(np.abs(Ts[0]) ** 2 / v, 0)
    energy = np.bincount(fb[sel], weights=own[sel], minlength=nb)[:nb]
    keep = counts >= MIN_FRAMES
    scale = np.sqrt(var)
    z = np.where(keep[None, :] & (scale > 0), corr / np.where(scale > 0, scale, 1), 0.0)
    return (z, np.where(keep[None, :], corr, 0.0), np.where(keep[None, :], scale, 0.0),
            np.where(keep, energy, 0.0))


def _local_gain(R: np.ndarray, PX: np.ndarray) -> np.ndarray:
    """Least-squares complex gain over 9 bands x 5 frames: follows a compressor or a noise
    suppressor that changes the level faster than the one long filter can."""
    num = uniform_filter(np.real(R * np.conj(PX)), (9, 5), mode="nearest") + \
        1j * uniform_filter(np.imag(R * np.conj(PX)), (9, 5), mode="nearest")
    den = uniform_filter(np.abs(PX) ** 2, (9, 5), mode="nearest") + 1e-30
    return num / den


def _carrier_signals(original: np.ndarray, rate: int, key: bytes) -> list[np.ndarray]:
    """Time signals of the real carrier and each decoy, unmodulated, as the mono downmix of
    the marked channels' carriers (the reader works on the mean of all channels)."""
    two = original.reshape(len(original), -1).astype(np.float64)
    whichs = ["mark", *range(N_DECOYS)]
    out = [np.zeros(len(two)) for _ in whichs]
    for ch in _marked_channels(two.shape[1]):
        f, X = _stft(two[:, ch], rate)
        b = _band(f)
        S = 10 ** (LEVEL_DB / 20) * _shape(X)[b]
        for i, w in enumerate(whichs):
            full = np.zeros(X.shape, np.complex128)
            full[b] = S * carrier_chips(key, w, b.stop - b.start, X.shape[1])
            out[i] += _istft(full, rate, len(two)) / two.shape[1]
    return out


def _path(x: np.ndarray, y: np.ndarray, rate: int) -> np.ndarray:
    """One long filter h (centred, length NS) with y ~ x * h, from the Welch cross-spectrum."""
    ns = 1 << 16 if rate > 30000 else 1 << 15
    while ns > 4096 and len(x) < 12 * ns:
        ns //= 2
    _, sxy = csd(x, y, rate, nperseg=ns)
    _, sxx = welch(x, rate, nperseg=ns)
    H = sxy / (sxx + 1e-12 * sxx.max() + 1e-30)
    return np.roll(np.fft.irfft(H, ns), ns // 2)


def _apply(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    return fftconvolve(x, h)[len(h) // 2:len(h) // 2 + len(x)]


def _line_up_resampled(sus: np.ndarray, orig: np.ndarray, rate: int,
                       candidates: list[tuple[float, float, float]]) -> Lineup | None:
    """Try each coarse (speed, offset); keep the one whose 1 s blocks line up best on a
    straight line (x1.0 unless another is clearly better), refine its speed once more, and
    put the suspect on the original's sample grid."""
    found = []
    for speed, offset, _ in candidates:
        s1 = _stretch(sus, speed)                       # now at the original's pace
        off = int(round(offset * rate))
        q, d, w = fine_lags(s1, orig, rate, off)
        line = _fit_line(q, d, w, rate)
        if line is not None:
            found.append((_line_quality(q, d, w, line, rate), speed, off, line))
    if not found:
        return None
    best = max(found, key=lambda t: t[0])
    ones = [t for t in found if t[1] == 1.0 and t[0] >= 0.97 * best[0]]
    if ones:
        best = ones[0]
    _, speed, off, (a, b) = best                        # stretched[q] ~ orig[q + off + a + b q]
    if abs(b) > 2e-5:                                   # a speed between grid steps: measure again there
        speed2 = speed * (1 + b)
        s1 = _stretch(sus, speed2)
        off2 = int(round(off + a))
        q, d, w = fine_lags(s1, orig, rate, off2)
        line = _fit_line(q, d, w, rate)
        if line is not None and _line_quality(q, d, w, line, rate) >= 0.9 * best[0]:
            speed, off, (a, b) = speed2, off2, line
    total = speed * (1 + b)
    s2 = _stretch(sus, total) if abs(total - 1) > 1e-7 else sus.copy()
    start = off + a                                     # original sample at s2[0]
    k = int(round(start))
    aligned = np.zeros(len(orig))
    lo, hi = max(0, k), min(len(orig), k + len(s2))
    if hi - lo < rate:
        return None
    aligned[lo:hi] = s2[lo - k:hi - k]
    return Lineup(total, start / rate, "resampled", aligned, lo, hi)


def _line_up_tempo(sus: np.ndarray, orig: np.ndarray, rate: int, speed: float, offset: float) -> Lineup:
    """Pitch kept, tempo changed (e.g. a time-stretch): each original frame is found in the
    suspect by its own cross-correlation around where the speed puts it."""
    n, hop = _frame(rate)
    nf = len(orig) // hop + 1
    sb, ob = _bandpass(sus, rate), _bandpass(orig, rate)
    D = int(0.03 * rate)
    win = np.hanning(n + 1)[:-1]
    nfft = 1 << int(math.ceil(math.log2(2 * n + 2 * D)))
    frames = np.zeros((n // 2 + 1, nf), np.complex128)
    okf = np.zeros(nf, bool)
    obpad = np.concatenate([np.zeros(n // 2), ob, np.zeros(n)])
    for k0 in range(0, nf, 256):
        ks = np.arange(k0, min(nf, k0 + 256))
        c = ks * hop                                     # original centre
        p = np.round((c / rate - offset) / speed * rate).astype(int)   # suspect centre, predicted
        good = (p - n // 2 - D >= 0) & (p + n // 2 + D <= len(sus)) & (c + n // 2 <= len(orig)) & (c - n // 2 >= 0)
        ks, c, p = ks[good], c[good], p[good]
        if len(ks) == 0:
            continue
        oi = c[:, None] + np.arange(n)[None, :]          # padded index = c - n/2 + n/2
        A = obpad[oi] * win
        si = p[:, None] - n // 2 - D + np.arange(n + 2 * D)[None, :]
        B = sb[si]
        G = np.fft.rfft(B, nfft) * np.conj(np.fft.rfft(A, nfft))
        r = np.fft.irfft(G, nfft)[:, :2 * D + 1]
        e = np.sqrt(np.sum(A ** 2, 1) * np.sum(B ** 2, 1)) + 1e-12
        i = np.argmax(r, 1)
        strong = r[np.arange(len(i)), i] / e > 0.05
        pos = p - D + i                                  # suspect centre of the match
        idx = pos[:, None] - n // 2 + np.arange(n)[None, :]
        F = np.fft.rfft(sus[idx] * win, axis=1).T / win.sum()
        frames[:, ks[strong]] = F[:, strong]
        okf[ks[strong]] = True
    lo = int(np.flatnonzero(okf)[0] * hop) if okf.any() else 0
    hi = int(np.flatnonzero(okf)[-1] * hop) if okf.any() else 0
    return Lineup(speed, offset, "tempo", np.zeros(0), lo, hi, frames, okf)


def read(suspect: np.ndarray, original: np.ndarray, rate: int, key: bytes, n_bits_: int | None = None,
         offset: float | None = None, suspect_rate: int | None = None) -> AudioReading:
    """Read the audio bits of `suspect` against `original` (both (n,) or (n, channels) floats;
    `original` at `rate`, `suspect` at `suspect_rate`, default the same). `offset` is the
    original time (s) at the suspect's start when known (e.g. from the picture's time map)."""
    orig = _mono(original)
    sus = _mono(suspect)
    if suspect_rate and suspect_rate != rate:
        g = math.gcd(int(rate), int(suspect_rate))
        sus = resample_poly(sus, rate // g, suspect_rate // g)
    nb = n_bits(len(orig), rate) if n_bits_ is None else n_bits_
    cands = coarse_candidates(sus, orig, rate, offset)
    speed, off, peak = cands[0]
    carriers = _carrier_signals(original, rate, key)
    f, X0 = _stft(orig, rate)
    b = _band(f)
    fb = frame_bits(X0.shape[1], rate)
    n, hop = _frame(rate)

    tries = []
    lu = _line_up_resampled(sus, orig, rate, cands)
    if lu is not None:
        tries.append(_evidence_resampled(lu, orig, carriers, rate, b, fb, nb))
    if abs(speed - 1) > 0.004 or lu is None:
        tries.append(_evidence_tempo(_line_up_tempo(sus, orig, rate, speed, off), X0, carriers, rate, b, fb, nb))
    if not tries:
        z0 = np.zeros(nb)
        return AudioReading(z0, z0.copy(), z0.copy(), np.zeros((N_DECOYS, nb)), 0.0, speed, off, "none", 1.0,
                            dict(peak=peak), z0.copy(), z0.copy())
    best = min(tries, key=lambda t: t[1])               # the lineup that explains the programme best
    (z, corr, scale, energy), fit, lu_used = best
    used = z[0] != 0
    expected = np.where(scale[0] > 0, energy / np.where(scale[0] > 0, scale[0], 1), 0.0)
    if used.sum() >= 8:
        # The decoys were never embedded, so their z's spread is the null spread: calibrate on it
        # (neighbouring cells are correlated, so the per-cell noise scale alone is too small).
        null = math.sqrt(float(np.mean(z[1:, used] ** 2)))
        if null > 0:
            z, scale, expected = z / null, scale * null, expected / null
    presence = 0.0
    if used.sum() >= 8:
        diff = z[0, used] ** 2 - np.mean(z[1:, used] ** 2, 0)
        presence = float(np.mean(diff) / (np.std(diff, ddof=1) / math.sqrt(used.sum()) + 1e-12))
    # How much of the modelled mark is really there (from energies only: the real carrier's z^2
    # above the decoys', against the modelled z^2), and so the z each bit can be expected to give.
    # A bit expected to give under MIN_EXPECTED (a pause, a passage the noise drowns) is a coin
    # flip: it counts as not read. Signs and codewords play no part, so the bound still holds.
    strength = 0.0
    if used.sum() >= 8:
        gain2 = float(np.mean(z[0, used] ** 2 - np.mean(z[1:, used] ** 2, 0)))
        strength = math.sqrt(max(gain2, 0.0) / max(float(np.mean(expected[used] ** 2)), 1e-12))
    expected = strength * expected
    zout = np.where(used & (expected >= MIN_EXPECTED), z[0], 0.0)
    return AudioReading(zout, corr[0], scale[0], z[1:], presence, lu_used.speed, lu_used.offset, lu_used.mode,
                        float(fit), dict(peak=peak, strength=strength, fits={t[2].mode: float(t[1]) for t in tries}),
                        expected, z[0])


def _evidence_resampled(lu: Lineup, orig, carriers, rate, b, fb, nb):
    n, hop = _frame(rate)
    lo, hi = lu.lo, lu.hi
    h = _path(orig[lo:hi], lu.aligned[lo:hi], rate)
    pred = np.zeros(len(orig))
    pred[lo:hi] = _apply(orig, h)[lo:hi]
    _, R = _stft(lu.aligned, rate)
    _, PX = _stft(pred, rate)
    R, PX = R[b], PX[b]
    frames = np.arange(R.shape[1]) * hop
    ok = (frames - n // 2 >= lo) & (frames + n // 2 <= hi)
    g = _local_gain(R, PX)
    Res = R - g * PX
    Ts = []
    for c in carriers:
        cc = np.zeros(len(orig))
        cc[lo:hi] = _apply(c, h)[lo:hi]
        Ts.append(g * _stft(cc, rate)[1][b])
    fit = np.sum(np.abs(Res[:, ok]) ** 2) / (np.sum(np.abs(R[:, ok]) ** 2) + 1e-30)
    return _bit_stats(Res, Ts, fb, ok, nb), fit, lu


def _evidence_tempo(lu: Lineup, X0, carriers, rate, b, fb, nb):
    R = lu.frames[b]
    X = X0[b][:, :R.shape[1]]
    ok = lu.okf[:R.shape[1]]
    H = np.sum(R[:, ok] * np.conj(X[:, ok]), 1) / (np.sum(np.abs(X[:, ok]) ** 2, 1) + 1e-30)
    PX = H[:, None] * X
    g = _local_gain(R, PX)
    Res = np.where(ok[None, :], R - g * PX, 0)
    Ts = [np.where(ok[None, :], g * H[:, None] * _stft(c, rate)[1][b][:, :R.shape[1]], 0) for c in carriers]
    fit = np.sum(np.abs(Res[:, ok]) ** 2) / (np.sum(np.abs(R[:, ok]) ** 2) + 1e-30)
    fbb = fb[:R.shape[1]]
    return _bit_stats(Res, Ts, fbb, ok, nb), fit, lu
