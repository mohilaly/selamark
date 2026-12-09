"""Where a short clip sits in the film: a clip with one cut in it fits the film's motion at every
cut that looks alike, so its place is settled by the picture, never by a guess."""

import numpy as np

import sela_mark.detect as dt


def film_track(n=2400, cuts=(300, 900, 1500, 2100), seed=3):
    """A quiet film whose cuts all move alike: (2, n) activity, as `activity_track` gives."""
    rng = np.random.default_rng(seed)
    t = 0.02 * rng.standard_normal((2, n))
    bump = np.array([0.0, 6.0, 1.5, 0.4])
    for c in cuts:
        t[0, c : c + 4] += bump
        t[1, c : c + 4] += bump[::-1] - 1.0
    return t


def test_a_clip_that_fits_at_several_cuts_is_not_placed_by_motion_alone():
    film = film_track()
    clip = film[:, 880:1000]  # 5 s around the second cut
    mapping, _ = dt.time_map(dt._normalise(film), dt._normalise(clip), 24.0, lambda f: None)
    assert (mapping < 0).all(), "the motion fits four cuts alike: nothing may be placed on it alone"


def test_the_picture_settles_where_such_a_clip_sits():
    film = film_track()
    clip = film[:, 880:1000]
    asked = []

    def confirm(suspect_frame, original_frame):
        asked.append((suspect_frame, original_frame))
        return 80.0 if original_frame - suspect_frame == 880 else 0.0

    mapping, _ = dt.time_map(dt._normalise(film), dt._normalise(clip), 24.0, lambda f: None, confirm=confirm)
    assert (mapping == np.arange(120) + 880).all()
    assert 2 <= len({o - s for s, o in asked}) <= dt.PLACE_PEAKS, (
        "a few cuts were looked at, not the whole film"
    )


def test_a_picture_that_fits_two_places_settles_nothing():
    """Inside one long shot the picture is the same at both moments: still not placed."""
    film = film_track()
    clip = film[:, 880:1000]
    mapping, _ = dt.time_map(
        dt._normalise(film),
        dt._normalise(clip),
        24.0,
        lambda f: None,
        confirm=lambda s, o: 80.0 if o - s in (880, 1480) else 0.0,
    )
    assert (mapping < 0).all()
    mapping, _ = dt.time_map(
        dt._normalise(film), dt._normalise(clip), 24.0, lambda f: None, confirm=lambda s, o: 0.0
    )
    assert (mapping < 0).all(), "no picture fits: not placed"


def test_a_clip_placed_by_its_motion_is_never_asked_about():
    rng = np.random.default_rng(5)
    film = np.cumsum(rng.standard_normal((2, 2400)), axis=1) * 0.1 + rng.standard_normal((2, 2400))
    clip = film[:, 700:1180]

    def confirm(s, o):
        raise AssertionError("the motion fits one moment only")

    mapping, _ = dt.time_map(dt._normalise(film), dt._normalise(clip), 24.0, lambda f: None, confirm=confirm)
    assert (mapping == np.arange(480) + 700).all()


def test_the_speed_the_picture_confirms_wins_over_one_that_fits_by_chance():
    """The 5 s clip of the bench: no place at its own speed by motion alone, and a chance fit at
    x0.96. With the picture asked, it sits at x1.0 where it belongs."""
    film = film_track()
    clip = film[:, 880:1000]
    seen = []

    def confirm(suspect_frame, original_frame):
        seen.append(suspect_frame)
        return 80.0 if abs(original_frame - suspect_frame - 880) <= 1 else 0.0

    mapping, speed = dt.align(film, clip, 24.0, confirm=confirm)
    assert speed == 1.0 and (mapping == np.arange(120) + 880).all()
    assert all(0 <= s < 120 for s in seen), "the picture is asked for by the suspect's own frame number"


# ---------- the whole trace, on a film of still shots ----------

import subprocess  # noqa: E402

import pytest  # noqa: E402

from sela_mark.embed import Settings, embed  # noqa: E402

KEY = bytes(range(32))


def shots_film(path, shots=10, seconds=4):
    """Still shots joined by hard cuts: every cut moves alike, so a clip with one cut in it fits
    the film's motion at every cut."""
    parts = []
    for i in range(shots):
        parts += [
            "-f",
            "lavfi",
            "-t",
            str(seconds),
            "-i",
            f"testsrc2=s=640x360:r=24,trim=start_frame={7 + 31 * i}:end_frame={8 + 31 * i},"
            f"hue=h={36 * i},loop=loop=-1:size=1,noise=alls=6:allf=t,setpts=N/24/TB",
        ]
    chain = "".join(f"[{i}:v]" for i in range(shots)) + f"concat=n={shots}:v=1:a=0"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *parts,
            "-filter_complex",
            chain,
            "-r",
            "24",
            "-c:v",
            "libx264",
            "-crf",
            "12",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


@pytest.mark.slow
def test_a_short_clip_of_a_film_of_still_shots_is_placed_where_it_was_cut_from(tmp_path):
    src = tmp_path / "shots.mp4"
    shots_film(src)
    man = embed(
        src,
        tmp_path / "out",
        ["Name One", "Name Two"],
        "shots",
        Settings(),
        tmp_path / "keys",
        key=KEY,
        visible=False,
    )
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "17.5",
            "-i",
            str(tmp_path / "out" / "shots_r002_NameTwo.mp4"),
            "-t",
            "5",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "24",
            str(clip),
        ],
        check=True,
    )
    said = []
    res = dt.detect(man, clip, log=said.append)
    placed = [(j, o) for j, o in res.evidence.time_map if o >= 0]
    assert placed, said
    assert res.speed == 1.0 and all(abs(o - j - 420) <= 1 for j, o in placed), (res.speed, placed[:3], said)
    assert any("by its picture" in line for line in said), said
    assert res.accused in ([], ["Name Two"]), "a clip this short may not name anyone, and never the wrong one"


# ---------- how many frames a trace reads ----------


def test_a_short_clip_has_every_frame_read_and_a_long_one_is_read_as_before():
    """Six frames a segment is plenty over minutes of film; a clip of a few seconds has little
    else to go on, so all of its frames are read."""
    short = {seg: list(range(100 * seg, 100 * seg + 18)) for seg in range(5)}  # 5 s, 18 usable frames each
    want = dt.frames_to_read(short, {j: j + 7 for js in short.values() for j in js}, 6)
    assert len(want) == 90 and want[103] == 110
    long = {seg: list(range(100 * seg, 100 * seg + 18)) for seg in range(225)}  # 3:45
    mapping = {j: j for js in long.values() for j in js}
    want = dt.frames_to_read(long, mapping, 6)
    assert len(want) == 225 * 6
    assert sorted(j for j in want if j < 100) == [0, 3, 7, 10, 14, 17], "the same six as it always read"
    middling = {seg: list(range(100 * seg, 100 * seg + 18)) for seg in range(40)}  # 40 s
    want = dt.frames_to_read(middling, {j: j for js in middling.values() for j in js}, 6)
    assert dt.READ_AT_LEAST <= len(want) <= dt.READ_AT_LEAST + 40, (
        "never fewer than the floor, when the clip has them"
    )


# ---------- what a trace that names nobody says ----------


def test_a_mark_that_nearly_names_someone_is_too_damaged_not_absent():
    """The test for "is any mark here" looks at no codeword and weakens when the bits are noisy.
    A file in which one recipient's score is already far past chance holds the mark: it is too
    damaged to name anyone, never "mark not found"."""
    said = dt.unnamed_verdict
    assert said(could_name=False, presence=9.0, best_log10=-1.0, n_rec=4) == "not enough evidence"
    assert said(could_name=True, presence=0.3, best_log10=-0.2, n_rec=4) == "mark not found"
    assert said(could_name=True, presence=7.0, best_log10=-0.2, n_rec=4) == "no match", (
        "the mark, fitting nobody"
    )
    assert said(could_name=True, presence=2.4, best_log10=-6.3, n_rec=4) == "not enough evidence"
    assert said(could_name=True, presence=2.4, best_log10=-3.2, n_rec=4) == "mark not found", (
        "one in a thousand over all four recipients is the least that counts"
    )
    assert said(could_name=True, presence=2.4, best_log10=-3.7, n_rec=4) == "not enough evidence"
