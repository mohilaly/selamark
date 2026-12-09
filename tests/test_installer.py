"""The Windows build fails when Inno Setup fails, and never reports an installer left from an
earlier build as this one. ISCC here is a small .cmd standing in for it."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not shutil.which("pwsh"),
    reason="the Windows installer is made on Windows, with PowerShell 7",
)


def make_installer(tmp_path, iscc_body: str):
    """Run the installer step with this ISCC; its %SETUP% is where the real one would write."""
    iscc = tmp_path / "ISCC.cmd"
    iscc.write_text("@echo off\r\n" + iscc_body + "\r\n", encoding="ascii")
    out = tmp_path / "dist"
    out.mkdir(exist_ok=True)
    (tmp_path / "app").mkdir(exist_ok=True)
    return subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(ROOT / "packaging" / "make_installer.ps1"),
            "-Version",
            "9.9.9",
            "-SourceDir",
            str(tmp_path / "app"),
            "-OutDir",
            str(out),
            "-Iscc",
            str(iscc),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env=dict(os.environ, SETUP=str(out / "selamark-9.9.9-win64-setup.exe")),
    ), out / "selamark-9.9.9-win64-setup.exe"


def test_a_failed_iscc_fails_the_build_and_the_old_installer_is_not_reported(tmp_path):
    (tmp_path / "dist").mkdir()
    old = tmp_path / "dist" / "selamark-9.9.9-win64-setup.exe"
    old.write_text("an installer from an earlier build", encoding="utf-8")
    run, setup = make_installer(tmp_path, "echo Error on line 12: something & exit /b 2")
    assert run.returncode != 0
    assert "Inno Setup failed" in run.stdout + run.stderr and "exit code 2" in run.stdout + run.stderr
    assert not setup.exists(), "an old installer is never left to look like this build's"


def test_an_iscc_that_says_it_worked_but_made_nothing_fails_the_build(tmp_path):
    run, setup = make_installer(tmp_path, "exit /b 0")
    assert run.returncode != 0 and "made no" in run.stdout + run.stderr


def test_a_good_iscc_run_reports_its_installer(tmp_path):
    run, setup = make_installer(tmp_path, 'echo setup> "%SETUP%"')
    assert run.returncode == 0, run.stdout + run.stderr
    assert setup.exists() and setup.name in run.stdout


def test_an_upgrade_removes_the_earlier_versions_program_files_first():
    """An upgrade wrote the new files over the old: a library or module the new version no longer
    carries stayed in {app}\\_internal, and could be loaded in place of the right one. The installer
    now removes that folder before it installs (it holds only the program; jobs, keys and settings are
    elsewhere), and removes nothing else whole."""
    import re

    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    section = iss[iss.index("[InstallDelete]") : iss.index("[Icons]")]
    assert re.search(r'^Type: filesandordirs; Name: "\{app\}\\_internal"\s*$', section, re.M), section
    whole = re.findall(r"^Type: filesandordirs; .*$", iss, re.M)
    assert whole == ['Type: filesandordirs; Name: "{app}\\_internal"'], whole
