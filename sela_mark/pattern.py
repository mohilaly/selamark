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
        k[max(0, int(y0 * gh)):int(np.ceil(y1 * gh)), max(0, int(x0 * gw)):int(np.ceil(x1 * gw))] = 0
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
    return np.stack([wy[j][:, None] * wx[i][None, :] for j in range(ty) for i in range(tx)]).astype(np.float32)


def ramp(pos: int, seg_frames: int, ramp_frames: int) -> float:
    """Fade the mark in and out at segment edges so a sign change never pops."""
    if ramp_frames <= 0:
        return 1.0
    return float(min(1.0, (pos + 0.5) / ramp_frames, (seg_frames - pos - 0.5) / ramp_frames))
