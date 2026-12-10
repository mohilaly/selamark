"""Find whose copy a suspect video is.

0. Exact file: if the suspect is byte-for-byte an issued copy, say so.
1. Time: line the suspect up with the original on a per-frame activity track (survives crop,
   scaling, camcording and frame-rate changes; handles trims, re-cut pieces and small speed
   changes). A still with no motion is placed by the job's own patterns instead.
2. Space: for chosen frames, register the suspect onto the original with SIFT + homography
   (crop, scale, rotation, perspective, mirror).
3. Signal: residual = suspect - photometric fit of the original; correlate with each segment's
   pattern in the pass band to get a soft bit per tile per segment.
4. Identity: Tardos score per recipient, with a Chernoff bound on the chance that a recipient
   whose copy was not used scores that high. Verdicts:
   - exact copy: byte-for-byte an issued copy;
   - match: an issued copy met the threshold;
   - not enough evidence: even a perfect fit could not have met it (too short, too damaged);
   - mark not found: no codeword fits and the job's mark is not detectably there (decoy test);
   - no match: the job's mark is there but fits no issued copy (e.g. many copies mixed).
"""

from __future__ import annotations

import math
import multiprocessing as mp
import os
import sys
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from . import audio
from . import pattern as pt
from .embed import SOUND_VERSION, Manifest, Recipient, sha256
from .errors import DamagedKeyFile, OriginalDiffers, TooShort
from .keys import biases, codeword, log10_false_alarm_bound, score, score_parts
from .progress import CancelToken, Meter, Reporter
from .video import (
    SOUND_RATE,
    check_filters,
    probe,
    probe_sound,
    read_luma,
    read_sound,
    source_chain,
    working_size,
)

WORK_W = 640
TRACK = (64, 36)
SPEEDS = (1.0, 1.04, 1 / 1.04, 1.1, 1 / 1.1)
MIN_INLIERS = 15
N_DECOYS = 8
PLACE_PEAKS = 6  # moments a clip's motion fits alike that are looked at as pictures
PLACE_CLEAR = 0.7  # the picture settles a place only if no other fits this share as well
PLACE_TRIES = 48  # pictures compared at most, to place one suspect
READ_AT_LEAST = 480  # frames a trace reads, when the suspect has them: all of a short clip
PRESENT = 5.0  # presence t above which the mark counts as found
FOUND_LOG10 = -3.0  # ... or one recipient's score this unlikely by chance, over all recipients
STILL_MARGIN = 2.0  # a still excerpt is moved only if the real patterns beat every decoy set by this
STAGES = {"hash": 4, "align": 30, "read": 64, "score": 2}  # rough share of the time each takes
READ_COST = 30  # a frame read for the mark costs about this many frames merely decoded
TRACKS = 8  # recipients, strongest first, whose agreement per second is kept
SAMPLES = 6  # frames kept as examples of the mark, one per sixth of the suspect
SOUND_PIECE_S = 30.0  # the suspect's sound is read this much at a time
SOUND_MARGIN_S = 3.0  # with the original's sound this much either side of where the picture puts it
SOUND_MIN_S = 3.0  # a stretch of the suspect shorter than this is not read for its sound
SOUND_MAX_S = 600.0  # at most this much of the suspect's sound is read, spread over it
SOUND_PRESENT = 3.0  # the sound's bits are scored only if its presence test (no codeword) passes this
SOUND_SHARE = 0.2  # of the read stage, the share the sound takes when it is read


# ---------- 1. time ----------


def activity_track(
    path: Path,
    chain: str,
    tick: Callable[[float], None],
    start: float | None = None,
    frames: int | None = None,
    threads: int | None = None,
) -> np.ndarray:
    """Per frame: how much the centre of the picture changed, and how its brightness moved; from
    `start` seconds, at most `frames` frames (default: the whole file). `threads` caps the decoder
    for a track made beside a render (the same track)."""
    mean, diff, prev = [], [], None
    reader = read_luma(path, chain, TRACK, start=start, threads=threads)  # streamed: ~170k frames a feature
    try:
        for f in reader:
            tick(1)
            c = f[6:30, 10:54].astype(np.float32)  # centre, away from borders and bars
            mean.append(float(c.mean()))
            diff.append(0.0 if prev is None else float(np.abs(c - prev).mean()))
            prev = c
            if frames is not None and len(mean) >= frames:
                break
    finally:
        reader.close()
    if len(mean) < 2:
        raise TooShort(path)
    return np.stack([np.array(diff), np.r_[0.0, np.diff(mean)]])  # (2, n), raw


def suspect_chain(fps: Fraction) -> str:
    """How a suspect is read: on the original's clock, nothing else assumed about it."""
    return f"fps={fps.numerator}/{fps.denominator}"


class Memo(Protocol):
    """Where detect gets a file's SHA-256 and activity track. A caller that keeps them between
    checks (a search over many jobs) passes its own; each must be what the plain functions give.
    One with `alignments` and `registrations` dicts also keeps the time map and each frame's
    registration there, for the next job of the same film read in the same search."""

    def sha256(self, path: Path, tick: Callable[[float], None]) -> str: ...

    def track(self, path: Path, chain: str, tick: Callable[[float], None]) -> np.ndarray: ...


class Plain:
    """Compute every time."""

    def sha256(self, path: Path, tick: Callable[[float], None]) -> str:
        return sha256(path, tick)

    def track(self, path: Path, chain: str, tick: Callable[[float], None]) -> np.ndarray:
        return activity_track(path, chain, tick)


def _normalise(track: np.ndarray) -> np.ndarray:
    out = []
    for f in track:
        f = f - np.median(f)
        out.append(f / (np.std(f) + 1e-6))
    return np.stack(out)


def _resample(track: np.ndarray, speed: float) -> np.ndarray:
    """The suspect's track on the original's clock, if the suspect plays `speed` times faster."""
    n = track.shape[1]
    if speed == 1.0:
        return track
    t = np.arange(int(n * speed)) / speed
    return np.stack([np.interp(t, np.arange(n), ch) for ch in track])


def _ncc(signal: np.ndarray, window: np.ndarray) -> np.ndarray:
    """Normalised cross-correlation of window over signal, averaged over channels."""
    from scipy.signal import correlate  # imported on first use: SciPy takes a second to load

    n = window.shape[1]
    out = 0
    for s, w in zip(signal, window):
        w = w - w.mean()
        wn = np.linalg.norm(w) + 1e-9
        num = correlate(s, w, mode="valid", method="fft")
        cs, cs2 = np.cumsum(np.r_[0, s]), np.cumsum(np.r_[0, s * s])
        sums, sums2 = cs[n:] - cs[:-n], cs2[n:] - cs2[:-n]
        den = np.sqrt(np.maximum(sums2 - sums * sums / n, 1e-9)) * wn
        out = out + num / den
    return out / len(signal)


def _peaks(r: np.ndarray, guard: int, floor: float, limit: int) -> list[int]:
    """The best offsets of one window, each at least `guard` from the others and no worse than
    `floor`, best first, `limit` at most."""
    r, out = r.copy(), []
    while len(out) < limit:
        j = int(np.argmax(r))
        if r[j] < floor:
            break
        out.append(j)
        r[max(0, j - guard) : j + guard + 1] = -np.inf
    return out


def time_map(
    orig_track: np.ndarray,
    susp_track: np.ndarray,
    fps: float,
    tick: Callable[[float], None],
    strict: bool = False,
    ambiguous: list | None = None,
    confirm: Callable[[int, int], float] | None = None,
) -> tuple[np.ndarray, float]:
    """Original frame index for every suspect frame (-1 where unknown), and a match quality.

    Long windows (20 s) find the offset reliably; short ones (6 s) follow cuts in a re-edit.
    A window counts only if its best offset clearly beats every other offset. `strict`: a window
    that leaves no other offset to beat (as wide as the original, give or take 2 s) does not count
    either. `tick` hears the share of the windows done. `ambiguous`, if given, hears (start, end)
    of each window that fits well enough but at more than one moment (an original that repeats);
    the mapping is the same either way. `confirm`, if given, settles such a window by its picture:
    asked (suspect frame, original frame) for the window's middle at each moment it fits, it says
    how well the two pictures fit (0: not at all). The window counts where the picture fits, if
    it fits one moment clearly better than every other. Nothing here looks at a codeword.
    """
    n_s, n_o = susp_track.shape[1], orig_track.shape[1]
    votes: list[tuple[int, int, int, float]] = []  # (start, end, offset, ncc)
    plans = []
    for window_s, min_ncc in ((20.0, 0.45), (6.0, 0.6)):
        win = min(n_s, n_o, max(int(window_s * fps), 48))
        step = max(win // 2, 1)
        starts = list(range(0, max(n_s - win, 0) + 1, step))
        if starts[-1] != n_s - win and n_s > win:
            starts.append(n_s - win)
        plans.append((win, min_ncc, starts))
    n_windows = sum(len(starts) for _, _, starts in plans)
    guard = int(2 * fps)
    for win, min_ncc, starts in plans:
        for k in starts:
            tick(1 / n_windows)
            r = _ncc(orig_track, susp_track[:, k : k + win])
            j = int(np.argmax(r))
            rest = np.r_[r[: max(0, j - guard)], r[j + guard + 1 :]]
            if strict and not rest.size:
                continue
            second = float(rest.max()) if rest.size else -1.0
            if r[j] >= min_ncc and r[j] - second >= 0.08:
                votes.append((k, k + win, j - k, float(r[j])))
            elif r[j] >= min_ncc:
                if ambiguous is not None:
                    ambiguous.append((k, k + win))
                if confirm is not None:
                    mid = k + win // 2
                    fits = sorted(
                        ((confirm(mid, c + win // 2), c) for c in _peaks(r, guard, r[j] - 0.08, PLACE_PEAKS)),
                        reverse=True,
                    )
                    if fits and fits[0][0] > 0 and all(f < PLACE_CLEAR * fits[0][0] for f, _ in fits[1:]):
                        votes.append((k, k + win, fits[0][1] - k, float(r[fits[0][1]])))
    mapping = np.full(n_s, -1, dtype=np.int64)
    best = np.full(n_s, -np.inf)
    for a, b, off, q in votes:
        idx = np.arange(a, b)
        better = q > best[a:b]
        mapping[idx[better]] = idx[better] + off
        best[idx[better]] = q
    mapping[(mapping < 0) | (mapping >= n_o)] = -1
    quality = float(np.sum(np.where(mapping >= 0, best, 0.0)))
    return mapping, quality


def align(
    orig_track: np.ndarray,
    susp_track: np.ndarray,
    fps: float,
    tick: Callable[[float], None] = lambda f: None,
    strict: bool = False,
    ambiguous: list | None = None,
    confirm: Callable[[int, int], float] | None = None,
) -> tuple[np.ndarray, float]:
    """Best mapping over a few playback speeds. Returns (orig index per suspect frame, speed).
    `tick` hears the share of the work done; `strict` and `ambiguous` (at any speed) as in time_map.
    The speeds are tried side by side (each is a time map of its own, on SciPy's FFT) and weighed
    in their order, so the answer is the one trying them in turn gives. `confirm` as in time_map,
    asked by the suspect's own frame number; with it the speeds are tried one after another, the
    file's own speed first, so the pictures it may compare go to the likeliest speed."""
    o = _normalise(orig_track)
    lock = threading.Lock()

    def heard(f: float) -> None:
        with lock:
            tick(f / len(SPEEDS))

    def one(sp: float):
        twice = [] if ambiguous is not None else None
        last = susp_track.shape[1] - 1
        seen = None if confirm is None else (lambda i, oj: confirm(min(last, int(round(i / sp))), oj))
        mp_, q = time_map(o, _normalise(_resample(susp_track, sp)), fps, heard, strict, twice, seen)
        return mp_, q / sp, twice  # quality per suspect frame, comparable across speeds

    if confirm is not None:
        tried = [one(sp) for sp in SPEEDS]
    else:
        with ThreadPoolExecutor(len(SPEEDS), thread_name_prefix="selamark-align") as pool:
            tried = list(pool.map(one, SPEEDS))
    best = (None, 0.0, 1.0)
    for sp, (mp_, q, twice) in zip(SPEEDS, tried):
        if ambiguous is not None:
            ambiguous.extend(twice)
        if best[0] is None or q > best[1] * 1.05:
            best = (mp_, q, sp)
    mp, _, sp = best
    n = susp_track.shape[1]
    i = np.minimum(np.rint(np.arange(n) * sp).astype(np.int64), len(mp) - 1)
    return mp[i], sp


def picture_fit(
    suspect: Path,
    s_chain: str,
    ssize: tuple[int, int],
    original: Path,
    chain: str,
    osize: tuple[int, int],
    fps: float,
    tries: int = PLACE_TRIES,
) -> Callable[[int, int], float]:
    """`confirm` for `align`: how well suspect frame j fits original frame k as a picture (the
    inliers of `register`, 0 when it does not register), for `tries` pairs at most. It reads two
    frames and no key, so asking it cannot bias a verdict."""
    frames: dict[int, np.ndarray | None] = {}
    feats: dict[int, tuple | None] = {}
    seen: dict[tuple[int, int], float] = {}

    def one(path: Path, ch: str, size: tuple[int, int], n: int) -> np.ndarray | None:
        reader = read_luma(path, ch, size, start=n / fps if n else None)
        try:
            return next(reader, None)
        finally:
            reader.close()

    def confirm(j: int, k: int) -> float:
        if (j, k) not in seen:
            if len(seen) >= tries:
                return 0.0
            if j not in frames:
                frames[j] = one(suspect, s_chain, ssize, j)
            if k not in feats:
                o = one(original, chain, osize, k)
                feats[k] = None if o is None else _features(o)
            H, n_in = (None, 0) if frames[j] is None or feats[k] is None else register(frames[j], feats[k])
            seen[(j, k)] = float(n_in) if H is not None else 0.0
        return seen[(j, k)]

    return confirm


# ---------- 2. space ----------

_sift = None


def _features(img: np.ndarray):
    global _sift
    if _sift is None:
        _sift = cv2.SIFT_create(nfeatures=2000)
    return _sift.detectAndCompute(img, None)


def register(susp: np.ndarray, orig_feats) -> tuple[np.ndarray | None, int]:
    """Homography taking suspect pixels to original pixels, and its inlier count.

    Rejected unless the inliers are many and spread over the picture, so a fit on one logo or
    one patch of texture cannot pass.
    """
    kp_o, des_o = orig_feats
    best = (None, 0)
    if des_o is None or len(kp_o) < 8:
        return best
    area = susp.shape[0] * susp.shape[1]
    for flip in (False, True):
        img = cv2.flip(susp, 1) if flip else susp
        kp_s, des_s = _features(img)
        if des_s is None or len(kp_s) < 8:
            continue
        pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(des_s, des_o, k=2)
        good = [m for m, *rest in pairs if rest and m.distance < 0.75 * rest[0].distance]
        if len(good) < 12:
            continue
        src = np.float32([kp_s[m.queryIdx].pt for m in good])
        dst = np.float32([kp_o[m.trainIdx].pt for m in good])
        H, inl = cv2.findHomography(src, dst, cv2.USAC_MAGSAC, 2.5)
        if H is None or not np.isfinite(H).all():
            continue
        inl = inl.ravel().astype(bool)
        n_in = int(inl.sum())
        if n_in < MIN_INLIERS or cv2.contourArea(cv2.convexHull(src[inl])) < 0.05 * area:
            continue
        if n_in > best[1]:
            if flip:
                w = susp.shape[1]
                F = np.array([[-1, 0, w - 1], [0, 1, 0], [0, 0, 1]], np.float64)
                H = H @ F
            best = (H, n_in)
        if best[1] >= 40:
            break
    return best


# ---------- 3. signal ----------


@dataclass
class SegStats:
    c: np.ndarray
    d: np.ndarray
    frames: int = 0


def frame_evidence(
    susp: np.ndarray,
    orig: np.ndarray,
    H: np.ndarray,
    pats: np.ndarray,
    keep: np.ndarray,
    tiles: np.ndarray,
    split=None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Correlation and its noise scale for each pattern (real first, then decoys) and tile.
    `split`: the tiles taken apart (`pattern.split_tiles`), when the caller has them."""
    r = residual(susp, orig, H, keep)
    if r is None:
        return None
    c, d = tile_evidence(*r, pats, tiles, split)
    if not (np.isfinite(c).all() and np.isfinite(d).all()):
        return None
    return c, d


def tile_evidence(
    rb: np.ndarray, shape: np.ndarray, s2: float, pats: np.ndarray, tiles: np.ndarray, split=None
) -> tuple[np.ndarray, np.ndarray]:
    """For each pattern and tile: how the residual `rb` goes with the mark expected there
    (bandpass(shape * pattern * tile)), and that expectation's own energy times the residual's
    power `s2`.

    Measured one by one that is a band-pass of the whole grid for every pattern and tile: 36 for
    four tiles, 576 for sixty-four. The band-pass is its own transpose, so the residual is passed
    once and each tile's sum taken from it; and a tile is a row profile times a column profile,
    so the few waves the band-pass lets through are summed across for each column of tiles and
    then down for each row. The numbers are the same to about one part in a million.
    """
    split = split if split is not None else pt.split_tiles(tiles)
    c, d = np.zeros((len(pats), len(tiles))), np.zeros((len(pats), len(tiles)))
    if split is None:  # windows of some other kind: one by one
        for i, pat in enumerate(pats):
            for k, wt in enumerate(tiles):
                tb = pt.bandpass(shape * pat * wt)
                c[i, k], d[i, k] = float(np.sum(rb * tb)), s2 * float(np.sum(tb * tb))
        return c, d
    cols, rows, index = split
    gh, gw = shape.shape
    across, down, weight = pt.band_waves(gw, gh)
    marks = shape[None] * np.asarray(pats, np.float32)  # (patterns, gh, gw)
    held = pt.bandpass(rb)[None] * marks
    # For each column of tiles: every row of the grid summed across, against the residual and
    # against each wave. Then each row of tiles sums those down.
    with_rb = [
        np.matmul(held[:, :, x0:x1], prof.astype(np.float64)) for x0, x1, prof in cols
    ]  # (patterns, gh)
    waves = [
        np.matmul(marks[:, :, x0:x1], prof[:, None] * across[x0:x1]) for x0, x1, prof in cols
    ]  # (patterns, gh, n)
    for k, (row, col, scale) in enumerate(index):
        y0, y1, prof = rows[row]
        c[:, k] = scale * (with_rb[col][:, y0:y1] @ prof.astype(np.float64))
        spectrum = np.matmul(down[:, y0:y1] * prof[None, :], waves[col][:, y0:y1, :])  # (patterns, m, n)
        d[:, k] = s2 * scale * scale * np.einsum("pmn,mn->p", spectrum.real**2 + spectrum.imag**2, weight)
    return c, d


@lru_cache(maxsize=4)
def _gain_terms(gw: int, gh: int) -> np.ndarray:
    """1, x, y, x^2, xy, y^2 over the grid (x and y from -1 to 1): what a gain may be made of."""
    y, x = np.mgrid[0:gh, 0:gw].astype(np.float32)
    x, y = x / gw * 2 - 1, y / gh * 2 - 1
    return np.stack([np.ones_like(x), x, y, x * x, x * y, y * y])


def residual(susp: np.ndarray, orig: np.ndarray, H: np.ndarray, keep: np.ndarray):
    """What the suspect frame holds beyond the registered original, on the grid:
    (band-passed residual, expected shape of the mark, residual power), or None.

    The photometric fit is robust: grid cells the original cannot explain (a black box or
    blur over the names, burned-in subtitles, a logo) are found, widened and left out, and
    the frame is judged on the rest. It is one brightness curve for the whole picture, times a
    gain that varies smoothly over it: a filmed screen is brighter in the middle than at its
    edges (vignette, an uneven backlight), and without the gain what one curve leaves behind
    is leftover picture, many times the mark. The gain is a quadratic over the picture (six
    numbers): it bends once across the frame, where the mark's pattern has 2 to 14 cycles, so
    it cannot follow the mark.
    """
    h, w = orig.shape
    gh, gw = keep.shape
    s_w = cv2.warpPerspective(susp.astype(np.float32), H, (w, h), flags=cv2.INTER_LINEAR)
    valid = cv2.warpPerspective(np.ones_like(susp, np.float32), H, (w, h), flags=cv2.INTER_LINEAR)
    valid = cv2.erode((valid > 0.999).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(np.float32)
    # Work on the grid: the mark is low-frequency, and fine detail lost to scaling or blur
    # must not bias the photometric fit.
    v_g = pt.to_grid(valid, gw, gh)
    o_g = pt.to_grid(orig, gw, gh)
    s_g = pt.to_grid(s_w * valid, gw, gh) / np.maximum(v_g, 1e-6)
    full = (v_g > 0.98) & (keep > 0.5)  # the name cards differ per copy: leave them out
    base = full & (o_g > 18) & (o_g < 240)
    sel = base
    gain = np.ones_like(o_g)
    for _ in range(3):
        if sel.sum() < 0.15 * gw * gh:
            return None
        ov, sv = o_g[sel], (s_g / gain)[sel]
        A = np.stack([np.ones_like(ov), ov, ov * ov], 1)
        coef, *_ = np.linalg.lstsq(A, sv, rcond=None)
        if not np.isfinite(coef).all():
            return None
        curve = coef[0] + coef[1] * o_g + coef[2] * o_g * o_g
        # How much brighter or darker than the curve the suspect is, over the picture: least
        # squares on the cells kept.
        terms = _gain_terms(gw, gh)
        g, *_ = np.linalg.lstsq(np.stack([(t * curve)[sel] for t in terms], 1), s_g[sel], rcond=None)
        if not np.isfinite(g).all():
            return None
        gain = np.clip(np.tensordot(g.astype(np.float32), terms, axes=1), 0.3, 3.0)
        fit = curve * gain
        err = np.abs(s_g - fit)
        typical = 1.4826 * float(np.median(err[sel])) + 0.5
        bad = cv2.dilate(
            (err > 4 * typical).astype(np.uint8) & full.astype(np.uint8), np.ones((5, 5), np.uint8)
        ).astype(bool)
        new = base & ~bad
        if (new == sel).all():
            break
        sel = new
    full = full & ~bad
    # The registered original must explain what is left: the residual is the mark plus
    # noise, not leftover picture from a bad registration.
    if sel.sum() < 0.15 * gw * gh or np.corrcoef(fit[sel], s_g[sel])[0, 1] < 0.85:
        return None
    r_g = np.where(full, s_g - fit, 0.0).astype(np.float32)
    win = full.astype(np.float32)
    win = cv2.GaussianBlur(win, (0, 0), 1.5) * win
    if win.sum() < 0.15 * gw * gh:
        return None
    slope = np.maximum(coef[1] + 2 * coef[2] * o_g, 0) * gain
    shape = pt.visibility_mask(o_g) * keep * slope * win
    rb = pt.bandpass(r_g * win)
    s2 = float(np.mean(rb[win > 0] ** 2)) + 1e-6
    if not (np.isfinite(rb).all() and np.isfinite(shape).all()):
        return None
    return rb, shape, s2


# ---------- reading many frames: one segment's frames at a time, on worker processes ----------
#
# A frame's registration and evidence are the slow part of a read (SIFT, and 36 band-passed
# correlations). A long file is read on worker processes, each taking one segment's frames at a
# time in its own main thread, exactly as this process would: OpenCV's warp gives a (very slightly)
# different picture when its own thread pool is busy, so threads sharing one pool would change the
# numbers, and processes do not. The results are taken in the suspect's order, so the sums, the
# registration reused after a failed one and the examples kept are exactly those of a one-by-one
# read.

POOL_MIN_FRAMES = 240  # fewer frames than this are read here: starting workers costs a second or two


def pool_min_frames() -> int:
    """POOL_MIN_FRAMES, or SELAMARK_POOL_MIN_FRAMES (the self-test reads a short clip on workers)."""
    try:
        return max(0, int(os.environ["SELAMARK_POOL_MIN_FRAMES"]))
    except (KeyError, ValueError):
        return POOL_MIN_FRAMES


def read_workers() -> int:
    """Worker processes for a long read: all but two cores (the two decoders), at most 12.
    SELAMARK_READ_WORKERS sets it (1: read in this process)."""
    try:
        return max(1, int(os.environ["SELAMARK_READ_WORKERS"]))
    except (KeyError, ValueError):
        return max(1, min(12, (os.cpu_count() or 2) - 2))


def _watch_parent(pid: int) -> None:
    """End this worker when the process that started it ends (killed, crashed): a worker never
    outlives its read."""
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            os._exit(0)

        def wait() -> None:
            k32.WaitForSingleObject(handle, 0xFFFFFFFF)
            os._exit(0)
    else:

        def wait() -> None:
            import time

            while os.getppid() == pid:
                time.sleep(0.5)
            os._exit(0)

    threading.Thread(target=wait, daemon=True, name="selamark-parent-watch").start()


class _Job:
    """One read's job: its key, grid, keep mask and tiles, and a few segments' patterns. Each reader
    has its own, so reads in one process (two searches, two threads) never see each other's."""

    def __init__(self, key: bytes, gw: int, gh: int, keep: np.ndarray, tiles: np.ndarray):
        self.key, self.gw, self.gh, self.keep, self.tiles = key, gw, gh, keep, tiles
        self.split = pt.split_tiles(tiles)  # once for the read: every frame's tiles are measured together
        self.pats: dict[int, np.ndarray] = {}

    def patterns(self, seg: int) -> np.ndarray:
        """A segment's real pattern, then its decoys; the last few kept."""
        if seg not in self.pats:
            if len(self.pats) >= 8:
                self.pats.pop(next(iter(self.pats)))
            self.pats[seg] = np.stack(
                [pt.segment_pattern(self.key, seg, self.gw, self.gh)]
                + [pt.decoy_pattern(self.key, i, seg, self.gw, self.gh) for i in range(N_DECOYS)]
            )
        return self.pats[seg]

    def read_segment(self, seg: int, frames: list) -> list:
        """For each (suspect frame, original frame, registration or None, whether to register it
        here): (the registration, the frame's evidence with it or None)."""
        out = []
        for s, o, H, find in frames:
            if find:
                H = register(s, _features(o))[0]
            ev = (
                frame_evidence(s, o, H, self.patterns(seg), self.keep, self.tiles, self.split)
                if H is not None
                else None
            )
            out.append((H, ev))
        return out


# A pool worker reads for the one reader that started it: its job is set once, when it starts.
_worker_job: _Job | None = None

# What tells the maths library under numpy how many threads to use (OpenBLAS, MKL, Apple's Accelerate).
MATHS_THREADS = ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")


def _one_maths_thread_each() -> None:
    """Workers started from here on do their sums on one thread each: a worker is one of up to
    twelve, and left alone the maths library gives every one of them a thread for each core. It
    reads this when it loads, so it is said in the environment the workers are born with; a number
    someone set is kept. This process has its library loaded already and is not changed."""
    for name in MATHS_THREADS:
        os.environ.setdefault(name, "1")


def _start_worker(key: bytes, gw: int, gh: int, keep: np.ndarray, tiles: np.ndarray, parent: int) -> None:
    global _worker_job
    cv2.setNumThreads(1)  # one of up to twelve workers: its picture work stays on its own thread too
    _worker_job = _Job(key, gw, gh, keep, tiles)
    _watch_parent(parent)


@contextmanager
def _one_picture_thread():
    """Frames read in this process are read as a worker reads them, with OpenCV on one thread. On
    more, its picture work gives numbers that differ in the ninth digit: a trace's numbers would
    depend on whether workers read it and on how many cores the machine has."""
    was = cv2.getNumThreads()
    cv2.setNumThreads(1)
    try:
        yield
    finally:
        cv2.setNumThreads(was)


def _read_in_worker(seg: int, frames: list) -> list:
    return _worker_job.read_segment(seg, frames)


class _SegmentReader:
    """Reads one segment's frames at a time, here or on worker processes for a long read."""

    def __init__(self, frames: int, key: bytes, gw: int, gh: int, keep: np.ndarray, tiles: np.ndarray):
        n = read_workers()
        self.pool = None
        self.job = _Job(key, gw, gh, keep, tiles)
        # A daemonic process may not start children (Python's rule): it reads here.
        if frames >= pool_min_frames() and n > 1 and not mp.current_process().daemon:
            _one_maths_thread_each()
            self.pool = ProcessPoolExecutor(
                n,
                mp.get_context("spawn"),
                initializer=_start_worker,
                initargs=(key, gw, gh, keep, tiles, os.getpid()),
            )
        self.depth = 3 * n

    def submit(self, seg: int, frames: list) -> Future:
        if self.pool is not None:
            return self.pool.submit(_read_in_worker, seg, frames)
        f: Future = Future()
        with _one_picture_thread():
            f.set_result(self.job.read_segment(seg, frames))
        return f

    def close(self) -> None:
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)


def film_to_read(m: Manifest, original: Path | None, reference: Path | None) -> tuple[Path, str, bool]:
    """The film a read of the original uses, the chain it is read through, and whether it is the job's
    saved reference: `reference` when one was opened (`sela_mark.reference.opened`), read through its
    own chain; else the original (given, or where the key file says)."""
    if reference is not None:
        if m.reference is None:
            raise ValueError(f"job {m.job} has no saved reference")
        return Path(reference), m.reference["chain"], True
    original = Path(original or m.source)
    return original, m.chain or source_chain(probe(original), m.settings.get("pre_filter")), False


def _needs_reference(m: Manifest, original: Path | None, reference: Path | None) -> bool:
    """Whether a read must open the job's saved reference: none was given, the original is not where it
    was said to be, and the job has one."""
    return reference is None and m.reference is not None and not Path(original or m.source).exists()


def mark_residual(
    manifest_path: Path,
    suspect: Path,
    original: Path | None,
    suspect_frame: int,
    original_frame: int,
    reference: Path | None = None,
) -> np.ndarray | None:
    """What one suspect frame holds beyond the original frame it lines up with, read as detect
    reads it: the band-passed residual on the mark's grid (gh, gw), in grey levels, 0 over the
    name cards and wherever the original cannot explain the picture. Frames count on the
    original's clock. None when the two frames cannot be lined up. `reference`: an opened saved
    reference to read in place of the original; with none, the job's own is opened when the original
    is not found."""
    m = Manifest.load(manifest_path)
    if _needs_reference(m, original, reference):
        from .reference import opened

        with opened(manifest_path) as ref:
            return mark_residual(manifest_path, suspect, None, suspect_frame, original_frame, ref)
    original, chain, _ = film_to_read(m, original, reference)
    fps = Fraction(m.fps)
    check_filters(chain)
    frames = []
    for path, ch, f in (
        (suspect, f"fps={fps.numerator}/{fps.denominator}", suspect_frame),
        (original, chain, original_frame),
    ):
        reader = read_luma(path, ch, working_size(probe(path), WORK_W), start=float(f / fps))
        try:
            frames.append(next(reader, None))
        finally:
            reader.close()
    s, o = frames
    if s is None or o is None:
        return None
    H, _ = register(s, _features(o))
    if H is None:
        return None
    gw, gh = pt.grid_size(m.width, m.height)
    r = residual(s, o, H, pt.keep_mask(gw, gh, m.exclude))
    return None if r is None else r[0]


def _soft_bits(y: np.ndarray) -> np.ndarray:
    """The soft bits to three decimals for the evidence. A bit read faintly keeps its sign (0.001 at
    the least): 0 means only "not read", so the bits shown are the bits the scores were made from."""
    s = np.round(y, 3)
    return np.where((s == 0) & (y != 0), np.copysign(0.001, y), s)


def recipient_code(manifest_path: Path, recipient_id: str) -> np.ndarray | None:
    """The hidden code one recipient's copy carries: +1 or -1 for each segment and tile, as
    (segments, tiles). It is the sign the segment's pattern was painted with in that tile, and
    what a soft bit read from a file (`Evidence.soft`) is held against. None when the job has no
    such recipient."""
    m = Manifest.load(manifest_path)
    if not any(r.id == recipient_id for r in m.recipients):
        return None
    n_tiles = int(m.settings.get("tiles_x", 1)) * int(m.settings.get("tiles_y", 1))
    p = biases(m.key, m.n_bits, m.settings.get("tardos_cutoff", 0.05))
    return np.where(codeword(m.key, recipient_id, p), 1, -1).astype(np.int8).reshape(-1, n_tiles)


def mark_given(
    manifest_path: Path,
    original: Path | None,
    original_frame: int,
    recipient_id: str,
    reference: Path | None = None,
) -> np.ndarray | None:
    """The hidden mark one recipient's copy was given at one frame of the original: what `embed`
    added to the picture there, on the mark's grid (gh, gw), in grey levels, band-passed as
    `mark_residual` is so the two can be laid side by side. It is made from the key and the
    original alone, so it says what the copy was given and nothing about any file. None when the
    job has no such recipient or the frame cannot be read."""
    code = recipient_code(manifest_path, recipient_id)
    m = Manifest.load(manifest_path)
    seg, pos = divmod(original_frame, m.seg_frames)
    if code is None or not 0 <= seg < len(code):
        return None
    if _needs_reference(m, original, reference):
        from .reference import opened

        with opened(manifest_path) as ref:
            return mark_given(manifest_path, None, original_frame, recipient_id, ref)
    original, chain, _ = film_to_read(m, original, reference)
    fps = Fraction(m.fps)
    check_filters(chain)
    reader = read_luma(
        original, chain, working_size(probe(original), WORK_W), start=float(original_frame / fps)
    )
    try:
        o = next(reader, None)
    finally:
        reader.close()
    if o is None:
        return None
    gw, gh = pt.grid_size(m.width, m.height)
    tiles = pt.tile_windows(gw, gh, int(m.settings.get("tiles_x", 1)), int(m.settings.get("tiles_y", 1)))
    gain = float(m.settings.get("alpha", 1.2)) * pt.ramp(
        pos, m.seg_frames, int(m.settings.get("ramp_frames", 3))
    )
    field_ = (
        gain
        * pt.visibility_mask(pt.to_grid(o, gw, gh))
        * pt.keep_mask(gw, gh, m.exclude)
        * pt.segment_pattern(m.key, seg, gw, gh)
        * np.tensordot(code[seg].astype(np.float32), tiles, axes=1)
    )
    return pt.bandpass(field_)


def still_offset(
    suspect: Path,
    s_chain: str,
    ssize,
    n_s: int,
    original: Path,
    chain: str,
    osize,
    n_orig: int,
    key: bytes,
    gw: int,
    gh: int,
    keep: np.ndarray,
    tiles: np.ndarray,
    sf: int,
    rf: int,
    log,
    tick: Callable[[float], None],
) -> int:
    """Where a suspect of a still picture starts in the original, found from the job's segment
    patterns alone (no codeword), so a trimmed excerpt still lines up.

    Each candidate start is scored by the sign-free energy of the real patterns it predicts.
    The same search is run with each decoy pattern set, and the best real start is kept only
    if it beats every decoy set's own best start; otherwise the start is taken as 0. So an
    unmarked file gains nothing from the search, and the presence test stays fair.
    """
    if n_s < 3 * sf or n_orig - n_s < sf // 2:
        return 0  # too short to place, or no room to be trimmed
    reader = read_luma(original, chain, osize)
    try:
        o = next(reader, None)
    finally:
        reader.close()
    if o is None:
        return 0
    feats = _features(o)
    step = max(1, sf // 6)
    pick = set(np.unique(np.linspace(0, n_s - 1, min(240, n_s)).round().astype(int)).tolist())
    q = {}  # suspect frame -> band-passed residual times mark shape
    lastH = None
    reader = read_luma(suspect, s_chain, ssize)
    try:
        for j, frame in enumerate(reader):
            tick(1)
            if j not in pick:
                continue
            H, _ = register(frame, feats)
            H = H if H is not None else lastH
            if H is None:
                continue
            lastH = H
            r = residual(frame, o, H, keep)
            if r is not None:
                rb, shape, s2 = r
                q[j] = pt.bandpass(rb) * shape / math.sqrt(s2)  # the band-pass filter is self-adjoint
    finally:
        reader.close()
    if len(q) < 8:
        return 0
    offsets = list(range(0, n_orig - n_s + 1, step))
    n_segs = math.ceil(n_orig / sf)
    sets = 1 + N_DECOYS
    js = sorted(q)
    jarr = np.array(js)
    # Correlation of each kept frame with each segment's pattern, per tile, for the few segments
    # the suspect spans at the current offset: a window that slides along the original, so a
    # feature-length original never needs all its segments at once. Each segment is computed
    # once, and the tick between segments carries the cancel check.
    span = (jarr[-1] - jarr[0]) // sf + 3
    corr = np.zeros((sets, span, len(js), len(tiles)), np.float32)
    made = -1  # segments 0..made are computed
    per_seg = n_s / max(1, n_segs)  # the compare's share of the ticks, per segment

    def make(seg: int) -> None:
        tick(per_seg)
        pats = [pt.segment_pattern(key, seg, gw, gh)] + [
            pt.decoy_pattern(key, i, seg, gw, gh) for i in range(N_DECOYS)
        ]
        for a, pat in enumerate(pats):
            pw = pat[None] * tiles
            for b, j in enumerate(js):
                corr[a, seg % span, b] = np.tensordot(pw, q[j], axes=([1, 2], [0, 1]))

    best = np.full(sets, -np.inf)
    arg = np.zeros(sets, np.int64)
    for off in offsets:
        mo = jarr + off
        seg, pos = mo // sf, mo % sf
        ok = (rf <= pos) & (pos < sf - rf) & (seg < n_segs)
        if ok.sum() < 4:
            continue
        while made < seg[ok].max():
            made += 1
            make(made)
        e = np.sum(corr[:, seg[ok] % span, np.flatnonzero(ok)] ** 2, axis=(1, 2)) / ok.sum()
        better = e > best
        best[better], arg[better] = e[better], off
    # A clear margin over every decoy set, so chance alone almost never moves the start.
    if not np.isfinite(best[0]) or best[0] <= STILL_MARGIN * best[1:].max():
        log("  Could not place the still excerpt; assuming it starts at the original's first frame.")
        return 0
    log(f"  Still excerpt placed {arg[0]} frames into the original by its pattern.")
    return int(arg[0])


def frames_to_read(by_seg: dict[int, list[int]], mapping, frames_per_segment: int) -> dict[int, int]:
    """Suspect frame -> original frame, for the frames the mark is read from: `frames_per_segment`
    spread over each segment's lined-up frames, and more where that would leave fewer than
    READ_AT_LEAST in all (a clip of a few seconds has every frame read)."""
    if not by_seg:
        return {}
    per = max(frames_per_segment, math.ceil(READ_AT_LEAST / len(by_seg)))
    want: dict[int, int] = {}
    for js in by_seg.values():
        pick = np.linspace(0, len(js) - 1, min(per, len(js))).round().astype(int)
        for i in np.unique(pick):
            want[js[i]] = int(mapping[js[i]])
    return want


def unnamed_verdict(could_name: bool, presence: float, best_log10: float, n_rec: int) -> str:
    """What a trace that names nobody says. `could_name`: enough was read that a perfect fit
    would have named someone. `presence`: the test that looks at no codeword. `best_log10`: the
    bound of the recipient who fits best. A score a thousand times past chance (over all the
    recipients) shows the job's mark as surely as the presence test does: such a file is too
    damaged to name anyone, not unmarked. Either way nobody is named and nobody is cleared."""
    if not could_name:
        return "not enough evidence"
    if presence >= PRESENT:
        return "no match"
    if best_log10 <= FOUND_LOG10 - math.log10(max(1, n_rec)):
        return "not enough evidence"
    return "mark not found"


# ---------- 4. identity ----------


@dataclass
class Evidence:
    """What a viewer needs to show a trace: plain lists, so it serialises as it is.

    Frames count on the original's clock (`fps`). Segment k holds original frames
    k*seg_frames to (k+1)*seg_frames - 1 and carries one hidden bit per tile.
    """

    fps: str
    seg_frames: int
    n_frames: int  # the original's length
    suspect_frames: int  # the suspect's length, on the original's clock
    time_map: list[list[int]]  # [suspect frame, original frame or -1], one per second of the suspect
    covered: list[int]  # per segment: suspect frames lined up inside it (0: not in the suspect)
    read: list[int]  # per segment: frames the mark was read from
    energy: list[float]  # per segment: sum of its squared soft bits, how much it can say
    agreement: dict[str, list[float]]  # recipient id -> per segment share of their score (strongest rows)
    samples: list[list[int]]  # [suspect frame, original frame] of a few frames that carried the mark well
    exact: bool = False  # byte-for-byte an issued copy: nothing was read, the file itself is the proof
    soft: list[list[float]] = field(default_factory=list)  # per segment, per tile: the bit as read, -1 to 1
    #                                 (above 0 reads as +1 of `recipient_code`; 0: not read). Empty for an exact copy.


@dataclass
class Result:
    verdict: str  # "exact copy", "match", "no match", "mark not found", "not enough evidence"
    usable_bits: int
    total_bits: int
    mapped_frames: int
    speed: float = 1.0
    epsilon: float = 1e-6
    tests: int = 1
    presence: float = 0.0  # how clearly this job's hidden mark is in the file (t, about 0 if not)
    rows: list[dict] = field(default_factory=list)
    accused: list[str] = field(default_factory=list)
    evidence: Evidence | None = None
    used_reference: bool = False  # read against the job's saved reference: its original film was not found
    # The sound, when the job marked it: "" it did not; else "used" (its bits are in the score),
    # "not found" (read, but its mark is not clearly there: nothing added), "no sound" (the file
    # has none), "not placed" (the picture placed no stretch long enough to read its sound),
    # "needs original" (read against the saved reference, whose sound is not exact enough to stand
    # in for the original's: the sound mark's place is counted from the original's first sample).
    sound: str = ""
    sound_bits: int = 0  # bits read from the sound and scored (0 unless "used")
    sound_bits_total: int = 0  # bits the sound holds over the stretches read
    sound_presence: float = 0.0  # how clearly the job's sound mark is there (t, about 0 if not)


def exact_evidence(m: Manifest) -> Evidence:
    """An issued file, unchanged: every frame is the original's own, one for one."""
    n, sf = m.n_frames, m.seg_frames
    n_segs = math.ceil(n / sf)
    step = max(1, round(float(Fraction(m.fps))))
    mids = [min(n - 1, round((k + 0.5) * n_segs / SAMPLES) * sf + sf // 2) for k in range(SAMPLES)]
    return Evidence(
        m.fps,
        sf,
        n,
        n,
        [[j, j] for j in range(0, n, step)],
        [sf] * (n_segs - 1) + [n - sf * (n_segs - 1)],
        [0] * n_segs,
        [0.0] * n_segs,
        {},
        [[o, o] for o in dict.fromkeys(mids)],
        exact=True,
    )


def exact_result(m: Manifest, r: Recipient, epsilon: float = 1e-6, tests: int = 1) -> Result:
    """The verdict for a file that is byte-for-byte the copy issued to `r`: no mark is read."""
    res = Result(
        "exact copy",
        0,
        m.n_bits,
        0,
        epsilon=epsilon,
        tests=tests,
        accused=[r.name],
        evidence=exact_evidence(m),
    )
    res.rows.append(dict(id=r.id, name=r.name, exact=True))
    return res


def sound_stretches(
    mapping: np.ndarray,
    speed: float,
    fps: float,
    piece_s: float = SOUND_PIECE_S,
    min_s: float = SOUND_MIN_S,
    max_s: float = SOUND_MAX_S,
) -> list[tuple[int, int, int]]:
    """The stretches of the suspect whose sound is read: (first suspect frame, frame past the
    last, the original frame at the first). Each is one unbroken run of the time map (no cut in
    it), at most `piece_s` long and at least `min_s`; at most `max_s` in all, spread evenly over
    the suspect. Chosen from the time map alone: no codeword."""
    runs, j, n = [], 0, len(mapping)
    while j < n:
        if mapping[j] < 0:
            j += 1
            continue
        j0, mo0 = j, int(mapping[j])
        while j < n and mapping[j] >= 0 and abs(mapping[j] - (mo0 + (j - j0) * speed)) <= 2:
            j += 1
        runs.append((j0, j, mo0))
    step, least = max(1, round(piece_s * fps)), round(min_s * fps)
    pieces = []
    for j0, j1, mo0 in runs:
        for a in range(j0, j1, step):
            b = min(j1, a + step)
            if b - a >= least:
                pieces.append((a, b, int(round(mo0 + (a - j0) * speed))))
    most = max(1, int(max_s // piece_s))
    if len(pieces) > most:
        pieces = [pieces[i] for i in np.unique(np.linspace(0, len(pieces) - 1, most).round().astype(int))]
    return pieces


def _sound_pieces(suspect: Path, original: Path, stretches, speed: float, fps: float):
    """For `audio.read_pieces`: each stretch's sound, and the original's sound where the picture
    puts it, SOUND_MARGIN_S either side; only those stretches are decoded."""
    s_sound, o_sound = probe_sound(suspect), probe_sound(original)
    s_delay, o_delay = probe(suspect).av_delay, probe(original).av_delay
    rate, hop = SOUND_RATE, audio.hop(SOUND_RATE)
    for j0, j1, mo0 in stretches:
        a = round((s_delay + j0 / fps) * rate)
        b = round((s_delay + j1 / fps) * rate)
        if b - a < rate:
            continue
        sus = read_sound(suspect, s_sound, a, b - a)
        at = (o_delay + mo0 / fps) * rate  # the original's sample at the stretch's start
        o0 = max(0, int((at - SOUND_MARGIN_S * rate) // hop * hop))
        o1 = int(at + (b - a) * max(speed, 1.0) + SOUND_MARGIN_S * rate)
        orig = read_sound(original, o_sound, o0, o1 - o0)
        yield sus, orig, o0, (at - o0) / rate


def read_sound_mark(
    m: Manifest,
    suspect: Path,
    original: Path,
    mapping: np.ndarray,
    speed: float,
    log,
    tick: Callable[[float], None],
) -> tuple[str, audio.AudioReading | None, int]:
    """Read the job's sound mark from the suspect where the picture placed it. Returns (what came
    of it, as Result.sound; the reading or None; the bits the stretches read hold)."""
    a = m.sound
    if (
        a["version"] != SOUND_VERSION
        or a["rate"] != SOUND_RATE
        or a["frame"] != audio.FRAME_48K
        or a["bits_per_second"] != audio.BITS_PER_SECOND
    ):
        log("  The job's sound was marked by another version of SELAMARK; its sound is not read.")
        return "not found", None, 0
    if probe_sound(suspect) is None:
        log("  The file has no sound.")
        return "no sound", None, 0
    if probe_sound(original) is None:
        log("  The original has no sound to read the copy's sound against.")
        return "not found", None, 0
    fps = float(Fraction(m.fps))
    stretches = sound_stretches(mapping, speed, fps)
    if not stretches:
        log("  No stretch of the file is placed long enough to read its sound.")
        return "not placed", None, 0
    seconds = sum(j1 - j0 for j0, j1, _ in stretches) / fps
    log(f"Reading the sound from {len(stretches)} stretches ({seconds:.0f} s)...")
    r = audio.read_pieces(
        _sound_pieces(suspect, original, stretches, speed, fps),
        SOUND_RATE,
        m.key,
        a["bits"],
        tick=lambda: tick(1),
    )
    covered = int(r.info.get("covered", 0))
    if r.presence < SOUND_PRESENT:
        log(f"  The sound's mark is not clearly there (presence t {r.presence:.1f}): nothing added.")
        return "not found", r, covered
    log(f"  {int(r.used.sum())} of the sound's {covered} bits read (presence t {r.presence:.1f}).")
    return "used", r, covered


def all_bits(key: bytes, rid: str, p: np.ndarray, p_sound: np.ndarray | None) -> np.ndarray:
    """A recipient's codeword over the positions scored: the picture's, then the sound's."""
    x = codeword(key, rid, p)
    return x if p_sound is None else np.concatenate([x, audio.codeword(key, rid, p_sound)])


def detect(
    manifest_path: Path,
    suspect: Path,
    original: Path | None = None,
    frames_per_segment: int = 6,
    epsilon: float = 1e-6,
    tests: int = 1,
    force: bool = False,
    log=print,
    progress: Reporter | None = None,
    cancel: CancelToken | None = None,
    memo: Memo | None = None,
    reference: Path | None = None,
) -> Result:
    """`epsilon` is the allowed chance of naming anyone whose copy was not used, for this one
    pre-registered test. `tests` is how many suspect files (or manifests) you will check in total
    under the same budget; epsilon is split between them. `progress` hears the stages (hash,
    align, read, score) and the share of the whole check done; setting `cancel` stops it with
    `Cancelled`. `memo` supplies hashes and activity tracks it already holds.

    When the original is not found (not given and not where the key file says, or given and not
    there) and the job saved a reference of its film, the reference is read instead, through its own
    chain, and the result says so (`used_reference`). An opened reference can be passed as `reference`
    (`sela_mark.reference.opened`); its authenticity was proven when it was opened, so the original's
    hash check does not apply. With no reference, a missing original fails as before."""
    if not (0 < epsilon <= 1e-2):
        raise ValueError("epsilon must be in (0, 0.01]")
    if tests < 1:
        raise ValueError("tests must be at least 1")
    memo = memo or Plain()
    meter = Meter(STAGES, progress, cancel)
    meter.at("hash")
    m = Manifest.load(manifest_path)
    if not m.recipients:  # a key file reserved by a render that never finished (embed.publish)
        raise DamagedKeyFile("it names nobody: the render that wrote it did not finish.", Path(manifest_path))
    if _needs_reference(m, original, reference):
        from .reference import opened

        log("The original film was not found; reading the job's saved reference instead.")
        with opened(manifest_path) as ref:
            return detect(
                manifest_path,
                suspect,
                None,
                frames_per_segment,
                epsilon,
                tests,
                force,
                log,
                progress,
                cancel,
                memo,
                ref,
            )
    original, chain, used_reference = film_to_read(m, original, reference)
    tick = meter.counter("hash", original.stat().st_size + Path(suspect).stat().st_size)
    o_hash = memo.sha256(original, tick)
    if not used_reference and o_hash != m.source_sha256:
        if not force:
            raise OriginalDiffers()
        log("WARNING: the original differs from the one used to make the copies.")
    fps = Fraction(m.fps)
    key = m.key
    n_rec = len(m.recipients)

    h = memo.sha256(suspect, tick)
    same = [r for r in m.recipients if r.sha256 == h]
    if len(same) == 1:
        meter.finish()
        res = exact_result(m, same[0], epsilon, tests)
        res.used_reference = used_reference
        return res
    if same:  # identical issued files (older jobs): the hash cannot tell them apart
        log(f"Note: the file is identical to {len(same)} issued copies; reading the hidden mark instead.")

    check_filters(chain)  # the chain the copies were made with, run again: a clear stop if it can't be
    log("Lining up time...")
    s_chain = suspect_chain(fps)
    s_info = probe(suspect)
    ssize = working_size(s_info, WORK_W)
    tick = meter.counter("align", m.n_frames + s_info.duration * float(fps), 0, 0.7)
    otrack, strack = memo.track(original, chain, tick), memo.track(suspect, s_chain, tick)
    # The time map depends on the two tracks only: another job of the same film, read in the same
    # search, takes it from here.
    maps = getattr(memo, "alignments", None)
    film_key = (h, o_hash, s_chain, chain)
    if maps is not None and film_key in maps:
        mapping, speed = maps[film_key]
    else:
        twice: list = []
        mapping, speed = align(
            otrack, strack, float(fps), meter.counter("align", 1.0, 0.7, 1.0), ambiguous=twice
        )
        if twice and (speed != 1.0 or (mapping >= 0).sum() < 0.5 * len(mapping)):
            # The motion fits the film at more than one moment (a short clip with a cut or two in
            # it, a film that repeats), and what it settled alone is little or at another speed:
            # ask the pictures. Chosen without looking at any codeword.
            fit = picture_fit(
                suspect, s_chain, ssize, original, chain, working_size(probe(original), WORK_W), float(fps)
            )
            by_picture, sp = align(otrack, strack, float(fps), confirm=fit)
            if (by_picture >= 0).sum() > (mapping >= 0).sum() or (
                sp == 1.0 != speed and (by_picture >= 0).any()
            ):
                mapping, speed = by_picture, sp
                log(
                    f"  The motion fits the film at more than one moment; placed by its picture "
                    f"({int((mapping >= 0).sum())} frames)."
                )
        if maps is not None:
            maps[film_key] = (mapping, speed)
    if (mapping >= 0).sum() == 0 and strack.shape[1] <= otrack.shape[1] + float(fps):
        # Nothing moves enough to line up by activity (a still, a title card): assume the
        # suspect starts where the original starts. Chosen without looking at any codeword,
        # so the bound still holds; if the guess is wrong the evidence is just weak.
        log("  No motion to line up on; placing the still by the job's patterns...")
        off = still_offset(
            suspect,
            s_chain,
            ssize,
            strack.shape[1],
            original,
            chain,
            working_size(probe(original), WORK_W),
            otrack.shape[1],
            key,
            *pt.grid_size(m.width, m.height),
            pt.keep_mask(*pt.grid_size(m.width, m.height), m.exclude),
            pt.tile_windows(
                *pt.grid_size(m.width, m.height),
                int(m.settings.get("tiles_x", 1)),
                int(m.settings.get("tiles_y", 1)),
            ),
            m.seg_frames,
            int(m.settings.get("ramp_frames", 3)),
            log,
            meter.counter("align", 2 * strack.shape[1]),
        )  # reading it, then comparing
        mapping, speed = np.arange(strack.shape[1], dtype=np.int64) + off, 1.0
        mapping[mapping >= otrack.shape[1]] = -1
    mapped = int((mapping >= 0).sum())
    log(f"  {mapped} of {len(mapping)} suspect frames matched to the original (speed x{speed:.3f})")

    sf, rf = m.seg_frames, int(m.settings.get("ramp_frames", 3))
    gw, gh = pt.grid_size(m.width, m.height)
    keep = pt.keep_mask(gw, gh, m.exclude)
    tiles = pt.tile_windows(gw, gh, int(m.settings.get("tiles_x", 1)), int(m.settings.get("tiles_y", 1)))
    n_tiles = len(tiles)
    n_segs = m.n_bits // n_tiles
    by_seg: dict[int, list[int]] = {}
    for j, mo in enumerate(mapping):
        if mo < 0:
            continue
        seg, pos = divmod(int(mo), sf)
        if rf <= pos < sf - rf and seg < n_segs:
            by_seg.setdefault(seg, []).append(j)
    want = frames_to_read(by_seg, mapping, frames_per_segment)

    osize = working_size(probe(original), WORK_W)
    stats: dict[int, SegStats] = {}
    log(f"Reading the mark from {len(want)} frames...")

    orig_iter, o_idx, o_frame = None, -1, None

    def orig_frame(target: int):
        nonlocal orig_iter, o_idx, o_frame
        # o_frame is frame o_idx of the original, or None when the reader has given nothing since it
        # (re)started; o_idx is then the frame before the one it started at.
        if (
            orig_iter is None
            or target < o_idx
            or (target == o_idx and o_frame is None)
            or target - o_idx > 30 * float(fps)
        ):
            if orig_iter is not None:
                orig_iter.close()  # its ffmpeg stops now, not when the reader is collected
            start = max(0, target - 2)
            orig_iter = read_luma(original, chain, osize, start=start / float(fps) if start else None)
            o_idx, o_frame = start - 1, None
        while o_idx < target:
            f = next(orig_iter, None)
            if f is None:  # past the original's end: the last frame read stays the one at hand
                return None
            o_frame, o_idx = f, o_idx + 1
        return o_frame

    last = None  # (H, suspect frame, original frame) of the last registration
    done = 0
    samples: dict[
        int, tuple[float, int, int]
    ] = {}  # sixth of the suspect -> (strength, frame, original frame)
    reads_sound = m.sound is not None
    tick = meter.counter(
        "read", len(mapping) + READ_COST * len(want), 0, 1 - SOUND_SHARE if reads_sound else 1
    )
    # A frame's registration depends on the two pictures only: another job of the same film, read in
    # the same search, takes it from here instead of registering again.
    known = getattr(memo, "registrations", None)
    known = known.setdefault((h, o_hash, s_chain, chain, ssize, osize), {}) if known is not None else {}
    batch: list = []  # consecutive wanted frames of one segment: (j, mo, suspect, original)
    pending: deque = deque()  # (segment, its frames, their results), in the suspect's order

    def send() -> None:
        if batch:
            seg = batch[0][1] // sf
            work = [(s, o, known.get((j, mo)), (j, mo) not in known) for j, mo, s, o in batch]
            pending.append((seg, list(batch), reader.submit(seg, work)))
            batch.clear()

    ready: deque = deque()  # (suspect frame, original frame, segment, its evidence or its future), in order

    def settle() -> None:
        """The oldest batch's registrations, decided in order; its evidence queued for `take`."""
        nonlocal last
        seg, frames, fut = pending.popleft()
        for (j, mo, s_frame, o), (H, ev) in zip(frames, fut.result()):
            known[(j, mo)] = H
            # Reuse the last registration only within 2 s and only on the same unbroken stretch
            # (no cut or re-edit in between).
            if H is None and last is not None:
                lH, lj, lmo = last
                if j - lj <= 2 * float(fps) and abs((mo - lmo) - (j - lj) * speed) <= 2:
                    H = lH
                    ev = reader.submit(seg, [(s_frame, o, H, False)])  # its evidence with the one reused
            if H is None:
                continue
            last = (H, j, mo)
            ready.append((j, mo, seg, ev))
        while len(ready) > 6 * reader.depth:
            take()

    def take() -> None:
        """The oldest frame's evidence, added in the suspect's order."""
        j, mo, seg, ev = ready.popleft()
        if isinstance(ev, Future):
            ev = ev.result()[0][1]
        if ev is None:
            return
        st = stats.setdefault(
            seg, SegStats(np.zeros((1 + N_DECOYS, n_tiles)), np.zeros((1 + N_DECOYS, n_tiles)))
        )
        st.c += ev[0]
        st.d += ev[1]
        st.frames += 1
        strength = float(np.sum(ev[0][0] ** 2 / np.maximum(ev[1][0], 1e-9)))
        b = j * SAMPLES // len(mapping)
        if strength > samples.get(b, (-1.0,))[0]:
            samples[b] = (strength, j, mo)

    reader = _SegmentReader(len(want), key, gw, gh, keep, tiles)
    s_iter = None
    try:
        s_iter = read_luma(suspect, s_chain, ssize)
        for j, s_frame in enumerate(s_iter):
            tick(1)
            if j not in want:
                continue
            tick(READ_COST)
            done += 1
            if done % 500 == 0:
                log(f"  {done} of {len(want)} frames")
            mo = want[j]
            o = orig_frame(mo)
            if o is None:  # past the original's end from here: a later piece of a re-cut may not be
                continue
            if batch and batch[0][1] // sf != mo // sf:
                send()
            batch.append((j, mo, s_frame, o))
            while len(pending) > reader.depth:
                settle()
        send()
        while pending:
            settle()
        while ready:
            take()
    finally:  # on cancel too: no ffmpeg or worker is left running
        reader.close()
        if s_iter is not None:
            s_iter.close()
        if orig_iter is not None:
            orig_iter.close()

    sound, sound_reading, sound_total = "", None, 0
    if reads_sound and used_reference:
        # The reference holds the film's sound, but begins it with the encoder's lead-in and is not
        # sought to the sample (measured: 1024 samples early, seeks up to 37 samples off), and the
        # sound's mark is laid on a grid counted from the original's first sample.
        log(
            "  The sound's mark is read against the original film only, not its saved reference: the picture alone "
            "is read."
        )
        sound = "needs original"
    elif reads_sound:
        stretches = len(sound_stretches(mapping, speed, float(fps)))
        sound, sound_reading, sound_total = read_sound_mark(
            m,
            suspect,
            original,
            mapping,
            speed,
            log,
            meter.counter("read", max(1, stretches), 1 - SOUND_SHARE, 1),
        )

    meter.at("score")
    zall = np.zeros((1 + N_DECOYS, m.n_bits), np.float64)
    for seg, st in stats.items():
        ok = st.d > 1e-9
        zz = np.zeros_like(st.c)
        zz[ok] = st.c[ok] / np.sqrt(st.d[ok])
        zall[:, seg * n_tiles : (seg + 1) * n_tiles] = zz
    z = zall[0]
    used = np.flatnonzero(z != 0)
    # Is the mark there at all? Compare the real pattern's evidence energy with decoy patterns'
    # on the same bits (paired). Uses no codeword, so it says nothing about who.
    presence = 0.0
    if used.size >= 8:
        diff = zall[0, used] ** 2 - np.mean(zall[1:, used] ** 2, axis=0)
        presence = float(np.mean(diff) / (np.std(diff, ddof=1) / math.sqrt(used.size) + 1e-12))
    kappa = max(float(np.median(np.abs(z[used]))) if used.size else 1.0, 1e-3)
    y = np.tanh(z / kappa)  # fixed before any codeword is looked at

    p = biases(key, m.n_bits, m.settings.get("tardos_cutoff", 0.05))
    # The sound's bits are further positions of the same code, with their own keyed biases and
    # codewords and their own soft-bit scale, fixed (like the picture's) before any codeword is
    # looked at; they are added only when the sound's presence test passed. So a non-holder's
    # codeword is as independent of them as of the picture's, and the bound below still holds.
    p_sound = y_sound = None
    if sound == "used":
        y_sound = audio.soft(sound_reading.z)
        p_sound = audio.biases(key, len(y_sound))
    y_all = y if y_sound is None else np.concatenate([y, y_sound])
    p_all = p if p_sound is None else np.concatenate([p, p_sound])
    # Accuse when P(any innocent among n_rec, over all `tests`) <= epsilon, compared in log10.
    bar = math.log10(epsilon) - math.log10(n_rec) - math.log10(tests)
    res = Result(
        "no match",
        int(used.size),
        m.n_bits,
        mapped,
        speed,
        epsilon,
        tests,
        presence,
        used_reference=used_reference,
        sound=sound,
        sound_bits=int(np.sum(y_sound != 0)) if y_sound is not None else 0,
        sound_bits_total=sound_total,
        sound_presence=float(sound_reading.presence) if sound_reading is not None else 0.0,
    )
    for r in m.recipients:
        x = all_bits(key, r.id, p, p_sound)
        sc = score(y_all, x, p_all)
        lb = log10_false_alarm_bound(sc, y_all, p_all)
        agree = float(np.mean((y[used] > 0) == x[used])) if used.size else 0.0
        zsc = sc / (np.sqrt(np.sum(y_all * y_all)) + 1e-12)
        lb, zsc = float(lb), float(zsc)
        guilty = bool(lb <= bar)
        row = dict(
            id=r.id,
            name=r.name,
            score=sc,
            z=zsc,
            bit_agreement=agree,
            log10_false_alarm_bound=lb,
            accused=guilty,
        )
        if y_sound is not None:
            xs, read = x[len(y) :], y_sound != 0
            row["sound_score"] = score(y_sound, xs, p_sound)
            row["sound_agreement"] = float(np.mean((y_sound[read] > 0) == xs[read])) if read.any() else 0.0
        res.rows.append(row)
        if guilty:
            res.accused.append(r.name)
    res.rows.sort(key=lambda d: -d["score"])
    step = max(1, round(float(fps)))
    covered = np.bincount(mapping[mapping >= 0] // sf, minlength=n_segs)[:n_segs]
    res.evidence = Evidence(
        m.fps,
        sf,
        m.n_frames,
        len(mapping),
        [[j, int(mapping[j])] for j in range(0, len(mapping), step)],
        covered.tolist(),
        [stats[k].frames if k in stats else 0 for k in range(n_segs)],
        (y * y).reshape(n_segs, n_tiles).sum(1).tolist(),
        {
            r["id"]: score_parts(y, codeword(key, r["id"], p), p).reshape(n_segs, n_tiles).sum(1).tolist()
            for r in res.rows[:TRACKS]
        },
        [[j, mo] for _, j, mo in sorted(samples.values(), key=lambda t: t[1])],
        soft=_soft_bits(y).reshape(n_segs, n_tiles).tolist(),
    )
    best = y_all > 0  # the codeword that would fit this evidence perfectly
    if res.accused:
        res.verdict = "match"
    else:
        res.verdict = unnamed_verdict(
            log10_false_alarm_bound(score(y_all, best, p_all), y_all, p_all) <= bar,
            max(presence, res.sound_presence if sound == "used" else 0.0),
            min((r["log10_false_alarm_bound"] for r in res.rows), default=0.0),
            n_rec,
        )
    meter.finish()
    return res
