"""Print one version's notes from CHANGELOG.md, for its GitHub Release (.github/workflows/release.yml).

    python tools/release_notes.py 0.8.0 > notes.md

A version's section starts at its heading, "## 0.8.0 (4 December 2026)", and ends at the next
"## " heading. Exit 1 when the changelog has no section for that version, so a release is never
made without notes.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script, from any folder
from selamark_app.changelog import notes, path  # plain Python, no Qt: the release build has no packages

CHANGELOG = path()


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
