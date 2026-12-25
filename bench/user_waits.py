"""How long a user waits, step by step: a render as the app runs it, a trace's three steps, Make
Reference, and the pictures of Show Evidence. Every result is one JSON line on stdout.

  uv run python bench/user_waits.py render SOURCE WORK --job NAME [--n 4] [--encoder x264] [--key HEX]
                                    [--classic] [--no-reference]
  uv run python bench/user_waits.py trace KEYS CACHE FILE... [--cold]
  uv run python bench/user_waits.py reference MANIFEST
  uv run python bench/user_waits.py evidence MANIFEST SUSPECT [--moments 5]

render     the app's render: the film's activity track made beside the copies (selamark_app.runner's
           SourceTrack), embed() with the app's settings (fine pattern, Standard, unless --classic),
           the track and hash kept in WORK/cache. Prints seconds per stage and seconds per film-minute
           per copy.
trace      tools/trace_files.py's search, as the Trace page runs it, with the time each step started
           (exact copy, same film, hidden mark). --cold empties CACHE first.
reference  reference.make(force=True) on a job: Make Reference.
evidence   what Show Evidence decodes for one moment (both frames, the residual, the mark given), at
           MOMENTS moments of a trace's time map.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "bench"))


def _render(a) -> dict:
    from sela_mark.embed import Settings, embed
    from sela_mark.video import probe
    from selamark_app.runner import SourceTrack

    work = Path(a.work).resolve()
    copies, keys, cache = work / f"{a.job}-copies", work / "keys", work / "cache"
    shutil.rmtree(copies, ignore_errors=True)
    (keys / f"{a.job}.manifest.json").unlink(missing_ok=True)
    for f in keys.glob(f"{a.job}.*"):
        f.unlink()
    seg, tiles = (1.0, 2) if a.classic else (0.5, 8)
    s = Settings(
        seg_seconds=seg,
        tiles_x=tiles,
        tiles_y=tiles,
        alpha=1.2,
        encoder=a.encoder,
        parallel=a.parallel,
        save_reference=not a.no_reference,
    )
    names = [f"Name {i + 1}" for i in range(a.n)]
    stages: dict[str, float] = {}
    t0 = time.perf_counter()

    def heard(p) -> None:
        stages.setdefault(p.stage, round(time.perf_counter() - t0, 2))

    if a.sink:  # every encoder replaced by a sink that takes the frames: decode and marking only
        from copy_speed import patch_sinks

        patch_sinks(digest=False)
    film = SourceTrack(Path(a.source), None, None)
    key = bytes.fromhex(a.key) if a.key else None
    man = embed(Path(a.source), copies, names, a.job, s, keys, key=key, progress=heard)
    t_embed = time.perf_counter() - t0
    film.keep(Path(man), cache)
    film.stop()
    total = time.perf_counter() - t0
    minutes = probe(a.source).duration / 60
    order = [*stages, "end"]
    marks = [*stages.values(), round(t_embed, 2)]
    return dict(
        what="render",
        source=str(a.source),
        encoder=a.encoder,
        copies=a.n,
        parallel=a.parallel,
        pattern="classic" if a.classic else "fine",
        reference=not a.no_reference,
        sink=a.sink,
        seconds=round(total, 2),
        track_wait_s=round(total - t_embed, 2),
        stages={st: round(marks[i + 1] - marks[i], 2) for i, st in enumerate(order[:-1])},
        s_per_film_minute_per_copy=round(total / minutes / a.n, 2),
        manifest=str(man),
    )


def _trace(a) -> list[dict]:
    from trace_files import trace

    cache = Path(a.cache).resolve()
    out = []
    for f in a.files:
        if a.cold:
            shutil.rmtree(cache, ignore_errors=True)
        r = trace(Path(f).resolve(), Path(a.keys).resolve(), cache)
        r = {k: v for k, v in r.items() if k != "steps"}
        out.append(dict(what="trace", cold=a.cold, **r))
    return out


def _reference(a) -> dict:
    from sela_mark.reference import make

    stages: dict[str, float] = {}
    t0 = time.perf_counter()

    def heard(p) -> None:
        stages.setdefault(p.stage, round(time.perf_counter() - t0, 2))

    make(Path(a.manifest), progress=heard, force=True)
    return dict(
        what="reference", manifest=a.manifest, seconds=round(time.perf_counter() - t0, 2), stages=stages
    )


def _evidence(a) -> dict:
    import numpy as np

    from sela_mark.detect import detect, mark_given, mark_residual
    from sela_mark.embed import Manifest
    from sela_mark.video import grab_frame

    man = Path(a.manifest)
    m = Manifest.load(man)
    res = detect(man, Path(a.suspect), Path(m.source))
    pairs = [p for p in res.evidence.time_map if p[1] >= 0]
    picks = [pairs[int(i)] for i in np.linspace(0, len(pairs) - 1, a.moments)]
    rid = res.accused[0] if res.accused else m.recipients[0].id
    times = []
    for s_f, o_f in picks:
        t0 = time.perf_counter()
        grab_frame(Path(a.suspect), s_f / float(eval(m.fps)), (m.width, m.height))
        grab_frame(
            Path(m.source), o_f / float(eval(m.fps)), (m.width, m.height), m.settings.get("pre_filter")
        )
        t1 = time.perf_counter()
        mark_residual(man, Path(a.suspect), Path(m.source), int(s_f), int(o_f))
        t2 = time.perf_counter()
        mark_given(man, Path(m.source), int(o_f), rid)
        t3 = time.perf_counter()
        times.append(dict(frames=round(t1 - t0, 2), residual=round(t2 - t1, 2), given=round(t3 - t2, 2)))
    per = [sum(t.values()) for t in times]
    return dict(what="evidence", moments=times, mean_s=round(sum(per) / len(per), 2))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("source")
    r.add_argument("work")
    r.add_argument("--job", required=True)
    r.add_argument("--n", type=int, default=4)
    r.add_argument("--parallel", type=int, default=8)
    r.add_argument("--encoder", default="x264")
    r.add_argument("--key")
    r.add_argument("--classic", action="store_true")
    r.add_argument("--no-reference", action="store_true")
    r.add_argument("--sink", action="store_true", help="no encoders: decode and marking only")
    t = sub.add_parser("trace")
    t.add_argument("keys")
    t.add_argument("cache")
    t.add_argument("files", nargs="+")
    t.add_argument("--cold", action="store_true")
    f = sub.add_parser("reference")
    f.add_argument("manifest")
    e = sub.add_parser("evidence")
    e.add_argument("manifest")
    e.add_argument("suspect")
    e.add_argument("--moments", type=int, default=5)
    a = ap.parse_args()
    got = {"render": _render, "trace": _trace, "reference": _reference, "evidence": _evidence}[a.cmd](a)
    for line in got if isinstance(got, list) else [got]:
        print(json.dumps(line, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
