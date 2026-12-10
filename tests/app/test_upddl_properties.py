"""The update path installs only what the release key signed: any change to the installer, to
SHA256SUMS.txt or to its signature is refused and leaves nothing; the download writes only new
files; and Setup starts only from the very bytes whose SHA-256 was checked.

Each release is served from a local stand-in for GitHub on 127.0.0.1, signed with the tests' key;
Setup is never started (Popen is replaced).

Bugs these guard: an installer reused or written through a file already in the update folder, an
installer swapped between its check and Setup starting, an installer or list not signed by the key.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_update import PAGE, GitHub
from test_update_install import SECRET, Started

from selamark_app import signature, update
from selamark_app.update import Problem, Release, UpdateError

FIXTURE_OK = [HealthCheck.function_scoped_fixture]  # monkeypatch: each example sets what it needs
VERSION, TAG = "99.0.0", "v99.0.0"
NAME = f"selamark-{VERSION}-win64-setup.exe"
INSTALLER = b"MZ" + bytes(range(256)) * 16  # 4 KiB: the rule does not depend on the size


@pytest.fixture(scope="module")
def github():
    gh = GitHub()
    yield gh
    gh.close()


TLS = update.tls()  # only plain HTTP to 127.0.0.1 here: one context, not one per request


@pytest.fixture
def windows(monkeypatch):
    """The tests' key is the release key, and this computer is a Windows PC."""
    monkeypatch.setattr(update, "tls", lambda: TLS)
    monkeypatch.setattr(update, "RELEASE_KEYS", (signature.public_key(SECRET).hex(),))
    monkeypatch.setattr(update, "_here", lambda: ("win32", "AMD64"))


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def signed() -> dict[str, bytes]:
    sums = f"{sha(INSTALLER)}  {NAME}\n{'0' * 64}  ffmpeg-9.1.tar.bz2\n".encode()
    return {
        NAME: INSTALLER,
        update.SUMS: sums,
        update.SUMS_SIG: signature.sign(SECRET, sums).hex().encode() + b"\n",
    }


def serve(gh: GitHub, files: dict[str, bytes]) -> Release:
    """The release on the stand-in, each file at its own address, as GitHub lists them."""
    gh.hits.clear()
    for n, body in files.items():
        gh.answer(200, body, {"Content-Type": "application/octet-stream"}, path=f"/dl/{TAG}/{n}")
    raw = dict(
        tag_name=TAG,
        html_url=PAGE + TAG,
        assets=[
            dict(name=n, size=len(b), browser_download_url=f"{gh.url}/dl/{TAG}/{n}") for n, b in files.items()
        ],
    )
    gh.answer(200, json.dumps(raw).encode())
    return update.fetch_latest(gh.latest)


@st.composite
def changes(draw, data: bytes) -> bytes:
    """`data` with one byte changed, put in or taken out, anywhere."""
    i = draw(st.integers(0, len(data) - 1))
    how = draw(st.sampled_from(["change", "insert", "delete"]))
    if how == "delete":
        return data[:i] + data[i + 1 :]
    b = draw(st.integers(0, 255).filter(lambda b: how == "insert" or b != data[i]))
    return data[:i] + bytes([b]) + data[i + (how == "change") :]


@st.composite
def tampered(draw):
    which = draw(st.sampled_from([NAME, update.SUMS, update.SUMS_SIG]))
    files = signed()
    files[which] = draw(changes(files[which]))
    return which, files


def same_signature(sig_file: bytes) -> bool:
    """Whether a changed signature file still reads as the very signature the key made (hex in
    other case, other spaces around it)."""
    try:
        return bytes.fromhex(sig_file.decode("ascii").strip()) == bytes.fromhex(
            signed()[update.SUMS_SIG].decode().strip()
        )
    except (UnicodeDecodeError, ValueError):
        return False


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURE_OK)
@given(tampered())
def test_any_byte_changed_in_the_installer_the_list_or_its_signature_is_refused(github, windows, case):
    """Rule: with one byte of the installer, of SHA256SUMS.txt or of its signature changed, put in or
    taken out, Update Now refuses (not signed, damaged or not a release) and keeps no file; the
    installer is not even asked for unless the list's signature holds. Harm: a forged or damaged
    installer run as SELAMARK's update."""
    which, files = case
    rel = serve(github, files)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        if which == update.SUMS_SIG and same_signature(files[which]):
            path, digest = update.download_installer(rel, folder)
            assert path.read_bytes() == INSTALLER and digest == sha(INSTALLER)
            return
        with pytest.raises(UpdateError) as e:
            update.download_installer(rel, folder)
        assert e.value.problem in (Problem.NOT_SIGNED, Problem.DAMAGED, Problem.BAD_RELEASE), e.value
        assert list(folder.iterdir()) == [], "nothing is kept"
    if which != NAME:
        assert not any(h.endswith(NAME) for h in github.hits), "the installer is never asked for"


@settings(max_examples=40, deadline=None, suppress_health_check=FIXTURE_OK)
@given(st.lists(st.binary(max_size=64), min_size=1, max_size=3), st.booleans())
def test_a_download_writes_only_a_new_file_and_never_one_already_there(github, windows, planted, free_name):
    """Rule: every file already in the folder (the installer's name, "name (2).exe", ...) is neither
    taken as the download, nor written to, nor deleted; Download takes the first free name, Update
    Now refuses. Harm: a planted installer run as the update, or someone's file overwritten."""
    rel = serve(github, signed())
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        names = [NAME if i == 0 else NAME.replace(".exe", f" ({i + 1}).exe") for i in range(len(planted))]
        for n, body in zip(names, planted, strict=True):
            (folder / n).write_bytes(body)
        if free_name:
            path, _ = update.download_installer(rel, folder, free_name=True)
            assert path.name == NAME.replace(".exe", f" ({len(planted) + 1}).exe")
            assert path.read_bytes() == INSTALLER
        else:
            with pytest.raises(UpdateError) as e:
                update.download_installer(rel, folder)
            assert e.value.problem is Problem.INSTALL
        assert all((folder / n).read_bytes() == b for n, b in zip(names, planted, strict=True))
        assert len(list(folder.iterdir())) == len(planted) + free_name


REL = Release(VERSION, None, "", PAGE + TAG, TAG)


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURE_OK)
@given(st.none() | changes(INSTALLER))
def test_setup_starts_only_from_the_bytes_whose_sha256_was_checked(monkeypatch, windows, changed):
    """Rule: the hand-over starts Setup exactly when the installer's bytes, read again at the
    hand-over, are the ones whose signed SHA-256 was checked; otherwise nothing starts, no note is
    written and there is no go. Harm: a program swapped in after the check runs as the update."""
    started = []
    monkeypatch.setattr(update.subprocess, "Popen", lambda cmd, **kw: started.append(cmd) or Started())
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        attempt = folder / "selamark-99.0.0-abc123"
        attempt.mkdir()
        setup = attempt / NAME
        setup.write_bytes(INSTALLER if changed is None else changed)
        ready = update.Ready(setup, setup, sha(INSTALLER), attempt)
        if changed is None:
            update.hand_over(REL, ready, folder, pid=4242)
            assert [c[0] for c in started] == [str(setup)]
            assert (folder / update.PENDING).exists() and (attempt / update.GO).exists()
        else:
            with pytest.raises(UpdateError) as e:
                update.hand_over(REL, ready, folder, pid=4242)
            assert e.value.problem is Problem.DAMAGED
            assert (
                started == []
                and not (folder / update.PENDING).exists()
                and not (attempt / update.GO).exists()
            )
