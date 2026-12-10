"""A long mark read runs on worker processes: the same numbers as one frame after another, a second
job of the same film registers no frame again, and no worker outlives its read."""

import os
import subprocess
import sys
import textwrap
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from test_roundtrip import KEY, OTHER_KEY, leak, make_clip

import sela_mark.detect as dt
from sela_mark.detect import Plain, detect
from sela_mark.embed import Settings, embed
from sela_mark.progress import Cancelled

FIELDS = (
    "verdict",
    "usable_bits",
    "total_bits",
    "mapped_frames",
    "speed",
    "epsilon",
    "tests",
    "presence",
    "rows",
    "accused",
)


def numbers(r):
    return {k: getattr(r, k) for k in FIELDS} | {"evidence": asdict(r.evidence)}


@pytest.fixture(scope="module")
def films(tmp_path_factory):
    """One 40 s film, two jobs of it (two keys), a re-encoded leak of job A's second copy and the
    two first copies averaged."""
    d = tmp_path_factory.mktemp("workers")
    src = d / "src.mp4"
    make_clip(src)
    a = embed(src, d / "a", ["One", "Two", "Three"], "A", Settings(), d / "keys", visible=False, key=KEY)
    b = embed(src, d / "b", ["Uno", "Dos"], "B", Settings(), d / "keys", visible=False, key=OTHER_KEY)
    lk = d / "leak.mp4"
    leak(d / "a" / "A_r002_Two.mp4", lk, ["-vf", "scale=480:-2", "-c:v", "libx264", "-b:v", "300k"])
    mix = d / "mix.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(d / "a" / "A_r001_One.mp4"),
            "-i",
            str(d / "a" / "A_r003_Three.mp4"),
            "-filter_complex",
            "[0:v][1:v]blend=all_mode=average",
            "-c:v",
            "libx264",
            "-crf",
            "20",
            "-an",
            str(mix),
        ],
        check=True,
    )
    return src, a, b, lk, mix


@pytest.mark.slow
def test_reading_on_workers_gives_every_number_a_one_by_one_read_gives(films, monkeypatch):
    src, a, _, lk, mix = films
    for suspect in (lk, mix):
        monkeypatch.setenv("SELAMARK_READ_WORKERS", "1")
        here = detect(a, suspect, src, log=lambda *_: None)
        monkeypatch.setenv("SELAMARK_READ_WORKERS", "3")
        monkeypatch.setattr(dt, "POOL_MIN_FRAMES", 0)
        pooled = detect(a, suspect, src, log=lambda *_: None)
        monkeypatch.undo()
        assert numbers(pooled) == numbers(here)
    assert here.verdict == "match" and set(here.accused) == {"One", "Three"}


class Kept(Plain):
    """A search's memo: hashes and tracks as Plain gives them, and the time maps and registrations
    it keeps."""

    def __init__(self):
        self.registrations, self.alignments = {}, {}


@pytest.mark.slow
def test_a_second_job_of_the_same_film_registers_no_frame_again(films, monkeypatch):
    """Two jobs of one film, read in one search: the frames' registrations do not depend on the
    job, so the second read takes them from the first (each was SIFT on two pictures)."""
    src, a, b, lk, _ = films
    monkeypatch.setenv("SELAMARK_READ_WORKERS", "1")
    calls, aligned = [], []
    real, real_align = dt.register, dt.align
    monkeypatch.setattr(dt, "register", lambda s, f: calls.append(1) or real(s, f))
    monkeypatch.setattr(dt, "align", lambda *a, **k: aligned.append(1) or real_align(*a, **k))
    memo = Kept()
    first = detect(b, lk, src, log=lambda *_: None, memo=memo)
    n = len(calls)
    assert n > 0 and first.verdict == "mark not found"
    second = detect(a, lk, src, log=lambda *_: None, memo=memo)
    assert len(calls) == n, "the second job registered frames again"
    assert len(aligned) == 1, "the second job lined up time again"
    assert numbers(second) == numbers(detect(a, lk, src, log=lambda *_: None))
    assert second.accused == ["Two"]


@pytest.mark.slow
def test_cancel_during_a_read_on_workers_stops_it_and_ends_every_worker(films, monkeypatch):
    src, a, _, lk, _ = films
    monkeypatch.setenv("SELAMARK_READ_WORKERS", "2")
    monkeypatch.setattr(dt, "POOL_MIN_FRAMES", 0)
    readers, workers = [], []

    class Reader(dt._SegmentReader):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            readers.append(self)

        def close(self):
            workers.extend(self.pool._processes.values())
            super().close()

    monkeypatch.setattr(dt, "_SegmentReader", Reader)

    class Stop:
        def __init__(self):
            self.n = 0

        def is_set(self):
            self.n += bool(readers)
            return self.n > 300  # well into the read: some frames are with the workers

    t0 = time.monotonic()
    with pytest.raises(Cancelled):
        detect(a, lk, src, log=lambda *_: None, cancel=Stop())
    assert time.monotonic() - t0 < 60
    assert readers and workers, "the read ran on workers"
    assert all(not p.is_alive() for p in workers)


CHILD = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, {root!r})
    import numpy as np
    import sela_mark.detect as dt
    if __name__ == "__main__":
        r = dt._SegmentReader(10 ** 6, bytes(32), 16, 16, np.ones((16, 16), np.float32), np.ones((1, 16, 16), np.float32))
        for f in [r.pool.submit(time.sleep, 0.5) for _ in range(2)]:
            f.result()
        print(" ".join(str(p) for p in r.pool._processes), flush=True)
        time.sleep(120)
""")


def test_no_worker_outlives_its_reader_when_the_reader_is_killed(tmp_path):
    """The engine is killed after Cancel's grace, or crashes: its read's workers end with it."""
    from selamark_app.runner import pid_alive

    script = tmp_path / "reader.py"
    script.write_text(CHILD.format(root=str(Path(__file__).resolve().parents[1])), encoding="utf-8")
    out = tmp_path / "out.txt"
    with open(out, "w") as fo, open(tmp_path / "err.txt", "w") as fe:
        child = subprocess.Popen(
            [sys.executable, str(script)],
            stdout=fo,
            stderr=fe,
            env=dict(os.environ, SELAMARK_READ_WORKERS="2"),
        )
    try:
        deadline = time.monotonic() + 60
        while not out.read_text().strip():
            assert child.poll() is None, (tmp_path / "err.txt").read_text()
            assert time.monotonic() < deadline
            time.sleep(0.1)
        workers = [int(p) for p in out.read_text().split()]
        assert workers and all(pid_alive(p) for p in workers)
    finally:
        child.kill()
        child.wait()
    deadline = time.monotonic() + 15
    while any(pid_alive(p) for p in workers):
        assert time.monotonic() < deadline, "a worker outlived its reader"
        time.sleep(0.2)


def test_the_speeds_of_a_time_line_up_are_tried_at_once(monkeypatch):
    """align tries five playback speeds; each is a time map of its own, so they run side by side.
    The answer is the one trying them in turn gives (combined in the same order)."""
    import numpy as np

    rng = np.random.default_rng(1)
    o = np.abs(rng.normal(size=(2, 6000))).cumsum(1) % 7
    s = o[:, 2000:2480] + rng.normal(0, 0.1, (2, 480))
    on = dt._normalise(o)
    best = None
    for sp in dt.SPEEDS:  # align as it was: one speed after another
        mp, q = dt.time_map(on, dt._normalise(dt._resample(s, sp)), 24.0, lambda f: None)
        q /= sp
        if best is None or q > best[1] * 1.05:
            best = (mp, q, sp)
    n = s.shape[1]
    i = np.minimum(np.rint(np.arange(n) * best[2]).astype(np.int64), len(best[0]) - 1)
    mapping, speed = dt.align(o, s, 24.0)
    assert speed == best[2] and np.array_equal(mapping, best[0][i])
    real = dt.time_map

    def slow(*args, **kw):
        time.sleep(0.3)
        return real(*args, **kw)

    monkeypatch.setattr(dt, "time_map", slow)
    t0 = time.monotonic()
    dt.align(o, s, 24.0)
    assert time.monotonic() - t0 < 0.3 * len(dt.SPEEDS) / 2, "the speeds were tried one after another"


def _frames(n: int = 3):
    """Suspect and original luma frames that line up (the identity registration), with picture
    enough for the photometric fit: a gradient and soft shapes, a little noise on the suspect."""
    import numpy as np

    rng = np.random.default_rng(7)
    y, x = np.mgrid[0:360, 0:640].astype(np.float32)
    orig = 50 + 140 * x / 640 + 30 * np.sin(y / 23) * np.cos(x / 41)
    return [
        (orig + rng.normal(0, 1.0, orig.shape).astype(np.float32), orig, np.eye(3), False) for _ in range(n)
    ]


def _job(key: bytes, width: int, height: int, exclude, tiles_xy):
    import sela_mark.pattern as pt

    gw, gh = pt.grid_size(width, height)
    return key, gw, gh, pt.keep_mask(gw, gh, exclude), pt.tile_windows(gw, gh, *tiles_xy)


def test_two_reads_in_one_process_keep_their_own_jobs(monkeypatch):
    """A job's key, grid, keep mask and tiles were one global per process, reset by every new
    reader: a second read started in the same process (another detect on another thread) made the
    first read the rest of its frames with the second's key and layout."""
    import numpy as np

    monkeypatch.setenv("SELAMARK_READ_WORKERS", "1")  # both read in this process
    a = _job(b"A" * 32, 1920, 1080, [[0.0, 0.85, 1.0, 1.0]], (2, 2))
    b = _job(b"B" * 32, 1440, 1080, [], (1, 1))
    frames = _frames()

    def alone(job):
        r = dt._SegmentReader(len(frames), *job)
        try:
            return [r.submit(seg, frames).result() for seg in (0, 1, 2)]
        finally:
            r.close()

    want_a, want_b = alone(a), alone(b)
    ra, rb = dt._SegmentReader(len(frames), *a), dt._SegmentReader(len(frames), *b)
    got_a, got_b = [], []
    for seg in (0, 1, 2):
        got_a.append(ra.submit(seg, frames).result())
        got_b.append(rb.submit(seg, frames).result())
    ra.close()
    rb.close()

    def same(x, y):
        return all(
            ex is not None and ey is not None and all(np.array_equal(p, q) for p, q in zip(ex, ey))
            for seg_x, seg_y in zip(x, y)
            for (_, ex), (_, ey) in zip(seg_x, seg_y)
        )

    assert same(got_a, want_a), "the first read kept its own key and layout"
    assert same(got_b, want_b)
    assert want_a[0][0][1][0].shape[1] == 4 and want_b[0][0][1][0].shape[1] == 1, "four tiles and one"


def test_each_worker_does_its_sums_on_one_thread(monkeypatch):
    """A worker measures a frame with matrix sums, and the maths library would give each of twelve
    workers a thread for every core: hundreds of threads fighting over the machine (a 20-core box
    showed a load of 500 with three traces going). Workers are started with one maths thread each;
    a number the user set is left alone."""
    names = ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
    for k in names:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MKL_NUM_THREADS", "3")
    monkeypatch.setenv("SELAMARK_READ_WORKERS", "2")
    r = dt._SegmentReader(
        10**6, bytes(32), 16, 16, np.ones((16, 16), np.float32), np.ones((1, 16, 16), np.float32)
    )
    try:
        assert r.pool is not None
        assert [r.pool.submit(os.getenv, k).result(timeout=120) for k in names] == ["1", "3", "1"]
        import cv2

        if sys.platform != "darwin":  # on a Mac OpenCV runs on one thread once told to, and still reports the
            # core count (measured: after setNumThreads(1), wall time equals CPU time and getNumThreads says 14)
            assert r.pool.submit(cv2.getNumThreads).result(timeout=120) == 1, (
                "and its picture work on one thread"
            )
    finally:
        r.close()
    monkeypatch.delenv("OPENBLAS_NUM_THREADS")
    r = dt._SegmentReader(
        3, bytes(32), 16, 16, np.ones((16, 16), np.float32), np.ones((1, 16, 16), np.float32)
    )
    assert r.pool is None and "OPENBLAS_NUM_THREADS" not in os.environ, (
        "a read in this process changes nothing"
    )
    r.close()


def test_a_clip_of_a_few_seconds_is_read_on_the_workers(monkeypatch):
    """A read of 72 frames (a 6 s clip at 24 fps with the fine pattern) ran in the engine's own process,
    one frame after another: a 10 s clip took 26 s to trace on a 20-thread machine, 11 s on the workers,
    with the same numbers (test_reading_on_workers_gives_every_number_a_one_by_one_read_gives). A read
    too short to pay for starting the workers stays here (a 5 s clip was slower on them on a Mac)."""
    monkeypatch.setenv("SELAMARK_READ_WORKERS", "4")
    monkeypatch.delenv("SELAMARK_POOL_MIN_FRAMES", raising=False)
    for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        # starting workers sets these: setenv records what was there (or that nothing was), so the
        # test's end puts it back; delenv alone records nothing for a name that is not set
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    r = dt._SegmentReader(
        72, bytes(32), 16, 16, np.ones((16, 16), np.float32), np.ones((1, 16, 16), np.float32)
    )
    short = dt._SegmentReader(
        71, bytes(32), 16, 16, np.ones((16, 16), np.float32), np.ones((1, 16, 16), np.float32)
    )
    try:
        assert r.pool is not None and short.pool is None
    finally:
        r.close()
        short.close()
