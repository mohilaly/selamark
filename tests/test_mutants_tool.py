"""The mutant runner never leaves a bug in the working tree: a file held for a moment is put back once
it is free, and one it cannot put back stops the run and says so."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import mutants


def test_a_file_held_for_a_moment_is_put_back(tmp_path, monkeypatch):
    f = tmp_path / "search.py"
    f.write_bytes(b"mutated")
    real, fails = Path.write_bytes, [2]

    def held(self, data):
        if self == f and fails[0]:
            fails[0] -= 1
            raise OSError(22, "Invalid argument")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", held)
    mutants.restore(f, b"original", wait_s=0)
    assert f.read_bytes() == b"original"


def test_a_file_that_cannot_be_put_back_stops_the_run(tmp_path, monkeypatch):
    f = tmp_path / "search.py"
    f.write_bytes(b"mutated")

    def held(self, data):
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr(Path, "write_bytes", held)
    with pytest.raises(SystemExit, match="still holds a mutant"):
        mutants.restore(f, b"original", tries=3, wait_s=0)
