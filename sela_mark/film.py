"""Is a suspect file one of our films? A quick look before the slow read of the hidden mark.

The suspect's activity track (as detect lines up time) is taken over a few stretches spread
through the file, or over the whole of a short one, and lined up with a job's source track by
detect's own `align`. Where seconds line up, a few frames are checked as pictures too (detect's
`register`): activity alone can line up two unrelated films that merely change alike. The frames
are spread over everything that lined up, each where the picture moves, so a fade or a dark
scene cannot stand for the whole. Only motion that does not line up says "another film"; pictures
that fail to register where the motion lines up say nothing (the caller reads the mark), and so
does one steady run of PARTIAL_S (a short stretch of our film inside a longer file), and so does
a stretch that fits the film at more than one moment (a film that repeats a stretch). A picture
that hardly moves (a still, a title card) or repeats itself (a test pattern, a loop) cannot be
lined up this way at all: its activity fits many moments, so it does not even line up with
itself, and not lining up with a film then says nothing.
Nothing here looks at a key or a codeword, so choosing which jobs to read cannot bias a verdict.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable

import numpy as np

from .detect import WORK_W, _features, activity_track, align, register, suspect_chain
from .errors import TooShort
from .video import probe, read_luma, working_size

EXCERPTS = 10               # stretches looked at in a long suspect
EXCERPT_S = 30.0            # each this long
WHOLE_S = 300.0             # a suspect up to this long is looked at whole
SAME_S = 20.0               # seconds that must line up to call it the same film...
PARTIAL_S = 5.9             # ...or this much in one steady run: a stretch of our film inside another file (one
                            # 6 s window of detect's time map, 143 frames at 23.976 fps; a 10 s floor missed 7 s
                            # stretches at most starting points)
SHORTEST_S = 6.0            # the shortest stretch of our film found wherever it sits in a file (measured)
SAME_SHARE = 0.25           # ...or this share of what was looked at, for a short suspect
SAME_MIN_S = 2.0            # never less than this
STILL_MOTION = 0.25         # grey levels: a picture whose frames change less than this hardly moves
PICTURES = 5                # lined-up moments checked as pictures, spread over all that lined up
SMOOTH = 5                  # frames: a lone spike of activity (a cut) does not count as motion


@dataclass(frozen=True)
class Look:
    """What was taken from the suspect: one activity track per stretch (starting at `starts`
    seconds), on the clock `fps`."""
    fps: Fraction
    starts: tuple[float, ...]
    tracks: tuple[np.ndarray, ...]

    @property
    def seconds(self) -> float:
        return sum(t.shape[1] for t in self.tracks) / float(self.fps)

    @property
    def moving(self) -> bool:
        """Enough motion to line up by: a still or a title card has none."""
        diff = np.concatenate([t[0, 1:] for t in self.tracks if t.shape[1] > 1] or [np.zeros(1)])
        return float(np.median(diff)) >= STILL_MOTION


@dataclass(frozen=True)
class Lineup:
    seconds: float                          # of what was seen, how much lines up with the source
    moments: tuple[tuple[float, int], ...]  # (suspect seconds, source frame), spread over all that lined up
    run: float = 0.0                        # the longest stretch lined up at one steady offset, seconds
    ambiguous: bool = False                 # a stretch fits the source well at more than one moment


def _longest_run(mapping: np.ndarray) -> int:
    """Frames in the longest stretch where each lined-up frame follows the last in the source
    (0 to 3 frames on, as any playback speed align tries gives)."""
    ok = mapping >= 0
    if not ok.any():
        return 0
    step = np.diff(mapping)
    joined = np.r_[False, ok[1:] & ok[:-1] & (step >= 0) & (step <= 3), False].astype(np.int8)
    edges = np.flatnonzero(np.diff(joined))
    lengths = edges[1::2] - edges[::2]
    return int(lengths.max()) + 1 if lengths.size else 1


def looked_at(duration: float) -> float:
    """Seconds of a file this long that `look` takes: all of a short one, EXCERPTS stretches of a
    long one."""
    return duration if duration <= WHOLE_S else EXCERPTS * EXCERPT_S


def look(path: Path, fps: Fraction, duration: float, tick: Callable[[float], None]) -> Look:
    """The suspect's activity on the clock `fps`: whole if short, else EXCERPTS stretches."""
    chain = suspect_chain(fps)
    if duration <= WHOLE_S:
        try:
            return Look(fps, (0.0,), (activity_track(path, chain, tick),))
        except TooShort:
            return Look(fps, (), ())
    n = round(EXCERPT_S * float(fps))
    starts, tracks = [], []
    for start in np.linspace(0.0, max(0.0, duration - EXCERPT_S - 1.0), EXCERPTS):
        try:
            tracks.append(activity_track(path, chain, tick, start=float(start) or None, frames=n))
            starts.append(float(start))
        except TooShort:
            continue
    return Look(fps, tuple(starts), tuple(tracks))


def _motion(t: np.ndarray) -> np.ndarray:
    """Per frame, how much the picture moves around it (a running median, so a cut alone is not
    motion)."""
    d = t[0]
    if d.size < SMOOTH:
        return d.copy()
    pad = np.pad(d, SMOOTH // 2, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, SMOOTH), axis=1)


def lined_up(source: np.ndarray, seen: Look) -> Lineup:
    """How much of what was seen lines up with the source track, and the moments to check as
    pictures: every lined-up frame in order, cut into PICTURES equal parts, and in each part the
    frame that moves most."""
    fps = float(seen.fps)
    at, to, moves, run, twice = [], [], [], 0, []
    for start, t in zip(seen.starts, seen.tracks):
        if t.shape[1] < 2 or source.shape[1] < 2:
            continue
        mapping, _ = align(source, t, fps, ambiguous=twice)
        run = max(run, _longest_run(mapping))
        ok = np.flatnonzero(mapping >= 0)
        at.append(start + ok / fps)
        to.append(mapping[ok])
        moves.append(_motion(t)[ok])
    at, to, moves = (np.concatenate(x) if x else np.zeros(0) for x in (at, to, moves))
    if not at.size:
        return Lineup(0.0, (), ambiguous=bool(twice))
    moments = []
    for part in np.array_split(np.arange(at.size), min(PICTURES, at.size)):
        if part.size:
            i = part[int(np.argmax(moves[part]))]
            moments.append((float(at[i]), int(to[i])))
    return Lineup(at.size / fps, tuple(moments), run / fps, bool(twice))


def needed(seen: Look) -> float:
    """Seconds that must line up to say anything about what was seen."""
    return max(SAME_MIN_S, min(SAME_S, SAME_SHARE * seen.seconds))


def enough(lineup: Lineup, seen: Look) -> bool:
    """Enough lines up to be worth checking as pictures."""
    return lineup.seconds >= needed(seen)


def partial(lineup: Lineup) -> bool:
    """Too little lines up in all, but one steady run is long enough that the file may hold a
    stretch of the film (a compilation): never "another film", the mark is read."""
    return lineup.run >= PARTIAL_S


def telling(seen: Look) -> bool:
    """Whether not lining up with a film shows it is another film: what was seen moves, and
    enough of it lines up with itself at one moment only (the test any true copy would pass).
    Only windows that leave other moments to beat count: a clip as short as its window lines up
    with itself trivially, so a clip too short to tell says nothing."""
    if not seen.moving:
        return False
    fps = float(seen.fps)
    own = sum(int((align(t, t, fps, strict=True)[0] >= 0).sum()) for t in seen.tracks if t.shape[1] > 1) / fps
    return own >= needed(seen)


def _frame(path: Path, chain: str, seconds: float) -> np.ndarray | None:
    reader = read_luma(path, chain, working_size(probe(path), WORK_W), start=seconds or None)
    try:
        return next(reader, None)
    finally:
        reader.close()


def same_picture(suspect: Path, original: Path, chain: str, fps: Fraction, lineup: Lineup) -> bool:
    """Whether any lined-up moment shows the same picture in both files (the suspect frame
    registers onto the original's, as detect needs before it reads the mark). False says only
    that no picture confirmed it, never that it is another film."""
    for t, f in lineup.moments:
        s, o = _frame(suspect, suspect_chain(fps), t), _frame(original, chain, f / float(fps))
        if s is not None and o is not None and register(s, _features(o))[0] is not None:
            return True
    return False
