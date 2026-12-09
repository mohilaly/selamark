"""The picture fit behind every read of the mark: what the suspect frame holds beyond the
original. A filmed screen is brighter in the middle than at its edges; one brightness curve for
the whole picture cannot follow that, and what it leaves behind drowns the mark."""

import cv2
import numpy as np

import sela_mark.detect as dt
import sela_mark.pattern as pt


def scene(seed=4, size=(640, 360)):
    """A picture with detail at every scale, as a film frame has."""
    rng = np.random.default_rng(seed)
    w, h = size
    img = np.zeros((h, w), np.float32)
    for s in (4, 12, 40):
        img += cv2.resize(
            rng.standard_normal((h // s + 1, w // s + 1)).astype(np.float32),
            (w, h),
            interpolation=cv2.INTER_CUBIC,
        ) * (s**0.5)
    return np.clip(128 + 9 * img, 30, 225).astype(np.float32)


def read_bit(susp, orig, pat, keep):
    """How clearly the pattern reads in `susp` (its z, as frame_evidence scores one tile)."""
    r = dt.residual(susp, orig, np.eye(3), keep)
    if r is None:
        return None
    rb, shape, s2 = r
    tb = pt.bandpass(shape * pat)
    return float(np.sum(rb * tb) / np.sqrt(s2 * np.sum(tb * tb)))


def marked(orig, pat, strength=1.5):
    gh, gw = pat.shape
    field = cv2.resize(
        pt.visibility_mask(pt.to_grid(orig, gw, gh)) * pat, orig.shape[::-1], interpolation=cv2.INTER_CUBIC
    )
    return orig + strength * field


def test_a_screen_brighter_in_the_middle_still_reads():
    orig = scene()
    gw, gh = pt.grid_size(640, 360)
    keep = np.ones((gh, gw), np.float32)
    pat = pt.segment_pattern(bytes(range(32)), 7, gw, gh)
    copy = marked(orig, pat)
    flat = read_bit(copy, orig, pat, keep)
    y, x = np.mgrid[0:360, 0:640].astype(np.float32)
    vignette = (
        1.0 - 0.45 * (((x - 320) / 320) ** 2 + ((y - 180) / 180) ** 2) / 2
    )  # 1.0 in the middle, 0.55 in a corner
    filmed = read_bit(copy * vignette, orig, pat, keep)
    assert flat is not None and flat > 4
    assert filmed is not None, "the frame is not thrown away"
    assert filmed > 0.6 * flat, (filmed, flat)
    plain = read_bit(orig * vignette, orig, pat, keep)
    assert plain is not None and abs(plain) < 0.35 * filmed, (
        "and an unmarked frame filmed alike reads as nothing"
    )


def test_an_even_copy_reads_as_it_did():
    """The gain field has nothing to follow in a copy that was only re-encoded: it must not take
    the mark for unevenness."""
    orig = scene(9)
    gw, gh = pt.grid_size(640, 360)
    keep = np.ones((gh, gw), np.float32)
    pat = pt.segment_pattern(bytes(range(32)), 3, gw, gh)
    z = read_bit(marked(orig, pat), orig, pat, keep)
    assert z is not None and z > 0.97 * EVEN_Z, z


EVEN_Z = 191.0  # what the detector gave before the gain was added (0.13.0)
