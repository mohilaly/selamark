"""A frame's evidence, a bit for each part of the picture: the fine pattern has 64 parts where there
were 4, and measuring each on its own (a band-pass of the whole grid for every part and pattern)
took eight times as long. They are measured together, and the numbers stay what they were."""

import numpy as np
import pytest

import sela_mark.detect as dt
from sela_mark import pattern as pt

KEY = bytes(range(32))


def one_by_one(rb, shape, s2, pats, tiles):
    """As every trace before 0.14 measured it."""
    c, d = np.zeros((len(pats), len(tiles))), np.zeros((len(pats), len(tiles)))
    for i, pat in enumerate(pats):
        for k, wt in enumerate(tiles):
            tb = pt.bandpass(shape * pat * wt)
            c[i, k], d[i, k] = float(np.sum(rb * tb)), s2 * float(np.sum(tb * tb))
    return c, d


def frame(gw, gh, seed=0):
    rng = np.random.default_rng(seed)
    pats = np.stack(
        [pt.segment_pattern(KEY, 3, gw, gh)] + [pt.decoy_pattern(KEY, j, 3, gw, gh) for j in range(3)]
    )
    rb = pt.bandpass(rng.standard_normal((gh, gw)).astype(np.float32))
    shape = (rng.random((gh, gw)) * (rng.random((gh, gw)) > 0.1)).astype(np.float32)  # some of it masked out
    return rb, shape, 1.7, pats


@pytest.mark.parametrize(
    "gw,gh,tx,ty",
    [
        (256, 144, 2, 2),
        (256, 144, 8, 8),
        (256, 144, 4, 4),
        (256, 107, 8, 8),
        (256, 144, 1, 1),
        (256, 139, 3, 2),
        (256, 455, 2, 2),
    ],
)
def test_every_part_measured_together_reads_as_each_did_alone(gw, gh, tx, ty):
    rb, shape, s2, pats = frame(gw, gh)
    tiles = pt.tile_windows(gw, gh, tx, ty)
    want_c, want_d = one_by_one(rb, shape, s2, pats, tiles)
    c, d = dt.tile_evidence(rb, shape, s2, pats, tiles)
    assert c.shape == want_c.shape and d.shape == want_d.shape
    assert np.abs(c - want_c).max() <= 2e-5 * np.abs(want_c).max()
    assert (np.abs(d - want_d) <= 2e-5 * want_d).all()
    z, want_z = c / np.sqrt(d), want_c / np.sqrt(want_d)
    assert np.abs(z - want_z).max() < 1e-4, "the score a bit gets is the same"


def test_parts_that_are_not_rows_and_columns_are_still_measured():
    """Any windows may be given; only ones that are a row times a column are measured together."""
    gw, gh = 256, 144
    rb, shape, s2, pats = frame(gw, gh, seed=2)
    rng = np.random.default_rng(5)
    odd = rng.random((3, gh, gw)).astype(np.float32)
    assert pt.split_tiles(odd) is None and pt.split_tiles(pt.tile_windows(gw, gh, 8, 8)) is not None
    want_c, want_d = one_by_one(rb, shape, s2, pats, odd)
    c, d = dt.tile_evidence(rb, shape, s2, pats, odd)
    assert np.allclose(c, want_c, rtol=1e-6, atol=1e-6) and np.allclose(d, want_d, rtol=1e-6)


def test_a_fine_patterns_frame_is_measured_in_a_fraction_of_the_time():
    import time

    rb, shape, s2, pats = frame(256, 144)
    pats = np.concatenate([pats, pats, pats[:1]])  # nine, as a trace has: the real one and eight decoys
    tiles = pt.tile_windows(256, 144, 8, 8)
    split = pt.split_tiles(tiles)
    dt.tile_evidence(rb, shape, s2, pats, tiles, split)  # the first call builds what the grid needs
    t = time.perf_counter()
    for _ in range(3):
        dt.tile_evidence(rb, shape, s2, pats, tiles, split)
    together = (time.perf_counter() - t) / 3
    t = time.perf_counter()
    one_by_one(rb, shape, s2, pats, tiles)
    alone = time.perf_counter() - t
    assert together < alone / 3, f"{together * 1000:.0f} ms together, {alone * 1000:.0f} ms one by one"
