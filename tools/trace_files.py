"""Trace files the way the Trace page does (selamark_app.search.search: every job in a keys folder,
nothing chosen), against a keys folder and a cache of your own, and print what the card would say:
the answer, who is named, how sure, and how long each step took.

    uv run python tools/trace_files.py --keys KEYS --cache CACHE [--out results.jsonl] FILE...

KEYS holds the jobs' manifests (copies of them: every trace writes a line in the job's checks log
beside its manifest, so never point this at a real keys folder whose log must stay as it is).
CACHE is where hashes and film tracks are kept between searches (delete it to time a first search).
Each result is printed as one JSON line, also appended to --out. Peak memory is the process's own.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sela_mark.progress import Progress  # noqa: E402
from selamark_app import answer  # noqa: E402
from selamark_app.model import Library, SearchRequest  # noqa: E402
from selamark_app.search import known_jobs, search  # noqa: E402


def peak_rss_mb() -> float | None:
    try:
        import resource

        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(
            r / (1 << 20) if sys.platform == "darwin" else r / 1024, 1
        )  # bytes on macOS, KB on Linux
    except ImportError:
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            c = PMC()
            c.cb = ctypes.sizeof(c)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
            return round(c.PeakWorkingSetSize / (1 << 20), 1)
        except Exception:  # noqa: BLE001
            return None


def trace(
    path: Path,
    keys: Path,
    cache: Path,
    epsilon: float = 1e-6,
    frames: int = 6,
    first: Path | None = None,
    verbose: bool = False,
) -> dict:
    """One search, as the Trace page runs it, and what its card says."""
    jobs = known_jobs(Library(), keys)
    t0 = time.monotonic()
    marks: list[tuple[float, str]] = []  # (seconds, what) each time the step's text changes
    stages: dict[str, float] = {}
    last = [""]

    def progress(p: Progress) -> None:
        now = round(time.monotonic() - t0, 1)
        stages.setdefault(p.stage, now)
        if p.message and p.message != last[0]:
            last[0] = p.message
            marks.append((now, p.message))
            if verbose:
                print(f"  {now:8.1f} s  {p.message}", file=sys.stderr, flush=True)

    def log(s: str) -> None:
        now = round(time.monotonic() - t0, 1)
        marks.append((now, "log: " + s))
        if verbose:
            print(f"  {now:8.1f} s  log: {s}", file=sys.stderr, flush=True)

    req = SearchRequest(path, jobs, cache, first, epsilon, frames)
    cpu0 = os.times()
    error = None
    try:
        out = search(req, progress=progress, log=log)
    except Exception as e:  # noqa: BLE001 - a crash is a result here
        out, error = None, f"{type(e).__name__}: {e}"
    wall = round(time.monotonic() - t0, 1)
    cpu1 = os.times()
    cpu = round(cpu1.user + cpu1.system - cpu0.user - cpu0.system, 1)  # this process; ffmpeg's own is apart
    res = dict(
        file=str(path),
        size_bytes=path.stat().st_size,
        wall_s=wall,
        cpu_s=cpu,
        stage_start_s=stages,
        peak_rss_mb=peak_rss_mb(),
        steps=marks,
    )
    if out is None:
        return dict(res, error=error)
    w = answer.words(out, None)
    t = out.trace
    res.update(
        answer=out.answer.name,
        badge=w.badge,
        headline=w.headline,
        line=w.line,
        sure=w.sure,
        how=w.how,
        named=list(t.accused) if t else [],
        verdict=t.verdict.value if t else None,
        presence=round(t.presence, 2) if t else None,
        usable_bits=t.usable_bits if t else None,
        total_bits=t.total_bits if t else None,
        mapped_frames=t.mapped_frames if t else None,
        log10_bound=round(answer.wrong_odds(out), 2) if t and t.rows else None,
        tests=out.tests,
        jobs=[
            dict(
                job=x.job,
                film=x.film.value if x.film else None,
                seconds=x.seconds,
                verdict=x.verdict.value if x.verdict else None,
                by_hash=x.by_hash.value if x.by_hash else None,
                problem=x.problem.message if x.problem else None,
            )
            for x in out.tried
        ],
    )
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--keys", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--epsilon", type=float, default=1e-6)
    ap.add_argument("--frames", type=int, default=6)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    for f in a.files:
        r = trace(f.resolve(), a.keys.resolve(), a.cache.resolve(), a.epsilon, a.frames, verbose=a.verbose)
        line = json.dumps(r, ensure_ascii=False)
        print(line, flush=True)
        if a.out:
            with open(a.out, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
