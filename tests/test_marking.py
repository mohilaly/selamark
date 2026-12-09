"""The hidden mark is its arithmetic: every frame embed sends an encoder is the reference formula's,
byte for byte, however embed computes it."""

import io
import subprocess

import cv2
import numpy as np
import pytest

import sela_mark.embed as em
from sela_mark import pattern as pt
from sela_mark.keys import biases, codeword
from sela_mark.video import read_yuv

W, H = 650, 362  # 650 is not a multiple of any SIMD width, so row tails are marked too
FRAME = W * H * 3 // 2


class RawSink:
    """Stands in for an encoder: the copy is the raw yuv420p stream it was sent."""

    def __init__(self, out, *args, **kwargs):
        self.stdin, self.stderr = open(out, "wb"), io.BytesIO()

    def kill(self):
        pass

    def wait(self):
        return 0


@pytest.fixture(scope="module")
def raw_copies(tmp_path_factory):
    d = tmp_path_factory.mktemp("exact")
    src = d / "src.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={W}x{H}:r=24:d=4",
            "-vf",
            "noise=alls=6:allf=t",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    mp = pytest.MonkeyPatch()
    mp.setattr(em, "open_encoder", RawSink)
    mp.setattr(em, "frame_count", lambda path: path.stat().st_size // FRAME)
    try:
        s = em.Settings(header="Private copy for", footer="Private copy for {name}", parallel=2)
        # A fixed key: over 4 s, 1.3% of random keys give two of five people the same marks, and the
        # engine then refuses the job (two copies byte-identical).
        man = em.embed(
            src, d / "out", ["One", "Two", "Three", "Four", "Five"], "ex", s, d / "keys", key=bytes(range(32))
        )
    finally:
        mp.undo()
    return src, em.Manifest.load(man), d / "out"


@pytest.mark.slow
def test_every_copy_carries_the_reference_mark(raw_copies):
    src, m, out = raw_copies
    s = em.Settings(**m.settings)
    gw, gh = pt.grid_size(W, H)
    tiles = pt.tile_windows(gw, gh, s.tiles_x, s.tiles_y)
    keep = pt.keep_mask(gw, gh, m.exclude)
    p = biases(m.key, m.n_bits, s.tardos_cutoff)
    codes = {
        r.id: np.where(codeword(m.key, r.id, p), 1.0, -1.0).astype(np.float32).reshape(-1, len(tiles))
        for r in m.recipients
    }
    raws = {r.id: np.fromfile(out / r.file, np.uint8).reshape(-1, FRAME) for r in m.recipients}
    assert all(len(raw) == m.n_frames == 96 for raw in raws.values())
    changed = 0
    for i, (y, u, v) in enumerate(read_yuv(src, m.chain, (W, H))):
        seg, pos = divmod(i, m.seg_frames)
        base = (
            s.alpha
            * pt.ramp(pos, m.seg_frames, s.ramp_frames)
            * pt.visibility_mask(pt.to_grid(y, gw, gh))
            * keep
            * pt.segment_pattern(m.key, seg, gw, gh)
        )
        yf = y.astype(np.float32)
        for rid, raw in raws.items():
            field = cv2.resize(
                base * np.tensordot(codes[rid][seg], tiles, axes=1), (W, H), interpolation=cv2.INTER_CUBIC
            )
            want = np.clip(np.rint(yf + field), 0, 255).astype(np.uint8)
            assert np.array_equal(raw[i, : W * H].reshape(H, W), want), (rid, i)
            assert raw[i, W * H :].tobytes() == u.tobytes() + v.tobytes(), (rid, i)
            changed += int(np.count_nonzero(want != y))
    assert changed > 0.1 * len(raws) * m.n_frames * W * H


def test_marking_rounds_half_to_even_and_saturates_like_the_reference():
    y = np.tile(np.array([0, 1, 2, 3, 254, 255, 0, 255, 10, 10, 10, 10, 0, 0, 0, 0, 0, 0], np.uint8), 3)[None]
    f = np.tile(
        np.array(
            [
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                0.5,
                -0.5,
                300,
                -1.5,
                -2.5,
                2.5,
                1.5,
                -0.6,
                -1,
                -300,
                0.49999997,
                -0.0,
                7.25,
            ],
            np.float32,
        ),
        3,
    )[None]
    want = np.clip(np.rint(y.astype(np.float32) + f), 0, 255).astype(np.uint8)
    assert np.array_equal(cv2.add(y, f, dtype=cv2.CV_8U), want)
