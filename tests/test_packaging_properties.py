"""Packaging rules that are plain text: the installer removes only what it made, and every step the
release and CI workflows run parses in the shell that runs it.

Bugs these guard: an upgrade removed the whole Start-menu folder with the user's own shortcuts in it
(B069); PowerShell read "$setup:" as a scoped variable and the release build stopped at that step
(B209).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
ISS = ROOT / "packaging" / "installer.iss"
FLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def section(text: str, name: str) -> list[str]:
    m = re.search(rf"^\[{name}\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    return [
        ln.strip()
        for ln in (m.group(1) if m else "").splitlines()
        if ln.strip() and not ln.strip().startswith(";")
    ]


def entries(name: str) -> list[dict[str, str]]:
    out = []
    for ln in section(ISS.read_text(encoding="utf-8"), name):
        out.append(
            {k.strip(): v.strip().strip('"') for k, v in (p.split(":", 1) for p in ln.split(";") if ":" in p)}
        )
    return out


@pytest.mark.parametrize("name", ["InstallDelete", "UninstallDelete"])
def test_the_installer_deletes_only_what_it_made(name):
    """Rule: the installer removes a whole folder only for {app}\\_internal (the program it carries);
    anything else only as a named file it made, or as a folder only if it is empty. Harm: an upgrade
    or uninstall deletes the user's own files, such as shortcuts put in the Start-menu folder."""
    for e in entries(name):
        kind, target = e["Type"].lower(), e["Name"]
        assert kind in ("files", "dirifempty", "filesandordirs"), e
        if kind == "filesandordirs":
            assert target == "{app}\\_internal", f"{name} removes all of {target}"
        if kind == "files":
            assert not re.search(r"[*?]", target) and target.lower().endswith((".lnk", ".exe", ".dll")), e


def run_steps():
    """(workflow, job, step, shell, script) for every `run:` step, its ${{ }} filled in."""
    for path in FLOWS:
        flow = yaml.safe_load(path.read_text(encoding="utf-8"))
        default = ((flow.get("defaults") or {}).get("run") or {}).get("shell")
        for jname, job in flow["jobs"].items():
            runs_on = str(job.get("runs-on", ""))
            job_default = ((job.get("defaults") or {}).get("run") or {}).get("shell") or default
            for i, step in enumerate(job.get("steps", [])):
                if "run" not in step:
                    continue
                shell = step.get("shell") or job_default or ("pwsh" if "windows" in runs_on else "bash")
                script = re.sub(r"\$\{\{.*?\}\}", "x", step["run"])
                yield path.name, jname, step.get("name", i), shell, script


def test_every_run_step_is_in_a_shell_the_check_below_knows():
    assert {s[3] for s in run_steps()} <= {"bash", "pwsh"}, {s[3] for s in run_steps()}


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="needs PowerShell 7 (pwsh)")
def test_every_powershell_step_parses():
    """Rule: every step the workflows run in PowerShell parses. Harm: the release build stops at a
    step that never ran before a tag was pushed (B209)."""
    scripts = {f"{f} / {j} / {s}": text for f, j, s, sh, text in run_steps() if sh == "pwsh"}
    check = (
        "$all = [Console]::In.ReadToEnd() | ConvertFrom-Json -AsHashtable; "
        "foreach ($k in $all.Keys) { $t = $null; $e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseInput($all[$k], [ref]$t, [ref]$e); "
        "foreach ($x in $e) { Write-Output ($k + ': ' + $x.Message) } }"
    )
    out = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", check],
        input=json.dumps(scripts),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "", out.stdout


def _bash_parses() -> bool:
    """Whether the bash found can check a script at all. On a Windows runner the first bash may be
    WSL's launcher in System32, which, with no Linux installed, refuses every script with no message."""
    if shutil.which("bash") is None:
        return False
    try:
        out = subprocess.run(["bash", "-n"], input="true\n", capture_output=True, text=True, timeout=60)
    except OSError:
        return False
    return out.returncode == 0


@pytest.mark.skipif(not _bash_parses(), reason="needs a bash that can check a script (bash -n)")
def test_every_bash_step_parses():
    """Rule: every step the workflows run in bash parses (bash -n). Harm: a release or CI run stops
    at a step that never ran before."""
    bad = []
    for f, j, s, sh, text in run_steps():
        if sh != "bash":
            continue
        out = subprocess.run(
            ["bash", "-n"], input=text, capture_output=True, text=True, encoding="utf-8", timeout=60
        )
        if out.returncode:
            bad.append(f"{f} / {j} / {s}: {out.stderr.strip()}")
    assert bad == []
