"""The self-test proves the build it runs in: its own ffmpeg, which version and commit it is, and
the producer's journey with fixed keys, two jobs from one film included."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import sela_mark
from sela_mark import video
from selamark_app import selftest
from selamark_app.store import fixed_key

ROOT = Path(__file__).parents[2]


def git(*args) -> str:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_from_source_it_records_the_version_and_the_commit():
    got = selftest.build_identity()
    assert got["version"] == sela_mark.__version__
    assert got["commit"].split()[0] == git("rev-parse", "HEAD")


def test_a_frozen_app_records_the_commit_it_was_built_from(tmp_path, monkeypatch):
    (tmp_path / "BUILD").write_text("0123abcd\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert selftest.build_identity() == dict(version=sela_mark.__version__, commit="0123abcd")


@pytest.fixture
def frozen_at(tmp_path, monkeypatch):
    """A frozen app in tmp_path/app; returns a function that places ffmpeg and ffprobe in a folder."""
    names = [t + (".exe" if sys.platform == "win32" else "") for t in ("ffmpeg", "ffprobe")]
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(app), raising=False)
    monkeypatch.setattr(sys, "executable", str(app / names[0].replace("ffmpeg", "selamark")))
    monkeypatch.delenv("SELAMARK_FFMPEG_DIR", raising=False)
    video.ffmpeg_paths.cache_clear()

    def place(folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        for n in names:
            (folder / n).write_bytes(b"")
        return folder

    yield app, place
    video.ffmpeg_paths.cache_clear()


def test_a_frozen_app_passes_only_with_its_own_ffmpeg(frozen_at, tmp_path, monkeypatch):
    app, place = frozen_at
    place(app)
    ok, detail = selftest.bundled_ffmpeg()
    assert ok, detail
    monkeypatch.setenv("SELAMARK_FFMPEG_DIR", str(place(tmp_path / "elsewhere")))
    video.ffmpeg_paths.cache_clear()
    ok, detail = selftest.bundled_ffmpeg()
    assert not ok and "elsewhere" in detail, "an ffmpeg from outside the app proves nothing about the build"


def test_the_self_test_gives_each_job_a_fixed_key(tmp_path, qapp):
    assert selftest.store(tmp_path / "state", tmp_path).job_key is fixed_key


@pytest.mark.slow
def test_the_self_test_passes_from_source(tmp_path):
    out = tmp_path / "selftest"
    said = tmp_path / "selftest.out.txt"
    with open(
        said, "w", encoding="utf-8"
    ) as f:  # a file, never a pipe: an engine left behind would hold a pipe open
        run = subprocess.run(
            [sys.executable, "-m", "selamark_app", "--selftest", str(out)],
            cwd=ROOT,
            stdout=f,
            stderr=subprocess.STDOUT,
            timeout=1500,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        )
    report = json.loads((out / "selftest.json").read_text(encoding="utf-8"))
    failed = [c for c in report["checks"] if not c["ok"]]
    assert run.returncode == 0 and not failed, (
        failed or said.read_text(encoding="utf-8", errors="replace")[-2000:]
    )
    assert report["version"] == sela_mark.__version__ and report["commit"].split()[0] == git(
        "rev-parse", "HEAD"
    )
    names = [c["check"] for c in report["checks"]]
    for check in (
        "viewer shows the first frame",
        "second job from the same film rendered",
        "trace the second job's copy, nothing chosen",
        "restart keeps the library",
        "restart keeps the settings",
        "reopened after that quit: the jobs, the settings, nothing half made",
        "the window says its name in capitals and its version",
        "a card set to come and go is on the copy when it shows and off when it does not",
        "three files traced in turn: the list says who each names, and each opens its own answer",
        "reveal shows the mark painted into the named copy, and the hidden code given and read",
        "a file dropped into the watched folder is traced",
        "restart keeps the watched folder",
    ):
        assert check in names


def test_the_self_test_checks_the_update_path(tmp_path, monkeypatch):
    """Fast: the update part of the self-test alone (a local server stands in for GitHub)."""
    monkeypatch.delenv("SELAMARK_SELFTEST_ONLINE", raising=False)
    checks = []
    selftest._updates(tmp_path, lambda name, ok, detail="": checks.append((name, ok, detail)))
    assert [(n, ok) for n, ok, _ in checks] == [
        ("update: a newer release is found", True),
        ("update: its page is under the repository's releases on github.com", True),
        ("update: a release whose page is elsewhere is refused", True),
        ("update: a redirect off the GitHub API is refused", True),
        ("update: the release key is built in", True),
        ("update: a signed installer is downloaded and kept", True),
        ("update: an installer another key signed is never downloaded", True),
        ("update: a download that is not the signed file is deleted", True),
        ("update: trusted roots for HTTPS", True),
    ], checks
    assert not list(tmp_path.iterdir()), "the downloads are not left in the report's folder"
    from selamark_app import update

    assert update.RELEASE_KEYS == ("5f45bb40615e61e4edc3ddec2fbdb9a6d07224e219966b4b92fb46761a920b4c",), (
        "the throwaway key is put back"
    )
