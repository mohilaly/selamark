"""The record of every check made against a job: one JSON line per check in
`<job>.checks.jsonl` beside its manifest. The error budget assumes the checks were planned, so
every check is logged, by the command line and the app alike."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__
from .embed import sha256

if TYPE_CHECKING:
    from .detect import Result


def checks_log(manifest: Path) -> Path:
    return manifest.with_name(manifest.name.replace(".manifest.json", "") + ".checks.jsonl")


def checks_made(manifest: Path) -> int:
    """How many checks the job's log holds: its lines, counted as bytes, so a damaged line is
    still counted and never stops the count."""
    with open(checks_log(manifest), "rb") as f:
        return sum(1 for ln in f if ln.strip())


def checks_of(manifest: Path, suspect_sha256: str) -> list[dict]:
    """Every check in the job's log of the file with this SHA-256, oldest first."""
    out = []
    with open(checks_log(manifest), encoding="utf-8") as f:
        for ln in f:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("suspect_sha256") == suspect_sha256:
                out.append(rec)
    return out


def record_check(
    manifest: Path,
    suspect: Path,
    res: Result,
    original: Path | None,
    force: bool,
    frames_per_segment: int,
    suspect_sha256: str | None = None,
) -> tuple[dict, int]:
    """Append this check to the job's log; return its record and how many checks the log holds.
    `suspect_sha256`, when the caller already has it, saves reading the suspect again."""
    rec = dict(
        date=datetime.now().astimezone().isoformat(timespec="seconds"),
        suspect=str(suspect),
        suspect_sha256=suspect_sha256 or sha256(suspect),
        manifest_sha256=sha256(manifest),
        epsilon=res.epsilon,
        tests=res.tests,
        verdict=res.verdict,
        accused=res.accused,
        tool=__version__,
        original="saved reference"
        if getattr(res, "used_reference", False)
        else str(original)
        if original
        else "as in manifest",
        force=force,
        frames_per_segment=frames_per_segment,
    )
    with open(checks_log(manifest), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec, checks_made(manifest)
