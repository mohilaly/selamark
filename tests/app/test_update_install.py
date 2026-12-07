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

from selamark_app import signature, update
from selamark_app.update import Problem, Release, UpdateError

from test_update import PAGE, GitHub  # noqa: F401  (the stand-in for api.github.com)

SECRET = bytes(range(32))           # the tests' release key
INSTALLER = b"MZ" + bytes(range(256)) * 12000       # about 3 MB: a download of several chunks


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


def publish(gh: GitHub, version: str = "99.0.0", installer: bytes = INSTALLER, signed_installer: bytes | None = None,
            key: bytes = SECRET, without: tuple[str, ...] = (), listed: bool = True, sig: bytes | None = None,
            size: int | None = None) -> dict[str, bytes]:
    """A release on the stand-in: this computer's installer, SHA256SUMS.txt and its signature."""
    tag, name = f"v{version}", f"selamark-{version}-win64-setup.exe"
    sums = (f"{hashlib.sha256(signed_installer or installer).hexdigest()}  {name}\n" if listed else "") + \
        f"{'0' * 64}  ffmpeg-9.1.tar.bz2\n"
    files = {name: installer, update.SUMS: sums.encode(),
             update.SUMS_SIG: sig if sig is not None else signature.sign(key, sums.encode()).hex().encode() + b"\n"}
    for n in without:
        files.pop(n)
    for n, body in files.items():
        gh.answer(200, body, {"Content-Type": "application/octet-stream"}, path=f"/dl/{tag}/{n}")
    raw = dict(tag_name=tag, draft=False, prerelease=False, published_at="2026-12-20T09:30:00Z", body="Notes",
               html_url=PAGE + tag,
               assets=[dict(name=n, size=size if (size is not None and n == name) else len(b),
                            browser_download_url=f"{gh.url}/dl/{tag}/{n}") for n, b in files.items()])
    gh.answer(200, json.dumps(raw).encode())
    return files


def latest(gh: GitHub) -> Release:
    return update.fetch_latest(gh.latest)


# ---------- which installer, and where it may come from ----------

@pytest.mark.parametrize("here, name", [(("win32", "AMD64"), "selamark-1.2.3-win64-setup.exe"),
                                        (("darwin", "arm64"), "selamark-1.2.3-macos-arm64.dmg"),
                                        (("darwin", "x86_64"), None), (("linux", "x86_64"), None),
                                        (("win32", "ARM64"), None)])
def test_the_installer_for_this_computer(monkeypatch, here, name):
    monkeypatch.setattr(update, "_here", lambda: here)
    assert update.installer_name("1.2.3") == name


def test_a_release_lists_its_files_from_their_own_addresses():
    raw = dict(tag_name="v1.0.0", html_url=PAGE + "v1.0.0", assets=[
        dict(name="selamark-1.0.0-win64-setup.exe", size=10,
             browser_download_url=update.DOWNLOADS + "v1.0.0/selamark-1.0.0-win64-setup.exe"),
        dict(name=update.SUMS, size=5, browser_download_url=update.DOWNLOADS + "v1.0.0/" + update.SUMS),
        dict(name=update.SUMS_SIG, size=5, browser_download_url=update.DOWNLOADS + "v1.0.0/" + update.SUMS_SIG)])
    rel = Release.from_github(raw)
    assert [a.name for a in rel.assets] == ["selamark-1.0.0-win64-setup.exe", update.SUMS, update.SUMS_SIG]
    assert rel.installable() and rel.tag == "v1.0.0"


@pytest.mark.parametrize("url", [
    "https://github.com/mohilaly/selamark/releases/download/v0.9.0/selamark-1.0.0-win64-setup.exe",   # another tag
    "https://github.com/someone/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe",
    "https://evil.example/mohilaly/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe",
    "http://github.com/mohilaly/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe",
    "https://github.com/mohilaly/selamark/releases/download/v1.0.0/selamark-1.0.0-win64-setup.exe?x=1",
    "https://github.com/mohilaly/selamark/releases/download/v1.0.0/other.exe",                         # another name
    "http://127.0.0.1:8080/dl/v1.0.0/selamark-1.0.0-win64-setup.exe",            # the stand-in, from GitHub's answer
    "", None, 5])
def test_a_file_whose_address_is_not_its_releases_own_is_left_out(url):
    raw = dict(tag_name="v1.0.0", html_url=PAGE + "v1.0.0",
               assets=[dict(name="selamark-1.0.0-win64-setup.exe", size=10, browser_download_url=url)])
    rel = Release.from_github(raw)
    assert rel.assets == () and not rel.installable()


def test_the_stand_ins_files_are_taken_only_from_the_stand_in(github):
    publish(github)
    assert latest(github).installable()
    name = "selamark-99.0.0-win64-setup.exe"
    for url in ("https://evil.example/dl/v99.0.0/" + name, update.DOWNLOADS + "v99.0.0/" + name,
                f"{github.url}/dl/v98.0.0/{name}", f"{github.url}/dl/v99.0.0/other.exe"):
        raw = dict(tag_name="v99.0.0", html_url=PAGE + "v99.0.0", assets=[dict(name=name, size=1, browser_download_url=url)])
        assert Release.from_github(raw, local=True).assets == (), url


@pytest.mark.parametrize("source, target, ok", [
    (update.DOWNLOADS + "v1/x", "https://release-assets.githubusercontent.com/github-production-release-asset/1?jwt=x", True),
    (update.DOWNLOADS + "v1/x", "https://objects.githubusercontent.com/github-production-release-asset-2e65be/1", True),
    (update.DOWNLOADS + "v1/x", "http://release-assets.githubusercontent.com/x", False),
    (update.DOWNLOADS + "v1/x", "https://release-assets.githubusercontent.com.evil.example/x", False),
    (update.DOWNLOADS + "v1/x", "https://evil.example/x", False),
    (update.DOWNLOADS + "v1/x", "http://127.0.0.1:8080/x", False),
    (update.DOWNLOADS + "v1/x", "https://u:p" + "@release-assets.githubusercontent.com/x", False),
    (update.DOWNLOADS + "v1/x", "https://release-assets.githubusercontent.com:8443/x", False),
    ("http://127.0.0.1:8080/dl/v1/x", "http://127.0.0.1:8080/elsewhere", True),
    ("http://127.0.0.1:8080/dl/v1/x", "http://127.0.0.1:9090/elsewhere", False),
    ("http://127.0.0.1:8080/dl/v1/x", "https://release-assets.githubusercontent.com/x", False)])
def test_where_a_download_may_be_sent(source, target, ok):
    assert update.download_redirect_ok(source, target) is ok


# ---------- the signed list ----------

def test_the_list_reads_as_sha256sum_writes_it():
    a, b = "a" * 64, "b" * 64
    assert update.parse_sums(f"{a}  one.exe\n{b} *two.dmg\n\n".encode()) == {"one.exe": a, "two.dmg": b}


@pytest.mark.parametrize("text", [b"zz  one.exe\n", ("a" * 64 + "  ../one.exe\n").encode(),
                                  ("a" * 64 + "one.exe\n").encode(), ("A" * 64 + "  one.exe\n").encode(),
                                  ("a" * 64 + "  one.exe\n" + "b" * 64 + "  one.exe\n").encode(), b"\xff\xfe"])
def test_anything_else_in_the_list_is_refused(text):
    with pytest.raises(UpdateError) as e:
        update.parse_sums(text)
    assert e.value.problem is Problem.BAD_RELEASE


def test_the_list_counts_only_with_the_release_keys_signature():
    sums = ("a" * 64 + "  one.exe\n").encode()
    good = signature.sign(SECRET, sums).hex().encode()
    assert update.signed_sums(sums, good + b"\r\n") == {"one.exe": "a" * 64}
    for sig in (signature.sign(bytes(32), sums).hex().encode(), good[:-2], b"", b"not hex",
                signature.sign(SECRET, sums + b" ").hex().encode()):
        with pytest.raises(UpdateError) as e:
            update.signed_sums(sums, sig)
        assert e.value.problem is Problem.NOT_SIGNED
    with pytest.raises(UpdateError):
        update.signed_sums(sums + ("b" * 64 + "  two.exe\n").encode(), good)
    with pytest.raises(UpdateError):
        update.signed_sums(sums, good, keys=())


# ---------- the download ----------

def test_the_signed_installer_is_downloaded(github, tmp_path):
    files = publish(github)
    seen: list[tuple[int, int]] = []
    path = update.download_installer(latest(github), tmp_path, lambda g, t: seen.append((g, t)))
    assert path == tmp_path / "selamark-99.0.0-win64-setup.exe" and path.read_bytes() == INSTALLER
    assert [p.rsplit("/", 1)[-1] for p in github.hits[1:]] == [update.SUMS, update.SUMS_SIG, path.name], \
        "the signature is checked before the installer is asked for"
    assert seen[-1] == (len(INSTALLER), len(INSTALLER)) and [g for g, _ in seen] == sorted(g for g, _ in seen)
    assert list(tmp_path.iterdir()) == [path] and files


@pytest.mark.parametrize("case", ["no signature", "another key", "not listed", "no list"])
def test_an_installer_the_release_key_did_not_sign_is_never_downloaded(github, tmp_path, case):
    publish(github, without=((update.SUMS_SIG,) if case == "no signature" else (update.SUMS,) if case == "no list"
                             else ()), key=bytes(32) if case == "another key" else SECRET, listed=case != "not listed")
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
    assert not any(tmp_path.iterdir()), "nothing is kept, not even the partial file"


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


def test_an_installer_already_downloaded_and_matching_is_used_again(github, tmp_path):
    publish(github)
    first = update.download_installer(latest(github), tmp_path)
    github.hits.clear()
    assert update.download_installer(latest(github), tmp_path) == first
    assert not any(h.endswith("-win64-setup.exe") for h in github.hits)
    first.write_bytes(b"changed")
    assert update.download_installer(latest(github), tmp_path).read_bytes() == INSTALLER, "a changed one is replaced"


def test_a_release_without_an_installer_for_this_computer(github, tmp_path, monkeypatch):
    publish(github)
    monkeypatch.setattr(update, "_here", lambda: ("linux", "x86_64"))
    rel = latest(github)
    assert not rel.installable()
    with pytest.raises(UpdateError) as e:
        update.download_installer(rel, tmp_path)
    assert e.value.problem is Problem.NO_INSTALLER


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


@pytest.mark.parametrize("bundle, words", [("Applications/SELAMARK.app", None),
                                           ("private/var/folders/x/AppTranslocation/ABC/d/SELAMARK.app", "Applications"),
                                           ("Applications/selamark-folder", "SELAMARK.app")])
def test_a_mac_copy_updates_itself_only_from_its_own_app(monkeypatch, tmp_path, bundle, words):
    exe = tmp_path / bundle / "Contents" / "MacOS" / "selamark"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(update, "_here", lambda: ("darwin", "arm64"))
    got = update.cannot_install_here()
    assert got is None if words is None else words in got


def test_the_windows_installer_waits_for_this_app_and_opens_it_again(tmp_path):
    cmd = update.windows_command(tmp_path / "setup.exe", 4242, tmp_path / "install.log")
    assert cmd == [str(tmp_path / "setup.exe"), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
                   "/waitpid=4242", "/relaunch=yes", f"/LOG={tmp_path / 'install.log'}"]


def test_the_installer_script_waits_and_opens_it_again():
    """The other half of windows_command: packaging/installer.iss reads /waitpid and /relaunch."""
    iss = (Path(__file__).parents[2] / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "{param:waitpid|0}" in iss and "WaitForSingleObject" in iss
    assert "{param:relaunch|no}" in iss and 'Check: Relaunch' in iss


def test_the_hand_over_starts_the_installer_and_notes_it(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    rel = Release("99.0.0", None, "", PAGE + "v99.0.0", "v99.0.0")
    update.hand_over(rel, tmp_path / "setup.exe", tmp_path, pid=4242)
    (cmd, kw), = started
    assert cmd == update.windows_command(tmp_path / "setup.exe", 4242, tmp_path / "install-99.0.0.log")
    if sys.platform == "win32":
        assert kw["creationflags"] & subprocess.DETACHED_PROCESS, "it outlives this app"
    assert json.loads((tmp_path / update.PENDING).read_text(encoding="utf-8"))["to"] == "99.0.0"


def test_a_hand_over_that_cannot_start_notes_nothing(monkeypatch, tmp_path):
    def fail(*a, **k):
        raise OSError("no such file")
    monkeypatch.setattr(update.subprocess, "Popen", fail)
    with pytest.raises(UpdateError) as e:
        update.hand_over(Release("99.0.0", None, "", PAGE + "v99.0.0"), tmp_path / "setup.exe", tmp_path, pid=1)
    assert e.value.problem is Problem.INSTALL and "no such file" in e.value.message
    assert not (tmp_path / update.PENDING).exists()


# ---------- the macOS helper (a real shell; the app it "opens" is a stand-in) ----------

posix = pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="the helper is a sh script")


def run_helper(tmp_path, staged_ok: bool = True, wait: float = 0.6) -> tuple[subprocess.CompletedProcess, Path]:
    target = tmp_path / "Applications" / "SELAMARK.app"
    (target / "Contents").mkdir(parents=True)
    (target / "Contents" / "old").write_text("old")
    staged = tmp_path / "update" / "SELAMARK.app"
    if staged_ok:
        (staged / "Contents").mkdir(parents=True)
        (staged / "Contents" / "new").write_text("new")
    helper = tmp_path / "helper.sh"
    helper.write_text(update.MAC_HELPER, encoding="utf-8")
    opener = tmp_path / "opener.sh"
    opener.write_text('#!/bin/sh\necho "$1" >> "$(dirname "$0")/opened"\n', encoding="utf-8")
    opener.chmod(0o755)
    app = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({wait})"])
    t = time.monotonic()
    done = subprocess.run(["sh", str(helper), str(app.pid), str(staged), str(target), str(tmp_path / "result.txt"),
                           str(opener)], capture_output=True, text=True, timeout=60)
    app.wait()
    assert time.monotonic() - t >= wait * 0.8, "the helper waited for the app to quit"
    return done, target


@posix
def test_the_mac_helper_puts_the_new_app_in_place_after_the_app_quits(tmp_path):
    done, target = run_helper(tmp_path)
    assert done.returncode == 0, done.stderr
    assert (target / "Contents" / "new").exists() and not (target / "Contents" / "old").exists()
    assert (tmp_path / "result.txt").read_text().strip() == "installed"
    assert (tmp_path / "opened").read_text().strip() == str(target), "the new one is opened"
    assert sorted(p.name for p in target.parent.iterdir()) == ["SELAMARK.app"], "the old one is gone"


@posix
def test_the_mac_helper_puts_the_old_app_back_when_the_new_one_cannot_go_in(tmp_path):
    done, target = run_helper(tmp_path, staged_ok=False)
    assert done.returncode == 1
    assert (target / "Contents" / "old").exists(), "the old app is where it was"
    assert "old one is back" in (tmp_path / "result.txt").read_text()
    assert (tmp_path / "opened").read_text().strip() == str(target)
    assert sorted(p.name for p in target.parent.iterdir()) == ["SELAMARK.app"]


# ---------- the next start ----------

def test_the_next_start_says_it_is_updated_and_clears_the_download(tmp_path):
    (tmp_path / "selamark-99.0.0-win64-setup.exe").write_bytes(b"x")
    (tmp_path / "install-99.0.0.log").write_text("log")
    (tmp_path / update.PENDING).write_text(json.dumps({"from": "1.0.0", "to": "99.0.0", "log": ""}))
    ok, text = update.outcome(tmp_path, current="99.0.0")
    assert ok and "updated to 99.0.0" in text
    assert sorted(p.name for p in tmp_path.iterdir()) == ["install-99.0.0.log"]
    assert update.outcome(tmp_path, current="99.0.0") is None, "said once"


def test_the_next_start_says_when_it_was_not_installed_and_why(tmp_path):
    log = tmp_path / "install-99.0.0.log"
    log.write_text("log")
    (tmp_path / update.MAC_RESULT).write_text("macOS did not let the new SELAMARK be put in place; the old one is back.\n")
    (tmp_path / update.PENDING).write_text(json.dumps({"from": "1.0.0", "to": "99.0.0", "log": str(log)}))
    ok, text = update.outcome(tmp_path, current="1.0.0")
    assert not ok and "99.0.0 was not installed; this is still 1.0.0" in text
    assert "the old one is back" in text and str(log) in text and "Update Now again" in text


@pytest.mark.parametrize("body", ["not json", "{}", '{"to": null}x'])
def test_a_damaged_note_is_dropped(tmp_path, body):
    (tmp_path / update.PENDING).write_text(body)
    assert update.outcome(tmp_path) is None and not (tmp_path / update.PENDING).exists()


# ---------- in the window ----------

from conftest import open_sheet  # noqa: E402


@pytest.fixture
def installing(window, github, monkeypatch):
    """A window on an installed copy that can update itself; the hand-over is recorded, never run."""
    opened, handed = [], []
    monkeypatch.setattr(update, "_browse", opened.append)
    monkeypatch.setattr(update, "cannot_install_here", lambda: None)
    monkeypatch.setattr(update, "hand_over", lambda rel, ready, folder, pid=None: handed.append((rel.version, ready, folder)))
    w = window()
    w.update_url = github.latest
    return w, opened, handed


def title(w):
    s = open_sheet(w)
    return s.title.text() if s is not None else None


def offered(w, github, qtbot, version="99.0.0"):
    w.check_for_updates()
    qtbot.waitUntil(lambda: title(w) == f"SELAMARK {version} is available", timeout=10000)
    return open_sheet(w)


def test_update_now_downloads_checks_and_installs_as_the_window_closes(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    s = offered(w, github, qtbot)
    assert list(s.buttons) == ["Later", "Release Page", "Update Now"]
    assert "signed with SELAMARK's release key" in s.text.text()
    s.buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "SELAMARK 99.0.0 is ready to install", timeout=20000)
    ready = open_sheet(w)
    assert list(ready.buttons) == ["Not Now", "Restart and Install"]
    folder = w.store.data_dir / "update"
    setup = folder / "selamark-99.0.0-win64-setup.exe"
    assert setup.read_bytes() == INSTALLER and handed == []
    ready.buttons["Restart and Install"].click()
    assert handed == [("99.0.0", setup, folder)]
    assert not w.isVisible(), "SELAMARK closes so the installer can replace it"


def test_release_page_opens_the_release_instead(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    offered(w, github, qtbot).buttons["Release Page"].click()
    assert opened == [PAGE + "v99.0.0"] and not any("/dl/" in h for h in github.hits)


def test_a_release_this_copy_cannot_install_is_offered_as_its_page(installing, github, qtbot, monkeypatch):
    w, opened, handed = installing
    publish(github, without=(update.SUMS_SIG,))
    s = offered(w, github, qtbot)
    assert list(s.buttons) == ["Later", "Get It"] and "no signed installer for this computer" in s.text.text()
    s.dismiss()
    monkeypatch.setattr(update, "cannot_install_here", lambda: "SELAMARK cannot write to C:\Apps, where it is installed.")
    publish(github)
    s = offered(w, github, qtbot)
    assert list(s.buttons) == ["Later", "Get It"] and "cannot write to C:\Apps" in s.text.text()


@pytest.mark.parametrize("when", ["before the download", "before the install"])
def test_nothing_is_installed_while_a_render_runs(installing, github, qtbot, monkeypatch, when):
    w, opened, handed = installing
    publish(github)
    s = offered(w, github, qtbot)
    if when == "before the install":
        s.buttons["Update Now"].click()
        qtbot.waitUntil(lambda: title(w) == "SELAMARK 99.0.0 is ready to install", timeout=20000)
        s = open_sheet(w)
    monkeypatch.setattr(type(w.mark.driver), "busy", property(lambda d: d is w.mark.driver))     # a render runs
    s.buttons["Update Now" if when == "before the download" else "Restart and Install"].click()
    assert title(w) == "Update when the render has finished"
    assert handed == [] and w.isVisible()
    if when == "before the download":
        assert not any("/dl/" in h for h in github.hits), "nothing is downloaded"


def test_a_release_the_key_did_not_sign_says_so_and_offers_its_page(installing, github, qtbot):
    w, opened, handed = installing
    publish(github, key=bytes(32))
    offered(w, github, qtbot).buttons["Update Now"].click()
    qtbot.waitUntil(lambda: title(w) == "SELAMARK could not update", timeout=20000)
    s = open_sheet(w)
    assert "not signed with SELAMARK's release key" in s.text.text() and list(s.buttons) == ["OK", "Release Page"]
    s.buttons["Release Page"].click()
    assert opened == [PAGE + "v99.0.0"] and handed == []
    assert not any(h.endswith("-win64-setup.exe") for h in github.hits)


def test_stopping_the_download_leaves_nothing(installing, github, qtbot):
    w, opened, handed = installing
    publish(github)
    offered(w, github, qtbot)
    github.gate.clear()                         # GitHub holds its answer
    open_sheet(w).buttons["Update Now"].click()
    assert title(w) == "Downloading SELAMARK 99.0.0…"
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
    qtbot.waitUntil(lambda: title(w) == "SELAMARK 99.0.0 is ready to install", timeout=20000)
    open_sheet(w).buttons["Restart and Install"].click()
    assert w.isVisible() and title(w) == "SELAMARK could not update"
    assert "Setup.exe could not start" in open_sheet(w).text.text()


@pytest.mark.parametrize("installed", [True, False])
def test_the_next_start_says_whether_the_update_was_installed(window, installed):
    import sela_mark
    w = window()
    folder = w.store.data_dir / "update"
    folder.mkdir(parents=True)
    to = sela_mark.__version__ if installed else "99.0.0"
    (folder / update.PENDING).write_text(json.dumps({"from": "0.1.0", "to": to, "log": ""}))
    s = w.show_update_outcome()
    assert s.title.text() == ("SELAMARK is updated" if installed else "The update was not installed")
    assert w.show_update_outcome() is None, "once"
