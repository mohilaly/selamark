"""One version, written in one place: sela_mark.__version__. The app shows it in About, the
self-test records it, pyproject.toml reads it (hatchling, dynamic), and the build scripts and the
PyInstaller spec read it; none of them writes a version of its own."""

import platform
import re
import tomllib
from pathlib import Path

import sela_mark

ROOT = Path(__file__).parents[1]


def test_the_version_is_written_only_in_sela_mark():
    assert re.fullmatch(r"\d+\.\d+\.\d+", sela_mark.__version__)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in project["project"] and project["project"]["dynamic"] == ["version"]
    assert project["tool"]["hatch"]["version"]["path"] == "sela_mark/__init__.py"
    locked = next(
        p
        for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
        if p["name"] == "selamark"
    )
    assert "version" not in locked, "uv.lock keeps no copy of a dynamic version"
    assert not (ROOT / "packaging" / "VERSION").exists()
    for script in ("build_win.ps1", "build_mac.sh", "selamark.spec"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8")
        assert "sela_mark" in text and sela_mark.__version__ not in text, script


def test_the_project_names_the_pythons_its_packages_are_built_with():
    """The Windows packages are built with Python 3.14 and the macOS ones with 3.13; no other
    Python is tested, so none other is allowed."""
    from packaging.specifiers import SpecifierSet

    pinned = SpecifierSet(
        tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["requires-python"]
    )
    assert platform.python_version() in pinned
    assert {v: v in pinned for v in ("3.12.9", "3.13.0", "3.14.9", "3.15.0")} == {
        "3.12.9": False,
        "3.13.0": True,
        "3.14.9": True,
        "3.15.0": False,
    }
