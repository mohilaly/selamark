"""Every key file a release wrote reads the same with today's code: what a trace takes from it (the
biases, each person's codeword, the patterns and decoys, the tiles, the area left out, and the sound's
biases, codewords and carrier) is what that release's own code took from it: bit for bit where it is
exact, to 1e-5 where it is computed in floating point.

The key files and what each release read from them are kept in tests/data/old_key_files/ by
tools/old_key_files.py, run once per release with that release's code.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sela_mark.embed import Manifest
from tools.old_key_files import read

DATA = Path(__file__).parent / "data" / "old_key_files"
RELEASES = sorted(p.name.removesuffix(".keyfile.json") for p in DATA.glob("*.keyfile.json"))


def test_a_key_file_of_every_release_since_0_8_is_kept_for_each_pattern_it_offered():
    assert {"v0.8.0-classic", "v0.13.0-half-second", "v0.14.0-fine", "v0.14.1-classic"} <= set(RELEASES)
    for tag in RELEASES:
        assert (DATA / f"{tag}.read.json").is_file(), f"{tag}: what its code read is missing"


def same(now, then, where: str) -> None:
    """Exact for digests, names and counts; within 1e-5 for values computed in floating point (the
    last bits of sin, exp and an FFT differ between machines)."""
    if isinstance(then, dict):
        assert set(now) == set(then), f"{where}: {sorted(set(now) ^ set(then))}"
        for k in then:
            same(now[k], then[k], f"{where} {k}")
    elif isinstance(then, list) and then and isinstance(then[0], float):
        assert now == pytest.approx(then, abs=1e-5), f"{where} reads differently today"
    else:
        assert now == then, f"{where} reads differently today"


@pytest.mark.parametrize("tag", RELEASES)
def test_a_released_key_file_reads_as_its_own_release_read_it(tag, tmp_path):
    key_file = tmp_path / f"{tag}.manifest.json"
    key_file.write_bytes((DATA / f"{tag}.keyfile.json").read_bytes())
    m = Manifest.load(key_file)
    then = json.loads((DATA / f"{tag}.read.json").read_text(encoding="utf-8"))
    now = read(m, m.key)
    same(now, then, tag)
    assert [r.name for r in m.recipients] == ["Name One", "Name Two"]
