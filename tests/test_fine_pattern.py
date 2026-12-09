"""The fine pattern: 64 parts of the picture, each carrying a bit, twice a second. With 4 parts
once a second a clip of 5 s holds 20 bits of a copy's code, too few to name anyone; with the fine
pattern it holds 640."""

import subprocess

import numpy as np
import pytest

from sela_mark import pattern as pt
from sela_mark.detect import detect
from sela_mark.embed import Settings, embed

from test_roundtrip import make_clip

KEY, OTHER_KEY = bytes(range(32)), bytes(range(100, 132))
NAMES = ["Name One", "Name Two", "Name Three"]


def test_the_classic_patterns_parts_are_what_they_always_were():
    """A job made before the fine pattern is read with the windows it was painted with."""
    gw, gh = 256, 144

    def before(n: int, k: int) -> np.ndarray:  # as 0.13 made an axis: an edge 0.06 of the picture wide
        u = (np.arange(n) + 0.5) / n
        edges = [np.ones(n)] + [0.5 * (1 + np.tanh((u - i / k) / 0.06)) for i in range(1, k)] + [np.zeros(n)]
        return np.stack([edges[i] - edges[i + 1] for i in range(k)])

    wx, wy = before(gw, 2), before(gh, 2)
    old = np.stack([wy[j][:, None] * wx[i][None, :] for j in range(2) for i in range(2)]).astype(np.float32)
    assert np.array_equal(pt.tile_windows(gw, gh, 2, 2), old)


@pytest.mark.parametrize("n", [2, 4, 8])
def test_every_part_has_a_middle_of_its_own_whatever_their_number(n):
    """An edge as wide as the classic pattern's would be wider than a part of the fine one: no part
    would reach full strength anywhere. An edge is in proportion to its part."""
    tiles = pt.tile_windows(256, 144, n, n)
    assert tiles.shape == (n * n, 144, 256) and np.allclose(tiles.sum(axis=0), 1.0, atol=1e-5)
    assert tiles.reshape(n * n, -1).max(axis=1).min() > 0.98
    assert np.allclose(tiles.reshape(n * n, -1).sum(axis=1), 256 * 144 / (n * n), rtol=1e-3), (
        "each as large as the next"
    )


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    d = tmp_path_factory.mktemp("fine")
    src = d / "src.mp4"
    make_clip(src, seconds=30)
    return d, src


def five_seconds(copy, out):
    """5 s from inside a copy, shrunk and re-encoded as a clip passed around is."""
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "11",
            "-i",
            str(copy),
            "-t",
            "5",
            "-vf",
            "scale=480:-2",
            "-c:v",
            "libx264",
            "-crf",
            "26",
            "-an",
            str(out),
        ],
        check=True,
    )
    return out


@pytest.mark.slow
def test_five_seconds_of_a_fine_copy_name_it_and_of_a_classic_copy_name_nobody(film):
    d, src = film
    fine = embed(
        src,
        d / "fine",
        NAMES,
        "fine",
        Settings(seg_seconds=0.5, tiles_x=8, tiles_y=8),
        d / "keys",
        key=KEY,
        visible=False,
    )
    res = detect(
        fine, five_seconds(d / "fine" / "fine_r002_NameTwo.mp4", d / "fine5.mp4"), log=lambda *_: None
    )
    assert res.verdict == "match" and res.accused == ["Name Two"], (res.verdict, res.usable_bits)
    assert res.total_bits == 60 * 64 and res.usable_bits >= 8 * 64, (
        "sixty steps of 64 bits; the clip holds ten"
    )
    classic = embed(
        src, d / "classic", NAMES, "classic", Settings(), d / "keys", key=OTHER_KEY, visible=False
    )
    res = detect(
        classic,
        five_seconds(d / "classic" / "classic_r002_NameTwo.mp4", d / "classic5.mp4"),
        log=lambda *_: None,
    )
    assert res.accused == [] and res.verdict == "not enough evidence", (res.verdict, res.usable_bits)
    assert res.total_bits == 30 * 4


@pytest.mark.slow
def test_a_fine_job_names_nobody_from_the_film_without_its_mark(film):
    d, src = film
    man = d / "keys" / "fine.manifest.json"
    if not man.exists():
        embed(
            src,
            d / "fine",
            NAMES,
            "fine",
            Settings(seg_seconds=0.5, tiles_x=8, tiles_y=8),
            d / "keys",
            key=KEY,
            visible=False,
        )
    plain = d / "plain.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-vf",
            "scale=480:-2",
            "-c:v",
            "libx264",
            "-crf",
            "26",
            "-an",
            str(plain),
        ],
        check=True,
    )
    res = detect(man, plain, log=lambda *_: None)
    assert res.accused == [] and res.verdict == "mark not found", (res.verdict, res.presence)


@pytest.mark.slow
def test_one_frame_of_a_fine_copy_names_nobody(film):
    """A recorded limit: a screenshot holds one step's 64 bits at most, far too few to name anyone
    (and nothing to place it in the film by). The trace says so and names nobody; the name printed
    on the picture is what answers a screenshot."""
    from sela_mark.errors import TooShort

    d, src = film
    man = d / "keys" / "fine.manifest.json"
    if not man.exists():
        embed(
            src,
            d / "fine",
            NAMES,
            "fine",
            Settings(seg_seconds=0.5, tiles_x=8, tiles_y=8),
            d / "keys",
            key=KEY,
            visible=False,
        )
    shot = d / "shot.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "12",
            "-i",
            str(d / "fine" / "fine_r002_NameTwo.mp4"),
            "-frames:v",
            "1",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-an",
            str(shot),
        ],
        check=True,
    )
    try:
        res = detect(man, shot, log=lambda *_: None)
    except TooShort:
        return
    assert res.accused == [] and res.verdict in ("not enough evidence", "mark not found"), (
        res.verdict,
        res.usable_bits,
    )
