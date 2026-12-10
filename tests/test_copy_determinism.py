"""A copy is a function of the film, the job's key, the settings and the person: the frames handed to a
copy's encoder are the same bit for bit however many copies one decode feeds at once, and on every
run. Anything that makes renders faster (batching, threads, how a frame is marked) must keep this, so
a change to how copies are made can be proved to change no copy.

The encoders are stood in for by sinks that keep the SHA-256 of every byte they are sent
(bench/copy_speed.py's hash mode), so encoder differences between machines do not enter.
"""

from __future__ import annotations

import hashlib

import pytest
from test_roundtrip import KEY, make_clip

import sela_mark.embed as em
from sela_mark.embed import Manifest, Settings, embed


class DigestSink:
    def __init__(self, out, size):
        self.out, self.size = out, size
        self.h, self.n = hashlib.sha256(), 0
        self.stdin, self.stderr = self, self

    def write(self, b) -> int:
        self.h.update(b)
        self.n += memoryview(b).nbytes
        return memoryview(b).nbytes

    def read(self) -> bytes:
        return b""

    def close(self) -> None:
        pass

    def kill(self) -> None:
        pass

    def wait(self) -> int:
        w, h = self.size
        self.out.write_text(f"{self.n // (w * h * 3 // 2)} {self.h.hexdigest()}\n", encoding="utf-8")
        return 0


@pytest.fixture
def sinks(monkeypatch):
    monkeypatch.setattr(em, "open_encoder", lambda out, size, *a, **kw: DigestSink(out, size))
    monkeypatch.setattr(em, "frame_count", lambda path: int(path.read_text(encoding="utf-8").split()[0]))


def digests(src, tmp, run: str, s: Settings, names) -> dict[str, str]:
    man = embed(src, tmp / run / "copies", names, "det", s, tmp / run / "keys", key=KEY)
    m = Manifest.load(man)
    return {r.name: (tmp / run / "copies" / r.file).read_text(encoding="utf-8") for r in m.recipients}


@pytest.mark.slow
@pytest.mark.parametrize("pattern", [(1.0, 2), (0.5, 8)], ids=["classic", "fine"])
def test_a_copy_is_the_same_bit_for_bit_however_it_is_batched(tmp_path, sinks, pattern):
    src = tmp_path / "film.mp4"
    make_clip(src, size="640x360", seconds=6)
    seg, tiles = pattern
    names = ["Name One", "Name Two", "Name Three", "Name Four", "Name Five"]
    base = dict(seg_seconds=seg, tiles_x=tiles, tiles_y=tiles, save_reference=False)
    one = digests(src, tmp_path, "one", Settings(parallel=1, **base), names)
    many = digests(src, tmp_path, "many", Settings(parallel=8, **base), names)
    again = digests(src, tmp_path, "again", Settings(parallel=2, **base), names)
    assert one == many == again
    assert len(set(one.values())) == len(names), "every person's copy differs"
