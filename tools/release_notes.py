"""Print one version's notes from CHANGELOG.md, for its GitHub Release (.github/workflows/release.yml).

    python tools/release_notes.py 0.8.0 > notes.md

A version's section starts at its heading, "## 0.8.0 (4 December 2026)", and ends at the next
"## " heading. Exit 1 when the changelog has no section for that version, so a release is never
made without notes.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"


def notes(version: str, text: str) -> str | None:
    m = re.search(rf"^## {re.escape(version)}(?=[ \t(]|$)[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() + "\n" if m and m.group(1).strip() else None


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    found = notes(argv[1], CHANGELOG.read_text(encoding="utf-8"))
    if found is None:
        print(f"CHANGELOG.md has no notes for {argv[1]}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(found)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
