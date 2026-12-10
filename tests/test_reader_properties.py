"""Decoders that stop part way, generated: ffmpeg stands in as a process that hands over some whole
frames (or sound blocks), maybe a piece of one more, and ends with any exit code. A decode that ends with
an error must never pass for the whole film: the frames it gave are handed on, and then it raises.

tests/test_pipes.py runs real stand-in processes (a chatty or failing decoder) by example."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from sela_mark import video
from sela_mark.errors import UnreadableVideo


class Decoder:
    """A finished ffmpeg: what it wrote, what it said, and how it ended."""

    def __init__(self, out: bytes, rc: int):
        self.stdout, self.stderr, self.rc = io.BytesIO(out), io.BytesIO(b"its last words"), rc

    def wait(self, timeout=None) -> int:
        return self.rc

    def kill(self) -> None:
        pass


@pytest.fixture
def decoder(monkeypatch):
    made: list[Decoder] = []

    def start(out: bytes, rc: int) -> None:
        made.clear()
        monkeypatch.setattr(video, "_popen", lambda cmd, **kw: made.append(Decoder(out, rc)) or made[-1])

    monkeypatch.setattr(video, "ffmpeg_paths", lambda: ("ffmpeg", "ffprobe"))
    return start


FIXTURES_ACROSS_EXAMPLES = [HealthCheck.function_scoped_fixture]  # each example sets its own decoder
EXIT = st.sampled_from([0, 0, 1, -9, 255, 3221225477])


@settings(max_examples=150, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(
    st.integers(1, 6).map(lambda n: 2 * n),
    st.integers(1, 6).map(lambda n: 2 * n),
    st.integers(0, 5),
    st.integers(0, 40),
    EXIT,
    st.booleans(),
)
def test_a_picture_decode_that_fails_part_way_never_passes_for_the_whole_film(
    decoder, w, h, n, extra, rc, check
):
    """For any number of whole frames a decoder gives before it ends, and any exit code: every whole
    frame is handed on as it was written, and then, if the decoder ended with an error and the reader
    checks, the read raises UnreadableVideo instead of ending as if the film were whole. Harm: a decoder
    that died part way gave a short film that embed and detect took for the whole one."""
    frame = w * h * 3 // 2
    data = np.random.default_rng(n * 1000 + w * h).integers(
        0, 256, frame * n + min(extra, frame - 1), np.uint8
    )
    decoder(data.tobytes(), rc)
    got = []
    reader = video.read_yuv(Path("film.mp4"), "fps=24/1", (w, h), check=check)
    if check and rc != 0:
        with pytest.raises(UnreadableVideo):
            for planes in reader:
                got.append(planes)
    else:
        got = list(reader)
    assert len(got) == n
    for i, (y, u, v) in enumerate(got):
        assert y.shape == (h, w) and u.shape == v.shape == (h // 2, w // 2)
        whole = np.concatenate([y.ravel(), u.ravel(), v.ravel()])
        assert np.array_equal(whole, data[i * frame : (i + 1) * frame])


@settings(max_examples=150, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(st.integers(1, 8), st.integers(0, 4), st.integers(1, 5), st.integers(0, 30), EXIT)
def test_a_sound_decode_that_fails_part_way_never_passes_for_the_whole_track(
    decoder, channels, blocks, block, extra, rc
):
    """For any sound a decoder gives before it ends, and any exit code: every whole sample is handed on,
    and then, if the decoder ended with an error, the read raises instead of ending as if the track were
    whole. Harm: a marked sound is made from, or read against, a track cut short."""
    sound = video.Sound(channels, "", 48000, "aac", 0.0, 1.0, 1)
    size = 4 * channels
    samples = blocks * block + extra // size
    data = np.arange(samples * channels, dtype="<f4").tobytes() + bytes(extra % size)
    decoder(data, rc)
    got = []
    reader = video.sound_reader(Path("film.mp4"), sound, block=block)
    if rc != 0:
        with pytest.raises(UnreadableVideo):
            for b in reader:
                got.append(b)
    else:
        got = list(reader)
    whole = np.concatenate(got) if got else np.zeros((0, channels), "<f4")
    assert whole.shape == (samples, channels)
    assert np.array_equal(whole.ravel(), np.arange(samples * channels, dtype="<f4"))
