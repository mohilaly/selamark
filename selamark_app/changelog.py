"""The change list, CHANGELOG.md, as the app and the release build read it.

A version's section starts at its heading, "## 0.8.0 (4 December 2026)", and ends at the next
"## " heading. The release build prints one version's section as its GitHub Release's notes
(tools/release_notes.py); the app shows the sections a person has not seen yet (What's new). Plain
Python, with no Qt, so the release build runs it without the app's packages.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

HEADING = re.compile(r"^## (\S+)[^\n]*$", re.M)


def path() -> Path:
    """Where the change list is: inside the packaged app (packaging/selamark.spec puts it there),
    or at the top of the repository when run from source."""
    bundle = getattr(sys, "_MEIPASS", None)
    return (Path(bundle) if bundle else Path(__file__).resolve().parent.parent) / "CHANGELOG.md"


def read() -> str | None:
    try:
        return path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # missing or damaged: the app shows no notes
        return None


def parse_version(text: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise ValueError(f"not a version: {text!r}")
    return tuple(int(g) for g in m.groups())


def notes(version: str, text: str) -> str | None:
    m = re.search(rf"^## {re.escape(version)}(?=[ \t(]|$)[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() + "\n" if m and m.group(1).strip() else None


def since(last: str | None, current: str, text: str) -> list[tuple[str, str]]:
    """(heading, notes) of each version after `last` up to `current`, newest first. With no last
    version, or one that is not a version, `current` alone."""
    try:
        low = parse_version(last) if last else None
    except ValueError:
        low = None
    try:
        high = parse_version(current)
    except ValueError:
        return []
    found = []
    for m in HEADING.finditer(text):
        try:
            v = parse_version(m.group(1))
        except ValueError:
            continue
        if (v == high if low is None else low < v <= high) and (body := notes(m.group(1), text)):
            found.append((m.group(0)[3:].strip(), body))
    return found
