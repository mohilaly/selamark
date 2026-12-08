"""The engine's refusals and failures by name, so a caller can tell them apart without reading
the message. Each is also the built-in type it was raised as before (ValueError,
FileExistsError, ...), and its message is the one the command line prints."""
from __future__ import annotations

import errno
from pathlib import Path


class EngineError(Exception):
    """A failure the person running selamark can act on."""


class KeysInsideCopies(EngineError, ValueError):
    def __init__(self) -> None:
        super().__init__("the keys folder must not be the output folder or inside it")


class JobLocked(EngineError, FileExistsError):
    def __init__(self, job: str, lock: Path):
        self.job, self.lock = job, lock
        super().__init__(f"job {job} is running or crashed; if no run is going, delete {lock}")


class WouldOverwrite(EngineError, FileExistsError):
    def __init__(self, files: list[str]):
        self.files = files
        super().__init__(f"will not overwrite: {', '.join(files[:5])}")


class Unmarkable(EngineError, RuntimeError):
    """The picture leaves no room for the hidden mark (black, flat or almost white).
    `markable` and `seconds` are known when too few seconds can carry it."""

    def __init__(self, message: str, markable: int | None = None, seconds: int | None = None):
        self.markable, self.seconds = markable, seconds
        super().__init__(message)


class TextDoesNotFit(EngineError, ValueError):
    def __init__(self, text: str, size: tuple[int, int]):
        self.text, self.size = text, size
        super().__init__(f"'{text}' does not fit a {size[0]}x{size[1]} picture; shorten it")


class OriginalDiffers(EngineError, ValueError):
    def __init__(self) -> None:
        super().__init__("the original is not the file the copies were made from (use --force to try anyway)")


class NotAVideo(EngineError, ValueError):
    """ffprobe cannot read the file, or it has no video stream or frame rate."""

    def __init__(self, path: Path, why: str):
        self.path = path
        super().__init__(f"{path}: {why}")


class TooShort(EngineError, ValueError):
    def __init__(self, path: Path):
        self.path = path
        super().__init__(f"{path}: too few frames to line up")


class WrongDuration(EngineError, RuntimeError):
    def __init__(self) -> None:
        super().__init__("source is longer than its reported duration; re-mux it first")


class OtherScheme(EngineError, ValueError):
    def __init__(self, scheme: str, reads: str):
        self.scheme = scheme
        super().__init__(f"manifest uses scheme {scheme}; this build reads {reads}")


class BadJobName(EngineError, ValueError):
    def __init__(self) -> None:
        super().__init__("job name: letters, digits, _ . - only")


class EncoderFailed(EngineError, RuntimeError):
    def __init__(self, errors: list[str], encoder: str = ""):
        super().__init__("encoder failed: " + " | ".join(errors))
        self.encoder = encoder


class NoFfmpeg(EngineError, FileNotFoundError):
    pass


class FilterUnavailable(EngineError, ValueError):
    """A picture chain (the Pre-filter, or one a key file keeps) names filters the ffmpeg in use
    does not have."""

    def __init__(self, names: list[str]):
        self.names = list(names)
        super().__init__(f"the ffmpeg in use has no filter named {', '.join(self.names)}")


class DiskFull(EngineError, OSError):
    """The copies did not fit: the drive holding `folder` ran out of space (`free` bytes left)."""

    def __init__(self, folder: Path, free: int):
        self.folder, self.free = folder, free
        super().__init__(errno.ENOSPC, f"the drive holding {folder} is full: {free / 1e6:,.0f} MB free")

    def __str__(self) -> str:
        return self.strerror


class SourceChanged(EngineError, RuntimeError):
    """The source file was replaced or written to while its copies were made: the manifest
    could not say which film they came from, so nothing is published."""

    def __init__(self, path: Path):
        self.path = path
        super().__init__(f"{path} changed while its copies were made; nothing was published")


class SuspectChanged(EngineError, RuntimeError):
    """The file being traced was replaced or written to while it was read: an answer would be recorded
    against the SHA-256 of a file that is no longer the one read, so none is given."""

    def __init__(self, path: Path):
        self.path = Path(path)
        super().__init__(f"{path} changed while it was traced; no answer was recorded")


class UnreadableVideo(EngineError, RuntimeError):
    """ffmpeg stopped while decoding `path` (a damaged or cut-short file, or a chain it cannot run)."""

    def __init__(self, path: Path, why: str):
        self.path = Path(path)
        super().__init__(f"ffmpeg failed reading {path}: {why}")


class DamagedKeyFile(EngineError, ValueError):
    """A key file (manifest) that is not what selamark wrote: not JSON, or a field a search or a
    read relies on is missing or of the wrong kind."""

    def __init__(self, what: str, path: Path | None = None):
        self.what, self.path = what, Path(path) if path is not None else None
        super().__init__(f"The key file is damaged: {what}")


class ReferenceDamaged(EngineError, ValueError):
    """A job's saved reference does not open as that job's: changed, cut short or reordered since it was
    saved, not a reference at all, or another job's (its key does not open it). It is never read: a
    trace treats the job as having no reference."""

    def __init__(self, why: str, path: Path | None = None):
        self.why, self.path = why, Path(path) if path is not None else None
        super().__init__(f"the job's saved reference can't be used: {why}")


class ReferenceNotMade(EngineError, RuntimeError):
    """A job's reference was not made, and nothing of it was left: the film changed while it was
    read (the reference would not be of the film the copies came from), or another window is making
    this job's reference now. `why` says which, as the end of a sentence."""

    def __init__(self, why: str):
        self.why = why
        super().__init__(f"the reference was not made: {why}")


class ReferenceFailed(EngineError, RuntimeError):
    """ffmpeg could not make a job's saved reference; its own words say why."""

    def __init__(self, said: str):
        self.said = said
        super().__init__(f"the small reference of the film could not be made: {said}")
