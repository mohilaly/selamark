#!/usr/bin/env python3
"""This project's one check: `python check.py` (`python3` on macOS and Linux).

It runs the bans and steps listed in check.toml beside this file, prints one line per step and
the tail of whatever failed, and exits 1 when anything failed. CI runs the same command, so a
change that passes here passes there.

    python check.py              everything
    python check.py --fast       skip the steps marked slow
    python check.py --only lint  the named steps (comma separated; "bans" names the bans)
    python check.py -v           print all the output of a failed step, not only its tail
    python check.py --baseline   record today's ban hits as debt (it only ever shrinks, see below)

check.toml:

    [[step]]
    name = "tests"
    run = "uv run pytest -q"
    slow = true                  # optional: skipped by --fast
    os = ["linux", "mac"]        # optional: runs on these systems only (windows, linux, mac)
    timeout = 600                # optional: seconds, default 1800

    [[ban]]
    name = "literal-box-path"
    pattern = 'F:\\\\Dev|C:\\\\Users'           # a regular expression, tried on each line
    files = ["**/*.py"]                          # optional globs, default every file git knows
    exclude = ["tests/fixtures/**"]              # optional globs
    why = "Read the folder from config.py: a literal path breaks on the other boxes."

A ban is the place for a correction: when a mistake comes back, write the pattern and a `why`
that names the right way. Debt: when a ban is added to code that already breaks it, `--baseline`
writes the hits per file to check-baseline.json and the check then fails only on a file with
more hits than its debt. `--baseline` adds debt for a ban it has never seen and lowers the
numbers of the others; it never raises one, so a new hit is fixed, not recorded.

This file is copied from a shared kit that several projects use; change it there, then update
the copy here.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path

KIT = 2
ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "check.toml"
BASELINE = ROOT / "check-baseline.json"
OWN = {"check.py", "check.toml", "check-baseline.json"}
SYSTEM = {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")
TAIL = 40
MAX_BYTES = 1_000_000
SHOWN = 15


def glob_re(glob):
    """A git-style glob as a regular expression on a forward-slash path."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out + r"\Z")


def project_files():
    """Every file git tracks or would track, as forward-slash paths; a plain walk outside git."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard", "-z"],
                             capture_output=True, timeout=120)
        if out.returncode == 0:
            return sorted(p for p in out.stdout.decode("utf-8", "replace").split("\0") if p)
    except (OSError, subprocess.SubprocessError):
        pass
    found = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in {"node_modules", "__pycache__"}]
        found += [(Path(folder) / n).relative_to(ROOT).as_posix() for n in names]
    return sorted(found)


def ban_hits(ban, files):
    """{path: [(line number, line)]} for one ban."""
    pattern = re.compile(ban["pattern"])
    wanted = [glob_re(g) for g in ban.get("files", ["**"])]
    skipped = [glob_re(g) for g in ban.get("exclude", [])]
    hits = {}
    for path in files:
        if path in OWN or not any(w.match(path) for w in wanted) or any(s.match(path) for s in skipped):
            continue
        full = ROOT / path
        try:
            if full.stat().st_size > MAX_BYTES:
                continue
            text = full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found = [(n, line.strip()) for n, line in enumerate(text.splitlines(), 1) if pattern.search(line)]
        if found:
            hits[path] = found
    return hits


def read_baseline():
    """The recorded debt. A file that cannot be read stops the check: rebuilding it from today's
    hits would record every new hit as debt."""
    if not BASELINE.exists():
        return {}
    try:
        debt = json.loads(BASELINE.read_text(encoding="utf-8"))
        if not isinstance(debt, dict) or not all(
                isinstance(files, dict) and all(isinstance(n, int) for n in files.values()) for files in debt.values()):
            raise ValueError("not {ban: {file: hits}}")
    except (OSError, ValueError) as error:
        print(f"check: {BASELINE.name} cannot be read ({error}). Bring it back from Git, then run again.")
        sys.exit(2)
    return debt


def write_baseline(bans, files):
    """Add debt for bans the baseline has never seen; lower, never raise, the rest."""
    old = read_baseline()
    new = {}
    for ban in bans:
        now = {path: len(found) for path, found in ban_hits(ban, files).items()}
        if ban["name"] in old:
            now = {path: min(count, old[ban["name"]][path]) for path, count in now.items() if path in old[ban["name"]]}
        new[ban["name"]] = dict(sorted(now.items()))   # kept when empty: the ban has been seen
    if new:
        BASELINE.write_text(json.dumps(new, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    elif BASELINE.exists():
        BASELINE.unlink()
    total = sum(sum(v.values()) for v in new.values())
    print(f"check: baseline written, {total} hits of debt in {sum(len(v) for v in new.values())} files.")
    return 0


def run_bans(bans, files):
    """Print each ban broken beyond its debt. Returns the number of bans that failed."""
    debt = read_baseline()
    failed = 0
    for ban in bans:
        owed = debt.get(ban["name"], {})
        over = {path: found for path, found in ban_hits(ban, files).items() if len(found) > owed.get(path, 0)}
        if not over:
            continue
        failed += 1
        print(f"FAIL ban {ban['name']}: {ban['why']}")
        lines = [(path, n, line, owed.get(path, 0)) for path, found in over.items() for n, line in found]
        for path, n, line, allowed in lines[:SHOWN]:
            note = f"  (this file's debt is {allowed} hits, it now has {len(over[path])})" if allowed else ""
            print(f"  {path}:{n}: {line[:160]}{note}")
        if len(lines) > SHOWN:
            print(f"  and {len(lines) - SHOWN} more")
    return failed


def stop_tree(proc):
    """Stop a step's shell and every process it started."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


def run_step(step, verbose):
    """Run one step. Returns (passed, seconds)."""
    env = dict(os.environ, PYTHONUTF8="1", NO_COLOR="1", FORCE_COLOR="0")
    started = time.time()
    limit = step.get("timeout", 1800)
    # Its own process group, so a step that runs late is stopped with everything it started.
    proc = subprocess.Popen(step["run"], shell=True, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
    try:
        raw = proc.communicate(timeout=limit)[0]
        passed = proc.returncode == 0
    except subprocess.TimeoutExpired:
        stop_tree(proc)
        try:
            raw = proc.communicate(timeout=10)[0]
        except subprocess.TimeoutExpired:
            raw = b""
        passed, raw = False, raw + f"\nstopped after {limit} s".encode()
    text = raw.decode("utf-8", "replace")
    seconds = time.time() - started
    print(f"{'ok  ' if passed else 'FAIL'} {step['name']}  {seconds:.1f}s  ({step['run']})")
    if not passed:
        lines = text.rstrip().splitlines()
        if not verbose and len(lines) > TAIL:
            print(f"  ... {len(lines) - TAIL} lines above, shown with -v")
            lines = lines[-TAIL:]
        print("\n".join("  " + line for line in lines))
    return passed, seconds


def problems(config):
    """What is wrong with check.toml, as lines for the reader."""
    for key in ("step", "ban"):
        tables = config.get(key, [])
        if not isinstance(tables, list) or not all(isinstance(table, dict) for table in tables):
            return [f"write [[{key}]] with two brackets, one for each {key}"]
    found = []
    for step in config.get("step", []):
        if not step.get("name") or not step.get("run"):
            found.append(f"a [[step]] needs name and run: {step}")
    for ban in config.get("ban", []):
        if not all(ban.get(key) for key in ("name", "pattern", "why")):
            found.append(f"a [[ban]] needs name, pattern and why: {ban}")
            continue
        try:
            re.compile(ban["pattern"])
        except re.error as error:
            found.append(f"ban {ban['name']}: pattern does not compile: {error}")
    names = [x["name"] for x in config.get("step", []) + config.get("ban", []) if x.get("name")]
    found += [f"the name {name} is used twice" for name in sorted({n for n in names if names.count(n) > 1})]
    if not config.get("step") and not config.get("ban"):
        found.append("check.toml lists no step and no ban")
    return found


def main(argv):
    parser = argparse.ArgumentParser(description="This project's one check.")
    parser.add_argument("--fast", action="store_true", help="skip the steps marked slow")
    parser.add_argument("--only", default="", help="run the named steps only; bans = the bans")
    parser.add_argument("-v", "--verbose", action="store_true", help="all the output of a failed step")
    parser.add_argument("--baseline", action="store_true", help="record today's ban hits as debt")
    parser.add_argument("--version", action="store_true", help="print the kit version")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if args.version:
        print(KIT)
        return 0
    try:
        config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        print(f"check: cannot read {CONFIG.name}: {error}")
        return 2
    wrong = problems(config)
    if wrong:
        print("check: fix check.toml first:\n  " + "\n  ".join(wrong))
        return 2
    bans, steps = config.get("ban", []), config.get("step", [])
    if args.baseline:
        return write_baseline(bans, project_files())
    only = {name for name in args.only.split(",") if name}
    unknown = only - {"bans"} - {s["name"] for s in steps}
    if unknown:
        print(f"check: no step named {', '.join(sorted(unknown))}; steps: {', '.join(s['name'] for s in steps)}")
        return 2
    started, failed, skipped = time.time(), [], []
    if bans and (not only or "bans" in only):
        broken = run_bans(bans, project_files())
        if broken:
            failed.append("bans")
        else:
            print(f"ok   bans  ({len(bans)})")
    for step in steps:
        if only and step["name"] not in only:
            continue
        if (args.fast and step.get("slow")) or SYSTEM not in step.get("os", [SYSTEM]):
            skipped.append(step["name"])
            continue
        if not run_step(step, args.verbose)[0]:
            failed.append(step["name"])
    note = f", skipped {', '.join(skipped)}" if skipped else ""
    if failed:
        print(f"check: FAILED: {', '.join(failed)}{note}")
        return 1
    print(f"check: passed in {time.time() - started:.0f}s{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
