"""Is a suspect one of our films: which moments are checked as pictures. Synthetic activity
tracks, no video, so it runs in a moment."""
from fractions import Fraction

import numpy as np

from sela_mark import film


def track(n: int, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.stack([np.abs(rng.normal(3, 2, n)), rng.normal(0, 1, n)])


def test_pictures_are_checked_across_the_whole_lined_up_stretch_not_at_one_midpoint():
    """One midpoint per lined-up run was checked as a picture, so a dark fade at the middle of
    a real leak made it "not our film". The moments now spread over every lined-up frame, each
    where the picture moves."""
    src = track(2400)                          # 100 s of film at 24 fps
    seen_t = src[:, 600:1800].copy()           # the suspect: 50 s of it, from 25 s in
    seen_t[:, 560:640] = 0.0                   # black at its midpoint: nothing moves
    seen = film.Look(Fraction(24), (0.0,), (seen_t,))
    lu = film.lined_up(src, seen)
    times = sorted(t for t, _ in lu.moments)
    assert len(times) == film.PICTURES >= 3, times
    assert times[0] < 50 / 3 and times[-1] > 2 * 50 / 3, ("spread over the whole stretch", times)
    assert not any(560 / 24 <= t < 640 / 24 for t in times), ("never where nothing moves", times)
    for t, f in lu.moments:
        assert abs(f - (round(t * 24) + 600)) <= 1, "each moment is a lined-up pair"


def test_a_suspect_that_lines_up_nowhere_has_no_moments():
    seen = film.Look(Fraction(24), (0.0,), (track(600, seed=7),))
    lu = film.lined_up(track(2400), seen)
    assert lu.seconds < film.needed(seen) and len(lu.moments) <= film.PICTURES
    assert film.lined_up(track(2400), film.Look(Fraction(24), (), ())) == film.Lineup(0.0, ())


def test_a_short_excerpt_of_a_repeating_film_is_never_ruled_another_film():
    """With one 20 s window over a clip up to about 22 s, aligning the clip with itself left no
    other offset to compare, so every frame "lined up with itself" and a short excerpt of a film
    that repeats (a loop, a test pattern) was ruled another film without its mark being read."""
    period = track(72, seed=3)                         # 3 s at 24 fps
    src = np.tile(period, 20)                          # 60 s of a film that repeats every 3 s
    seen = film.Look(Fraction(24), (0.0,), (src[:, 240:600].copy(),))     # 15 s of it
    assert not film.enough(film.lined_up(src, seen), seen), "a repeating film lines up nowhere for sure"
    assert seen.moving
    assert not film.telling(seen), "too short to tell: not lining up says nothing"


def test_a_short_clip_that_does_not_repeat_still_tells():
    seen = film.Look(Fraction(24), (0.0,), (track(288, seed=5),))         # 12 s
    assert film.telling(seen)


def test_a_short_stretch_of_our_film_inside_a_longer_file_lines_up_in_part():
    """8 s of our film inside a 200 s file (a compilation) lined up for less than the 20 s
    "enough", and was called another film. One steady run of PARTIAL_S now counts: the caller
    reads the mark. A file with none of our film has no such run."""
    src = track(2400)
    t = track(4800, seed=99)
    t[:, 2000:2192] = src[:, 1000:1192]
    seen = film.Look(Fraction(24), (0.0,), (t,))
    lu = film.lined_up(src, seen)
    assert not film.enough(lu, seen) and film.telling(seen)
    assert lu.run >= film.PARTIAL_S and film.partial(lu), lu.run
    unrelated = film.Look(Fraction(24), (0.0,), (track(4800, seed=98),))
    assert not film.partial(film.lined_up(src, unrelated))


def never_another_film(src, t) -> bool:
    seen = film.Look(Fraction(24), (0.0,), (t,))
    lu = film.lined_up(src, seen)
    return film.enough(lu, seen) or film.partial(lu) or lu.ambiguous


def test_a_short_stretch_of_our_film_is_found_wherever_it_sits_in_the_file():
    """Whether a stretch was found depended on where it sat: 5 to 7 s of our film in a
    40 s file was "Not our film" at most starting points, and 8 s in a 200 s file was read at 8 of
    20. Every starting point, every half second, of a stretch of SHORTEST_S (the limit the card
    states) in a 40 s file is now read."""
    src = track(2400)
    host = track(960, seed=77)
    n = round(film.SHORTEST_S * 24)
    missed = []
    for p in np.arange(0, 40 - film.SHORTEST_S + 1e-9, 0.5):
        t = host.copy()
        a = int(round(p * 24))
        t[:, a:a + n] = src[:, 600:600 + n]
        if not never_another_film(src, t):
            missed.append(float(p))
    assert missed == [], f"ruled another film starting at {missed} s"
    for seed in range(30):
        unrelated = track(960, seed=200 + seed)
        assert not never_another_film(src, unrelated), seed


def test_an_excerpt_of_a_stretch_the_source_holds_twice_is_ambiguous_not_another_film():
    """A genuine excerpt of a source that repeats a stretch (a recurring bumper, a
    test pattern) fits two moments equally well, so every window failed the margin, nothing lined
    up, and since the excerpt itself does not repeat it "told": another film, mark never read. A
    window that clears the floor but not the margin is now ambiguous, which never says another film."""
    part = track(360, seed=11)                                   # 15 s
    src = np.concatenate([track(600, seed=12), part, track(600, seed=13), part, track(600, seed=14)], axis=1)
    seen = film.Look(Fraction(24), (0.0,), (part.copy(),))
    lu = film.lined_up(src, seen)
    assert film.telling(seen) and not film.enough(lu, seen) and not film.partial(lu), "why it was another film"
    assert lu.ambiguous
    for seed in range(20):
        unrelated = film.Look(Fraction(24), (0.0,), (track(360, seed=100 + seed),))
        assert not film.lined_up(src, unrelated).ambiguous, seed
