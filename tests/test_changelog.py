"""The change list the app carries (CHANGELOG.md): one version's notes, and the notes of every
version since the one a person last opened."""

from pathlib import Path

import sela_mark
from selamark_app import changelog

TEXT = (
    "# Changelog\n\nIntro.\n\n"
    "## 1.2.0 (3 Jan 2027)\n\n- Newest\n\n"
    "## 1.1.0 (2 Jan 2027)\n\n- Middle\n\n"
    "## 1.0.0 (1 Jan 2027)\n\n- Old\n"
)


def test_a_versions_notes_are_its_section_only():
    assert changelog.notes("1.1.0", TEXT) == "- Middle\n"
    assert changelog.notes("1.0.0", TEXT) == "- Old\n"
    assert changelog.notes("1.0", TEXT) is None and changelog.notes("2.0.0", TEXT) is None


def test_since_gives_every_version_after_the_last_seen_up_to_this_one_newest_first():
    got = changelog.since("1.0.0", "1.2.0", TEXT)
    assert [h for h, _ in got] == ["1.2.0 (3 Jan 2027)", "1.1.0 (2 Jan 2027)"]
    assert got[1][1] == "- Middle\n"


def test_since_leaves_out_versions_newer_than_this_one_and_the_one_already_seen():
    assert [h for h, _ in changelog.since("1.1.0", "1.1.0", TEXT)] == []
    assert [h for h, _ in changelog.since("1.0.0", "1.1.0", TEXT)] == ["1.1.0 (2 Jan 2027)"]


def test_since_nothing_seen_gives_this_version_alone():
    assert [h for h, _ in changelog.since(None, "1.1.0", TEXT)] == ["1.1.0 (2 Jan 2027)"]


def test_since_an_unreadable_last_version_gives_this_version_alone():
    assert [h for h, _ in changelog.since("not a version", "1.2.0", TEXT)] == ["1.2.0 (3 Jan 2027)"]


def test_the_app_finds_its_changelog_with_this_versions_notes():
    text = changelog.read()
    assert text is not None and changelog.notes(sela_mark.__version__, text)


def test_the_packaged_app_carries_the_changelog():
    spec = (Path(__file__).parents[1] / "packaging" / "selamark.spec").read_text(encoding="utf-8")
    assert '(str(ROOT / "CHANGELOG.md"), ".")' in spec


def test_since_a_current_version_that_is_not_x_y_z_gives_nothing():
    assert changelog.since(None, "1.2.0rc1", TEXT) == []


def test_a_damaged_changelog_reads_as_none(tmp_path, monkeypatch):
    bad = tmp_path / "CHANGELOG.md"
    bad.write_bytes(b"## 1.0.0\n\xff\xfe broken")
    monkeypatch.setattr(changelog, "path", lambda: bad)
    assert changelog.read() is None
