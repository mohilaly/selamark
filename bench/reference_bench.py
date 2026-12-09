"""How much a trace loses when it reads a job's saved reference instead of its original film.

    uv run python bench/reference_bench.py KEYFILE ORIGINAL ATTACK[=r002] [ATTACK[=r001] ...] [--json OUT]

For a job made with a saved reference (any job made since the reference was added; an older one gets
it with Make Reference or `sela_mark.reference.make`), each attack file is traced twice: against the
original film, then with the original out of reach, against the reference. `=r002` names the
recipient whose copy the attack was made from, so the right one's score is shown; without it the
strongest is. It prints both side by side, with the reference's size and bit rate, its projected size
for 2 hours, and how long it took to open (decrypt) it.

Media (films, attacks, key files) stay outside the repository or in its ignored `work/` folder.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sela_mark import reference  # noqa: E402
from sela_mark.detect import detect  # noqa: E402
from sela_mark.embed import Manifest  # noqa: E402


def score(res, rid: str | None) -> tuple[float, str]:
    """The named recipient's z (or the strongest's), and who it is."""
    rows = [r for r in res.rows if "z" in r]
    if not rows:
        return float("nan"), "exact copy" if res.verdict == "exact copy" else "-"
    row = next((r for r in rows if r["id"] == rid), None) if rid else max(rows, key=lambda r: r["z"])
    return (float(row["z"]), row["id"]) if row else (float("nan"), "-")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("manifest", type=Path)
    ap.add_argument("original", type=Path)
    ap.add_argument("attacks", nargs="+", help="suspect files, each optionally FILE=rNNN")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    m = Manifest.load(a.manifest)
    if m.reference is None:
        print("This job has no saved reference: make one first (sela_mark.reference.make).")
        return 2
    t0 = time.perf_counter()
    with reference.opened(a.manifest) as plain:
        opened_s = time.perf_counter() - t0
        size = m.reference["size"]
        film_s = m.n_frames / float(eval(m.fps))  # noqa: S307 - "24000/1001"
        out = dict(
            reference_bytes=size,
            plain_bytes=plain.stat().st_size,
            film_seconds=round(film_s, 2),
            kbps=round(size * 8 / film_s / 1000),
            gb_per_2h=round(size / film_s * 7200 / 1e9, 3),
            open_seconds=round(opened_s, 2),
            cases=[],
        )
        print(
            f"reference: {size:,} bytes for {film_s:.0f} s of film = {out['kbps']} kbit/s "
            f"({out['gb_per_2h']} GB for 2 hours); opened in {opened_s:.2f} s"
        )
        print(
            f"{'attack':32s} {'who':>5s} {'z original':>11s} {'z reference':>12s} {'ratio':>6s}  "
            f"{'verdict (original / reference)'}"
        )
        for spec in a.attacks:
            path, _, rid = spec.partition("=")
            path = Path(path)
            quiet = lambda *_: None  # noqa: E731
            t1 = time.perf_counter()
            with_original = detect(a.manifest, path, a.original, log=quiet)
            t2 = time.perf_counter()
            with_reference = detect(a.manifest, path, None, log=quiet, reference=plain)
            t3 = time.perf_counter()
            zo, who = score(with_original, rid or None)
            zr, _ = score(with_reference, rid or None)  # with no recipient named: each side's strongest
            ratio = zr / zo if zo and zo == zo and zr == zr else float("nan")
            case = dict(
                attack=path.name,
                recipient=who,
                z_original=round(zo, 2),
                z_reference=round(zr, 2),
                ratio=round(ratio, 3),
                verdict_original=with_original.verdict,
                verdict_reference=with_reference.verdict,
                named_original=with_original.accused,
                named_reference=with_reference.accused,
                seconds_original=round(t2 - t1, 1),
                seconds_reference=round(t3 - t2, 1),
            )
            out["cases"].append(case)
            print(
                f"{path.name[:32]:32s} {who:>5s} {zo:11.2f} {zr:12.2f} {ratio:6.3f}  "
                f"{with_original.verdict} {with_original.accused} / {with_reference.verdict} "
                f"{with_reference.accused}",
                flush=True,
            )
    if a.json:
        a.json.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
