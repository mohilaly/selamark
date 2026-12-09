"""How long other footage lines up by motion with a job's film, by chance: every 30 s stretch of a
file (not only the 10 the film step takes) lined up with the job's source track as the film step
does, and the line-ups checked as pictures. One JSON line per file.

    uv run python tools/chance_lineups.py MANIFEST --cache CACHE [--original FILE] FILE...

A line-up whose picture registers is the same film (a re-cut, a trailer); one that does not is
motion alone: chance, for footage known to be another film (our own film's dark scenes can line up
unconfirmed too). The film step calls a stretch our film once one steady run reaches film.PARTIAL_S
seconds, or once film.needed() seconds line up in all.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sela_mark import film  # noqa: E402
from sela_mark.detect import activity_track, suspect_chain  # noqa: E402
from sela_mark.embed import Manifest  # noqa: E402
from sela_mark.video import probe  # noqa: E402
from selamark_app.search import DiskMemo  # noqa: E402


def scan(
    path: Path, source: np.ndarray, original: Path, chain: str, fps: Fraction, window_s: float = 30.0
) -> dict:
    t0 = time.monotonic()
    whole = activity_track(path, suspect_chain(fps), lambda n: None)
    n = round(window_s * float(fps))
    rows = []
    for a in range(0, whole.shape[1] - n // 2, n):
        t = whole[:, a : a + n]
        seen = film.Look(fps, (a / float(fps),), (t,))
        lu = film.lined_up(source, seen)
        same = None
        if film.enough(lu, seen) or film.partial(lu):
            try:
                same = film.same_picture(path, original, chain, fps, lu)
            except Exception:  # noqa: BLE001
                same = None
        rows.append(
            dict(
                start_s=round(a / float(fps), 1),
                seconds=round(lu.seconds, 1),
                run=round(lu.run, 1),
                enough=film.enough(lu, seen),
                partial=film.partial(lu),
                ambiguous=lu.ambiguous,
                moving=seen.moving,
                same_picture=same,
            )
        )
    # Motion that lines up with no picture to confirm it: chance for unrelated footage, but also
    # our own film in a dark or soft scene. Which it is, the caller knows.
    unconfirmed = [r for r in rows if r["same_picture"] is not True]
    return dict(
        file=path.name,
        duration_s=round(probe(path).duration, 1),
        windows=len(rows),
        lined_up=sum(r["enough"] or r["partial"] for r in rows),
        same_picture=sum(r["same_picture"] is True for r in rows),
        unconfirmed_lined_up=sum(r["enough"] or r["partial"] for r in unconfirmed),
        longest_unconfirmed_run_s=max((r["run"] for r in unconfirmed), default=0.0),
        longest_unconfirmed_seconds=max((r["seconds"] for r in unconfirmed), default=0.0),
        wall_s=round(time.monotonic() - t0, 1),
        rows=rows,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--original", type=Path)
    a = ap.parse_args()
    m = Manifest.load(a.manifest)
    original = a.original or Path(m.source)
    source = DiskMemo(a.cache).track(original, m.chain, lambda n: None)
    for f in a.files:
        print(json.dumps(scan(f, source, original, m.chain, Fraction(m.fps)), ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
