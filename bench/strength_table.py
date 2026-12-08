"""The results of `bench/strength_grid.py` as the README's table: one row for each setting benched.

  uv run python bench/strength_table.py WORKDIR

Reads each setting's `result.json` and `bench_report.json` under WORKDIR. z is the right recipient's
score in a case (the highest when a case names several); "bound" is the most often someone who never
had the copy would score that high, as a power of ten rounded towards the weaker claim.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

NAMES = {0.8: "Lighter", 1.2: "Standard", 1.8: "Stronger"}
ENCODERS = {"x264": "x264", "nvenc": "NVENC", "videotoolbox": "VideoToolbox"}
SHOWN = ("clean", "trim_20s", "camcord_sim")       # the re-encode, the 20 s excerpt, the simulated phone recording


def bound_words(log10_bound: float) -> str:
    """The bound as a power of ten, rounded towards the weaker claim: 10^-25.6 is "10^-25", never
    "10^-26". The bench stores the exponent to one decimal, so a stored -26.0 may have been -25.96:
    that half step is given away too, and it reads "10^-25"."""
    return f"10^{math.ceil(round(log10_bound + 0.05, 2))}"


def row(folder: Path) -> tuple[tuple, str] | None:
    """The table's row for one setting's folder; None, and a line on stderr, for a folder that holds
    no finished setting, so a row missing from the table is never missing silently."""
    try:
        r = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        cases = {c["attack"]: c for c in json.loads((folder / "bench_report.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError) as e:
        print(f"left out: {folder.name} ({type(e).__name__}: {e})", file=sys.stderr)
        return None
    a, seg, size = r["alpha"], r["seg_seconds"], r.get("card_size", 100)
    enc, crf = r.get("encoder", "x264"), r.get("crf", 17)
    lines = folder.name.endswith("_lines")
    name = f"{NAMES[a]} ({a:g})" if a in NAMES else f"{a:g}, not offered"
    q = r.get("quality") or {}
    z = [f"{cases[k]['best_z']:.1f}" if cases[k]["ok"] else f"not named ({cases[k]['best_z']:.1f})" for k in SHOWN]
    phone = cases["camcord_sim"]
    cells = [name, f"{seg:g} s", f"{ENCODERS[enc]}, CRF {crf}",
             f"{size} %" + (", header and footer" if lines else ""), f"{r['passed']} of {r['cases']}",
             f"{q['vmaf']:.1f} ({q['vmaf_lowest_frame']:.1f})" if q else "", f"{q['psnr']:.1f}" if q else "",
             z[0], z[1], f"{z[2]} ({bound_words(phone['best_log10_bound'])})"]
    order = ((enc, crf) != ("x264", 17), size != 100, a not in NAMES, seg not in (0.5, 1.0), a, seg, enc, crf)
    return order, "| " + " | ".join(cells) + " |"


def main() -> int:
    rows = sorted(r for f in Path(sys.argv[1]).iterdir() if f.is_dir() and (r := row(f)) is not None)
    print("| Hidden mark | Pattern | Encoder, Quality | Name size | Cases passed | VMAF (lowest frame) | PSNR dB | z, "
          "re-encode | z, 20 s excerpt | z, simulated phone recording (bound) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for _, line in rows:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
