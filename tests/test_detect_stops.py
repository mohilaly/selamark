"""Placing a still excerpt stops at Cancel, even against a feature-length original: no file is
decoded here, the frames are made up and the registration is taken as found."""

import threading
import time

import cv2
import numpy as np
import pytest

from sela_mark import detect as dt
from sela_mark import pattern as pt
from sela_mark.progress import Cancelled

W, H = 320, 180
N_S = 96  # the suspect: 4 s at 24 fps


def within(seconds, fn):
    out = {}

    def go():
        try:
            out["value"] = fn()
        except BaseException as e:  # noqa: BLE001
            out["error"] = e

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"still running after {seconds} s"
    if "error" in out:
        raise out["error"]
    return out["value"]


@pytest.fixture
def still(monkeypatch):
    """A textured still and a 4 s suspect of it with a little noise; every frame registers."""
    rng = np.random.default_rng(7)
    base = cv2.GaussianBlur(rng.normal(0, 1, (H, W)).astype(np.float32), (0, 0), 6)
    base = np.clip(128 + 50 * base / base.std(), 30, 220).astype(np.uint8)
    readers = []

    def read_luma(path, chain, size, start=None, threads=None):
        def frames():
            try:
                if path == "original":
                    yield base
                    return
                for _ in range(N_S):
                    yield np.clip(base + rng.normal(0, 1.5, base.shape), 0, 255).astype(np.uint8)
            finally:
                readers.remove(gen)

        gen = frames()
        readers.append(gen)
        return gen

    monkeypatch.setattr(dt, "read_luma", read_luma)
    monkeypatch.setattr(dt, "_features", lambda img: None)
    monkeypatch.setattr(dt, "register", lambda frame, feats: (np.eye(3), 50))
    return readers


def place(n_orig, tick):
    gw, gh = pt.grid_size(W, H)
    return dt.still_offset(
        "suspect",
        "",
        (W, H),
        N_S,
        "original",
        "",
        (W, H),
        n_orig,
        bytes(32),
        gw,
        gh,
        pt.keep_mask(gw, gh, []),
        pt.tile_windows(gw, gh, 2, 2),
        24,
        3,
        lambda *_: None,
        tick,
    )


def test_placing_a_still_against_a_feature_stops_at_cancel(still):
    """Cancel pressed once the suspect is read, while the job's patterns are compared: a one-hour
    original has 3,600 seconds of patterns to try. The ticks carry the cancel check."""
    seen = 0

    def tick(n):
        nonlocal seen
        if seen >= N_S:  # every suspect frame read: Cancel is pressed now
            raise Cancelled()
        seen += n

    t0 = time.monotonic()
    with pytest.raises(Cancelled):
        within(30, lambda: place(24 * 3600, tick))
    assert time.monotonic() - t0 < 30
    assert still == [], "every reader closed"


def test_placing_a_still_reads_each_reader_to_its_close(still):
    assert place(24 * 10, lambda n: None) in range(0, 24 * 10 - N_S + 1)
    assert still == [], "every reader closed"
