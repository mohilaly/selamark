"""How a trace reads the mark, over generated readings. Which frames are read (`frames_to_read`), what
a name card contributes to a frame's residual (`residual`, on synthetic pictures), and, through detect
with every film stood in for, which frames are registered and when a registration is reused: the time
map is given, each frame is a number, and a stand-in reader decides which frames register.

The slow round trips (a re-cut read past a short original, names blacked out) are in
tests/test_roundtrip.py."""

from __future__ import annotations

import itertools
import json
import math
from concurrent.futures import Future
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from sela_mark import detect as dt
from sela_mark import pattern as pt
from sela_mark.video import Info

READ_AT_LEAST = 480  # frames a trace reads when a clip has them (detect.READ_AT_LEAST)
FIXTURES_ACROSS_EXAMPLES = [HealthCheck.function_scoped_fixture]  # each example sets its own stand-ins


@st.composite
def segments(draw) -> tuple[dict[int, list[int]], np.ndarray]:
    """Suspect frames lined up in each segment (in the suspect's order), and the time map."""
    rng = np.random.default_rng(draw(st.integers(0, 2**32 - 1)))
    n = draw(st.integers(1, 3000))
    frames = rng.permutation(n)
    by_seg, at = {}, 0
    for seg in draw(st.lists(st.integers(0, 400), min_size=1, max_size=60, unique=True)):
        k = draw(st.integers(1, 40))
        if at + k > n:
            break
        by_seg[seg] = sorted(int(j) for j in frames[at : at + k])
        at += k
    assume(by_seg)
    return by_seg, rng.integers(0, 10**6, n)


@settings(max_examples=200, deadline=None)
@given(segments(), st.integers(1, 24))
def test_a_trace_reads_each_segment_evenly_and_a_short_clip_whole(seg, per):
    """For any frames lined up in any segments: each segment has its frames read, spread over it, as
    many as asked or more when that would leave fewer than READ_AT_LEAST in all (every frame of a short
    clip), never a frame of another segment, each with the original frame it is lined up with. Harm: a
    clip of a few seconds was read at 6 frames a segment and most of its evidence was thrown away."""
    by_seg, mapping = seg
    want = dt.frames_to_read(by_seg, mapping, per)
    each = max(per, math.ceil(READ_AT_LEAST / len(by_seg)))
    for js in by_seg.values():
        picked = [j for j in js if j in want]
        assert len(picked) == min(each, len(js))
        if len(js) > 1 and len(picked) > 1:
            assert picked[0] == js[0] and picked[-1] == js[-1], "spread over the segment"
    assert set(want) <= {j for js in by_seg.values() for j in js}
    assert all(want[j] == mapping[j] for j in want)


# ---- a name card never feeds the residual (B238) ----

W, H = 512, 288  # two pixels a grid cell each way: the grid is 256 x 144


@st.composite
def frames_with_cards(draw):
    rng = np.random.default_rng(draw(st.integers(0, 2**32 - 1)))
    picture = rng.normal(0, 1, (H // 8, W // 8)).astype(np.float32)
    orig = np.clip(128 + 45 * np.kron(picture, np.ones((8, 8), np.float32)), 30, 225)
    orig = (orig + rng.normal(0, 3, orig.shape)).astype(np.float32)
    gain, lift = draw(st.floats(0.8, 1.2)), draw(st.floats(-15, 15))
    susp = np.clip(gain * orig + lift + rng.normal(0, draw(st.floats(0.5, 3)), orig.shape), 0, 255)
    cards = draw(
        st.lists(
            st.tuples(st.floats(0, 0.8), st.floats(0, 0.8), st.floats(0.05, 0.3), st.floats(0.03, 0.2)).map(
                lambda b: [b[0], b[1], min(1.0, b[0] + b[2]), min(1.0, b[1] + b[3])]
            ),
            min_size=1,
            max_size=3,
        )
    )
    return (
        orig,
        susp.astype(np.float32),
        cards,
        draw(st.sampled_from(["black", "white", "noise", "another name"])),
    )


@settings(max_examples=40, deadline=None)
@given(frames_with_cards())
def test_what_lies_under_a_name_card_changes_nothing_the_mark_is_read_from(f):
    """For any picture and any name cards on it: whatever the suspect shows where the cards are (another
    recipient's name, a black or white box, noise), the frame's residual, the mark's expected shape and
    the noise power are exactly the same. Harm: the burned-in name, different in every copy, went into
    the residual and the noise estimate and weakened the evidence on short excerpts."""
    orig, susp, cards, cover = f
    gw, gh = pt.grid_size(W, H)
    keep = pt.keep_mask(gw, gh, cards)
    under = np.kron((keep <= 0.5).astype(np.uint8), np.ones((2, 2), np.uint8)).astype(bool)
    assume(under.any() and not under.all())
    other = susp.copy()
    fill = {
        "black": np.zeros_like(susp),
        "white": np.full_like(susp, 255),
        "noise": np.random.default_rng(1).uniform(0, 255, susp.shape).astype(np.float32),
        "another name": np.where(np.indices(susp.shape).sum(0) % 7 < 3, 235, susp).astype(np.float32),
    }[cover]
    other[under] = fill[under]
    eye = np.eye(3)
    a, b = dt.residual(susp, orig, eye, keep), dt.residual(other, orig, eye, keep)
    assert (a is None) == (b is None)
    if a is not None:
        assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1]) and a[2] == b[2]


# ---- which frames are registered, and which registration a frame reuses (B138, B236) ----

FPS = 24
SF, RF = 24, 3  # frames a segment, ramp frames at each end (not read)


class Reader:
    """Stands in for the frame reader: a frame registers when the test says so, its registration
    naming the frame it came from; every frame sent to register, and every reuse, is kept."""

    def __init__(self, registers):
        self.registers, self.tried, self.reused, self.depth = registers, [], [], 3
        self.pairs: list[tuple[int, int]] = []  # (suspect frame, original frame) of every frame sent

    def __call__(self, frames, key, gw, gh, keep, tiles):
        return self

    def submit(self, seg, work):
        out = []
        for s, o, h, find in work:
            j, mo = int(s[0]), int(o[0])
            if find:
                self.tried.append(j)
                self.pairs.append((j, mo))
                h = ("own", j, mo) if self.registers(j) else None
            else:
                self.reused.append((j, mo, h))
            ev = (
                (np.full((1 + dt.N_DECOYS, 1), 0.1), np.ones((1 + dt.N_DECOYS, 1))) if h is not None else None
            )
            out.append((h, ev))
        f: Future = Future()
        f.set_result(out)
        return f

    def close(self):
        pass


class Memo:
    def __init__(self, original, n_orig, n_susp):
        self.original, self.n_orig, self.n_susp = original, n_orig, n_susp

    def sha256(self, path, tick):
        return "0" * 64 if Path(path) == self.original else "f" * 64

    def track(self, path, chain, tick):
        return np.zeros((3, self.n_orig if Path(path) == self.original else self.n_susp))


_n = itertools.count()


def trace(folder: Path, monkeypatch, mapping: np.ndarray, n_frames: int, n_orig: int, registers) -> Reader:
    """detect over a stood-in suspect (frame j is the number j) lined up by `mapping`, against an
    original of which `n_orig` frames can be read, of a job `n_frames` long."""
    n_segs = math.ceil(n_frames / SF)
    path = folder / f"k{next(_n)}.manifest.json"
    d = dict(
        version=2,
        job="j",
        key_hex="11" * 32,
        source=str(folder / "film.mp4"),
        source_sha256="0" * 64,
        width=64,
        height=36,
        fps=f"{FPS}/1",
        n_frames=n_frames,
        seg_frames=SF,
        n_bits=n_segs,
        exclude=[],
        settings={"tiles_x": 1, "tiles_y": 1, "ramp_frames": RF},
        recipients=[dict(id="r001", name="Name One", file="j_r001.mp4", sha256="1" * 64)],
        chain=f"fps={FPS}/1",
    )
    path.write_text(json.dumps(d), encoding="utf-8")
    suspect = folder / "suspect.mp4"

    def read_luma(p, chain, size, start=None, threads=None):
        if Path(p) == suspect:
            yield from (np.array([j]) for j in range(len(mapping)))
        else:
            yield from (np.array([i]) for i in range(round((start or 0) * FPS), n_orig))

    reader = Reader(registers)
    monkeypatch.setattr(
        dt, "probe", lambda p: Info(64, 36, Fraction(FPS), len(mapping) / FPS, False, None, False, {})
    )
    monkeypatch.setattr(dt, "check_filters", lambda chain: None)
    monkeypatch.setattr(dt, "align", lambda *a, **k: (mapping.copy(), 1.0))
    monkeypatch.setattr(dt, "read_luma", read_luma)
    monkeypatch.setattr(dt, "_SegmentReader", reader)
    dt.detect(path, suspect, memo=Memo(folder / "film.mp4", n_orig, len(mapping)), log=lambda *_: None)
    return reader


def wanted(mapping: np.ndarray, n_frames: int) -> dict[int, int]:
    """The frames a trace means to read, as detect lines them up into segments."""
    by_seg: dict[int, list[int]] = {}
    for j, mo in enumerate(mapping):
        if mo >= 0 and RF <= mo % SF < SF - RF and mo // SF < math.ceil(n_frames / SF):
            by_seg.setdefault(int(mo // SF), []).append(j)
    return dt.frames_to_read(by_seg, mapping, 6)


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("read")
    (d / "film.mp4").write_bytes(b"the original")
    (d / "suspect.mp4").write_bytes(b"a suspect")
    return d


@st.composite
def recuts(draw, max_frames: int = 400) -> tuple[np.ndarray, int]:
    """A re-cut: pieces of the film in any order, some not lined up (-1); the job's length."""
    n_frames = draw(st.integers(2 * SF, max_frames))
    pieces = draw(
        st.lists(
            st.tuples(st.integers(1, 60), st.one_of(st.just(-1), st.integers(0, n_frames - 1))),
            min_size=1,
            max_size=6,
        )
    )
    mapping = []
    for length, start in pieces:
        mapping += [-1] * length if start < 0 else [min(start + k, n_frames - 1) for k in range(length)]
    assume(max(mapping) >= 0)  # nothing lined up is a still, placed by its pattern (not stood in for here)
    return np.array(mapping, dtype=np.int64), n_frames


SHARE = st.floats(0, 1)  # of the job's length, past the first segment, the original reads


def readable(n_frames: int, share: float) -> int:
    return SF + round(share * (n_frames - SF))


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(recuts(), SHARE)
def test_every_frame_lined_up_before_the_originals_end_is_read_whatever_comes_before_it(
    folder, monkeypatch, cut, share
):
    """For any re-cut and any original that reads shorter than the job (a piece lined up past its last
    frame read), every frame the trace means to read that lies before the original's last frame is sent
    to be read, whatever pieces came before it. Harm: one piece past the end stopped the read, and the
    later pieces of a re-cut were never read."""
    mapping, n_frames = cut
    n_orig = readable(n_frames, share)
    reader = trace(folder, monkeypatch, mapping, n_frames, n_orig, lambda j: True)
    expected = {j for j, mo in wanted(mapping, n_frames).items() if mo < n_orig - 1}
    assert expected <= set(reader.tried)
    assert all(mapping[j] < n_orig for j in reader.tried)


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(recuts(), SHARE)
@example((np.array([37, 38, 39, 55, 39, 38]), 96), (40 - SF) / (96 - SF))  # 39 again after 55: once not read
def test_the_originals_last_frame_is_read_too(folder, monkeypatch, cut, share):
    """As above, for the original's last frame as well. Harm: one frame of evidence is lost."""
    mapping, n_frames = cut
    n_orig = readable(n_frames, share)
    reader = trace(folder, monkeypatch, mapping, n_frames, n_orig, lambda j: True)
    assert {j for j, mo in wanted(mapping, n_frames).items() if mo < n_orig} <= set(reader.tried)


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(recuts(max_frames=2400), SHARE)
@example((np.array([10, 850, 847]), 1000), (100 - SF) / (1000 - SF))  # 847 after a restart that read nothing
@example((np.array([10, 802, 799]), 1000), (800 - SF) / (1000 - SF))  # 799, the last frame, the same way
def test_every_frame_is_read_beside_the_original_frame_it_lines_up_with(folder, monkeypatch, cut, share):
    """For any re-cut, also ones that jump more than 30 s (the original's reader starts again), each
    frame sent to be read goes with the original frame it lines up with, and every frame lined up within
    the original is read. Harm: a frame's mark is read against another picture, or a frame is lost."""
    mapping, n_frames = cut
    n_orig = readable(n_frames, share)
    reader = trace(folder, monkeypatch, mapping, n_frames, n_orig, lambda j: True)
    assert all(mo == mapping[j] for j, mo in reader.pairs), reader.pairs
    assert {j for j, mo in wanted(mapping, n_frames).items() if mo < n_orig} <= set(reader.tried)


@st.composite
def shots(draw) -> tuple[np.ndarray, int, set[int]]:
    """Shots of a film one after another, and the frames that register. Between two shots is a cut: the
    time map jumps by more than the 2 frames detect allows a stretch for rounding."""
    n_frames = 24 * 30
    mapping: list[int] = []
    lines: list[int] = []  # each shot's original frame minus its suspect frame
    for length, start in draw(
        st.lists(st.tuples(st.integers(24, 240), st.integers(0, n_frames - 241)), min_size=1, max_size=4)
    ):
        line = start - len(mapping)
        if any(abs(line - other) <= 2 for other in lines):
            continue
        lines.append(line)
        mapping += [start + k for k in range(length)]
    fails = draw(st.lists(st.tuples(st.integers(0, len(mapping) - 1), st.integers(1, 200)), max_size=4))
    registers = set(range(len(mapping)))
    for at, length in fails:
        registers -= set(range(at, at + length))
    return np.array(mapping, dtype=np.int64), n_frames, registers


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(shots())
def test_a_registration_is_never_reused_across_a_cut(folder, monkeypatch, s):
    """For any shots and any frames that fail to register, a frame that reuses another's registration
    lies on the same unbroken stretch of the time map as the frame it came from: never across a cut.
    Harm: frames after a cut were read with the last shot's geometry, and the residual held leftover
    picture."""
    mapping, n_frames, registers = s
    reader = trace(folder, monkeypatch, mapping, n_frames, n_frames, registers.__contains__)
    for j, mo, (_, j0, mo0) in reader.reused:
        assert mo - mo0 == j - j0, (j, j0)


@pytest.mark.xfail(
    strict=True,
    reason="live weakness: a reused registration is written down as the last one, so each reuse restarts "
    "the 2 s window and one fit is carried along a whole uncut stretch where registration keeps failing",
)
@settings(max_examples=30, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(shots())
def test_a_registration_is_reused_only_within_two_seconds_of_its_own_frame(folder, monkeypatch, s):
    """A frame that fails to register reuses a registration only from a frame at most 2 s before it.
    Harm: on a long dark or blurred stretch of a filmed screen, whose framing drifts, every frame is read
    with a fit made seconds or minutes earlier, and the evidence weakens."""
    mapping, n_frames, registers = s
    reader = trace(folder, monkeypatch, mapping, n_frames, n_frames, registers.__contains__)
    for j, _, (_, j0, _) in reader.reused:
        assert j - j0 <= 2 * FPS, (j, j0)
