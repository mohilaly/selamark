"""The hidden signal: a keyed low-frequency luma pattern per segment, shaped by a visibility mask.

Everything is computed on a small grid (GRID_W wide, the picture's aspect) and resized to the
frame, so the embedder (full resolution) and the detector (working resolution) agree.
"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np

from .keys import normal

GRID_W = 256
F_LO, F_HI = 2.0, 14.0  # pass band, in cycles per picture width


def grid_size(width: int, height: int) -> tuple[int, int]:
    return GRID_W, max(16, round(GRID_W * height / width))


@lru_cache(maxsize=8)
def band_filter(gw: int, gh: int) -> np.ndarray:
    kx = np.fft.rfftfreq(gw, d=1 / gw)
    ky = np.fft.fftfreq(gh, d=1 / gh) * (gw / gh)
    r = np.hypot(kx[None, :], ky[:, None])
    lo = np.clip((r - F_LO / 2) / (F_LO / 2), 0, 1)
    hi = np.clip((1.5 * F_HI - r) / (0.5 * F_HI), 0, 1)
    return (lo * hi).astype(np.float32)


def bandpass(img: np.ndarray) -> np.ndarray:
    gh, gw = img.shape
    return np.fft.irfft2(np.fft.rfft2(img) * band_filter(gw, gh), s=img.shape).astype(np.float32)


def segment_pattern(key: bytes, seg: int, gw: int, gh: int) -> np.ndarray:
    z = normal(key, gh * gw, "pattern", seg).reshape(gh, gw).astype(np.float32)
    p = bandpass(z)
    return p / p.std()


def decoy_pattern(key: bytes, j: int, seg: int, gw: int, gh: int) -> np.ndarray:
    """A pattern never embedded, with the same statistics: the detector's yardstick for
    'is any mark here at all', independent of every recipient's codeword."""
    z = normal(key, gh * gw, "decoy", j, seg).reshape(gh, gw).astype(np.float32)
    p = bandpass(z)
    return p / p.std()


def to_grid(img: np.ndarray, gw: int, gh: int) -> np.ndarray:
    return cv2.resize(img.astype(np.float32), (gw, gh), interpolation=cv2.INTER_AREA)


def visibility_mask(y_grid: np.ndarray) -> np.ndarray:
    """Allowed strength per grid cell: more in texture, none in black, little in highlights."""
    mu = cv2.GaussianBlur(y_grid, (0, 0), 2.0)
    var = cv2.GaussianBlur(y_grid * y_grid, (0, 0), 2.0) - mu * mu
    act = np.sqrt(np.maximum(var, 0))
    m = np.clip(0.5 + act / 12.0, 0.5, 2.0)
    lum = np.clip((mu - 22) / 40, 0, 1) * np.clip((245 - mu) / 30, 0, 1)
    return cv2.GaussianBlur(m * lum, (0, 0), 1.5)


def keep_mask(gw: int, gh: int, exclude: list[list[float]]) -> np.ndarray:
    """1 where the mark may go, 0 inside excluded rectangles (normalised x0, y0, x1, y1)."""
    k = np.ones((gh, gw), np.float32)
    for x0, y0, x1, y1 in exclude:
        k[max(0, int(y0 * gh)) : int(np.ceil(y1 * gh)), max(0, int(x0 * gw)) : int(np.ceil(x1 * gw))] = 0
    return cv2.GaussianBlur(k, (0, 0), 1.0) * k


@lru_cache(maxsize=8)
def tile_windows(gw: int, gh: int, tx: int, ty: int) -> np.ndarray:
    """Smooth partition of unity over a tx x ty layout: (tx*ty, gh, gw), summing to 1 everywhere.

    Each tile carries its own bit; the soft edges keep a sign change between tiles invisible.
    An edge is as wide as it is between two tiles of a 2 x 2 layout, in proportion to the tile:
    with more tiles a fixed width would be wider than the tile itself.
    """

    def axis(n: int, k: int) -> np.ndarray:
        u = (np.arange(n) + 0.5) / n
        edges = [np.ones(n)]
        for i in range(1, k):
            edges.append(0.5 * (1 + np.tanh((u - i / k) / (0.12 / k))))
        edges.append(np.zeros(n))
        return np.stack([edges[i] - edges[i + 1] for i in range(k)])  # (k, n)

    wx, wy = axis(gw, tx), axis(gh, ty)
    return np.stack([wy[j][:, None] * wx[i][None, :] for j in range(ty) for i in range(tx)]).astype(
        np.float32
    )


SPLIT_TOL = 1e-8  # a tile's window below this share of its peak is taken as nothing


def split_tiles(tiles: np.ndarray):
    """Tile windows that are each a row profile times a column profile, taken apart so every
    tile of a frame can be measured in one go: (columns, rows, tiles), or None when the windows
    are not of that kind.

    columns: [(first, stop, profile over x)], rows: [(first, stop, profile over y)], each cut to
    where it is not nothing; tiles: for each tile (its row, its column, its scale), so that
    tile = scale * rows[row] (down) * columns[column] (across).
    """
    cols: list[np.ndarray] = []
    rows: list[np.ndarray] = []
    index = []

    def place(known: list[np.ndarray], prof: np.ndarray) -> int:
        for i, k in enumerate(known):
            if np.abs(k - prof).max() < 1e-6:
                return i
        known.append(prof)
        return len(known) - 1

    for t in np.asarray(tiles, np.float64):
        peak = float(t.max())
        if not peak > 0:
            return None
        y, x = np.unravel_index(int(np.argmax(t)), t.shape)
        across, down = t[y] / peak, t[:, x] / peak
        if np.abs(peak * down[:, None] * across[None, :] - t).max() > 1e-6 * peak:
            return None
        index.append((place(rows, down), place(cols, across), peak))

    def cut(prof: np.ndarray):
        on = np.flatnonzero(prof > SPLIT_TOL)
        return int(on[0]), int(on[-1]) + 1, prof[on[0] : on[-1] + 1].astype(np.float32)

    return [cut(c) for c in cols], [cut(r) for r in rows], index


@lru_cache(maxsize=4)
def band_waves(gw: int, gh: int):
    """The waves the band-pass lets through, as it weighs them: (across (gw, n), down (m, gh),
    weight (m, n)), so that for a picture x the energy of bandpass(x) is
    sum(weight * |down @ x @ across|^2). The filter is exactly nothing outside F_LO / 2 to
    1.5 * F_HI, which leaves a few hundred of the grid's waves."""
    f = band_filter(gw, gh).astype(np.float64)
    kx = np.flatnonzero(f.any(axis=0))
    ky = np.flatnonzero(f.any(axis=1))
    across = np.exp(-2j * np.pi * np.outer(np.arange(gw), kx) / gw)
    down = np.exp(-2j * np.pi * np.outer(np.fft.fftfreq(gh, d=1 / gh)[ky], np.arange(gh)) / gh)
    twice = np.where(
        (kx == 0) | ((gw % 2 == 0) & (kx == gw // 2)), 1.0, 2.0
    )  # the half spectrum's other half
    weight = f[np.ix_(ky, kx)] ** 2 * twice[None, :] / (gw * gh)
    return across.astype(np.complex64), down.astype(np.complex64), weight.astype(np.float32)


def ramp(pos: int, seg_frames: int, ramp_frames: int) -> float:
    """Fade the mark in and out at segment edges so a sign change never pops."""
    if ramp_frames <= 0:
        return 1.0
    return float(min(1.0, (pos + 0.5) / ramp_frames, (seg_frames - pos - 0.5) / ramp_frames))
