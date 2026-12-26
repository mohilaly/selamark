"""Update Now: the app downloads this computer's installer only when the release's SHA256SUMS.txt
carries the release key's signature and the installer's SHA-256 is the one it gives; then it hands
over to the installer (Windows) or a helper (macOS) and quits. Every download here comes from a
local stand-in for GitHub; no installer is ever started."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_update import PAGE, GitHub

from selamark_app import signature, update
from selamark_app.update import Problem, Release, UpdateError

SECRET = bytes(range(32))  # the tests' release key
INSTALLER = b"MZ" + bytes(range(256)) * 12000  # about 3 MB: a download of several chunks


@pytest.fixture
def github():
    gh = GitHub()
    yield gh
    gh.close()


@pytest.fixture(autouse=True)
def release_key(monkeypatch):
    """The tests' key is the release key, and this computer is a Windows PC: the installer's name
    does not depend on where the tests run."""
    monkeypatch.setattr(update, "RELEASE_KEYS", (signature.public_key(SECRET).hex(),))
    monkeypatch.setattr(update, "_here", lambda: ("win32", "AMD64"))


def publish(
    gh: GitHub,
    version: str = "99.0.0",
    installer: bytes = INSTALLER,
    signed_installer: bytes | None = None,
    key: bytes = SECRET,
    without: tuple[str, ...] = (),
    listed: bool = True,
    sig: bytes | None = None,
    size: int | None = None,
    notes: str = "Notes",
) -> dict[str, bytes]:
    """A release on the stand-in: this computer's installer, SHA256SUMS.txt and its signature."""
    tag, name = f"v{version}", f"selamark-{version}-win64-setup.exe"
    sums = (
        f"{hashlib.sha256(signed_installer or installer).hexdigest()}  {name}\n" if listed else ""
    ) + f"{'0' * 64}  ffmpeg-9.1.tar.bz2\n"
    files = {
        name: installer,
        update.SUMS: sums.encode(),
        update.SUMS_SIG: sig
        if sig is not None
        else signature.sign(key, sums.encode()).hex().encode() + b"\n",
    }
    for n in without:
        files.pop(n)
    for n, body in files.items():
        gh.answer(200, body, {"Content-Type": "application/octet-stream"}, path=f"/dl/{tag}/{n}")
    raw = dict(
        tag_name=tag,
        draft=False,
        prerelease=False,
        published_at="2026-12-20T09:30:00Z",
        body=notes,
        html_url=PAGE + tag,
        assets=[
            dict(
                name=n,
                size=size if (size is not None and n == name) else len(b),
                browser_download_url=f"{gh.url}/dl/{tag}/{n}",
            )
            for n, b in files.items()
        ],
    )
    gh.answer(200, json.dumps(raw).encode())
    return files


def latest(gh: GitHub) -> Release:
    return update.fetch_latest(gh.latest)


# ---------- which installer, and where it may come from ----------


@pytest.mark.parametrize(
    "here, name",
    [
        (("win32", "AMD64"), "selamark-1.2.3-win64-setup.exe"),
        (("darwin", "arm64"), "selamark-1.2.3-macos-arm64.dmg"),
        (("darwin", "x86_64"), None),
        (("linux", "x86_64"), None),
        (("win32", "ARM64"), None),
    ],
)
def test_the_installer_for_this_computer(monkeypatch, here, name):
    monkeypatch.setattr(update, "_here", lambda: here)
    assert update.installer_name("1.2.3") == name


def test_a_release_lists_its_files_from_their_own_addresses():
    raw = dict(
        tag_name="v1.0.0",
        html_url=PAGE + "v1.0.0",
        assets=[
            dict(
                name="selamark-1.0.0-win64-setup.exe",
                size=10,
                browser_download_url=update.DOWNLOADS + "v1.0.0/selamark-1.0.0-win64-setup.exe",
            ),
            dict(name=update.SUMS, size=5, browser_download_url=update.DOWNLOADS + "v1.0.0/" + update.SUMS),
            dict(
                name=update.SUMS_SIG,
                size=5,
                browser_download_url=update.DOWNLOADS + "v1.0.0/" + update.SUMS_SIG,
            ),
        ],
    )
    rel = Release.from_github(raw)
    assert [a.name for a in rel.assets] == ["selamark-1.0.0-win64-setup.exe", update.SUMS, update.SUMS_SIG]
    assert rel.installable() and rel.tag == "v1.0.0"


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/mohilaly/selamark/releases/download/v0.9.0/selamark-1.0.0-win64-setup.exe",  # another tag
        "https://github.com/someone/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe",
        "https://evil.example/mohilaly/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe",
        "http://github.com/mohilaly/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe",
        "https://github.com/mohilaly/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe?x=1",
        "https://github.com/mohilaly/selamark/releases/download/v1.0.0/other.exe",  # another name
        "http://127.0.0.1:8080/dl/v1.0.0/selamark-1.0.0-win64-setup.exe",  # the stand-in, from GitHub's answer
        "",
        None,
        5,
    ],
)
def test_a_file_whose_address_is_not_its_releases_own_is_left_out(url):
    raw = dict(
        tag_name="v1.0.0",
        html_url=PAGE + "v1.0.0",
        assets=[dict(name="selamark-1.0.0-win64-setup.exe", size=10, browser_download_url=url)],
    )
    rel = Release.from_github(raw)
    assert rel.assets == () and not rel.installable()


def test_the_stand_ins_files_are_taken_only_from_the_stand_in(github):
    publish(github)
    assert latest(github).installable()
    name = "selamark-99.0.0-win64-setup.exe"
    for url in (
        "https://evil.example/dl/v99.0.0/" + name,
        update.DOWNLOADS + "v99.0.0/" + name,
        f"{github.url}/dl/v98.0.0/{name}",
        f"{github.url}/dl/v99.0.0/other.exe",
    ):
        raw = dict(
            tag_name="v99.0.0",
            html_url=PAGE + "v99.0.0",
            assets=[dict(name=name, size=1, browser_download_url=url)],
        )
        assert Release.from_github(raw, local=True).assets == (), url


@pytest.mark.parametrize(
    "source, target, ok",
    [
        (
            update.DOWNLOADS + "v1/x",
            "https://release-assets.githubusercontent.com/github-production-release-asset/1?jwt=x",
            True,
        ),
        (
            update.DOWNLOADS + "v1/x",
            "https://objects.githubusercontent.com/github-production-release-asset-2e65be/1",
            True,
        ),
        (update.DOWNLOADS + "v1/x", "http://release-assets.githubusercontent.com/x", False),
        (update.DOWNLOADS + "v1/x", "https://release-assets.githubusercontent.com.evil.example/x", False),
        (update.DOWNLOADS + "v1/x", "https://evil.example/x", False),
        (update.DOWNLOADS + "v1/x", "http://127.0.0.1:8080/x", False),
        (update.DOWNLOADS + "v1/x", "https://u:p" + "@release-assets.githubusercontent.com/x", False),
        (update.DOWNLOADS + "v1/x", "https://release-assets.githubusercontent.com:8443/x", False),
        ("http://127.0.0.1:8080/dl/v1/x", "http://127.0.0.1:8080/elsewhere", True),
        ("http://127.0.0.1:8080/dl/v1/x", "http://127.0.0.1:9090/elsewhere", False),
        ("http://127.0.0.1:8080/dl/v1/x", "https://release-assets.githubusercontent.com/x", False),
    ],
)
def test_where_a_download_may_be_sent(source, target, ok):
    assert update.download_redirect_ok(source, target) is ok


# ---------- the signed list ----------


def test_the_list_reads_as_sha256sum_writes_it():
    a, b = "a" * 64, "b" * 64
    assert update.parse_sums(f"{a}  one.exe\n{b} *two.dmg\n\n".encode()) == {"one.exe": a, "two.dmg": b}


@pytest.mark.parametrize(
    "text",
    [
        b"zz  one.exe\n",
        ("a" * 64 + "  ../one.exe\n").encode(),
        ("a" * 64 + "one.exe\n").encode(),
        ("A" * 64 + "  one.exe\n").encode(),
        ("a" * 64 + "  one.exe\n" + "b" * 64 + "  one.exe\n").encode(),
        b"\xff\xfe",
    ],
)
def test_anything_else_in_the_list_is_refused(text):
    with pytest.raises(UpdateError) as e:
        update.parse_sums(text)
    assert e.value.problem is Problem.BAD_RELEASE


def test_the_list_counts_only_with_the_release_keys_signature():
    sums = ("a" * 64 + "  one.exe\n").encode()
    good = signature.sign(SECRET, sums).hex().encode()
    assert update.signed_sums(sums, good + b"\r\n") == {"one.exe": "a" * 64}
    for sig in (
        signature.sign(bytes(32), sums).hex().encode(),
        good[:-2],
        b"",
        b"not hex",
        signature.sign(SECRET, sums + b" ").hex().encode(),
    ):
        with pytest.raises(UpdateError) as e:
            update.signed_sums(sums, sig)
        assert e.value.problem is Problem.NOT_SIGNED
    with pytest.raises(UpdateError):
        update.signed_sums(sums + ("b" * 64 + "  two.exe\n").encode(), good)
    with pytest.raises(UpdateError):
        update.signed_sums(sums, good, keys=())


# ---------- the download ----------


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_the_signed_installer_is_downloaded(github, tmp_path):
    files = publish(github)
    seen: list[tuple[int, int]] = []
    path, digest = update.download_installer(latest(github), tmp_path, lambda g, t: seen.append((g, t)))
    assert path == tmp_path / "selamark-99.0.0-win64-setup.exe" and path.read_bytes() == INSTALLER
    assert digest == sha(INSTALLER), "the signed SHA-256 goes with it, for the check at the hand-over"
    assert [p.rsplit("/", 1)[-1] for p in github.hits[1:]] == [update.SUMS, update.SUMS_SIG, path.name], (
        "the signature is checked before the installer is asked for"
    )
    assert seen[-1] == (len(INSTALLER), len(INSTALLER)) and [g for g, _ in seen] == sorted(g for g, _ in seen)
    assert list(tmp_path.iterdir()) == [path] and files


@pytest.mark.parametrize("case", ["no signature", "another key", "not listed", "no list"])
def test_an_installer_the_release_key_did_not_sign_is_never_downloaded(github, tmp_path, case):
    publish(
        github,
        without=(
            (update.SUMS_SIG,) if case == "no signature" else (update.SUMS,) if case == "no list" else ()
        ),
        key=bytes(32) if case == "another key" else SECRET,
        listed=case != "not listed",
    )
    with pytest.raises(UpdateError) as e:
        update.download_installer(latest(github), tmp_path)
    assert e.value.problem is Problem.NOT_SIGNED
    assert not any(h.endswith("-win64-setup.exe") for h in github.hits), "the installer is never asked for"
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


def test_a_download_that_is_not_the_signed_file_is_deleted(github, tmp_path):
    publish(github, installer=INSTALLER[:-1] + b"!", signed_installer=INSTALLER)
    with pytest.raises(UpdateError) as e:
        update.download_installer(latest(github), tmp_path)
    assert e.value.problem is Problem.DAMAGED and "not the file" in e.value.message
    assert not any(tmp_path.iterdir()), "nothing is kept"


def test_a_download_longer_than_the_release_says_is_stopped(github, tmp_path):
    publish(github, size=1000)
    with pytest.raises(UpdateError) as e:
        update.download_installer(latest(github), tmp_path)
    assert e.value.problem is Problem.DAMAGED and not any(tmp_path.iterdir())


def test_a_stopped_download_leaves_nothing(github, tmp_path):
    publish(github)
    stop = threading.Event()
    with pytest.raises(UpdateError) as e:
        update.download_installer(latest(github), tmp_path, lambda g, t: stop.set(), stop)
    assert e.value.problem is Problem.CANCELLED and not any(tmp_path.iterdir())


def test_stop_ends_a_download_that_trickles_in(tmp_path, monkeypatch):
    """A server that sends a byte now and then never makes Stop wait for a whole chunk."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Trickle(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(1 << 20))
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Trickle)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    t = time.monotonic()
    try:
        with pytest.raises(UpdateError) as e:
            update._get(f"http://127.0.0.1:{server.server_port}/x", 1 << 21, lambda c: None, cancel=stop)
    finally:
        server.shutdown()
    assert e.value.problem is Problem.CANCELLED and time.monotonic() - t < 3


def test_a_redirect_is_followed_without_reading_its_body():
    class Body:
        closed = False

        def close(self):
            self.closed = True

        def read(self, *a):
            raise AssertionError("the redirect's body is never read")

    import urllib.request

    body = Body()
    req = urllib.request.Request(update.DOWNLOADS + "v1.0.0/selamark-1.0.0-win64-setup.exe")
    new = update._StayOnGitHubFiles().redirect_request(
        req, body, 302, "Found", {}, "https://release-assets.githubusercontent.com/x"
    )
    assert new is not None and body.closed


def test_stop_before_the_signed_list_arrives_downloads_nothing(github, tmp_path):
    publish(github)
    stop = threading.Event()
    stop.set()
    rel = latest(github)
    github.hits.clear()
    with pytest.raises(UpdateError) as e:
        update.download_installer(rel, tmp_path, cancel=stop)
    assert e.value.problem is Problem.CANCELLED and github.hits == [], "not even the list is asked for"


def test_a_file_already_in_the_way_is_neither_used_nor_written_through(github, tmp_path):
    """The installer is written only as a new file: one already there (planted, or a link elsewhere)
    is not taken as the download, not written to and not deleted."""
    publish(github)
    planted = tmp_path / "selamark-99.0.0-win64-setup.exe"
    planted.write_bytes(INSTALLER)
    with pytest.raises(UpdateError) as e:
        update.download_installer(latest(github), tmp_path)
    assert e.value.problem is Problem.INSTALL
    assert planted.read_bytes() == INSTALLER and sorted(tmp_path.iterdir()) == [planted]


def test_a_download_kept_beside_others_takes_a_free_name(github, tmp_path):
    """Download (for a copy that cannot update itself) saves into the Downloads folder: a file
    already there is kept, and the new one takes the next free name."""
    publish(github)
    planted = tmp_path / "selamark-99.0.0-win64-setup.exe"
    planted.write_bytes(b"mine")
    got = [update.download_installer(latest(github), tmp_path, free_name=True)[0] for _ in range(2)]
    assert [p.name for p in got] == [
        "selamark-99.0.0-win64-setup (2).exe",
        "selamark-99.0.0-win64-setup (3).exe",
    ]
    assert planted.read_bytes() == b"mine" and all(p.read_bytes() == INSTALLER for p in got)


def test_a_stop_ends_a_program_the_update_runs(tmp_path):
    """Unpacking on macOS runs hdiutil and ditto, which can take a while: Stop (or quitting) ends
    them rather than waiting."""
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    t = time.monotonic()
    with pytest.raises(UpdateError) as e:
        update._run([sys.executable, "-c", "import time; time.sleep(30)"], "waiting", cancel)
    assert e.value.problem is Problem.CANCELLED and time.monotonic() - t < 10


def test_a_program_the_update_runs_says_why_it_failed(tmp_path):
    with pytest.raises(UpdateError) as e:
        update._run([sys.executable, "-c", "import sys; sys.exit('no room')"], "copying")
    assert e.value.problem is Problem.INSTALL and "copying: no room" in e.value.message
    update._run([sys.executable, "-c", "pass"], "nothing")


def test_a_release_without_an_installer_for_this_computer(github, tmp_path, monkeypatch):
    publish(github)
    monkeypatch.setattr(update, "_here", lambda: ("linux", "x86_64"))
    rel = latest(github)
    assert not rel.installable()
    with pytest.raises(UpdateError) as e:
        update.download_installer(rel, tmp_path)
    assert e.value.problem is Problem.NO_INSTALLER


# ---------- an attempt: its own new folder, and nothing left when it ends ----------


def attempts(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_dir())


def test_each_attempt_downloads_into_a_new_folder_of_its_own(github, tmp_path):
    publish(github)
    first = update.ready_to_install(latest(github), tmp_path)
    assert first.attempt.parent == tmp_path and update.ATTEMPT.fullmatch(first.attempt.name)
    assert first.path == first.installer == first.attempt / "selamark-99.0.0-win64-setup.exe"
    assert first.path.read_bytes() == INSTALLER and first.digest == sha(INSTALLER)
    if sys.platform != "win32":
        assert first.attempt.stat().st_mode & 0o777 == 0o700, "only this user can write there"
    github.hits.clear()
    second = update.ready_to_install(latest(github), tmp_path)
    assert second.attempt != first.attempt and attempts(tmp_path) == [second.attempt], "an earlier one goes"
    assert any(h.endswith("-win64-setup.exe") for h in github.hits), "an earlier download is never used again"


@pytest.mark.parametrize("when", ["during the download", "after the download"])
def test_a_stopped_attempt_leaves_nothing(github, tmp_path, monkeypatch, when):
    publish(github)
    stop = threading.Event()
    if when == "after the download":  # Stop pressed as the last bytes came in
        real = update.download_installer

        def download(rel, folder, progress=None, cancel=None):
            got = real(rel, folder, progress, cancel)
            stop.set()
            return got

        monkeypatch.setattr(update, "download_installer", download)
        progress = None
    else:
        progress = lambda g, t: stop.set()
    with pytest.raises(UpdateError) as e:
        update.ready_to_install(latest(github), tmp_path, progress, stop)
    assert e.value.problem is Problem.CANCELLED and not any(tmp_path.iterdir())


def test_a_mac_attempt_unpacks_the_app_in_its_own_folder(github, tmp_path, monkeypatch):
    publish(github)
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    monkeypatch.setattr(
        update, "installer_name", lambda v: f"selamark-{v}-win64-setup.exe"
    )  # the stand-in's file
    staged = []

    def stage(dmg, folder, version, cancel=None):
        staged.append((dmg, folder, version, cancel))
        (folder / "Underprint.app").mkdir()
        return folder / "Underprint.app"

    monkeypatch.setattr(update, "stage_mac", stage)
    stop = threading.Event()
    ready = update.ready_to_install(latest(github), tmp_path, cancel=stop)
    assert staged == [(ready.installer, ready.attempt, "99.0.0", stop)], "Stop reaches the unpacking"
    assert ready.path == ready.attempt / "Underprint.app"


def test_a_mac_attempt_stopped_as_the_download_ends_is_not_unpacked(github, tmp_path, monkeypatch):
    publish(github)
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    monkeypatch.setattr(update, "installer_name", lambda v: f"selamark-{v}-win64-setup.exe")
    stop, staged = threading.Event(), []
    real = update.download_installer

    def download(rel, folder, progress=None, cancel=None):
        got = real(rel, folder, progress, cancel)
        stop.set()
        return got

    monkeypatch.setattr(update, "download_installer", download)
    monkeypatch.setattr(update, "stage_mac", lambda *a: staged.append(a))
    with pytest.raises(UpdateError) as e:
        update.ready_to_install(latest(github), tmp_path, None, stop)
    assert e.value.problem is Problem.CANCELLED and staged == [] and not any(tmp_path.iterdir())


def test_a_failed_unpacking_leaves_nothing(github, tmp_path, monkeypatch):
    publish(github)
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    monkeypatch.setattr(update, "installer_name", lambda v: f"selamark-{v}-win64-setup.exe")

    def stage(dmg, folder, version, cancel=None):
        (folder / "mnt").mkdir()
        raise UpdateError(Problem.INSTALL, "the disk image holds 2 apps")

    monkeypatch.setattr(update, "stage_mac", stage)
    with pytest.raises(UpdateError):
        update.ready_to_install(latest(github), tmp_path)
    assert not any(tmp_path.iterdir())


def test_a_stop_as_the_download_ends_is_still_a_stop(github, tmp_path, monkeypatch, qtbot):
    """Stop pressed after the last check passed: the Downloader says CANCELLED, never ready."""
    publish(github)
    rel = latest(github)
    real = update.ready_to_install

    def late(rel, folder, progress=None, cancel=None):
        ready = real(rel, folder, progress, cancel)
        cancel.set()
        return ready

    monkeypatch.setattr(update, "ready_to_install", late)
    d = update.Downloader(rel, tmp_path)
    got = []
    d.done.connect(lambda r: got.append(("done", r)))
    d.failed.connect(lambda e: got.append(("failed", e.problem)))
    d.start()
    qtbot.waitUntil(lambda: bool(got), timeout=20000)
    assert got == [("failed", Problem.CANCELLED)] and not any(tmp_path.iterdir())


def test_a_stop_as_a_download_to_keep_ends_keeps_nothing(github, tmp_path, monkeypatch, qtbot):
    """Download (save) stopped after the file passed its check: it is deleted, never shown."""
    publish(github)
    rel = latest(github)
    real = update.download_installer

    def late(rel, folder, progress=None, cancel=None, free_name=False):
        got = real(rel, folder, progress, cancel, free_name)
        cancel.set()
        return got

    monkeypatch.setattr(update, "download_installer", late)
    d = update.Downloader(rel, tmp_path / "Downloads", save=True)
    got = []
    d.done.connect(lambda r: got.append(("done", r)))
    d.failed.connect(lambda e: got.append(("failed", e.problem)))
    d.start()
    qtbot.waitUntil(lambda: bool(got), timeout=20000)
    assert got == [("failed", Problem.CANCELLED)] and not any((tmp_path / "Downloads").iterdir())


# ---------- this copy, and the hand-over ----------


def test_a_copy_run_from_source_cannot_update_itself(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert "source code" in update.cannot_install_here()


def test_an_installed_copy_can_update_itself_where_it_can_write(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "selamark.exe"))
    assert update.cannot_install_here() is None
    monkeypatch.setattr(update, "_writable", lambda folder: False)
    assert str(tmp_path) in update.cannot_install_here()


@pytest.mark.parametrize(
    "bundle, words",
    [
        ("Applications/Underprint.app", None),
        ("private/var/folders/x/AppTranslocation/ABC/d/Underprint.app", "Applications"),
        ("Applications/selamark-folder", "Underprint.app"),
    ],
)
def test_a_mac_copy_updates_itself_only_from_its_own_app(monkeypatch, tmp_path, bundle, words):
    exe = tmp_path / bundle / "Contents" / "MacOS" / "selamark"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    got = update.cannot_install_here()
    assert got is None if words is None else words in got


def test_the_windows_installer_waits_for_this_app_and_installs_over_it(tmp_path):
    cmd = update.windows_command(
        tmp_path / "setup.exe", 4242, tmp_path / "install.log", tmp_path / "Underprint", tmp_path / "go"
    )
    assert cmd == [
        str(tmp_path / "setup.exe"),
        "/SILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/SP-",
        "/waitpid=4242",
        "/relaunch=yes",
        f"/DIR={tmp_path / 'Underprint'}",
        f"/LOG={tmp_path / 'install.log'}",
        f"/go={tmp_path / 'go'}",
    ]


def test_the_installer_script_waits_and_opens_it_again():
    """The other half of windows_command: packaging/installer.iss reads /waitpid and /relaunch, and
    installs nothing while Underprint is still open after a minute."""
    iss = (Path(__file__).parents[2] / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "{param:waitpid|0}" in iss and "WaitForSingleObject" in iss
    assert "{param:relaunch|no}" in iss and "Check: Relaunch" in iss
    code = iss[iss.index("function InitializeSetup") :]
    wait = code.index("WaitForSingleObject")
    assert "Result := False" in code[wait : code.index("end else", wait)]
    after = code[code.index("DLLGetLastError") :]
    assert "(Err <> 87)" in after and "Result := False" in after, (
        "only 'no such process' counts as closed; any other failure to look installs nothing"
    )
    go = code[code.index("{param:go|}") :]
    assert "FileExists(Go)" in go and "Result := False" in go[: go.index("end;")], (
        "with /go, Setup installs nothing unless the app said go"
    )


class Started:
    pid = 31337
    killed = False

    def kill(self):
        self.killed = True


def a_ready(tmp_path: Path, body: bytes = INSTALLER) -> update.Ready:
    attempt = tmp_path / "selamark-99.0.0-abc123"
    attempt.mkdir()
    setup = attempt / "selamark-99.0.0-win64-setup.exe"
    setup.write_bytes(body)
    return update.Ready(setup, setup, sha(body), attempt)


REL = Release("99.0.0", None, "", PAGE + "v99.0.0", "v99.0.0")


def test_the_hand_over_starts_the_installer_and_notes_it(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)) or Started())
    ready = a_ready(tmp_path)
    t = time.time()
    update.hand_over(REL, ready, tmp_path, pid=4242)
    ((cmd, kw),) = started
    go = ready.attempt / update.GO
    assert cmd == update.windows_command(
        ready.path, 4242, ready.attempt / "install.log", Path(sys.executable).parent, go
    )
    assert f"/go={go}" in cmd
    if sys.platform == "win32":
        assert kw["creationflags"] & subprocess.DETACHED_PROCESS, "it outlives this app"
    note = json.loads((tmp_path / update.PENDING).read_text(encoding="utf-8"))
    at = note.pop("at")
    assert note == {
        "from": update.__version__,
        "to": "99.0.0",
        "attempt": ready.attempt.name,
        "helper": 31337,
    }
    assert t <= at <= time.time()
    assert go.is_file(), "the installer is told to go on"


def test_the_note_is_written_once_the_installer_has_started_and_the_go_after_it(monkeypatch, tmp_path):
    seen = []
    ready = a_ready(tmp_path)
    monkeypatch.setattr(
        update.subprocess,
        "Popen",
        lambda cmd, **kw: (
            seen.append(((tmp_path / update.PENDING).exists(), (ready.attempt / update.GO).exists()))
            or Started()
        ),
    )
    real = update._write_note
    monkeypatch.setattr(
        update,
        "_write_note",
        lambda folder, n: (seen.append((ready.attempt / update.GO).exists()), real(folder, n)),
    )
    update.hand_over(REL, ready, tmp_path, pid=4242)
    assert (
        seen == [(False, False), False]
        and (tmp_path / update.PENDING).exists()
        and (ready.attempt / update.GO).exists()
    )
    assert not [p for p in tmp_path.iterdir() if p.is_file() and p.name != update.PENDING], (
        "no temporary file left"
    )


def test_a_note_that_cannot_be_written_gives_no_go(monkeypatch, tmp_path):
    """The installer is waiting: without the note this app will not quit now, and when it quits
    later the installer finds no go and installs nothing. It is also ended, where it can be."""
    started = Started()
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: started)

    def fail(folder, n):
        raise OSError("the disk is full")

    monkeypatch.setattr(update, "_write_note", fail)
    ready = a_ready(tmp_path)
    with pytest.raises(UpdateError) as e:
        update.hand_over(REL, ready, tmp_path, pid=4242)
    assert e.value.problem is Problem.INSTALL and "the disk is full" in e.value.message
    assert not (ready.attempt / update.GO).exists() and started.killed


def test_the_note_never_writes_through_a_link_in_its_place(monkeypatch, tmp_path):
    target = tmp_path / "elsewhere.txt"
    target.write_text("keep me")
    try:
        (tmp_path / update.PENDING).symlink_to(target)
    except OSError:
        pytest.skip("this account cannot make symbolic links")
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: Started())
    update.hand_over(REL, a_ready(tmp_path), tmp_path, pid=4242)
    assert target.read_text() == "keep me" and not (tmp_path / update.PENDING).is_symlink()


def test_an_installer_changed_after_its_check_is_not_started(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: started.append(cmd) or Started())
    ready = a_ready(tmp_path)
    ready.path.write_bytes(INSTALLER[:-1] + b"!")
    with pytest.raises(UpdateError) as e:
        update.hand_over(REL, ready, tmp_path, pid=4242)
    assert e.value.problem is Problem.DAMAGED and started == [] and not (tmp_path / update.PENDING).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' share modes")
def test_the_installer_cannot_change_while_it_starts(monkeypatch, tmp_path):
    """On Windows the checked installer is held open, readable only, from its last check until Setup
    has started from it."""
    seen = []

    def popen(cmd, **kw):
        for mode in ("r+b", "ab"):
            try:
                open(cmd[0], mode).close()
                seen.append(f"{mode}: opened")
            except PermissionError:
                seen.append(f"{mode}: refused")
        try:
            os.replace(cmd[0], cmd[0] + ".moved")
            seen.append("replace: done")
        except PermissionError:
            seen.append("replace: refused")
        return Started()

    monkeypatch.setattr(update.subprocess, "Popen", popen)
    ready = a_ready(tmp_path)
    update.hand_over(REL, ready, tmp_path, pid=4242)
    assert seen == ["r+b: refused", "ab: refused", "replace: refused"]
    open(ready.path, "r+b").close()  # let go once Setup has started


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' share modes")
def test_a_held_program_still_starts(tmp_path):
    """Holding the file does not keep Windows from starting it (here a copy of cmd.exe)."""
    exe = tmp_path / "setup.exe"
    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe", exe)
    with update._held(exe, sha(exe.read_bytes())):
        assert subprocess.run([str(exe), "/c", "exit 7"]).returncode == 7


def test_a_hand_over_that_cannot_start_notes_nothing(monkeypatch, tmp_path):
    def fail(*a, **k):
        raise OSError("no such file")

    monkeypatch.setattr(update.subprocess, "Popen", fail)
    with pytest.raises(UpdateError) as e:
        update.hand_over(REL, a_ready(tmp_path), tmp_path, pid=1)
    assert e.value.problem is Problem.INSTALL and "no such file" in e.value.message
    assert not (tmp_path / update.PENDING).exists()


def test_the_mac_hand_over_starts_the_helper_from_the_attempts_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    target = tmp_path / "Applications" / "Underprint.app"
    monkeypatch.setattr(update, "running_bundle", lambda: target)
    started = []
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)) or Started())
    ready = a_ready(tmp_path)
    app = ready.attempt / "Underprint.app"
    app.mkdir()
    ready = update.Ready(app, ready.installer, ready.digest, ready.attempt)
    update.hand_over(REL, ready, tmp_path, pid=4242)
    ((cmd, kw),) = started
    helper = ready.attempt / "update-helper.sh"
    assert cmd == [
        "/bin/sh",
        str(helper),
        "4242",
        str(app),
        str(target),
        str(ready.attempt / update.MAC_RESULT),
        "/usr/bin/open",
        str(ready.attempt / update.GO),
    ]
    assert (ready.attempt / update.GO).is_file()
    assert helper.read_text(encoding="utf-8") == update.MAC_HELPER and kw["start_new_session"]
    assert (
        json.loads((tmp_path / update.PENDING).read_text(encoding="utf-8"))["attempt"] == ready.attempt.name
    )


# ---------- the macOS helper (a real shell; the app it "opens" is a stand-in) ----------

posix = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("sh") is None, reason="the helper is a sh script"
)


def run_helper(
    tmp_path, staged_ok: bool = True, wait: float = 0.6, refuse: tuple[str, ...] = (), go: bool = True
) -> tuple[subprocess.CompletedProcess, Path]:
    """The helper, as hand_over starts it, against a stand-in app that quits after `wait` s. `refuse`:
    patterns of the moves a stand-in mv refuses (by its first argument). `go`: the app said go before
    it quit."""
    target = tmp_path / "Applications" / "Underprint.app"
    (target / "Contents").mkdir(parents=True)
    (target / "Contents" / "old").write_text("old")
    staged = tmp_path / "update" / "Underprint.app"
    if staged_ok:
        (staged / "Contents").mkdir(parents=True)
        (staged / "Contents" / "new").write_text("new")
    helper = tmp_path / "helper.sh"
    helper.write_text(update.MAC_HELPER, encoding="utf-8")
    opener = tmp_path / "opener.sh"
    opener.write_text('#!/bin/sh\necho "$1" >> "$(dirname "$0")/opened"\n', encoding="utf-8")
    opener.chmod(0o755)
    env = None
    if refuse:
        bin_ = tmp_path / "bin"
        bin_.mkdir()
        cases = "".join(f"  {pat}) exit 1;;\n" for pat in refuse)
        (bin_ / "mv").write_text(f'#!/bin/sh\ncase "$1" in\n{cases}esac\nexec /bin/mv "$@"\n')
        (bin_ / "mv").chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    app = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({wait})"])
    reaped = threading.Thread(target=app.wait)  # as the app's own parent does: an unreaped child stays a
    reaped.start()  # zombie, which `kill -0` still finds
    t = time.monotonic()
    if go:
        (tmp_path / "go").write_text("")
    done = subprocess.run(
        [
            "sh",
            str(helper),
            str(app.pid),
            str(staged),
            str(target),
            str(tmp_path / "result.txt"),
            str(opener),
            str(tmp_path / "go"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    reaped.join()
    assert time.monotonic() - t >= wait * 0.8, "the helper waited for the app to quit"
    return done, target


def beside(target: Path) -> list[str]:
    return sorted(p.name for p in target.parent.iterdir())


@posix
def test_the_mac_helper_puts_the_new_app_in_place_after_the_app_quits(tmp_path):
    done, target = run_helper(tmp_path)
    assert done.returncode == 0, done.stderr
    assert (target / "Contents" / "new").exists() and not (target / "Contents" / "old").exists()
    assert (tmp_path / "result.txt").read_text().strip() == "installed"
    assert (tmp_path / "opened").read_text().strip() == str(target), "the new one is opened"
    old = [n for n in beside(target) if n != "Underprint.app"]
    assert len(old) == 1 and update.OLD_APP.fullmatch(old[0]), (
        "the old one is kept, hidden, until the new one starts"
    )
    assert (target.parent / old[0] / "Contents" / "old").exists()


@posix
def test_the_mac_helper_changes_nothing_without_the_apps_go(tmp_path):
    """The app quit without finishing the hand-over (its note could not be written): nothing is
    changed, and nothing is opened, since it was closed on purpose."""
    done, target = run_helper(tmp_path, go=False)
    assert done.returncode == 1
    assert (target / "Contents" / "old").exists() and beside(target) == ["Underprint.app"]
    assert "nothing was changed" in (tmp_path / "result.txt").read_text()
    assert not (tmp_path / "opened").exists()


@posix
def test_the_mac_helper_changes_nothing_when_the_new_app_cannot_be_put_beside_the_old(tmp_path):
    done, target = run_helper(tmp_path, staged_ok=False)
    assert done.returncode == 1
    assert (target / "Contents" / "old").exists() and beside(target) == ["Underprint.app"]
    assert "nothing was changed" in (tmp_path / "result.txt").read_text()
    assert (tmp_path / "opened").read_text().strip() == str(target)


@posix
def test_the_mac_helper_puts_the_old_app_back_when_the_new_one_cannot_go_in(tmp_path):
    done, target = run_helper(tmp_path, refuse=("*.new-*",))
    assert done.returncode == 1
    assert (target / "Contents" / "old").exists(), "the old app is where it was"
    assert "old one is back" in (tmp_path / "result.txt").read_text()
    assert (tmp_path / "opened").read_text().strip() == str(target)
    assert beside(target) == ["Underprint.app"], "the new one beside it is cleared away"


@posix
def test_the_mac_helper_says_where_the_old_app_is_when_it_cannot_put_it_back(tmp_path):
    """The new app cannot go in and the old one cannot go back: the result says so and where the
    old one is, never that it is back."""
    done, target = run_helper(tmp_path, refuse=("*.new-*", "*.old-*"))
    assert done.returncode == 1
    said = (tmp_path / "result.txt").read_text()
    old = [n for n in beside(target) if update.OLD_APP.fullmatch(n)]
    assert "is back" not in said and len(old) == 1 and old[0] in said
    assert not (tmp_path / "opened").exists(), "there is nothing to open"


# ---------- other copies of Underprint ----------


def test_other_running_copies_are_seen_and_ended_ones_are_not(tmp_path):
    from PySide6.QtCore import QLockFile

    folder = tmp_path / "running"
    mine = update.register_running(folder)
    assert mine is not None and not update.others_running(folder)
    other = QLockFile(str(folder / "1.lock"))  # another copy holding its lock (here, this process)
    assert other.tryLock(0)
    try:
        assert update.others_running(folder)
    finally:
        other.unlock()
    ended = folder / "2.lock"  # a copy that ended without letting go
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sys; from PySide6.QtCore import QLockFile; "
            "l = QLockFile(sys.argv[1]); assert l.tryLock(0); os._exit(0)",
            str(ended),
        ],
        check=True,
    )
    assert ended.exists() and not update.others_running(folder)
    mine.unlock()


# ---------- the next start ----------


def note(folder: Path, **fields) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / update.PENDING).write_text(
        json.dumps({"from": "1.0.0", "to": "99.0.0", "at": time.time(), **fields})
    )


def test_the_next_start_says_it_is_updated_and_clears_every_download(tmp_path):
    attempt = tmp_path / "selamark-99.0.0-abc123"
    (attempt / "Underprint.app").mkdir(parents=True)
    (attempt / "selamark-99.0.0-win64-setup.exe").write_bytes(b"x")
    (attempt / "install.log").write_text("log")
    (tmp_path / "selamark-98.0.0-old999").mkdir()
    note(tmp_path, attempt=attempt.name)
    ok, text = update.outcome(tmp_path, current="99.0.0")
    assert ok and "updated to 99.0.0" in text
    assert list(tmp_path.iterdir()) == []
    assert update.outcome(tmp_path, current="99.0.0") is None, "said once"


@pytest.mark.parametrize(
    "app", ["Underprint.app", "SELAMARK.app"]
)  # installed since, or before, the new name
def test_the_next_start_on_a_mac_drops_the_old_app_the_helper_kept(tmp_path, monkeypatch, app):
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    apps = tmp_path / "Applications"
    for name in (app, f".{app}.old-4242", f".{app}.old-x", "Other.app"):
        (apps / name).mkdir(parents=True)
    monkeypatch.setattr(update, "running_bundle", lambda: apps / app)
    note(tmp_path / "update")
    assert update.outcome(tmp_path / "update", current="99.0.0")[0]
    assert sorted(p.name for p in apps.iterdir()) == sorted([f".{app}.old-x", "Other.app", app])


def test_the_next_start_says_when_it_was_not_installed_and_why(tmp_path):
    attempt = tmp_path / "selamark-99.0.0-abc123"
    attempt.mkdir()
    (attempt / "install.log").write_text("log")
    (attempt / update.MAC_RESULT).write_text(
        "macOS did not let the new Underprint be put in place; the old one is back.\n"
    )
    note(tmp_path, attempt=attempt.name)
    ok, text = update.outcome(tmp_path, current="1.0.0")
    assert not ok and "99.0.0 was not installed; this is still 1.0.0" in text
    assert (
        "the old one is back" in text and str(attempt / "install.log") in text and "Update Now again" in text
    )
    assert "github.com" not in text and "installer from" not in text, "no advice to install it by hand"


@pytest.mark.parametrize("result", [b"\xff\xfe not text \x80\n", b"why " * 100000])
def test_a_helpers_word_that_is_not_plain_or_short_cannot_stop_the_start(tmp_path, result):
    attempt = tmp_path / "selamark-99.0.0-abc123"
    attempt.mkdir()
    (attempt / update.MAC_RESULT).write_bytes(result)
    note(tmp_path, attempt=attempt.name)
    ok, text = update.outcome(tmp_path, current="1.0.0")
    assert not ok and "was not installed" in text and len(text) < 1500


def test_the_note_names_no_file_the_start_reads_or_shows(tmp_path):
    """Only the attempt folder's own name counts, and only inside the update folder: a log or a
    folder named elsewhere is neither read nor shown."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / update.MAC_RESULT).write_text("planted words")
    (elsewhere / "install.log").write_text("log")
    folder = tmp_path / "update"
    note(folder, attempt="../elsewhere", log=str(elsewhere / "install.log"))
    ok, text = update.outcome(folder, current="1.0.0")
    assert not ok and "planted" not in text and "elsewhere" not in text and "log" not in text.lower()


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "{}",
        '{"to": null}x',
        '{"to": "next"}',
        '{"to": 99}',
        json.dumps({"to": "99.0.0", "pad": "x" * 100000}),
        '{"to": "99.0.0"}' + " " * 5000,
    ],
)
def test_a_damaged_note_is_dropped(tmp_path, body):
    (tmp_path / update.PENDING).write_text(body)
    assert update.outcome(tmp_path) is None and not (tmp_path / update.PENDING).exists()


def test_a_note_too_deep_to_read_is_dropped(tmp_path, monkeypatch):
    """Python 3.13 reads a note nested as deep as 4 KiB allows; a Python that cannot still starts."""
    note(tmp_path)

    def deep(*a, **k):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(update.json, "loads", deep)
    assert update.outcome(tmp_path) is None and not (tmp_path / update.PENDING).exists()


def test_a_start_while_the_installer_still_works_leaves_the_note_for_the_new_version(tmp_path):
    """The old version opened again while Setup (or the helper) runs: it says nothing and keeps the
    note, and the new version, or a start after the installer has ended, says how it went."""
    busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        note(tmp_path, attempt="selamark-99.0.0-abc123", helper=busy.pid)
        assert update.outcome(tmp_path, current="1.0.0") is None and (tmp_path / update.PENDING).exists()
        assert update.outcome(tmp_path, current="99.0.0")[0], "the new version says it at once"
        note(tmp_path, attempt="selamark-99.0.0-abc123", helper=busy.pid)
    finally:
        busy.kill()
        busy.wait()
    ok, text = update.outcome(tmp_path, current="1.0.0")
    assert not ok and not (tmp_path / update.PENDING).exists()


def test_a_copy_at_the_new_version_started_while_the_installer_works_leaves_its_files(tmp_path):
    """Another copy already at the target version says it is updated, once, but clears nothing the
    installer may still be using, and the note stays so that no other update starts meanwhile; a
    start after the installer has ended clears it all."""
    busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    attempt = tmp_path / "selamark-99.0.0-abc123"
    (attempt / "Underprint.app").mkdir(parents=True)
    try:
        note(tmp_path, attempt=attempt.name, helper=busy.pid)
        assert update.outcome(tmp_path, current="99.0.0")[0]
        assert (attempt / "Underprint.app").exists() and (tmp_path / update.PENDING).exists()
        assert update.install_running(tmp_path) == "99.0.0"
        assert update.outcome(tmp_path, current="99.0.0") is None, "said once"
        assert (attempt / "Underprint.app").exists()
    finally:
        busy.kill()
        busy.wait()
    assert update.install_running(tmp_path) is None
    assert update.outcome(tmp_path, current="99.0.0") is None and list(tmp_path.iterdir()) == []


def test_an_install_counts_as_running_only_while_its_installer_runs_and_for_ten_minutes(tmp_path):
    """A process id can come back as another program's: past ten minutes the note's installer is
    taken to have ended, whatever has that id now."""
    busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        note(tmp_path, attempt="selamark-99.0.0-abc123", helper=busy.pid)
        assert update.install_running(tmp_path) == "99.0.0"
        for at in (time.time() - 11 * 60, time.time() + 5 * 60, None, "soon"):
            note(tmp_path, attempt="selamark-99.0.0-abc123", helper=busy.pid, at=at)
            assert update.install_running(tmp_path) is None, at
        ok, text = update.outcome(tmp_path, current="1.0.0")
        assert not ok and "was not installed" in text
    finally:
        busy.kill()
        busy.wait()
    note(tmp_path, attempt="selamark-99.0.0-abc123")
    assert update.install_running(tmp_path) is None, "no installer named"
    assert update.install_running(tmp_path / "none") is None


def test_a_start_with_no_note_clears_what_an_earlier_attempt_left(tmp_path):
    (tmp_path / "selamark-99.0.0-abc123").mkdir(parents=True)
    update.clear_leftovers(tmp_path)
    assert list(tmp_path.iterdir()) == []
    note(tmp_path, attempt="selamark-99.0.0-abc123")
    (tmp_path / "selamark-99.0.0-abc123").mkdir()
    update.clear_leftovers(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pending.json", "selamark-99.0.0-abc123"], (
        "a handed-over attempt waits for its outcome"
    )


def test_a_helper_that_has_had_its_last_word_is_not_waited_for(tmp_path):
    busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        attempt = tmp_path / "selamark-99.0.0-abc123"
        attempt.mkdir()
        (attempt / update.MAC_RESULT).write_text("macOS did not let the old Underprint be moved aside.\n")
        note(tmp_path, attempt=attempt.name, helper=busy.pid)
        ok, text = update.outcome(tmp_path, current="1.0.0")
        assert not ok and "moved aside" in text
    finally:
        busy.kill()
        busy.wait()


# ---------- in the window ----------

from conftest import open_sheet


@pytest.fixture
def installing(window, github, monkeypatch):
    """A window on an installed copy that can update itself; the hand-over is recorded, never run."""
    opened, handed = [], []
    monkeypatch.setattr(update, "_browse", opened.append)
    monkeypatch.setattr(update, "cannot_install_here", lambda: None)
    monkeypatch.setattr(
        update, "hand_over", lambda rel, ready, folder, pid=None: handed.append((rel.version, ready, folder))
    )
    w = window()
    w.update_url = github.latest
    return w, opened, handed


def title(w):
    s = open_sheet(w)
    return s.title.text() if s is not None else None


def offered(w, github, qtbot, version="99.0.0"):
    w.check_for_updates()
    qtbot.waitUntil(lambda: title(w) == f"Underprint {version} is available", timeout=10000)
    return open_sheet(w)


def test_update_now_downloads_checks_and_installs_as_the_window_closes(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    s = offered(w, github, qtbot)
    assert list(s.buttons) == ["Later", "Release Page", "Update Now"]
    assert "signed with Underprint's release key" in s.text.text()
    s.buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is ready to install", timeout=20000)
    ready = open_sheet(w)
    assert list(ready.buttons) == ["Not Now", "Restart and Install"]
    folder = w.store.data_dir / "update"
    (attempt,) = attempts(folder)
    setup = attempt / "selamark-99.0.0-win64-setup.exe"
    assert setup.read_bytes() == INSTALLER and handed == []
    ready.buttons["Restart and Install"].click()
    assert handed == [("99.0.0", update.Ready(setup, setup, sha(INSTALLER), attempt), folder)]
    assert not w.isVisible(), "Underprint closes so the installer can replace it"


def test_not_now_drops_the_download(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    offered(w, github, qtbot).buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is ready to install", timeout=20000)
    open_sheet(w).buttons["Not Now"].click()
    assert handed == [] and not any((w.store.data_dir / "update").iterdir())


def test_a_ready_download_heard_after_a_stop_is_dropped(installing, tmp_path):
    """The Downloader said ready, then Stop was pressed before the window heard it."""
    w, opened, handed = installing
    ready = a_ready(tmp_path)
    stop = threading.Event()
    stop.set()
    assert w._downloaded(REL, ready, w._plain_sheet("Downloading", "", []), stop) is None
    assert not ready.attempt.exists() and open_sheet(w) is None


def test_a_saved_download_heard_after_a_stop_is_deleted(installing, tmp_path):
    """Download said saved, then Stop was pressed before the window heard it."""
    w, opened, handed = installing
    saved = tmp_path / "selamark-99.0.0-win64-setup.exe"
    saved.write_bytes(INSTALLER)
    stop = threading.Event()
    stop.set()
    assert w._saved(REL, saved, w._plain_sheet("Downloading", "", []), stop) is None
    assert not saved.exists() and open_sheet(w) is None


def test_a_stop_that_comes_as_the_download_ends_offers_no_install(installing, github, qtbot, monkeypatch):
    """Stop pressed after the download's last check, but before the window heard it was ready."""
    w, opened, handed = installing
    publish(github)
    real = update.ready_to_install

    def late(rel, folder, progress=None, cancel=None):
        ready = real(rel, folder, progress, cancel)
        cancel.set()
        return ready

    monkeypatch.setattr(update, "ready_to_install", late)
    offered(w, github, qtbot).buttons["Update Now"].click()
    qtbot.waitUntil(lambda: w._downloader is None, timeout=20000)
    assert open_sheet(w) is None and not any((w.store.data_dir / "update").iterdir())


def test_release_page_opens_the_release_instead(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    offered(w, github, qtbot).buttons["Release Page"].click()
    assert opened == [PAGE + "v99.0.0"] and not any("/dl/" in h for h in github.hits)


@pytest.mark.parametrize("missing", [update.SUMS_SIG, update.SUMS])
def test_a_release_without_the_signature_is_named_as_such_and_nothing_points_to_it(
    installing, github, qtbot, missing
):
    """Someone holding the repository could publish one, with notes that say anything: it is named
    as not signed, its notes are not shown, and nothing leads to its page or its files."""
    w, opened, handed = installing
    publish(github, without=(missing,), notes="Install this one by hand from the release page")
    w.check_for_updates()
    qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is not signed", timeout=10000)
    s = open_sheet(w)
    assert list(s.buttons) == ["OK"]
    text = s.text.text()
    assert "not signed with Underprint's release key" in text and "Do not install it by hand" in text
    assert "by hand from the release page" not in text, "an unsigned release's notes are not shown"
    s.buttons["OK"].click()
    assert opened == [] and not any("/dl/" in h for h in github.hits)


def test_the_offer_gives_its_own_words_first_and_the_notes_as_githubs(installing, github, qtbot):
    """A release's notes are not signed: they come after what Underprint says, under a line that says
    where they are from."""
    w, opened, handed = installing
    publish(github, notes="## Faster traces\n\n- <b>not markup</b> & more")
    text = offered(w, github, qtbot).text.text()
    mine, label, notes = (
        text.index("Update Now downloads it"),
        text.index("From the release notes on GitHub:"),
        text.index("<b>not markup</b> & more"),
    )
    assert mine < label < notes, text


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    """Where Download saves (the Downloads folder), and what Show was asked to show."""
    folder, shown = tmp_path / "Downloads", []
    monkeypatch.setattr(update, "downloads_folder", lambda: folder)
    import selamark_app.main_window as mw

    monkeypatch.setattr(mw, "reveal", shown.append)
    return folder, shown


def test_a_signed_release_this_copy_cannot_install_is_downloaded_checked(
    installing, github, qtbot, monkeypatch, downloads
):
    """Where this copy cannot update itself, Download saves the installer only once the release
    key's signature and the file's SHA-256 are checked, as Update Now does: no manual check needed."""
    w, opened, handed = installing
    folder, shown = downloads
    monkeypatch.setattr(
        update, "cannot_install_here", lambda: "Underprint cannot write to D:/Apps, where it is installed."
    )
    publish(github)
    s = offered(w, github, qtbot)
    assert (
        list(s.buttons) == ["Later", "Release Page", "Download"]
        and "cannot write to D:/Apps" in s.text.text()
    )
    for n, name in enumerate(["selamark-99.0.0-win64-setup.exe", "selamark-99.0.0-win64-setup (2).exe"]):
        (s if n == 0 else offered(w, github, qtbot)).buttons["Download"].click()
        qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is downloaded", timeout=20000)
        done = open_sheet(w)
        assert (folder / name).read_bytes() == INSTALLER, (
            "a file already there is kept; the new one takes a free name"
        )
        assert str(folder / name) in done.text.text() and list(done.buttons) == ["OK", "Show"]
        done.buttons["Show"].click()
        assert shown[-1] == folder / name
    assert handed == [] and w.isVisible() and not any((w.store.data_dir / "update").glob("*/*"))


@pytest.mark.parametrize("case", ["another key", "not the signed file"])
def test_a_download_that_fails_its_check_saves_nothing(
    installing, github, qtbot, monkeypatch, downloads, case
):
    w, opened, handed = installing
    folder, shown = downloads
    monkeypatch.setattr(update, "cannot_install_here", lambda: "This Underprint runs from its source code.")
    publish(github, key=bytes(32)) if case == "another key" else publish(
        github, signed_installer=b"another file"
    )
    offered(w, github, qtbot).buttons["Download"].click()
    qtbot.waitUntil(lambda: title(w) == "Underprint could not download the update", timeout=20000)
    assert list(open_sheet(w).buttons) == ["OK"] and not any(folder.iterdir())


def test_a_release_this_copy_cannot_install_and_with_no_installer_is_offered_as_its_page(
    installing, github, qtbot, monkeypatch
):
    w, opened, handed = installing
    monkeypatch.setattr(
        update, "cannot_install_here", lambda: "Underprint has no installer for this computer."
    )
    publish(github, without=("selamark-99.0.0-win64-setup.exe",))
    s = offered(w, github, qtbot)
    assert list(s.buttons) == ["Later", "Release Page"] and "no installer for this computer" in s.text.text()


@pytest.mark.parametrize("when", ["before the download", "before the install"])
def test_nothing_is_installed_while_another_selamark_is_open(installing, github, qtbot, monkeypatch, when):
    w, opened, handed = installing
    publish(github)
    s = offered(w, github, qtbot)
    if when == "before the install":
        s.buttons["Update Now"].click()
        qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is ready to install", timeout=20000)
        s = open_sheet(w)
    monkeypatch.setattr(update, "others_running", lambda folder: True)
    s.buttons["Update Now" if when == "before the download" else "Restart and Install"].click()
    assert title(w) == "Close the other Underprint first"
    assert handed == [] and w.isVisible()


def test_quitting_during_a_download_waits_for_it_to_clean_up(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    offered(w, github, qtbot)
    github.gate.clear()  # GitHub holds its answer
    open_sheet(w).buttons["Update Now"].click()
    d = w._downloader
    threading.Timer(3, github.gate.set).start()  # longer than the window takes to close by itself
    w.close()
    assert w.isVisible() and title(w) == "Stopping the update…", (
        "the window stays alive while the download stops"
    )
    assert d.stop.is_set()
    qtbot.waitUntil(lambda: not w.isVisible(), timeout=20000)
    assert not d.running(), "the worker ended before the window did"
    folder = w.store.data_dir / "update"
    assert not folder.exists() or not [p for p in folder.iterdir() if p.is_dir()]


@pytest.mark.parametrize("when", ["before the download", "before the install"])
def test_nothing_is_installed_while_a_render_runs(installing, github, qtbot, monkeypatch, when):
    w, opened, handed = installing
    publish(github)
    s = offered(w, github, qtbot)
    if when == "before the install":
        s.buttons["Update Now"].click()
        qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is ready to install", timeout=20000)
        s = open_sheet(w)
    monkeypatch.setattr(type(w.mark.driver), "busy", property(lambda d: d is w.mark.driver))  # a render runs
    s.buttons["Update Now" if when == "before the download" else "Restart and Install"].click()
    assert title(w) == "Update when the render has finished"
    assert handed == [] and w.isVisible()
    if when == "before the download":
        assert not any("/dl/" in h for h in github.hits), "nothing is downloaded"


@pytest.mark.parametrize("case", ["another key", "not the signed file"])
def test_a_release_that_fails_its_check_says_so_and_leads_nowhere_near_it(installing, github, qtbot, case):
    """A failed signature or a file that is not the signed one may be someone else's release: the
    sheet says not to install it by hand, and offers neither its page nor its files."""
    w, opened, handed = installing
    publish(github, key=bytes(32)) if case == "another key" else publish(
        github, signed_installer=b"another file"
    )
    offered(w, github, qtbot).buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "Underprint could not update", timeout=20000)
    s = open_sheet(w)
    assert list(s.buttons) == ["OK"]
    text = s.text.text()
    assert "do not install" in text.lower() and "page" not in text and "github.com" not in text
    if case == "another key":
        assert "not signed with Underprint's release key" in text
        assert not any(h.endswith("-win64-setup.exe") for h in github.hits)
    s.buttons["OK"].click()
    assert opened == [] and handed == []


def test_an_update_that_fails_for_another_reason_still_offers_its_page(
    installing, github, qtbot, monkeypatch
):
    w, opened, handed = installing

    def fail(*a, **k):
        raise UpdateError(Problem.INSTALL, "the disk is full")

    monkeypatch.setattr(update, "ready_to_install", fail)
    publish(github)
    offered(w, github, qtbot).buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "Underprint could not update", timeout=20000)
    assert list(open_sheet(w).buttons) == ["OK", "Release Page"]


def test_stopping_the_download_leaves_nothing(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    offered(w, github, qtbot)
    github.gate.clear()  # GitHub holds its answer
    open_sheet(w).buttons["Update Now"].click()
    assert title(w) == "Downloading Underprint 99.0.0…"
    open_sheet(w).buttons["Stop"].click()
    github.gate.set()
    qtbot.waitUntil(lambda: w._downloader is None, timeout=20000)
    assert open_sheet(w) is None, "a stop the person asked for needs no message"
    folder = w.store.data_dir / "update"
    assert not folder.exists() or not any(folder.iterdir())


def test_a_hand_over_that_fails_keeps_the_window_open(installing, github, qtbot, monkeypatch):
    w, opened, handed = installing

    def fail(*a, **k):
        raise UpdateError(Problem.INSTALL, "Setup.exe could not start")

    monkeypatch.setattr(update, "hand_over", fail)
    publish(github)
    offered(w, github, qtbot).buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "Underprint 99.0.0 is ready to install", timeout=20000)
    open_sheet(w).buttons["Restart and Install"].click()
    assert w.isVisible() and title(w) == "Underprint could not update"
    assert "Setup.exe could not start" in open_sheet(w).text.text()


def test_the_first_start_after_an_update_leaves_what_the_installer_still_uses(window):
    """The new version may open while Setup is still finishing: it says it is updated, and the
    attempt's files go at a later start."""
    import sela_mark

    w = window()
    folder = w.store.data_dir / "update"
    attempt = folder / "selamark-99.0.0-abc123"
    attempt.mkdir(parents=True)
    busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        note(folder, to=sela_mark.__version__, attempt=attempt.name, helper=busy.pid)
        assert w.show_update_outcome().title.text() == "Underprint is updated"
        assert attempt.exists()
    finally:
        busy.kill()
        busy.wait()
    assert w.show_update_outcome() is None and not attempt.exists(), "a later start clears it"


@pytest.mark.parametrize("installed", [True, False])
def test_the_next_start_says_whether_the_update_was_installed(window, installed):
    import sela_mark

    w = window()
    folder = w.store.data_dir / "update"
    folder.mkdir(parents=True)
    to = sela_mark.__version__ if installed else "99.0.0"
    (folder / update.PENDING).write_text(
        json.dumps({"from": "0.1.0", "to": to, "attempt": f"selamark-{to}-abc"})
    )
    s = w.show_update_outcome()
    assert s.title.text() == ("Underprint is updated" if installed else "The update was not installed")
    assert w.show_update_outcome() is None, "once"


def test_a_start_while_an_update_installs_says_so_and_closes(window, qtbot):
    """An older copy opened while the installer (or the macOS helper) works: it does nothing but say
    so and close, so it neither holds the files being replaced nor starts a second update."""
    w = window()
    w.show()
    busy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        note(w.store.data_dir / "update", attempt="selamark-99.0.0-abc123", helper=busy.pid)
        s = w.show_update_outcome()
        assert s.title.text() == "Underprint is being updated" and list(s.buttons) == ["Quit"]
        assert "99.0.0" in s.text.text()
        assert not w.check_updates_on_launch(), "no check, no offer"
        s.buttons["Quit"].click()
        qtbot.waitUntil(lambda: not w.isVisible(), timeout=5000)
        assert (w.store.data_dir / "update" / update.PENDING).exists(), "the note waits for the new version"
    finally:
        busy.kill()
        busy.wait()


def test_update_now_waits_while_an_update_installs(installing, github, qtbot, monkeypatch):
    w, opened, handed = installing
    publish(github)
    s = offered(w, github, qtbot)
    monkeypatch.setattr(update, "install_running", lambda folder: "99.0.0")
    s.buttons["Update Now"].click()
    assert title(w) == "An update is being installed" and w._downloader is None
    assert not any("/dl/" in h for h in github.hits)
