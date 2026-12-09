"""How fast copies are made, and where the time goes.

  uv run python bench/copy_speed.py SOURCE WORKDIR --mode full|null|hash|decode|ceiling
        [--n 10] [--encoder nvenc] [--parallel 8] [--runs 1] [--key HEX] [--profile OUT.prof]

Modes:
  full     embed() as the app and the command line run it (visible names on).
  null     embed() with every encoder replaced by a sink that only counts the frames: decode plus
           marking, no encoding.
  hash     as null, but each sink keeps the SHA-256 of the raw frames it was sent; the "copies"
           hold those digests, so two runs with the same --key prove the mark is bit-identical.
  decode   read the source through the source chain and do nothing else.
  ceiling  one decode feeding `parallel` real encoders the unmarked frames: what the encoders
           allow, with no marking at all.

Prints one JSON line per run (seconds, frames, per-stage seconds, CPU seconds of this Python
process; digests in hash mode).
"""

from __future__ import annotations

import argparse
import cProfile
import hashlib
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sela_mark.embed as em  # noqa: E402
from sela_mark.video import even_size, open_encoder, probe, read_yuv, source_chain  # noqa: E402


class _Pipe:
    def __init__(self, digest: bool):
        self.bytes, self.h = 0, hashlib.sha256() if digest else None

    def write(self, b) -> int:
        n = memoryview(b).nbytes
        self.bytes += n
        if self.h:
            self.h.update(b)
        return n

    def close(self) -> None:
        pass


class _Empty:
    def read(self) -> bytes:
        return b""

    def close(self) -> None:
        pass


class Sink:
    """Stands in for an ffmpeg encoder: takes the raw frames, writes no video."""

    frames: dict[str, int] = {}

    def __init__(self, out: Path, size, digest: bool):
        self.out, self.size = Path(out), size
        self.stdin, self.stderr = _Pipe(digest), _Empty()

    def kill(self) -> None:
        pass

    def wait(self) -> int:
        w, h = self.size
        n = self.stdin.bytes // (w * h * 3 // 2)
        Sink.frames[str(self.out)] = n
        tag = self.stdin.h.hexdigest() if self.stdin.h else f"{self.out.name} {self.stdin.bytes}"
        self.out.write_text(f"{n} {tag}\n", encoding="utf-8")
        return 0


def patch_sinks(digest: bool) -> None:
    em.open_encoder = lambda out, size, *a, **kw: Sink(out, size, digest)
    em.frame_count = lambda path: Sink.frames[str(path)]


def run_embed(src: Path, wd: Path, a, key: bytes | None) -> dict:
    out, keys = wd / "copies", wd / "keys"
    for d in (out, keys):
        shutil.rmtree(d, ignore_errors=True)
    stages: dict[str, float] = {}
    t0 = time.perf_counter()

    def hear(p):
        stages.setdefault(p.stage, time.perf_counter() - t0)

    s = em.Settings(encoder=a.encoder, parallel=a.parallel)
    names = [chr(ord("A") + i % 26) + (str(i // 26) if i >= 26 else "") for i in range(a.n)]
    man = em.embed(src, out, names, "speed", s, keys, visible=not a.no_visible, key=key, progress=hear)
    total = time.perf_counter() - t0
    order = list(stages) + ["end"]
    marks = list(stages.values()) + [total]
    res = {
        "seconds": round(total, 2),
        "stages": {st: round(marks[i + 1] - marks[i], 2) for i, st in enumerate(order[:-1])},
    }
    m = em.Manifest.load(man)
    res["frames"] = m.n_frames
    if a.mode == "hash":
        res["digests"] = {r.id: (out / r.file).read_text(encoding="utf-8").split()[1] for r in m.recipients}
    return res


def run_decode(src: Path) -> dict:
    info = probe(src)
    t0 = time.perf_counter()
    n = sum(1 for _ in read_yuv(src, source_chain(info), even_size(info)))
    return {"seconds": round(time.perf_counter() - t0, 2), "frames": n}


def run_ceiling(src: Path, wd: Path, a) -> dict:
    info = probe(src)
    size = even_size(info)
    out = wd / "ceiling"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        procs = []
        for i in range(a.parallel):
            png = None
            if not a.no_visible:
                png = Path(tmp) / f"{i}.png"
                em.render_visible(chr(ord("A") + i), size, em.Settings(), png)
            procs.append(
                open_encoder(
                    out / f"c{i}.mp4", size, info, src if info.has_audio else None, png, a.encoder, 17
                )
            )
        n = 0
        for y, u, v in read_yuv(src, source_chain(info), size):
            frame = y.tobytes() + u.tobytes() + v.tobytes()
            for p in procs:
                p.stdin.write(frame)
            n += 1
        for p in procs:
            p.stdin.close()
        rcs = [p.wait() for p in procs]
    return {
        "seconds": round(time.perf_counter() - t0, 2),
        "frames": n,
        "encoders": a.parallel,
        "failed": sum(1 for rc in rcs if rc),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("workdir", type=Path)
    ap.add_argument("--mode", choices=["full", "null", "hash", "decode", "ceiling"], default="full")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--encoder", default="nvenc")
    ap.add_argument("--parallel", type=int, default=8)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--no-visible", action="store_true")
    ap.add_argument("--key", help="hex job key, so two runs mark identically")
    ap.add_argument("--profile", type=Path, help="write a cProfile of the run here (do not report its time)")
    a = ap.parse_args()
    a.workdir.mkdir(parents=True, exist_ok=True)
    key = bytes.fromhex(a.key) if a.key else None
    if a.mode in ("null", "hash"):
        patch_sinks(a.mode == "hash")
    for _ in range(a.runs):
        prof = cProfile.Profile() if a.profile else None
        cpu0 = time.process_time()
        if prof:
            prof.enable()
        if a.mode == "decode":
            res = run_decode(a.source)
        elif a.mode == "ceiling":
            res = run_ceiling(a.source, a.workdir, a)
        else:
            res = run_embed(a.source, a.workdir, a, key)
        if prof:
            prof.disable()
            prof.dump_stats(a.profile)
        res.update(
            mode=a.mode,
            encoder=a.encoder,
            n=a.n,
            parallel=a.parallel,
            python_cpu_seconds=round(time.process_time() - cpu0, 1),
        )
        print(json.dumps(res), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
