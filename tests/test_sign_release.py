"""tools/sign_release.py: the release key signs a release's SHA256SUMS.txt, once every file it lists
is the file GitHub holds, and only with the key whose public half the app carries."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("sign_release", ROOT / "tools" / "sign_release.py")
sign_release = importlib.util.module_from_spec(spec)
sys.modules["sign_release"] = sign_release
spec.loader.exec_module(sign_release)

from selamark_app import signature, update  # noqa: E402

SECRET = bytes(range(32))
WIN, MAC = "selamark-1.2.0-win64-setup.exe", "selamark-1.2.0-macos-arm64.dmg"


@pytest.fixture
def app_key(monkeypatch):
    monkeypatch.setattr(update, "RELEASE_KEYS", (signature.public_key(SECRET).hex(),))
    monkeypatch.setenv("SELAMARK_SIGNING_KEY", SECRET.hex())


def sums_and_assets():
    """A release's SHA256SUMS.txt, and its files as GitHub's API lists them with their digests."""
    files = {WIN: "a" * 64, MAC: "b" * 64, "ffmpeg-9.1.tar.bz2": "c" * 64}
    sums = "".join(f"{h}  {n}\n" for n, h in files.items()).encode()
    assets = [dict(name=n, digest=f"sha256:{h}") for n, h in files.items()] + [dict(name="SHA256SUMS.txt", digest="x")]
    return sums, assets


def test_keygen_prints_the_secret_for_the_vault_and_its_public_half(capsys):
    assert sign_release.main(["keygen"]) == 0
    out, err = capsys.readouterr()
    secret = bytes.fromhex(out.strip())
    assert len(secret) == 32 and out.count("\n") == 1, "only the secret on stdout, for the vault's input"
    assert signature.public_key(secret).hex() in err


def test_sign_writes_a_signature_the_app_accepts(app_key, tmp_path):
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_bytes(sums_and_assets()[0])
    assert sign_release.main(["sign", str(sums)]) == 0
    sig = (tmp_path / "SHA256SUMS.txt.sig").read_bytes()
    assert update.signed_sums(sums.read_bytes(), sig)[WIN] == "a" * 64
    assert sign_release.main(["verify", str(sums), str(tmp_path / "SHA256SUMS.txt.sig")]) == 0


def test_a_key_the_app_does_not_hold_signs_nothing(app_key, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SELAMARK_SIGNING_KEY", bytes(32).hex())
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_bytes(sums_and_assets()[0])
    assert sign_release.main(["sign", str(sums)]) != 0
    assert not (tmp_path / "SHA256SUMS.txt.sig").exists()
    assert "not the key" in capsys.readouterr().err


def test_no_key_signs_nothing(app_key, tmp_path, monkeypatch):
    monkeypatch.delenv("SELAMARK_SIGNING_KEY")
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_bytes(b"")
    assert sign_release.main(["sign", str(sums)]) != 0


def test_a_release_whose_files_are_the_ones_listed_passes():
    assert sign_release.check_release(*sums_and_assets(), version="1.2.0") == []


@pytest.mark.parametrize("assets_change, words", [
    (lambda a: a[0].update(digest="sha256:" + "f" * 64), "GitHub's SHA-256"),
    (lambda a: a.pop(0), "not on the release"),
    (lambda a: a.append(dict(name="extra.zip", digest="sha256:" + "d" * 64)), "not in SHA256SUMS.txt"),
    (lambda a: a[1].update(digest=None), "GitHub's SHA-256")])
def test_a_release_whose_files_differ_from_the_list_is_not_signed(assets_change, words):
    sums, assets = sums_and_assets()
    assets_change(assets)
    problems = sign_release.check_release(sums, assets, version="1.2.0")
    assert problems and any(words in p for p in problems), problems


def test_a_release_without_both_installers_is_not_signed():
    sums, assets = sums_and_assets()
    sums = b"".join(ln + b"\n" for ln in sums.splitlines() if MAC.encode() not in ln)
    assets = [a for a in assets if a["name"] != MAC]
    assert any("macOS" in p for p in sign_release.check_release(sums, assets, version="1.2.0"))


def test_the_release_is_read_from_github_as_a_draft(monkeypatch):
    calls = []

    def gh(*args):
        calls.append(args)
        return json.dumps([dict(tag_name="v1.2.0", draft=False, assets=[])])
    monkeypatch.setattr(sign_release, "gh", gh)
    with pytest.raises(SystemExit) as e:
        sign_release.draft("v1.2.0")
    assert "published" in str(e.value), "a published release is not signed after the fact"
