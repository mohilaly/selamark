"""The field-test kit marks a real film excerpt, so its job gets a fresh secret key like any job:
never the fixed key of the tests, which anyone can work out from the public source."""

import importlib.util
import subprocess
import sys
from pathlib import Path

from sela_mark import embed as em

ROOT = Path(__file__).parents[1]


def load_tool():
    spec = importlib.util.spec_from_file_location("make_field_kit", ROOT / "tools" / "make_field_kit.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def test_a_field_kits_key_is_drawn_fresh_never_the_fixed_test_key(tmp_path, monkeypatch):
    tool = load_tool()
    seen = {}

    def embed(source, out_dir, names, job, s, keys_dir, visible=True, key=None, **kw):
        seen.update(job=job, key=key, names=names)
        return Path(keys_dir) / f"{job}.manifest.json"

    monkeypatch.setattr(em, "embed", embed)
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)
    )  # the excerpt cut
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "make_field_kit.py",
            str(tmp_path / "Film.mp4"),
            "--start",
            "60",
            "--kit",
            str(tmp_path / "kit"),
            "--store",
            str(tmp_path / "store"),
        ],
    )
    assert tool.main() == 0
    assert seen["names"] == list(tool.NAMES) and seen["job"].startswith(tool.JOB)
    assert seen["key"] is None, "embed draws the key itself (new_key): a fresh one for every kit"
