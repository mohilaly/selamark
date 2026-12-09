"""Reading a trace's evidence: what lined up with what, where the suspect sits in the film, how
strongly each second agrees with a recipient, and how every recipient stands against the bar
for naming. Pure (NumPy, no Qt), so the Trace page and the PDF report draw the same numbers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from sela_mark.detect import Evidence

from .model import TraceOutcome, Verdict, clock_text, odds_text

CONTINUOUS = 2  # frames of slack between two time-map pairs on one unbroken stretch
DETAIL_PAD = 0.15  # context shown either side of a short excerpt, as a share of its length
FULL_SCALE = 1.28  # grey levels of difference drawn at full colour: 100x amplified
HEAT_ALPHA = 0.85  # the strongest mark still lets the picture show through


@dataclass(frozen=True)
class Moment:
    """A place in a trace: a suspect frame, the original frame it shows, or both (frames count on
    the original's clock)."""

    suspect: int | None
    original: int | None


class TimeMap:
    """The suspect's frames against the original's, from the engine's pairs (one per second).

    Between two pairs on one unbroken stretch the frames are interpolated; across a cut each frame
    follows the nearer pair; where neither pair within a second lined up, the frame is unknown."""

    def __init__(self, ev: Evidence, speed: float):
        pairs = np.array(ev.time_map, np.float64).reshape(-1, 2)
        self.s, self.o = pairs[:, 0], pairs[:, 1]
        self.speed = speed
        self.step = float(self.s[1] - self.s[0]) if len(self.s) > 1 else 1.0
        self.suspect_frames, self.n_frames = ev.suspect_frames, ev.n_frames
        ok = self.o >= 0
        self.joined = (
            ok[:-1]
            & ok[1:]
            & (np.abs((self.o[1:] - self.o[:-1]) - (self.s[1:] - self.s[:-1]) * speed) <= CONTINUOUS)
        )

    def at_suspect(self, j: int) -> Moment:
        j = min(self.suspect_frames - 1, max(0, j))
        k = max(0, int(np.searchsorted(self.s, j, "right")) - 1)
        if k < len(self.joined) and self.joined[k]:
            t = (j - self.s[k]) / (self.s[k + 1] - self.s[k])
            return Moment(j, self._orig(self.o[k] + t * (self.o[k + 1] - self.o[k])))
        near = [
            i for i in (k, k + 1) if i < len(self.s) and self.o[i] >= 0 and abs(j - self.s[i]) <= self.step
        ]
        if not near:
            return Moment(j, None)
        i = min(near, key=lambda i: abs(j - self.s[i]))
        return Moment(j, self._orig(self.o[i] + (j - self.s[i]) * self.speed))

    def at_original(self, o: int) -> Moment:
        o = min(self.n_frames - 1, max(0, o))
        inside = np.flatnonzero(self.joined & (self.o[:-1] <= o) & (o <= self.o[1:]))
        if inside.size:
            k = inside[0]
            span = self.o[k + 1] - self.o[k]
            t = (o - self.o[k]) / span if span else 0.0
            return Moment(round(self.s[k] + t * (self.s[k + 1] - self.s[k])), o)
        ok = np.flatnonzero(self.o >= 0)
        if ok.size:
            i = ok[np.argmin(np.abs(self.o[ok] - o))]
            j = round(self.s[i] + (o - self.o[i]) / self.speed)
            if abs(o - self.o[i]) <= self.step * self.speed and 0 <= j < self.suspect_frames:
                return Moment(j, o)
        return Moment(None, o)

    def _orig(self, o: float) -> int | None:
        o = round(o)
        return o if 0 <= o < self.n_frames else None


@dataclass(frozen=True)
class Column:
    """One slice of the timeline: how much of it the suspect covers, how much the mark was read
    from, and how it agrees with a recipient's code (+ for, - against; about N(0, 1) for someone
    whose copy it is not)."""

    inside: float
    read: float
    z: float


def columns(ev: Evidence, track: list[float] | None, first: int, stop: int, n: int) -> list[Column]:
    """`n` columns over segments first..stop-1."""
    cov = np.array(ev.covered[first:stop]) > 0
    rd = np.array(ev.read[first:stop]) > 0
    q = np.array(ev.energy[first:stop], np.float64)
    c = np.array(track[first:stop], np.float64) if track is not None else np.zeros(len(q))
    count = stop - first
    out = []
    for i in range(n):
        a = i * count // n
        b = max(a + 1, (i + 1) * count // n)
        e = q[a:b].sum()
        out.append(
            Column(
                float(cov[a:b].mean()),
                float(rd[a:b].mean()),
                float(c[a:b].sum() / math.sqrt(e)) if e > 0 else 0.0,
            )
        )
    return out


BLOCK_SECONDS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600)
BLOCKS = 90  # about this many blocks across the evidence lane, whatever the length


def block_segments(ev: Evidence, seconds: float) -> int:
    """How many segments one block of the evidence lane sums, so that `seconds` of film show as
    about BLOCKS blocks: a second each for a short clip, a minute each for a feature. One second
    of a long film says almost nothing on its own; a minute of a leaked copy clearly agrees."""
    block = next((b for b in BLOCK_SECONDS if seconds / b <= BLOCKS), BLOCK_SECONDS[-1])
    return max(1, round(block * float(Fraction(ev.fps)) / ev.seg_frames))


def blocks(
    ev: Evidence, track: list[float] | None, first: int, stop: int, per: int
) -> list[tuple[int, int, Column]]:
    """Segments first..stop-1 in blocks of `per`: (first segment, stop segment, column) each."""
    return [
        (a, min(a + per, stop), columns(ev, track, a, min(a + per, stop), 1)[0])
        for a in range(first, stop, per)
    ]


def running_total(ev: Evidence, track: list[float]) -> np.ndarray:
    """Per segment, the recipient's z so far: it ends at their z."""
    total = math.sqrt(sum(ev.energy)) or 1.0
    return np.cumsum(np.array(track, np.float64)) / total


def clips(ev: Evidence) -> list[tuple[int, int]]:
    """The stretches of the original the suspect covers, as frames [lo, hi), in film order."""
    cov = np.r_[False, np.array(ev.covered) > 0, False].astype(np.int8)
    edges = np.flatnonzero(np.diff(cov))
    return [
        (int(a) * ev.seg_frames, min(ev.n_frames, int(b) * ev.seg_frames))
        for a, b in zip(edges[::2], edges[1::2])
    ]


def coverage_words(ev: Evidence) -> str:
    """How much of the film the suspect holds, and how much of that carried a readable mark."""
    fps = float(Fraction(ev.fps))
    film = ev.n_frames / fps
    if ev.exact:
        return f"The whole film, {clock_text(film)}, frame for frame."
    seconds = sum(1 for c in ev.covered if c)
    if not seconds:
        return "No part of the suspect file lined up with the film."
    held = sum(ev.covered) / fps
    read = sum(1 for r in ev.read if r)
    return (
        f"The suspect holds {clock_text(held)} of the film's {clock_text(film)} ({held / film:.0%}); "
        f"the mark was read in {read:,} of those {seconds:,} seconds."
    )


def detail_range(ev: Evidence) -> tuple[int, int]:
    """The original's frames [lo, hi) the detail timeline shows: the stretch the suspect covers,
    with some context; the whole film when the suspect covers most of it, or nothing."""
    segs = np.flatnonzero(np.array(ev.covered) > 0)
    n = ev.n_frames
    if not segs.size:
        return 0, n
    lo, hi = int(segs[0]) * ev.seg_frames, min(n, (int(segs[-1]) + 1) * ev.seg_frames)
    if hi - lo >= 0.8 * n:
        return 0, n
    pad = max(2 * ev.seg_frames, round(DETAIL_PAD * (hi - lo)))
    return max(0, lo - pad), min(n, hi + pad)


def naming_bar(o: TraceOutcome) -> float:
    """How strong a recipient's own evidence must be to be named, as odds 1 in 10^x (as detect
    sets it): the error chance divided between every recipient and every job the file could be."""
    return -(math.log10(o.epsilon) - math.log10(max(1, len(o.rows))) - math.log10(o.tests))


def counted(o: TraceOutcome, log10_bound: float) -> float:
    """A recipient's own bound counted over every recipient of the job and every job the file could
    be: the chance that naming them would be wrong, as the answer card gives it."""
    return log10_bound + math.log10(max(1, len(o.rows))) + math.log10(max(1, o.tests))


def odds_bar(o: TraceOutcome) -> float:
    """The bar for naming on the counted scale: the error chance itself, 1 in 10^x."""
    return -math.log10(o.epsilon)


@dataclass(frozen=True)
class Standing:
    """One recipient against the bar: the chance that naming them would be wrong (counted over
    every recipient and every job read, as the card gives it), as 1 in 10^strength."""

    id: str
    name: str
    strength: float
    named: bool
    text: str


def standings(o: TraceOutcome, recipients: tuple[str, ...]) -> list[Standing]:
    """Every recipient, strongest first. An exact copy names its file; every other copy differs."""
    if o.verdict is Verdict.EXACT:
        hit = o.rows[0]
        return [Standing(hit.id, hit.name, math.inf, True, "identical file")] + [
            Standing("", n, 0.0, False, "different file") for n in recipients if n != hit.name
        ]
    return [
        Standing(
            r.id,
            r.name,
            max(0.0, -counted(o, r.log10_bound)),
            r.accused,
            odds_text(counted(o, r.log10_bound)),
        )
        for r in o.rows
    ]


@dataclass(frozen=True, eq=False)
class CodeData:
    """One recipient's hidden code against what was read from the suspect: a column for each
    segment of the film, a row for each tile of the picture."""

    given: np.ndarray  # (segments, tiles) of +1 and -1: the sign each tile was painted with
    read: (
        np.ndarray | None
    )  # (segments, tiles), -1 to 1, 0 where nothing was read; None: the file was not read
    covered: np.ndarray  # per segment: is it in the suspect
    seg_frames: int
    fps: float
    who: str

    @property
    def segments(self) -> int:
        return len(self.given)


def code_data(ev: Evidence, given: np.ndarray, who: str) -> CodeData:
    """The code `given` to `who`'s copy (the engine's `recipient_code`) beside the bits the trace read."""
    n = min(len(given), len(ev.covered))
    # Nothing read (None) is an exact copy's alone: its words say "byte for byte".
    read = (
        None
        if ev.exact
        else (
            np.array(ev.soft, np.float32).reshape(-1, given.shape[1])[:n]
            if ev.soft
            else np.zeros(given[:n].shape, np.float32)
        )
    )
    return CodeData(
        given[:n], read, np.array(ev.covered[:n]) > 0, ev.seg_frames, float(Fraction(ev.fps)), who
    )


CODE_ROWS = 8  # a strip draws a row of bits for each part of the picture, up to this many parts


def code_dense(d: CodeData) -> bool:
    """A fine pattern: too many bits a step for a row each. Its strip shows each step's share
    read as given, and the bits themselves only for the moment in view."""
    return d.given.shape[1] > CODE_ROWS


def parts_across(tiles: int) -> int:
    """How many parts of the picture lie side by side, the rest in rows under them. Every layout
    the app makes is as many across as down; any other is drawn in one row."""
    n = math.isqrt(tiles)
    return n if n * n == tiles else tiles


def code_shares(d: CodeData) -> tuple[np.ndarray, np.ndarray]:
    """Per segment: (bits read from the suspect, how many of them are as the copy was given)."""
    if d.read is None:
        zero = np.zeros(d.segments, int)
        return zero, zero
    got = d.read != 0
    return got.sum(axis=1), (got & (np.sign(d.read) == d.given)).sum(axis=1)


def code_window(segments: int, at: int, columns: int) -> tuple[int, int]:
    """The segments [first, stop) a strip of `columns` cells shows, with segment `at` near its middle."""
    columns = max(1, min(columns, segments))
    first = min(max(0, at - columns // 2), segments - columns)
    return first, first + columns


def code_counts(d: CodeData) -> tuple[int, int]:
    """(bits read from the suspect, how many of them are as the copy was given)."""
    if d.read is None:
        return 0, 0
    got = d.read != 0
    return int(got.sum()), int((np.sign(d.read[got]) == d.given[got]).sum())


def code_words(d: CodeData, others: list[float], named: bool = True) -> str:
    """What the code strip shows, in a sentence. `others`: the share of the bits read that fits
    each other recipient's code (two copies share many bits by design, so it is never near none).
    `named`: the trace named this recipient; when it did not, the words say the bits do not either."""
    every = d.seg_frames / d.fps
    each = f"{d.given.shape[1]} bits every {every:g} s"
    if d.read is None:
        return (
            f"The file is byte for byte the copy made for {d.who}: this is the code that copy carries, {each}. "
            "Nothing needed reading."
        )
    read, same = code_counts(d)
    if not read:
        return f"The code of the copy made for {d.who}, {each}. No bit could be read from this file."
    out = (
        f"{same:,} of the {read:,} bits read from this file are the ones the copy made for {d.who} carries "
        f"({same / read:.0%})."
    )
    if others:
        lo, hi = min(others), max(others)
        fit = f"{lo:.0%}" if round(lo * 100) == round(hi * 100) else f"{lo:.0%} to {hi:.0%}"
        whose = "The other copy’s code fits" if len(others) == 1 else "The other copies’ codes fit"
        out += f" {whose} {fit} of them: every copy shares some bits with every other."
    if not named:
        out += f" This does not name {d.who}: a person is named only past the bar below."
    return out


def heat_rgba(r: np.ndarray, full: float = FULL_SCALE) -> np.ndarray:
    """False colour for a signed difference: warm where the suspect is brighter, cool where it is
    darker, clear where it does not differ. (h, w) grey levels in, (h, w, 4) RGBA out."""
    v = np.clip(r / full, -1.0, 1.0)
    a = np.abs(v)
    warm = np.array([255, 150, 50], np.float32), np.array([255, 236, 170], np.float32)
    cool = np.array([60, 150, 255], np.float32), np.array([175, 232, 255], np.float32)
    lo = np.where(v[..., None] >= 0, warm[0], cool[0])
    hi = np.where(v[..., None] >= 0, warm[1], cool[1])
    t = np.clip((a - 0.5) * 2, 0, 1)[..., None]
    rgb = lo + (hi - lo) * t
    alpha = np.clip(a * 1.4, 0, HEAT_ALPHA)[..., None] * 255
    return np.concatenate([rgb, alpha], -1).round().astype(np.uint8)
