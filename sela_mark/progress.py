"""Progress reports and cancellation shared by embed and detect, so a UI can drive them."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class Cancelled(Exception):
    """Raised inside embed or detect when the caller's cancel token is set."""


class CancelToken(Protocol):
    def is_set(self) -> bool: ...


@dataclass(frozen=True)
class Batch:
    """The recipients one encode covers, by their place in the names (first to stop - 1), and
    how much of their encode is done (0..1)."""

    first: int
    stop: int
    done: float


@dataclass(frozen=True)
class Progress:
    stage: str  # embed: prepare, encode, verify, publish. detect: hash, align, read, score
    done: float  # 0..1 over the whole operation
    message: str = ""
    batch: Batch | None = None  # embed's encode stage: the batch being encoded


Reporter = Callable[[Progress], None]


def check(cancel: CancelToken | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()


class Meter:
    """One job's progress: each stage's own 0..1 placed on the whole job by the stage's share
    of the time, never going back, reported about every 0.5% or 0.25 s. Every step also
    checks the cancel token."""

    STEP, EVERY = 0.005, 0.25

    def __init__(self, shares: dict[str, float], progress: Reporter | None, cancel: CancelToken | None):
        total, acc = sum(shares.values()), 0.0
        self._span = {}
        for stage, share in shares.items():
            self._span[stage] = (acc / total, share / total)
            acc += share
        self._last_stage = stage
        self._progress, self._cancel = progress, cancel
        self._done, self._sent, self._sent_at, self._stage, self._first = 0.0, -1.0, 0.0, None, None

    def at(self, stage: str, frac: float = 0.0, message: str = "", batch: Batch | None = None) -> None:
        check(self._cancel)
        if self._progress is None:
            return
        start, share = self._span[stage]
        self._done = max(self._done, start + share * min(max(frac, 0.0), 1.0))
        now = time.monotonic()
        first = batch.first if batch else None
        if (
            stage != self._stage
            or first != self._first
            or message
            or self._done - self._sent >= self.STEP
            or now - self._sent_at >= self.EVERY
        ):
            self._stage, self._first, self._sent, self._sent_at = stage, first, self._done, now
            self._progress(Progress(stage, self._done, message, batch))

    def note(self, stage: str, message: str) -> None:
        """Say `message` at where `stage` ends, even after a cancel: for what a stopped stage left."""
        if self._progress is not None:
            start, share = self._span[stage]
            self._done = max(self._done, start + share)
            self._stage, self._sent, self._sent_at = stage, self._done, time.monotonic()
            self._progress(Progress(stage, self._done, message))

    def counter(
        self, stage: str, total: float, lo: float = 0.0, hi: float = 1.0, batch: range | None = None
    ) -> Callable[[float], None]:
        """A tick(n) that moves `stage` from `lo` to `hi` as the ticks add up to `total`; with
        `batch`, each report also names those recipients and how far their encode is."""
        count = 0.0

        def tick(n: float = 1.0) -> None:
            nonlocal count
            count += n
            f = min(count / total, 1.0) if total > 0 else 1.0
            self.at(stage, lo + (hi - lo) * f, batch=Batch(batch.start, batch.stop, f) if batch else None)

        return tick

    def finish(self, message: str = "") -> None:
        """The job is done: report 1.0. Never cancels, since the work is already complete."""
        if self._progress is not None:
            self._done = 1.0
            self._progress(Progress(self._last_stage, 1.0, message))
