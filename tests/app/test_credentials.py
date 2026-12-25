"""What stays on this computer while signed in (selamark_app/credentials.py)."""

import sys

import pytest

from selamark_app import credentials

SECRET = '{"key": "00ff", "name": "اسم تجريبي"}'


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own store")
def test_a_secret_kept_on_windows_opens_again_and_its_file_says_nothing(tmp_path):
    place = tmp_path / "data" / "online.key"
    assert credentials.load(place) is None
    credentials.keep(place, SECRET)
    assert credentials.load(place) == SECRET and b"00ff" not in place.read_bytes()
    place.write_bytes(place.read_bytes()[:-1])
    assert credentials.load(place) is None, "a damaged one is no sign-in, never a crash"
    credentials.forget(place)
    assert not place.exists()
    credentials.forget(place)


def test_on_a_mac_the_secret_is_never_an_argument(tmp_path, monkeypatch):
    asked, stored = [], {}

    def security(*args, said=None):
        from subprocess import CompletedProcess

        asked.append(args)
        if args == ("-i",):
            stored["w"] = said.split(" -w ")[1].strip()
            return CompletedProcess(args, 0, "", "")
        return CompletedProcess(args, 0 if "w" in stored else 44, stored.get("w", "") + "\n", "")

    monkeypatch.setattr(credentials.sys, "platform", "darwin")
    monkeypatch.setattr(credentials, "_security", security)
    assert credentials.load(tmp_path / "x") is None
    credentials.keep(tmp_path / "x", SECRET)
    assert credentials.load(tmp_path / "x") == SECRET
    assert stored["w"] not in repr(asked) and "00ff" not in repr(asked)
