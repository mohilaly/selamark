"""Every verdict number detect gives for a set of suspect files, as JSON, so two versions of the
engine can be compared field by field (the evidence for the UI is left out: it is new).

    uv run python tools/verdict_snapshot.py MANIFEST ORIGINAL OUT.json SUSPECT [SUSPECT ...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sela_mark.detect import detect  # noqa: E402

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


def main(argv: list[str]) -> int:
    manifest, original, out, *suspects = map(Path, argv)
    snap = {}
    for s in suspects:
        res = detect(manifest, s, original, log=lambda *_: None)
        snap[s.name] = {k: getattr(res, k) for k in FIELDS}
        print(s.name, res.verdict, res.accused)
    out.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
