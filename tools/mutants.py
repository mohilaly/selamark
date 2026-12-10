"""Proves each property test can fail: puts a bug back (a mutant), runs the tests that guard against
it, and expects them to FAIL; then restores the file. A mutant its tests let through is a property
that proves nothing, and this script exits 1.

    uv run python tools/mutants.py              # every mutant
    uv run python tools/mutants.py B03 I01      # these only
    uv run python tools/mutants.py --list

Each mutant is a text replacement in one file (exactly one occurrence, else the mutant is reported as
stale: the code moved on and the mutant must be updated), and the tests to run against it. Mutants
are listed in tools/mutants/*.toml (one file per area; an id is unique across them). The working
tree's file is restored byte for byte even if the run is interrupted; a file another program holds
for a moment (Windows) is tried again for up to 10 s, and one that still cannot be written stops the
run, naming the file to restore with git.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LISTS = ROOT / "tools" / "mutants"


def restore(path: Path, before: bytes, tries: int = 50, wait_s: float = 0.2) -> None:
    """Put the file back as it was. On Windows another program (an editor, a virus scanner, a test's
    child process) may hold it for a moment: it is tried again for tries x wait_s seconds. A file
    that still cannot be put back stops the run: a bug must never be left in the working tree."""
    for i in range(tries):
        try:
            path.write_bytes(before)
            if path.read_bytes() == before:
                return
        except OSError:
            pass
        if i < tries - 1:
            time.sleep(wait_s)
    raise SystemExit(f"could not put back {path}: it still holds a mutant. Run: git checkout -- {path}")


def run(mutant: dict) -> tuple[str, float]:
    path = ROOT / mutant["file"]
    before = path.read_bytes()
    text = before.decode("utf-8")
    n = text.count(mutant["old"])
    if n != 1:
        return f"STALE ({n} matches)", 0.0
    t0 = time.monotonic()
    try:
        path.write_bytes(text.replace(mutant["old"], mutant["new"]).encode("utf-8"))
        rc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-x",
                "-p",
                "no:cacheprovider",
                "--hypothesis-profile=mutants",
                *mutant["tests"],
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        ).returncode
    finally:
        restore(path, before)
    took = time.monotonic() - t0
    return ("KILLED" if rc == 1 else "SURVIVED" if rc == 0 else f"ERROR (pytest exit {rc})"), took


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    mutants = [
        m
        for f in sorted(LISTS.glob("*.toml"))
        for m in tomllib.loads(f.read_text(encoding="utf-8"))["mutant"]
    ]
    ids = [m["id"] for m in mutants]
    if len(set(ids)) != len(ids):
        sys.exit(f"mutant ids used twice: {sorted({i for i in ids if ids.count(i) > 1})}")
    if a.ids:
        mutants = [m for m in mutants if m["id"] in a.ids]
    if a.list:
        for m in mutants:
            print(f"{m['id']}\t{m['rule']}")
        return 0
    bad = 0
    print("| id | rule | bug put back | tests | result | seconds |")
    print("|---|---|---|---|---|---|")
    for m in mutants:
        result, took = run(m)
        bad += result != "KILLED"
        print(
            f"| {m['id']} | {m['rule']} | {m['bug']} | {', '.join(Path(t).name for t in m['tests'])} "
            f"| {result} | {took:.0f} |",
            flush=True,
        )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
