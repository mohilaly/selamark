"""The app's domain: jobs, recipient rows, runs and the events that move them.

Pure Python: no Qt and no engine calls, so every rule here is testable on its own and the
child process can unpickle these types without importing the UI.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from sela_mark.checks import checks_made
from sela_mark.detect import Evidence
from sela_mark.progress import Batch

if TYPE_CHECKING:
    from sela_mark.video import Info

    from .search import Job

# ---------- runs: one state machine for a render and for a trace ----------


class Phase(Enum):
    IDLE = "idle"
    RUNNING = "running"
    CANCELLING = "cancelling"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


ALLOWED: dict[Phase, frozenset[Phase]] = {
    Phase.IDLE: frozenset({Phase.RUNNING}),
    Phase.RUNNING: frozenset({Phase.CANCELLING, Phase.DONE, Phase.FAILED, Phase.CANCELLED}),
    Phase.CANCELLING: frozenset({Phase.DONE, Phase.FAILED, Phase.CANCELLED}),
    Phase.DONE: frozenset({Phase.RUNNING, Phase.IDLE}),
    Phase.FAILED: frozenset({Phase.RUNNING, Phase.IDLE}),
    Phase.CANCELLED: frozenset({Phase.RUNNING, Phase.IDLE}),
}
BUSY = frozenset({Phase.RUNNING, Phase.CANCELLING})


class IllegalTransition(RuntimeError):
    pass


class ProblemKind(Enum):
    GENERAL = "general"
    INPUT = "input"  # something the user can fix in the form
    KEYS_FOLDER = "keys folder"
    LOCKED = "locked"
    EXISTS = "exists"
    UNMARKABLE = "unmarkable"
    NAME_TOO_LONG = "name too long"
    NOT_VIDEO = "not video"
    MISSING_ORIGINAL = "missing original"
    WRONG_ORIGINAL = "wrong original"
    BAD_ORIGINAL = "unreadable original"  # there, but could not be read as the job's film
    MISSING_KEY = "missing key file"  # a library job whose manifest is not where it was (an unplugged drive)
    MISSING_FILE = "missing file"
    ENGINE_CRASHED = "engine crashed"


@dataclass(frozen=True)
class Problem:
    kind: ProblemKind
    message: str  # one or two short sentences: what happened, what to do
    detail: str = ""  # the engine's own words, for the log
    path: Path | None = None  # the file the message is about (lock, missing original)
    text: str | None = None  # the name or line that does not fit


# Engine events: one tagged union carried from the child process over a multiprocessing queue.


@dataclass(frozen=True)
class Started:
    pid: int


@dataclass(frozen=True)
class Progressed:
    stage: str
    done: float  # 0..1 over the whole run
    message: str = ""
    batch: Batch | None = None  # a render's encode: the recipients being encoded now


@dataclass(frozen=True)
class Logged:
    text: str


@dataclass(frozen=True)
class Finished:
    outcome: RenderOutcome | SearchOutcome


@dataclass(frozen=True)
class Failed:
    problem: Problem
    leftovers: tuple[Path, ...] = ()  # files a crashed engine left that could not be removed


@dataclass(frozen=True)
class CancelledEv:
    leftovers: tuple[Path, ...] = ()  # files a hard stop could not remove


EngineEvent = Started | Progressed | Logged | Finished | Failed | CancelledEv


@dataclass(frozen=True)
class Run:
    phase: Phase = Phase.IDLE
    stage: str = ""
    done: float = 0.0
    message: str = ""
    started_at: float = 0.0
    problem: Problem | None = None
    outcome: RenderOutcome | SearchOutcome | None = None
    leftovers: tuple[Path, ...] = ()

    @property
    def busy(self) -> bool:
        return self.phase in BUSY

    def to(self, phase: Phase, **changes) -> Run:
        if phase not in ALLOWED[self.phase]:
            raise IllegalTransition(f"{self.phase.value} -> {phase.value}")
        return replace(self, phase=phase, **changes)

    def start(self, now: float) -> Run:
        return (
            Run().to(Phase.RUNNING, started_at=now)
            if self.phase is Phase.IDLE
            else self.to(
                Phase.RUNNING,
                stage="",
                done=0.0,
                message="",
                started_at=now,
                problem=None,
                outcome=None,
                leftovers=(),
            )
        )

    def cancel(self) -> Run:
        return self.to(Phase.CANCELLING) if self.phase is Phase.RUNNING else self

    def edited(self) -> Run:
        """The form changed. A finished run no longer describes it; a running one keeps the
        request it started from."""
        return self if self.phase is Phase.IDLE or self.busy else Run()

    def apply(self, ev: EngineEvent) -> Run:
        if not self.busy:
            return self  # a straggler after the run ended changes nothing
        match ev:
            case Progressed(stage=stage, done=done, message=message):
                return replace(self, stage=stage, done=max(self.done, min(1.0, done)), message=message)
            case Finished(outcome=outcome):
                return self.to(Phase.DONE, done=1.0, outcome=outcome)
            case Failed(problem=problem, leftovers=leftovers):
                return self.to(Phase.FAILED, problem=problem, leftovers=leftovers)
            case CancelledEv(leftovers=leftovers):
                return self.to(Phase.CANCELLED, leftovers=leftovers)
            case _:
                return self

    def seconds_left(self, now: float) -> float | None:
        """Time left from the rate so far; None until the rate means something."""
        elapsed = now - self.started_at
        if self.phase is not Phase.RUNNING or self.done < 0.03 or elapsed < 1.5:
            return None
        return elapsed * (1 - self.done) / self.done


def duration_text(seconds: float | None) -> str:
    if seconds is None:
        return ""
    s = max(0, round(seconds))
    if s < 60:
        return f"{s} s left"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s:02d} s left"
    h, m = divmod(m, 60)
    return f"{h} h {m:02d} min left"


def clock_text(seconds: float) -> str:
    """A length as H:MM:SS."""
    s = max(0, round(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def span_text(seconds: float) -> str:
    """A rough length of time in words: about 4 h 10 min."""
    m = round(seconds / 60)
    if m < 1:
        return "under a minute"
    return f"about {m} min" if m < 60 else f"about {m // 60} h {m % 60:02d} min"


def size_text(n: float) -> str:
    for unit, size in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6)):
        if n >= size:
            v = n / size
            return f"{v:.1f} {unit}" if v < 10 else f"{v:,.0f} {unit}"
    return "under 1 MB"


def seconds_text(seconds: float) -> str:
    """A length of time as it is typed into a box: "5 s", "2.5 s", "1:30", "1:00:00"."""
    v = round(max(0.0, seconds), 1)
    if v < 60:
        return f"{v:g} s"
    whole, tenth = divmod(round(v * 10), 10)
    h, m, s = whole // 3600, whole // 60 % 60, whole % 60
    text = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    return text + (f".{tenth}" if tenth else "")


def parse_seconds(text: str) -> float | None:
    """What `seconds_text` writes, and what a person types instead: "90", "90 s", "2 min", "1 h",
    "1:30", "1:00:00". None if it is none of these."""
    t = text.strip().lower().replace(",", ".")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?)?", t)
    if m:
        unit = (m.group(2) or "s")[0]
        return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[unit]
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d{1,2}(?:\.\d+)?)", t)
    if m and float(m.group(3)) < 60 and (m.group(1) is None or int(m.group(2)) < 60):
        return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return None


# Quality is the encoder's constant-quality number (CRF: lower is better and bigger). A person
# reads its name; the number stays in sight for those who know it.
CRF_RANGE = (10, 30)
QUALITY_LEVELS = (  # (the highest CRF of the level, its name, what to expect)
    (14, "Master", "As close to the source as H.264 gets. Very large files."),
    (18, "High", "Looks the same as the source. The usual choice."),
    (22, "Standard", "Close to the source; files about half the size of High."),
    (26, "Small", "Softer in dark and busy scenes. Small files."),
    (30, "Smallest", "Rough: for a quick look, not for a screening."),
)


def quality_name(crf: int) -> str:
    return next(name for top, name, _ in QUALITY_LEVELS if crf <= top or top == QUALITY_LEVELS[-1][0])


def quality_words(crf: int) -> str:
    return next(words for top, _, words in QUALITY_LEVELS if crf <= top or top == QUALITY_LEVELS[-1][0])


def quality_line(crf: int) -> str:
    """What a level is like, in few enough words to stand on one line beside a size."""
    return quality_words(crf).split(". ")[0].rstrip(".")


# The hidden mark: its strength as a choice of three (grey levels of 255, what it is called, what
# its tests showed) and its pattern: how often it changes, and into how many parts the picture is
# cut (each part carries one bit of a copy's code every time the pattern changes). The page offers
# only what was put through the attack bench and passed every case (`bench/strength_grid.py`; the
# README's "Bench results" has every figure). A pattern every 2 s or 4 s read worse in every case
# (4 s could not name a 20 s excerpt), so neither is offered. A phone recording of a screen was
# simulated in the bench; one real recording of a Standard copy with the classic pattern was traced
# on 8 December 2026. Every note says which.
MARK_PATTERNS = (  # how often the pattern changes (s), parts across and down, what it is called
    (0.5, 8, "Fine"),
    (1.0, 2, "Classic"),  # what every job had before 0.14
)
MARK_TESTED = (
    1.2,
    *MARK_PATTERNS[0][:2],
)  # what a job starts with: strength, pattern length (s), parts across
OLD_TILES = 2  # what a job holds that does not say: it was made or queued before the fine pattern
PHONE_SIMULATED = "Phone recording: simulated only; a real one may give “mark not found”."
PHONE_ONE_REAL = "Phone recording: one real one traced, the rest simulated; yours may not be."
MARK_STRENGTHS = (
    (0.8, "Lighter", "Changes the picture least. Passed Standard's tests."),
    (1.2, "Standard", "Tested against re-encoding, scaling, cropping and short clips."),
    (1.8, "Stronger", "Changes the picture most; may show in flat areas. Passed Standard's tests."),
)
# (strength, pattern length, parts across) -> what did not pass, in words ("": every case named the
# right people), from the 23 cases of 0.14's bench. The classic pattern names nobody from a clip of
# 5 s or 2 s (it never could: the two cases are new), and says so. Beside what the page offers: 4
# parts every 0.5 s, which 0.13 offered and a job made or queued with it still holds (a 2 s clip
# named nobody), and the 4 s pattern as Stronger, which failed a case of 0.13's 19. (The 2 s pattern passed
# those 19 and was never run on this version's clips of seconds: it says NOT TESTED.)
CLASSIC_SHORT = "Clips of 5 s and 2 s named nobody; the other 21 cases passed."
HALF_SECOND_SHORT = "A 2 s clip named nobody; the other 22 cases passed."
MARK_BENCH: dict[tuple[float, float, int], str] = (
    {(a, 0.5, 8): "" for a, _, _ in MARK_STRENGTHS}
    | {(a, 1.0, 2): CLASSIC_SHORT for a, _, _ in MARK_STRENGTHS}
    | {(a, 0.5, 2): HALF_SECOND_SHORT for a, _, _ in MARK_STRENGTHS}
    | {(1.8, 4.0, 2): "A 20 s clip was too short to name anyone; the other 18 cases passed."}
)
TESTED_TIP = (
    "Copies made with this strength and pattern were re-encoded, shrunk, cropped, cut to clips as short "
    "as 2 s, filmed in simulation and mixed together, 23 cases in all, and each trace named the right "
    "people. Not every Quality, encoder and name size was run with them: the README says which, under "
    "Bench results."
)
REFERENCE_NOTE = (
    "An encrypted low-resolution copy of the film, kept with the key, that lets a trace run after the "
    "original is moved. Keep the keys folder as private as the film."
)
ADVANCED_WORDS = (
    "The fine pattern passed every test with each of the three strengths. Change it only if you know why."
)
PATTERN_HINT = (
    "Fine cuts the picture into 64 parts and changes twice a second, so even a clip of a few seconds "
    "holds enough of a copy's code to name it. Classic (4 parts, once a second) is what a job started with "
    "before version 0.14: it cannot name anyone from a clip of a few seconds."
)


def pattern_name(seg_seconds: float, tiles: int) -> str:
    """What the page calls this pattern, or "" for one it does not offer."""
    return next((n for seg, t, n in MARK_PATTERNS if abs(seg - seg_seconds) < 0.005 and t == tiles), "")


def pattern_text(seg_seconds: float, tiles: int) -> str:
    """A pattern in words: its name when it has one, and what it is."""
    name = pattern_name(seg_seconds, tiles)
    return f"{name}{': ' if name else ''}{tiles * tiles} parts, every {seg_seconds:g} s"


def mark_choice(alpha: float) -> int:
    """Which of the three strengths this is; -1 for a number of one's own."""
    return next((i for i, (a, _, _) in enumerate(MARK_STRENGTHS) if abs(a - alpha) < 0.005), -1)


def mark_bench(alpha: float, seg_seconds: float, tiles: int = OLD_TILES) -> str | None:
    """What the bench showed for these settings: "" when every case passed, what did not pass, or
    None when they were never put through it."""
    return next(
        (
            said
            for (a, seg, n), said in MARK_BENCH.items()
            if abs(a - alpha) < 0.005 and abs(seg - seg_seconds) < 0.005 and n == tiles
        ),
        None,
    )


def mark_tested(alpha: float, seg_seconds: float, tiles: int = OLD_TILES) -> bool:
    """These settings were put through the bench and every case passed."""
    return mark_bench(alpha, seg_seconds, tiles) == ""


def mark_words(alpha: float, seg_seconds: float, tiles: int = OLD_TILES) -> str:
    """What the hidden mark's settings mean, for the line under the choice."""
    i = mark_choice(alpha)
    usual = abs(seg_seconds - MARK_TESTED[1]) < 0.005 and tiles == MARK_TESTED[2]
    own = "" if usual else f", {pattern_text(seg_seconds, tiles)}"
    said = mark_bench(alpha, seg_seconds, tiles)
    if said is None:
        what = f"{alpha:g} grey levels" if i < 0 else MARK_STRENGTHS[i][1]
        return f"{what}{own}. Not tested: a leaked copy may come back “mark not found”."
    filmed = PHONE_ONE_REAL if (i, seg_seconds, tiles) == (1, 1.0, 2) else PHONE_SIMULATED
    if usual and not said:
        return f"{MARK_STRENGTHS[i][2]} {filmed}"
    return f"{MARK_STRENGTHS[i][1]}{own}. {said or 'Passed the same tests.'} {filmed}"


STAGE_WORDS = {
    "prepare": "Preparing",
    "encode": "Encoding copies",
    "verify": "Checking copies",
    "publish": "Publishing",
    "reference": "Saving a small reference of the film",
}


# The app's name wherever a person reads it. It was SELAMARK up to 0.14: settings, data folders,
# file names and the update's files keep the "selamark" installed copies look for.
APP_NAME = "Underprint"
OLD_NAME = "SELAMARK"


def app_title() -> str:
    """The name with the version, as the window's title bar gives it."""
    from sela_mark import __version__

    return f"{APP_NAME} {__version__}"


# ---------- requests and outcomes (picklable: they cross to the child) ----------


# Where a name can be put with one choice: (label, x, y) of its centre, as shares of the picture.
CARD_PLACES = (
    ("Left", 0.176, 0.5125),
    ("Centre", 0.5, 0.5125),
    ("Right", 0.824, 0.5125),
    ("Top left", 0.176, 0.2),
    ("Top centre", 0.5, 0.2),
    ("Top right", 0.824, 0.2),
    ("Bottom left", 0.176, 0.8),
    ("Bottom centre", 0.5, 0.8),
    ("Bottom right", 0.824, 0.8),
)
CARD_XY = (0.05, 0.95)  # how near an edge the name's centre may go
CARD_MEET = 0.05  # two names nearer the middle than this are one, as the engine draws them
CARD_SIZE, CARD_OPACITY = (50, 200), (10, 100)  # percent
CARD_SHOW_S, CARD_OFF_S, CARD_FADE_S = (1.0, 3600.0), (1.0, 3600.0), (0.0, 10.0)  # on for, off for, each fade
CARD_EVERY_S = (CARD_SHOW_S[0] + CARD_OFF_S[0], CARD_SHOW_S[1] + CARD_OFF_S[1])  # on and off together


@dataclass(frozen=True)
class CardLook:
    """The visible name card's look: where the name sits, how big, how strong, and when it shows.
    As it comes it is the card every copy had before there was a choice."""

    x: float = 0.176  # the name's centre, as a share of the width
    y: float = 0.5125  # and of the height
    both: bool = True  # a second name, mirrored on the opposite side
    size: int = 100  # percent
    opacity: int = 41  # percent
    timed: bool = False  # it comes and goes: on for `show_s`, off for the rest of `every_s`
    show_s: float = 5.0
    every_s: float = 30.0
    fade_s: float = 0.5

    @property
    def place(self) -> str:
        """The named place the name sits at, or "Custom"."""
        return next(
            (n for n, x, y in CARD_PLACES if abs(x - self.x) < 5e-4 and abs(y - self.y) < 5e-4), "Custom"
        )

    def settings(self) -> dict[str, object]:
        """The engine's settings for this look."""
        return dict(
            card_x=self.x,
            card_y=self.y,
            card_both=self.both,
            card_size=self.size,
            card_opacity=self.opacity,
            card_show_s=self.show_s if self.timed else 0.0,
            card_every_s=self.every_s if self.timed else 0.0,
            card_fade_s=self.fade_s,
        )

    def valid(self) -> CardLook:
        """This look with every value inside what the app offers (a stored value may not be)."""

        def within(v, lo, hi):
            return min(hi, max(lo, v))

        show = within(self.show_s, *CARD_SHOW_S)
        x = 0.5 if self.both and round(abs(self.x - 0.5), 6) < CARD_MEET else within(self.x, *CARD_XY)
        return CardLook(
            x,
            within(self.y, *CARD_XY),
            self.both,
            within(self.size, *CARD_SIZE),
            within(self.opacity, *CARD_OPACITY),
            self.timed,
            show,
            within(self.every_s, show + CARD_OFF_S[0], show + CARD_OFF_S[1]),
            within(self.fade_s, CARD_FADE_S[0], min(CARD_FADE_S[1], show / 2)),
        )


def card_text(c: CardLook) -> str:
    """A look in a few words: "Left and opposite, size 100%, opacity 41%, all the time"."""
    where = c.place.lower() if c.place != "Custom" else f"at {c.x:.0%} across, {c.y:.0%} down"
    twice = " and opposite" if c.both and abs(c.x - 0.5) > 1e-6 else ""
    when = (
        f"on for {seconds_text(c.show_s)}, off for {seconds_text(c.every_s - c.show_s)}"
        if c.timed
        else "all the time"
    )
    return f"{where}{twice}, size {c.size}%, opacity {c.opacity}%, {when}"


@dataclass(frozen=True)
class MarkJob:
    source: Path
    job: str
    names: tuple[str, ...]
    copies_dir: Path
    keys_dir: Path
    visible: bool = True
    header: str | None = None
    footer: str | None = None
    card: CardLook = CardLook()
    encoder: str = "x264"
    crf: int = 17
    parallel: int = 8
    alpha: float = MARK_TESTED[0]
    seg_seconds: float = MARK_TESTED[1]
    pre_filter: str | None = None
    tiles: int = MARK_TESTED[2]  # parts of the picture across, and as many down
    save_reference: bool = True  # save a small encrypted reference of the film with the key
    audio: bool = False  # also mark the first sound track (More settings); off as a job comes
    cache_dir: Path | None = field(default=None, compare=False)  # where searches keep film tracks
    # This render's own mark on what it makes (its partial copies' names, its locks' content),
    # recorded before it starts: crash clean-up offers only files carrying it.
    run_id: str = field(default_factory=lambda: os.urandom(4).hex(), compare=False)


def job_to_raw(job: MarkJob) -> dict[str, object]:
    """A job as plain data, for the queue kept between launches (store.save_queue)."""
    d = asdict(job)
    for k in ("source", "copies_dir", "keys_dir"):
        d[k] = str(d[k])
    d["names"] = list(job.names)
    del d["cache_dir"], d["run_id"]  # where searches keep their tracks, and one run's own mark
    return d


def job_from_raw(d: object, cache_dir: Path | None = None) -> MarkJob | None:
    """The job `job_to_raw` wrote, or None if this is not one: a queue file is data from disk, and
    may be damaged or changed by hand. Every value must be of its kind and inside what the Mark
    page itself can make, so a job read here is one the page could have queued."""

    def number(v, lo, hi, whole=False):
        if (
            isinstance(v, bool)
            or not isinstance(v, (int, float))
            or not math.isfinite(v)
            or not lo <= v <= hi
        ):
            raise ValueError(v)
        if whole and v != int(v):
            raise ValueError(v)
        return int(v) if whole else float(v)

    def text(v, needed=False):
        if v is None and not needed:
            return None
        if not isinstance(v, str) or (needed and not v.strip()):
            raise ValueError(v)
        return v or None

    def flag(v):
        if not isinstance(v, bool):
            raise ValueError(v)
        return v

    try:
        c = d["card"]
        card = CardLook(
            number(c["x"], 0, 1),
            number(c["y"], 0, 1),
            flag(c["both"]),
            number(c["size"], *CARD_SIZE, whole=True),
            number(c["opacity"], *CARD_OPACITY, whole=True),
            flag(c["timed"]),
            number(c["show_s"], *CARD_SHOW_S),
            number(c["every_s"], *CARD_EVERY_S),
            number(c["fade_s"], *CARD_FADE_S),
        )
        if not isinstance(d["names"], list):
            return None
        names = tuple(text(n, needed=True) for n in d["names"])
        job, encoder = text(d["job"], needed=True), text(d["encoder"], needed=True)
        taken = all(
            n == clean_name(n) and name_problem(n, list(names[:i])) is None for i, n in enumerate(names)
        )
        if (
            card != card.valid()
            or not names
            or not taken
            or encoder not in ENCODERS
            or not JOB_RE.fullmatch(job)
        ):
            return None
        return MarkJob(
            source=Path(text(d["source"], needed=True)),
            job=job,
            names=names,
            copies_dir=Path(text(d["copies_dir"], needed=True)),
            keys_dir=Path(text(d["keys_dir"], needed=True)),
            visible=flag(d["visible"]),
            header=text(d["header"]),
            footer=text(d["footer"]),
            card=card,
            encoder=encoder,
            crf=number(d["crf"], *CRF_RANGE, whole=True),
            parallel=number(d["parallel"], 1, 16, whole=True),
            alpha=number(d["alpha"], 0.6, 2.4),
            seg_seconds=number(d["seg_seconds"], 0.5, 4.0),
            tiles=number(d.get("tiles", OLD_TILES), 1, 16, whole=True),
            pre_filter=text(d["pre_filter"]),
            save_reference=flag(d.get("save_reference", True)),
            cache_dir=cache_dir,
            audio=flag(d.get("audio", False)),
        )  # a job queued before the switch: off
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


# Output pixels a render makes per second, all copies together, measured with ten 1080p copies of a
# test pattern after the speed-up of 3 Dec 2026: nvenc 470e6 and x264 466e6 on the RTX 3090 Ti / Ryzen 9950X3D PC
# (2 min clip, 127 s); videotoolbox 600e6 and x264 325e6 on the M3 Max (1 min clip, 50 s and 92 s).
# x264 takes the slower machine's rate, so the estimate errs long.
RENDER_RATE = {"x264": 325e6, "nvenc": 470e6, "videotoolbox": 600e6}
# Bits per pixel at quality 17, from ten marked copies of a 2-minute 1080p test pattern: x264
# 8.8 Mbit/s, nvenc 12.3 Mbit/s. Not yet measured on film, whose grain may make copies bigger.
# Every 6 steps of quality halve it.
BITS_PER_PIXEL_17 = {"x264": 0.18, "nvenc": 0.25, "videotoolbox": 0.18}
AUDIO_BPS = 256_000
LONG_JOB_S = 30 * 60  # ask before a render this long, or this big
BIG_JOB_BYTES = 50e9
SPACE_MARGIN, SPACE_SPARE = 1.25, 1e9  # room on the drive beyond the estimate: grainier film, and the system


@dataclass(frozen=True)
class RenderEstimate:
    bytes: float
    seconds: float

    @property
    def long(self) -> bool:
        return self.seconds > LONG_JOB_S or self.bytes > BIG_JOB_BYTES

    @property
    def space_needed(self) -> float:
        return self.bytes * SPACE_MARGIN + SPACE_SPARE


def estimate_render(f: ClipFacts, copies: int, encoder: str, crf: int) -> RenderEstimate:
    """Roughly how big the copies will be together, and how long making them takes."""
    pixels = f.width * f.height * f.frames * copies
    bits = pixels * BITS_PER_PIXEL_17.get(encoder, 0.18) * 2 ** ((17 - crf) / 6)
    if f.has_audio:
        bits += AUDIO_BPS * f.duration * copies
    return RenderEstimate(bits / 8, pixels / RENDER_RATE.get(encoder, 150e6))


@dataclass(frozen=True)
class RenderOutcome:
    manifest: Path
    copies: tuple[Path, ...]
    reference_note: str = ""  # why the film's small reference could not be saved (empty: saved, or off)


@dataclass(frozen=True)
class Kept:
    """What a render that was stopped hard (killed after Cancel, or crashed) had already published:
    the clean-up keeps a published key file and published copies (`runner.owned`)."""

    key: Path | None  # the job's key file, if it was published
    copies: tuple[Path, ...]  # the copies at their own names
    missing: tuple[str, ...]  # the people whose copy is not there
    unproven: tuple[Path, ...] = ()  # empty files at the job's names: nothing proves them the run's

    @property
    def anything(self) -> bool:
        return self.key is not None or bool(self.copies)

    @property
    def complete(self) -> bool:
        return self.key is not None and not self.missing


def unproven_words(paths) -> str:
    """What to say of empty files a stopped render may have left at its names (`Kept.unproven`)."""
    if not paths:
        return ""
    files = ", ".join(str(p) for p in paths)
    it = "it" if len(paths) == 1 else "them"
    return (
        f" An empty file is at {files}: the render was stopped as it was putting a file in place on a drive "
        f"that could not do that in one step, and Underprint cannot prove the empty file is its own, so it left "
        f"{it} alone. Delete {it} if {it} is not yours; until then this job's name is taken."
        if len(paths) == 1
        else f" Empty files are at {files}: the render was stopped as it was putting files in place on a drive "
        f"that could not do that in one step, and Underprint cannot prove them its own, so it left them alone. "
        "Delete them if they are not yours; until then this job's name is taken."
    )


def kept_words(k: Kept, copies_dir: Path, keys_dir: Path, cancelled: bool) -> tuple[str, str, str]:
    """(message, tone, bar text) for a render stopped hard after it had published something or left
    an empty file it cannot prove its own: what is on disk, never "no copies were kept" or "try
    again" when copies are there."""
    text, tone, bar = _kept_words(k, copies_dir, keys_dir, cancelled)
    if k.unproven:
        text += unproven_words(k.unproven)
        tone = "error" if tone == "error" else "warning"
    return text, tone, bar


def _kept_words(k: Kept, copies_dir: Path, keys_dir: Path, cancelled: bool) -> tuple[str, str, str]:
    n = len(k.copies) + len(k.missing)
    lead = "Render cancelled" if cancelled else "The engine stopped unexpectedly"
    if not k.anything:
        return f"{lead}. No copies were kept.", "warning", "Render stopped: see the message above"
    if k.complete:
        which = "its copy is" if n == 1 else f"all {n} copies are"
        return (
            f"{lead} after the copies were made: {which} in {copies_dir}, and the key in {keys_dir}. They are "
            "finished and checked; nothing needs to be made again. Keep the key private.",
            "info",
            f"{n} {'copy' if n == 1 else 'copies'} made before the render stopped",
        )
    who = ", ".join(k.missing)
    if k.key is None:
        return (
            f"{lead} while it was putting the copies in place: {len(k.copies)} of {n} copies are in "
            f"{copies_dir}, but no key file was kept, so they cannot be traced. Delete them before sending "
            "any, and render the job again under a new name.",
            "error",
            "Render stopped: see the message above",
        )
    return (
        f"{lead} while it was putting the copies in place: the key file ({keys_dir}) and {len(k.copies)} of {n} "
        f"copies ({copies_dir}) were kept; the copy for {who} was not made. Keep the key file: it traces the "
        "copies that were made. To make the missing copies, render them as a new job.",
        "warning",
        f"Render stopped: {len(k.copies)} of {n} copies made",
    )


class Verdict(Enum):
    EXACT = "exact copy"
    MATCH = "match"
    NO_MATCH = "no match"
    NOT_FOUND = "mark not found"
    NOT_ENOUGH = "not enough evidence"


class Tone(Enum):
    POSITIVE = "positive"  # green: a person is named
    WARNING = "warning"  # amber: the mark is there or may be, nobody named
    NEUTRAL = "neutral"  # grey: nothing found
    INFO = "info"  # blue: byte-for-byte an issued file


SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def odds_text(log10_bound: float) -> str:
    """A false-alarm bound as odds a producer can read: 1 in 16 billion, 1 in 10¹⁸. Rounded down,
    so the odds shown are never stronger than the bound (10^-15.6 is 1 in 10¹⁵, not 10¹⁶)."""
    if log10_bound >= -math.log10(2):  # odds under 1 in 2 would round down to "1 in 1"
        return "–"
    if log10_bound < -15:
        return "1 in 10" + str(math.floor(-log10_bound)).translate(SUPERSCRIPT)
    odds = 10**-log10_bound
    for size, word in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million"), (1e3, "thousand")):
        if odds >= size:
            return f"1 in {math.floor(odds / size):,} {word}"
    return f"1 in {math.floor(odds):,}"


BOUND_HEAD = "By chance, at most"  # the scores tables' column: each person's counted figure


def odds_sentence(log10_bound: float, many: bool = False) -> str:
    """The one sentence the card, the report and the quick start use for how sure a match is: what
    the engine bounds, counted over every recipient and job read (never "the chance this is
    wrong")."""
    s = f"Someone who never had this copy would score this high at most {odds_text(log10_bound)} times."
    return s[:-1] + ", for each person named." if many else s


@dataclass(frozen=True)
class ScoreRow:
    id: str
    name: str
    z: float = 0.0
    bit_agreement: float = 0.0
    log10_bound: float = 0.0
    accused: bool = False
    exact: bool = False


@dataclass(frozen=True)
class TraceOutcome:
    verdict: Verdict
    accused: tuple[str, ...]
    rows: tuple[ScoreRow, ...]
    presence: float
    usable_bits: int
    total_bits: int
    mapped_frames: int
    speed: float
    epsilon: float
    tests: int
    record: Mapping[str, object]  # the line written to the job's .checks.jsonl
    checks_recorded: int  # lines in that log, this check included
    evidence: Evidence | None = None  # what lined up with what, and how each second agrees
    earlier: tuple[Mapping[str, object], ...] = ()  # earlier checks of the same file in the job's log
    earlier_unread: bool = False  # the job's log could not be read (damaged): earlier checks unknown
    used_reference: bool = False  # read against the job's saved reference: its original film was not found
    sound: str = ""  # the job's sound: "" not marked; "used", "not found", "no sound", "not placed",
    # "needs original" (sela_mark.detect.Result.sound)
    sound_bits: int = 0  # bits read from the sound and scored
    sound_bits_total: int = 0  # bits the stretches of sound read hold
    sound_presence: float = 0.0  # how clearly the sound's mark is there


PRESENCE_FOUND = 5.0  # sela_mark.detect.PRESENT: mark counts as found above this
SOUND_FOUND = 3.0  # sela_mark.detect.SOUND_PRESENT: the sound's bits are scored above this
PHONE_NOTE = (
    "Filmed off a screen with a phone? One real recording has been traced; the other tests are simulated, "
    "so a phone recording of a marked copy can come back “mark not found” or “too damaged to tell”: "
    "neither clears anyone."
)


# ---------- the search: one file in, every job this computer knows ----------


@dataclass(frozen=True)
class SearchRequest:
    suspect: Path
    jobs: tuple[Job, ...]  # selamark_app.search.Job: a manifest and where its original is now
    cache_dir: Path  # hashes and film tracks kept between searches
    first: Path | None = None  # a job to try first (Jobs page, Trace a File)
    epsilon: float = 1e-6  # the most it may be that anyone named did not leak, for this file
    frames_per_segment: int = 6
    force: bool = False  # read the mark even if an original differs from the job's


class Film(Enum):
    """What the quick look said about one job's film."""

    SAME = "same film"
    OTHER = "another film"
    UNKNOWN = "could not tell"  # the suspect hardly moves, or is too short to line up
    NO_ORIGINAL = "original missing"  # its film could not be looked at


class ByHash(Enum):
    """What the file's SHA-256 says about a job beyond "different file"."""

    SOURCE = "source file"  # the file is this job's untouched source
    SAME_SOURCE = "same film, not this copy"  # an exact copy from another job made from this job's source


@dataclass(frozen=True)
class Tried:
    """One job the search looked at, and what it found there."""

    manifest: Path
    job: str
    film: Film | None = None  # None: never looked at (an exact copy ended the search)
    seconds: float = 0.0  # of the suspect, how much lined up with this job's film
    verdict: Verdict | None = None  # the hidden mark, when it was read (or the file's hash matched)
    problem: Problem | None = None  # why the mark could not be read
    by_hash: ByHash | None = None  # the file is this job's source, or another job's copy of its film
    differs: bool = False  # its original is not the file its copies were made from (read anyway: force)
    reference: bool = False  # its original was not found: its film was its saved reference


ORIGINAL_GAPS = frozenset(
    {ProblemKind.MISSING_ORIGINAL, ProblemKind.WRONG_ORIGINAL, ProblemKind.BAD_ORIGINAL}
)


def unchecked(t: Tried) -> bool:
    """The search could not check this job: its key file, its original or a read failed, and
    nothing was found in it. A search with such a job clears nobody."""
    return t.verdict is None and (t.problem is not None or t.film is Film.NO_ORIGINAL)


def not_read(t: Tried) -> bool:
    """This job's film lined up (same film, or could not tell), but its mark was never read."""
    return t.verdict is None and t.problem is None and t.film in (Film.SAME, Film.UNKNOWN)


def original_gap(t: Tried) -> bool:
    """This job could not be checked for want of its original film: Relink Original helps."""
    return unchecked(t) and (t.film is Film.NO_ORIGINAL or t.problem.kind in ORIGINAL_GAPS)


class Answer(Enum):
    """The search's answer, strongest first: the first that holds is the one given."""

    EXACT = "exact copy"  # byte-for-byte an issued copy
    IDENTICAL = "identical copies"  # byte-for-byte the copy issued to more than one person
    MATCH = "match"  # the hidden mark names someone
    MIXED = "no match"  # our mark is there, but fits no single copy
    NEEDS_ORIGINAL = "needs original"  # our film, but its original is missing or not the same file
    DAMAGED = "too damaged"  # our film, too little of the mark left to name or clear anyone
    INCOMPLETE = "incomplete"  # nothing found in the jobs checked, but some could not be checked
    NOT_OURS = "not ours"  # our film, no mark of ours found: nobody named, nobody cleared
    UNMARKED = "unmarked"  # no mark of ours found; its picture could not be matched to a film
    OTHER_FILM = "other film"  # its picture matches none of our films
    NO_JOBS = "no jobs"


@dataclass(frozen=True)
class SearchOutcome:
    answer: Answer
    tried: tuple[Tried, ...]
    tests: int  # jobs whose mark was to be read: the error chance is split over them
    epsilon: float
    manifest: Path | None = None  # the job the answer comes from
    trace: TraceOutcome | None = None  # that job's own check, with its evidence
    source_file: bool = False  # the suspect is that job's untouched source file
    same_bytes: tuple[
        tuple[str, str, str], ...
    ] = ()  # (job, person, file) of each issued copy with these bytes
    suspect_sha256: str = ""  # the suspect's own SHA-256, read in this search: every report names it
    warnings: tuple[str, ...] = ()  # what went wrong beside the answer (a check that could not be recorded)
    duration_s: float = 0.0  # the suspect's length: how much of it the film step looked at


ANSWER_BADGE: dict[Answer, tuple[str, Tone]] = {
    Answer.EXACT: ("EXACT COPY", Tone.INFO),
    Answer.IDENTICAL: ("IDENTICAL COPIES", Tone.WARNING),
    Answer.MATCH: ("MATCH", Tone.POSITIVE),
    Answer.MIXED: ("NOBODY NAMED", Tone.WARNING),
    Answer.NEEDS_ORIGINAL: ("NEEDS THE ORIGINAL", Tone.WARNING),
    Answer.DAMAGED: ("TOO DAMAGED TO TELL", Tone.WARNING),
    Answer.INCOMPLETE: ("SEARCH INCOMPLETE", Tone.WARNING),
    Answer.NOT_OURS: ("NO MARK FOUND", Tone.NEUTRAL),
    Answer.UNMARKED: ("NO MARK FOUND", Tone.NEUTRAL),
    Answer.OTHER_FILM: ("NOT OUR FILM", Tone.NEUTRAL),
    Answer.NO_JOBS: ("NO JOBS", Tone.NEUTRAL),
}

# The search's steps, in order: (stage, what it checks).
SEARCH_STEPS = (("exact", "Exact copy"), ("film", "Same film"), ("mark", "Hidden mark"))


# ---------- recipients ----------


class RowStatus(Enum):
    READY = "Ready"
    QUEUED = "Queued"
    ENCODING = "Encoding"
    CHECKING = "Checking"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


@dataclass(frozen=True)
class RecipientRow:
    name: str
    status: RowStatus = RowStatus.READY
    progress: float = 0.0


def clean_name(name: str) -> str:
    return " ".join(name.split())


def _key(name: str) -> str:
    return clean_name(name).casefold()


def name_problem(name: str, others: list[str]) -> str | None:
    """Why `name` cannot join a list holding `others`, or None."""
    n = clean_name(name)
    if not n:
        return "A recipient needs a name."
    if _key(n) in {_key(o) for o in others}:
        return f"“{n}” is already in the list."
    return None


@dataclass(frozen=True)
class RosterChange:
    rows: tuple[RecipientRow, ...]
    refused: tuple[tuple[str, str], ...] = ()  # (name as given, why)

    @property
    def message(self) -> str:
        if not self.refused:
            return ""
        if len(self.refused) == 1:
            return self.refused[0][1]
        dup = sum(1 for _, why in self.refused if "already" in why)
        empty = len(self.refused) - dup
        parts = [f"{dup} already in the list" if dup else "", f"{empty} empty" if empty else ""]
        return f"Skipped {len(self.refused)} names: " + ", ".join(p for p in parts if p) + "."


def add_names(rows: tuple[RecipientRow, ...], names: list[str]) -> RosterChange:
    out, refused = list(rows), []
    for raw in names:
        why = name_problem(raw, [r.name for r in out])
        if why:
            refused.append((raw, why))
        else:
            out.append(RecipientRow(clean_name(raw)))
    return RosterChange(tuple(out), tuple(refused))


def rename(rows: tuple[RecipientRow, ...], index: int, name: str) -> RosterChange:
    others = [r.name for i, r in enumerate(rows) if i != index]
    why = name_problem(name, others)
    if why:
        return RosterChange(rows, ((name, why),))
    out = list(rows)
    out[index] = RecipientRow(clean_name(name))
    return RosterChange(tuple(out))


def remove(rows: tuple[RecipientRow, ...], indexes: set[int]) -> tuple[RecipientRow, ...]:
    return tuple(r for i, r in enumerate(rows) if i not in indexes)


HEADER_WORDS = {"name", "names", "recipient", "recipients", "full name", "الاسم", "الأسماء"}


def parse_names(text: str, csv_like: bool = False) -> list[str]:
    """Names from pasted text or a file: one per line; from a sheet, the first column."""
    text = text.lstrip("﻿")
    if csv_like:
        try:
            dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t") if text.strip() else csv.excel
        except csv.Error:  # one column (a "Name" sheet): no delimiter to find, one name per row
            dialect = csv.excel
        cells = [row[0] if row else "" for row in csv.reader(io.StringIO(text), dialect)]
    else:
        cells = [ln.split("\t")[0] for ln in text.splitlines()]
    names = [clean_name(c) for c in cells]
    names = [n for n in names if n]
    if names and names[0].casefold() in HEADER_WORDS:
        names = names[1:]
    return names


def rows_for_progress(rows: tuple[RecipientRow, ...], ev: Progressed) -> tuple[RecipientRow, ...]:
    """Each row's status during a render, from the encode batch the engine reports: rows
    before it are encoded, rows in it move with it, rows after it wait."""
    match ev:
        case Progressed(stage="verify" | "publish"):
            return tuple(replace(r, status=RowStatus.CHECKING, progress=1.0) for r in rows)
        case Progressed(stage="reference"):  # every copy is made by then
            return tuple(replace(r, status=RowStatus.DONE, progress=1.0) for r in rows)
        case Progressed(batch=Batch(first=first, stop=stop, done=done)):
            return tuple(
                replace(r, status=RowStatus.ENCODING, progress=1.0)
                if i < first
                else replace(r, status=RowStatus.ENCODING, progress=done)
                if i < stop
                else replace(r, status=RowStatus.QUEUED, progress=0.0)
                for i, r in enumerate(rows)
            )
    return tuple(replace(r, status=RowStatus.QUEUED, progress=0.0) for r in rows)


def rows_after(rows: tuple[RecipientRow, ...], phase: Phase) -> tuple[RecipientRow, ...]:
    status = {
        Phase.DONE: RowStatus.DONE,
        Phase.FAILED: RowStatus.FAILED,
        Phase.CANCELLED: RowStatus.CANCELLED,
    }.get(phase, RowStatus.READY)
    return tuple(replace(r, status=status, progress=1.0 if status is RowStatus.DONE else 0.0) for r in rows)


# ---------- validation at the form boundary ----------

JOB_RE = re.compile(r"[A-Za-z0-9_.-]+")


def suggest_job(source: Path, today: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "_", source.stem).strip("_")[:24] or "job"
    return f"{stem}_{today}"


KEYS_INSIDE_COPIES = (
    "The keys folder holds the secret key, so it can't be the copies folder or inside it. "
    "Choose a private folder somewhere else."
)


def pre_filter_problem(text: str, have) -> str | None:
    """What is wrong with a Pre-filter: a filter the bundled ffmpeg lacks (`have`: its filters; None
    when they can't be read, then that is not said), or one Underprint does not run."""
    from sela_mark.video import chain_filters, chain_problem

    if not text.strip():
        return None
    missing = [n for n in dict.fromkeys(chain_filters(text)) if have is not None and n not in have]
    if missing:
        names = ", ".join(f"“{n}”" for n in missing)
        return (
            f"Underprint's ffmpeg has no filter named {names}, so no copy could be made with this Pre-filter. "
            "Check the spelling, or clear the field."
        )
    if why := chain_problem(text.strip()):
        return f"This Pre-filter can't be used: {why}. Change it, or clear the field."
    return None


def folder_problem(copies: Path, keys: Path) -> str | None:
    c, k = copies.expanduser().resolve(), keys.expanduser().resolve()
    return KEYS_INSIDE_COPIES if k == c or k.is_relative_to(c) else None


def native_shortcut(portable: str, platform: str | None = None) -> str:
    """A Ctrl shortcut as this computer writes it: Ctrl+O on Windows, ⌘O on a Mac (as Qt writes
    it there). The one rule, for text made without Qt; widgets.shortcut uses it too."""
    if (platform or sys.platform) == "darwin" and portable.startswith("Ctrl+"):
        return "⌘" + portable.removeprefix("Ctrl+")
    return portable


def breaks_at_separators(text: str) -> str:
    """Text with a zero-width break after every path separator, so a long path wraps between its
    folders and never inside a name (Qt takes a path for one word)."""
    return text.replace("\\", "\\\u200b").replace("/", "/\u200b")


def job_problems(
    source_ready: bool, job: str, rows: tuple[RecipientRow, ...], copies: Path | None, keys: Path | None
) -> list[str]:
    out = []
    if not source_ready:
        out.append(
            f"Open the film first: drop it on the Film panel (1, top left) or press {native_shortcut('Ctrl+O')}."
        )
    if not rows:
        out.append("Add who gets a copy first: type a name in the list on the left (2).")
    if not job:
        out.append("Give the job a name.")
    elif not JOB_RE.fullmatch(job):
        out.append("The job name can use only letters, digits and _ . - (no spaces).")
    if copies is None or not str(copies).strip():
        out.append("Choose a copies folder.")
    if keys is None or not str(keys).strip():
        out.append("Choose a key folder (in More settings).")
    if copies and keys and str(copies).strip() and str(keys).strip():
        why = folder_problem(copies, keys)
        if why:
            out.append(why)
    return out


# ---------- time ----------


def timecode(frame: int, fps: Fraction) -> str:
    """HH:MM:SS:FF, non-drop, on the nearest whole frame rate."""
    base = max(1, round(float(fps)))
    frame = max(0, frame)
    ff = frame % base
    s = frame // base
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{ff:02d}"


# ---------- preferences and library ----------


def default_copies_dir(home: Path, platform: str = sys.platform) -> Path:
    return named_folder(home / ("Movies" if platform == "darwin" else "Videos"))


def named_folder(parent: Path, suffix: str = "") -> Path:
    """The folder in `parent` named after the app: the one made under its old name when that is
    there, so a person's copies and reports stay together."""
    old = parent / f"{OLD_NAME}{suffix}"
    return old if old.is_dir() else parent / f"{APP_NAME}{suffix}"


ENCODERS = ("x264", "nvenc", "videotoolbox")
ENCODER_NAME = {"x264": "x264, CPU", "nvenc": "NVIDIA NVENC", "videotoolbox": "Apple VideoToolbox"}
ENCODER_LABEL = {k: f"H.264 ({v})" for k, v in ENCODER_NAME.items()}
UI_SCALES = (100, 110, 125, 150)


@dataclass(frozen=True)
class Preferences:
    copies_dir: Path
    keys_dir: Path
    encoder: str = "x264"
    visible: bool = True
    header: str = ""
    footer: str = ""
    crf: int = 17
    parallel: int = 8
    ui_scale: int = 100
    check_updates: bool = True  # ask GitHub for a newer release on launch, at most once a day
    card: CardLook = CardLook()  # the visible card's look for new jobs
    main_colour: str = ""  # the panels' colour and the accent, as #rrggbb; "" is the one Underprint
    accent_colour: str = ""  # comes with (theme.palette). Read when the app opens.

    def to_raw(self) -> dict[str, object]:
        d = asdict(self)
        d["copies_dir"], d["keys_dir"] = str(self.copies_dir), str(self.keys_dir)
        d.update({f"card_{k}": v for k, v in d.pop("card").items()})
        return d

    @staticmethod
    def from_raw(raw: Mapping[str, object], defaults: Preferences) -> Preferences:
        """Parse stored values (strings, on some platforms) into a valid Preferences."""

        def text(k, d):
            v = raw.get(k)
            return str(v) if v not in (None, "") else d

        def num(k, d, lo, hi):
            try:
                return min(hi, max(lo, int(str(raw.get(k, d)))))
            except ValueError:
                return d

        def flag(k, d):
            v = raw.get(k, d)
            return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes")

        def real(k, d):
            try:
                v = float(str(raw.get(k, d)))
            except ValueError:
                return d
            return v if math.isfinite(v) else d

        def colour(k):
            v = str(raw.get(k) or "")
            return v.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else ""

        enc = text("encoder", defaults.encoder)
        scale = num("ui_scale", defaults.ui_scale, 100, 150)
        c = defaults.card
        p = Preferences(
            copies_dir=Path(text("copies_dir", str(defaults.copies_dir))),
            keys_dir=Path(text("keys_dir", str(defaults.keys_dir))),
            encoder=enc if enc in ENCODERS else defaults.encoder,
            visible=flag("visible", defaults.visible),
            header=text("header", defaults.header),
            footer=text("footer", defaults.footer),
            crf=num("crf", defaults.crf, 10, 30),
            parallel=num("parallel", defaults.parallel, 1, 16),
            ui_scale=scale if scale in UI_SCALES else defaults.ui_scale,
            check_updates=flag("check_updates", defaults.check_updates),
            card=CardLook(
                real("card_x", c.x),
                real("card_y", c.y),
                flag("card_both", c.both),
                round(real("card_size", c.size)),
                round(real("card_opacity", c.opacity)),
                flag("card_timed", c.timed),
                real("card_show_s", c.show_s),
                real("card_every_s", c.every_s),
                real("card_fade_s", c.fade_s),
            ).valid(),
            main_colour=colour("main_colour"),
            accent_colour=colour("accent_colour"),
        )
        if folder_problem(p.copies_dir, p.keys_dir):
            p = replace(p, keys_dir=defaults.keys_dir)
        return p


@dataclass(frozen=True)
class LibraryEntry:
    manifest: Path
    job: str
    created: str  # ISO date and time
    source: Path
    recipients: tuple[str, ...]
    copies_dir: Path | None  # unknown for a job added from its manifest alone
    original: Path | None = None  # relinked original, when the source moved

    @property
    def keys_dir(self) -> Path:
        return self.manifest.parent

    @property
    def original_path(self) -> Path:
        return self.original or self.source

    def checks_made(self) -> int:
        try:
            return checks_made(self.manifest)
        except OSError:
            return 0

    def to_raw(self) -> dict[str, object]:
        return dict(
            manifest=str(self.manifest),
            job=self.job,
            created=self.created,
            source=str(self.source),
            recipients=list(self.recipients),
            copies_dir=str(self.copies_dir) if self.copies_dir else None,
            original=str(self.original) if self.original else None,
        )

    @staticmethod
    def from_raw(d: Mapping[str, object]) -> LibraryEntry:
        return LibraryEntry(
            Path(str(d["manifest"])),
            str(d["job"]),
            str(d["created"]),
            Path(str(d["source"])),
            tuple(str(n) for n in d["recipients"]),
            Path(str(d["copies_dir"])) if d.get("copies_dir") else None,
            Path(str(d["original"])) if d.get("original") else None,
        )


@dataclass(frozen=True)
class Library:
    entries: tuple[LibraryEntry, ...] = ()

    def put(self, e: LibraryEntry) -> Library:
        """Add or replace (same manifest); newest first."""
        rest = tuple(x for x in self.entries if x.manifest != e.manifest)
        return Library((e,) + rest)

    def drop(self, manifest: Path) -> Library:
        return Library(tuple(x for x in self.entries if x.manifest != manifest))

    def find(self, manifest: Path) -> LibraryEntry | None:
        return next((x for x in self.entries if x.manifest == manifest), None)

    def dumps(self) -> str:
        return json.dumps(
            dict(version=1, jobs=[e.to_raw() for e in self.entries]), ensure_ascii=False, indent=2
        )

    @staticmethod
    def loads(text: str) -> Library:
        """Read a stored library; entries that cannot be read are skipped, never fatal."""
        try:
            raw = json.loads(text)
            jobs = raw.get("jobs", []) if isinstance(raw, dict) else []
        except ValueError:
            return Library()
        out = []
        for d in jobs:
            try:
                out.append(LibraryEntry.from_raw(d))
            except (KeyError, TypeError, ValueError):
                continue
        return Library(tuple(out))


def file_stamp(path: Path) -> tuple[int, int] | None:
    """A file's size and modified time: while they hold, it is the file that was probed."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


@dataclass(frozen=True)
class ClipFacts:
    path: Path
    width: int
    height: int
    fps: Fraction
    duration: float
    frames: int
    has_audio: bool
    audio_codec: str | None
    interlaced: bool
    size_bytes: int
    chain: str = field(default="", compare=False)
    sar: Fraction = Fraction(1)  # pixel shape: 64/45 makes 720 x 576 a 16:9 picture
    info: Info | None = field(default=None, compare=False)  # the file as probed, its odd size too
    stamp: tuple[int, int] | None = field(default=None, compare=False)  # its file_stamp before it was probed
    transfer: str = (
        ""  # the picture's transfer as ffprobe names it: smpte2084 (PQ) and arib-std-b67 (HLG) are HDR
    )
    sound_tracks: int = 0  # how many sound tracks the file has

    @property
    def aspect(self) -> float:
        """The picture's shape as displayed (width / height)."""
        return float(self.width * self.sar / self.height)
