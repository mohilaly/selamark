"""The ffmpeg inside selamark has every filter the earlier one had that a selamark chain can use.

A job's key file keeps the picture chain its copies were made with (the Pre-filter field's
filters among them), and a trace runs that chain again; the earlier releases (0.6.0 to 0.7.x)
shipped prebuilt ffmpeg builds with many more libraries. Their `ffmpeg -filters` lists are kept in
packaging/ffmpeg-0.7-filters; each filter there is in the new build, or left out for a reason a
chain does not need (packaging/fetch_ffmpeg.py, NOT_CARRIED): it needs a graphics card's interface,
captures the screen, loads plug-in code, listens on a socket, is an audio filter (a chain is
video), or decodes LCEVC."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("fetch_ffmpeg", ROOT / "packaging" / "fetch_ffmpeg.py")
fetch_ffmpeg = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fetch_ffmpeg
spec.loader.exec_module(fetch_ffmpeg)

NAMED = ("zscale", "drawtext", "subtitles", "ass", "delogo")  # the filters a chain uses most, by name


@pytest.mark.parametrize("system", ["windows", "macos"])
def test_the_earlier_builds_filters_are_recorded(system):
    old = fetch_ffmpeg.old_filters(system)
    assert len(old) > 450, len(old)
    for name in NAMED + ("scale", "crop", "bwdif", "eq", "hqdn3d", "unsharp"):
        assert name in old, name


def test_every_filter_left_out_has_a_reason_a_chain_does_not_need():
    old = set(fetch_ffmpeg.old_filters("windows")) | set(fetch_ffmpeg.old_filters("macos"))
    for name in NAMED:
        assert fetch_ffmpeg.not_carried(name) is None, f"{name} must be carried"
    assert set(fetch_ffmpeg.NOT_CARRIED) <= old, "only filters the earlier builds had are named"
    left_out = {n: fetch_ffmpeg.not_carried(n) for n in old if fetch_ffmpeg.not_carried(n)}
    assert set(left_out.values()) <= set(fetch_ffmpeg.NOT_CARRIED_WHY)
    for name, why in left_out.items():
        io = fetch_ffmpeg.old_filters("windows").get(name) or fetch_ffmpeg.old_filters("macos").get(name)
        if why == "audio":
            assert "V" not in io and "N" not in io, f"{name} ({io}) is not an audio filter"
    # every CPU filter of the earlier builds a video chain can name is carried, but LCEVC's
    cpu_video = sorted(
        n for n, why in left_out.items() if why not in ("gpu", "audio", "capture", "plug-in", "socket")
    )
    assert cpu_video == ["lcevc"], cpu_video


def test_no_filter_is_turned_off():
    """FFmpeg builds every filter of its own unless told not to: nothing in the configure line does."""
    for system in ("windows", "macos"):
        args = fetch_ffmpeg.CONFIGURE[system]
        assert not [a for a in args if a.startswith(("--disable-filter", "--disable-avfilter"))], system
        assert "--disable-autodetect" in args, "libraries are named, never picked up"


def bundled() -> tuple[str, Path]:
    system = "windows" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else None
    d = os.environ.get("SELAMARK_FFMPEG_DIR")
    if not (system and d) or fetch_ffmpeg.wrong(system, Path(d)):
        pytest.skip("SELAMARK_FFMPEG_DIR does not hold the pinned build for this system")
    return system, Path(d)


def test_the_bundled_ffmpeg_has_every_filter_of_the_earlier_one():
    system, d = bundled()
    out = subprocess.run(
        [str(d / f"ffmpeg{fetch_ffmpeg.EXE[system]}"), "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    have = fetch_ffmpeg.filter_names(out)
    assert fetch_ffmpeg.missing_filters(system, have) == []
    for name in NAMED:
        assert name in have, name
