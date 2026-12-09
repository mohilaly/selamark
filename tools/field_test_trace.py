"""Trace the files a person added to a field-test kit (tools/make_field_kit.py made it): a phone
recording of a screen, a video back from WhatsApp, anything else dropped in the kit's folder.
Each is searched as the Trace page searches, against the kit's own job only (its keys folder),
and the answer, who is named and how sure are printed. Files traced before are skipped unless
--again is given; the issued copies themselves are skipped unless --all is given.

    uv run python tools/field_test_trace.py [--kit "~/Desktop/selamark field test"] [--store STORE] [--again] [--all]

STORE (default: the kit store beside the app's data, SELA/selamark-field-test) holds the kit's
keys folder, its source and the search cache; every result is appended to STORE/traced.jsonl.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_field_kit import DEFAULT_KIT, default_store  # noqa: E402
from trace_files import trace  # noqa: E402

from sela_mark.embed import Manifest, sha256  # noqa: E402

VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".3gp", ".mts", ".hevc"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kit", type=Path, default=DEFAULT_KIT)
    ap.add_argument("--store", type=Path, default=default_store())
    ap.add_argument("--again", action="store_true", help="trace files traced before too")
    ap.add_argument("--all", action="store_true", help="trace the issued copies too")
    a = ap.parse_args()
    kit, store = a.kit.expanduser(), a.store.expanduser()
    keys = store / "keys"
    issued = {r.file for m in keys.glob("*.manifest.json") for r in Manifest.load(m).recipients}
    log = store / "traced.jsonl"
    seen = set()
    if log.exists():
        seen = {
            json.loads(line).get("sha256")
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
    files = sorted(
        p
        for p in kit.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO and (a.all or p.name not in issued)
    )
    if not files:
        print(f"No new video files in {kit}.")
        return 0
    for f in files:
        h = sha256(f)
        if h in seen and not a.again:
            print(f"{f.name}: traced before (use --again)")
            continue
        r = trace(f, keys, store / "cache")
        r["sha256"] = h
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        if "error" in r:
            print(f"{f.name}: the search failed: {r['error']} ({r['wall_s']} s)")
            continue
        who = ", ".join(r["named"]) or "nobody"
        read = (
            f"; mark read on {r['usable_bits']} of {r['total_bits']} bits, presence {r['presence']}"
            if r.get("usable_bits") is not None
            else ""
        )
        print(f"{f.name}: {r['badge']}, {r['headline']}. Named: {who}. {r['sure']} ({r['wall_s']} s{read})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
