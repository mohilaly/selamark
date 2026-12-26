"""The release build: its notes come from CHANGELOG.md, and the installers it names are the ones
the docs name."""

import importlib.util
import re
import sys
from pathlib import Path

import sela_mark

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("release_notes", ROOT / "tools" / "release_notes.py")
rn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rn)


def test_a_versions_notes_are_its_section_only():
    text = "# Changelog\n\n## 1.1.0 (2 Jan 2027)\n\n- New\n\n## 1.0.0 (1 Jan 2027)\n\n- Old\n"
    assert rn.notes("1.1.0", text) == "- New\n"
    assert rn.notes("1.0.0", text) == "- Old\n"
    assert rn.notes("1.0", text) is None and rn.notes("2.0.0", text) is None


def test_this_version_has_notes_in_the_changelog():
    assert rn.main(["release_notes.py", sela_mark.__version__]) == 0


def test_the_release_build_names_the_installers_the_docs_name():
    """Setup.exe and the dmg are named the same by the build scripts, the release workflow and the
    README; SHA256SUMS.txt lists both."""
    win, mac = "-win64-setup.exe", "-macos-arm64.dmg"
    flow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert f"selamark-$VERSION{win}" in flow and f"selamark-$VERSION{mac}" in flow
    assert "> SHA256SUMS.txt" in flow
    assert "selamark-$Version-win64-setup.exe" in (ROOT / "packaging" / "make_installer.ps1").read_text(
        encoding="utf-8"
    )
    assert "selamark-$VER-macos-arm64.dmg" in (ROOT / "packaging" / "build_mac.sh").read_text(
        encoding="utf-8"
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"selamark-<version>{win}" in readme and f"selamark-<version>{mac}" in readme


def test_a_release_is_only_ever_a_draft():
    flow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    creates = re.findall(r"gh release create[^\n]*", flow)
    assert creates and all("--draft" in c for c in creates)
    assert "gh release edit" not in flow and "--latest" not in flow


def _macos_tags() -> list[tuple[int, int]]:
    """The macOS versions the Apple silicon wheels in uv.lock were built for (arm64 and universal2)."""
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    return [(int(a), int(b)) for a, b in re.findall(r"-macosx_(\d+)_(\d+)_(?:arm64|universal2)\.whl", lock)]


def test_the_mac_app_asks_for_the_macos_its_libraries_need():
    """The bundle said macOS 13, but the locked OpenCV wheel is built for macOS 15 only: on 13 or 14
    the app would start and then fail to load it. The floor is at least the newest wheel's."""
    spec = (ROOT / "packaging" / "selamark.spec").read_text(encoding="utf-8")
    floor = tuple(int(x) for x in re.search(r'"LSMinimumSystemVersion": "(\d+)\.(\d+)"', spec).groups())
    assert floor >= max(_macos_tags()), (floor, max(_macos_tags()))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(rf"macOS {floor[0]} \w+ or later, Apple silicon", readme), "README's system requirements"


def test_the_windows_installer_installs_for_the_user_only():
    """The wizard asked "for me only, or for all users?" (and for an administrator's password on
    the second), while the README says it installs for you only, with no administrator rights."""
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert re.search(r"^PrivilegesRequired=lowest\s*$", iss, re.M), "no administrator rights"
    assert "PrivilegesRequiredOverridesAllowed" not in iss, "and no question that offers them"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "It installs for you only (no administrator rights)" in readme


def test_the_installers_name_the_app():
    """The Start menu, the installer and the Mac's Applications folder said "selamark", then
    "SELAMARK". A person reads Underprint; file names and the program's own name keep "selamark",
    which installed copies look for when they update."""
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert '#define AppName "Underprint"' in iss and "AppName={#AppName}" in iss
    assert re.search(r'^Name: "\{group\}\\{#AppName\}"', iss, re.M), "the Start menu entry"
    assert "UsePreviousGroup=no" in iss, "an upgrade's Start menu entry takes the new name"
    for old in (r"{autoprograms}\SELAMARK\SELAMARK.lnk", r"{autodesktop}\SELAMARK.lnk"):
        assert f'Type: files; Name: "{old}"' in iss, f"an upgrade removes the old name's shortcut {old}"
    assert not re.search(r"^Type: filesandordirs; .*\{(?:group|autoprograms|autodesktop)\}", iss, re.M), (
        "and removes nothing else a person may have put in that folder"
    )
    assert "AppId={{6C1F7E2A-9B3D-4E57-A0C2-5E1D7B9F4A31}" in iss, (
        "the same app to Windows: it upgrades in place"
    )
    spec = (ROOT / "packaging" / "selamark.spec").read_text(encoding="utf-8")
    assert (
        'name="Underprint.app"' in spec
        and '"CFBundleDisplayName": "Underprint"' in spec
        and '"CFBundleName": "Underprint"' in spec
    )
    assert 'bundle_identifier="sa.sela.selamark"' in spec, "the same app to macOS: its settings stay"
    for script in ("build_mac.sh", "build_win.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8")
        assert "selamark.app" not in text.lower() and "'selamark'" not in text.lower(), script
    flow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "selamark.app" not in flow.lower() and flow.count("Underprint.app") >= 4, (
        "the release tests the app under its name"
    )
