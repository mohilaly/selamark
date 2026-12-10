"""The engine in the app's own shapes: clip facts, the check record, verdict texts, and the
translation of engine errors into a sentence that says what to do.

The pages and the search also call the engine directly. Every `sela_mark` name the app may use is
listed in the Engine contract of `docs/APP-PLAN.md`; `tests/test_engine_api.py` holds the app to it.
"""

from __future__ import annotations

import errno
import os
from datetime import datetime
from pathlib import Path

from sela_mark import __version__
from sela_mark.detect import Result
from sela_mark.detect import recipient_code as engine_recipient_code
from sela_mark.embed import Manifest, Settings, output_names
from sela_mark.errors import (
    BadJobName,
    DamagedKeyFile,
    DiskFull,
    EncoderFailed,
    EngineError,
    FilterUnavailable,
    JobLocked,
    KeysInsideCopies,
    NoFfmpeg,
    NotAVideo,
    OriginalDiffers,
    OtherScheme,
    ReferenceDamaged,
    ReferenceFailed,
    ReferenceNotMade,
    SourceChanged,
    TextDoesNotFit,
    TooShort,
    Unmarkable,
    UnreadableVideo,
    UnsafeChain,
    WouldOverwrite,
    WrongDuration,
)
from sela_mark.video import probe, source_chain

from .model import (
    KEYS_INSIDE_COPIES,
    ClipFacts,
    LibraryEntry,
    MarkJob,
    Problem,
    ProblemKind,
    ScoreRow,
    TraceOutcome,
    Verdict,
    file_stamp,
    size_text,
)

ENGINE_VERSION = __version__  # the version the window and the report name


def clip_facts(path: Path) -> ClipFacts:
    stamp = file_stamp(path)  # before the probe: a file changed while it is probed is probed again
    info = probe(path)
    frames = round(info.duration * float(info.fps))
    return ClipFacts(
        Path(path),
        info.width // 2 * 2,
        info.height // 2 * 2,
        info.fps,
        info.duration,
        frames,
        info.has_audio,
        info.audio_codec,
        info.interlaced,
        Path(path).stat().st_size,
        source_chain(info),
        info.sar,
        info,
        stamp,
        info.color.get("color_transfer", ""),
        info.sound_tracks,
    )


def settings_for(job: MarkJob) -> Settings:
    return Settings(
        seg_seconds=job.seg_seconds,
        tiles_x=job.tiles,
        tiles_y=job.tiles,
        alpha=job.alpha,
        pre_filter=job.pre_filter or None,
        header=job.header or None,
        footer=job.footer or None,
        encoder=job.encoder,
        crf=job.crf,
        parallel=job.parallel,
        save_reference=job.save_reference,
        audio=job.audio,
        **job.card.settings(),
    )


def expected_outputs(job: MarkJob) -> list[Path]:
    """Every file a render of `job` publishes: the copies and the manifest."""
    return [job.copies_dir / f for _, f in output_names(job.job, list(job.names))] + [
        job.keys_dir / f"{job.job}.manifest.json"
    ]


def entry_from_manifest(manifest: Path, copies_dir: Path | None) -> LibraryEntry:
    """A library entry for a manifest made by the app or the command line."""
    m = Manifest.load(manifest)
    created = datetime.fromtimestamp(manifest.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    return LibraryEntry(
        manifest.resolve(),
        m.job,
        created,
        Path(m.source),
        tuple(r.name for r in m.recipients),
        copies_dir.resolve() if copies_dir else None,
    )


def sound_words(manifest: Path) -> str:
    """Whether a job's sound was marked, for the Jobs page."""
    try:
        a = Manifest.load(manifest).sound
    except (EngineError, OSError, ValueError):
        return "unknown"
    if a is None:
        return "Not marked: copied as it was"
    return (
        f"Marked too: a second hidden mark in the first sound track (AAC {a.get('bitrate') or 're-encoded'})"
    )


def manifest_original(manifest: Path) -> Path:
    return Path(Manifest.load(manifest).source)


def manifest_picture(manifest: Path) -> tuple[tuple[int, int], str | None]:
    """The original's picture size as the copies were made, and the pre-filter applied to it."""
    m = Manifest.load(manifest)
    return (m.width, m.height), m.settings.get("pre_filter")


def recipient_code(manifest: Path, recipient_id: str):
    """The hidden code one recipient's copy carries (segments by tiles, +1 and -1), or None when
    the job has no such recipient or its key file cannot be read."""
    try:
        return engine_recipient_code(manifest, recipient_id)
    except (EngineError, OSError, ValueError):
        return None


# ---------- trace results ----------


def trace_outcome(
    res: Result, record: dict, checks: int, earlier: tuple = (), earlier_unread: bool = False
) -> TraceOutcome:
    rows = tuple(
        ScoreRow(r["id"], r["name"], exact=True, accused=True)
        if r.get("exact")
        else ScoreRow(
            r["id"],
            r["name"],
            float(r["z"]),
            float(r["bit_agreement"]),
            float(r["log10_false_alarm_bound"]),
            bool(r["accused"]),
        )
        for r in res.rows
    )
    return TraceOutcome(
        Verdict(res.verdict),
        tuple(res.accused),
        rows,
        float(res.presence),
        int(res.usable_bits),
        int(res.total_bits),
        int(res.mapped_frames),
        float(res.speed),
        float(res.epsilon),
        int(res.tests),
        record,
        checks,
        res.evidence,
        tuple(earlier),
        earlier_unread,
        bool(getattr(res, "used_reference", False)),
        str(res.sound),
        int(res.sound_bits),
        int(res.sound_bits_total),
        float(res.sound_presence),
    )


def epsilon_words(eps: float) -> str:
    n = round(1 / eps)
    for size, word in ((10**9, "billion"), (10**6, "million"), (10**3, "thousand")):
        if n >= size and n % size == 0:
            k = n // size
            return f"1 in {k:,} {word}" if k > 1 else f"1 in a {word}"
    return f"1 in {n:,}"


# ---------- errors: what happened, and what to do ----------


def explain(exc: BaseException, *, original: Path | None = None) -> Problem:
    detail = f"{type(exc).__name__}: {exc}"
    match exc:
        case KeysInsideCopies():
            return Problem(ProblemKind.KEYS_FOLDER, KEYS_INSIDE_COPIES, detail)
        case JobLocked(job=job, lock=lock):
            return Problem(
                ProblemKind.LOCKED,
                f"Job “{job}” is locked: a render of it is running, or one stopped without "
                "cleaning up. If nothing is rendering it, delete the lock file and try again.",
                detail,
                lock,
            )
        case WouldOverwrite(files=files):
            return Problem(
                ProblemKind.EXISTS,
                f"This job already has copies or a key here ({', '.join(files[:5])}). "
                "Give the job a new name, or choose other folders.",
                detail,
            )
        case Unmarkable(markable=int() as have, seconds=total):
            return Problem(
                ProblemKind.UNMARKABLE,
                "This source is too dark or flat to carry the hidden mark: only "
                f"{have} of {total} seconds can hold it. Use a source with more picture in it.",
                detail,
            )
        case Unmarkable():
            return Problem(
                ProblemKind.UNMARKABLE,
                "This source is too dark or flat to carry the hidden mark: two "
                "copies came out identical. Use a source with more picture in it.",
                detail,
            )
        case TextDoesNotFit(text=text, size=(w, h)):
            return Problem(
                ProblemKind.NAME_TOO_LONG,
                f"“{text}” is too long to fit a {w}x{h} picture. "
                "Shorten it, or make the card smaller, or move the name away from the edge.",
                detail,
                text=text,
            )
        case OriginalDiffers():
            return Problem(
                ProblemKind.WRONG_ORIGINAL,
                "This original is not the file the copies were made from. "
                "Relink the right original, or tick “Use originals that differ” under Advanced.",
                detail,
            )
        case NotAVideo():
            return Problem(
                ProblemKind.NOT_VIDEO, "This file can't be read as a video. Choose another file.", detail
            )
        case TooShort():
            return Problem(
                ProblemKind.INPUT,
                "The suspect file is too short to trace: it needs at least a few seconds of video.",
                detail,
            )
        case WrongDuration():
            return Problem(
                ProblemKind.INPUT,
                "This source reports the wrong length. Re-save it (re-mux) in your editor and try again.",
                detail,
            )
        case OtherScheme():
            return Problem(
                ProblemKind.INPUT,
                "This job was made by another version of SELAMARK, so this version can't read its key.",
                detail,
            )
        case BadJobName():
            return Problem(
                ProblemKind.INPUT, "The job name can use only letters, digits and _ . - (no spaces).", detail
            )
        case DiskFull(folder=folder, free=free):
            return Problem(
                ProblemKind.INPUT,
                f"The drive holding {folder} is full ({size_text(free)} free), so the "
                "copies did not fit. Free up space there, or choose another copies folder, then render "
                "again.",
                detail,
                folder,
            )
        case OSError(errno=errno.ENOSPC, filename=name):
            where = f"The drive holding {Path(name).parent}" if name else "A drive SELAMARK writes to"
            return Problem(
                ProblemKind.INPUT,
                f"{where} is full. Free up space there, or choose another folder, then try again.",
                detail,
                Path(name).parent if name else None,
            )
        case EncoderFailed(encoder="nvenc"):
            return Problem(
                ProblemKind.GENERAL,
                "The NVIDIA NVENC encoder stopped. It needs NVIDIA driver 610.0 or "
                "later: update the graphics driver, or try the x264 encoder in Output, then render again.",
                detail,
            )
        case EncoderFailed():
            return Problem(
                ProblemKind.GENERAL,
                "The video encoder stopped. Try the x264 encoder in Output, then render again.",
                detail,
            )
        case SourceChanged(path=path):
            return Problem(
                ProblemKind.INPUT,
                f"The source {path.name} changed while its copies were being made, so "
                "none were kept. Leave the source as it is while rendering, then render again.",
                detail,
                path,
            )
        case NoFfmpeg():
            return Problem(
                ProblemKind.GENERAL,
                "SELAMARK can't find its ffmpeg. Reinstall SELAMARK, or set "
                "SELAMARK_FFMPEG_DIR to a folder holding ffmpeg and ffprobe.",
                detail,
            )
        case FilterUnavailable(names=names):
            which = ", ".join(f"“{n}”" for n in names)
            return Problem(
                ProblemKind.INPUT,
                f"The picture filters of this job use {which}, which SELAMARK's ffmpeg "
                "does not have. For a new job, change or clear the Pre-filter; a job made with another "
                "ffmpeg is traced with an ffmpeg that has it (SELAMARK_FFMPEG_DIR).",
                detail,
            )
        case UnsafeChain(why=why):
            return Problem(
                ProblemKind.INPUT,
                f"The picture filters of this job can't be used: {why}. For a new job, change or clear "
                "the Pre-filter.",
                detail,
            )
        case UnreadableVideo(path=path):
            return Problem(
                ProblemKind.INPUT,
                f"SELAMARK could not read {path.name} to its end: the file may be "
                "damaged or cut short. Try another copy of the file.",
                detail,
                path,
            )
        case ReferenceDamaged(why=why, path=path):
            return Problem(
                ProblemKind.INPUT,
                f"This job's saved reference can't be used: {why}. It was not read. Relink "
                "the original film to trace against this job, then use Make Reference on the Jobs page.",
                detail,
                path,
            )
        case ReferenceNotMade(why=why):
            return Problem(
                ProblemKind.GENERAL, f"The reference was not made: {why}. The job's key is as it was.", detail
            )
        case ReferenceFailed(said=said):
            return Problem(
                ProblemKind.GENERAL,
                f"The small reference of the film could not be made: ffmpeg stopped ({said[:120]}).",
                detail,
            )
        case DamagedKeyFile(what=what, path=path):
            return Problem(
                ProblemKind.INPUT,
                f"This job's key file is damaged: {what} Put back the copy from your "
                "backup of the keys folder, then trace again.",
                detail,
                path,
            )
        case FileNotFoundError(filename=name):
            missing = Path(name) if name else None
            if missing is not None and missing == original:
                return Problem(
                    ProblemKind.MISSING_ORIGINAL,
                    f"The original video is not at {missing}. Relink it to trace against this job.",
                    detail,
                    missing,
                )
            return Problem(
                ProblemKind.MISSING_FILE,
                f"A file is missing: {missing or exc}. Check it was not moved or renamed.",
                detail,
                missing,
            )
        case PermissionError(filename=name):
            return Problem(
                ProblemKind.INPUT,
                f"SELAMARK can't write to {name or 'that folder'}. Choose a folder you can write to.",
                detail,
                Path(name) if name else None,
            )
    text = str(exc).strip()
    first = text.splitlines()[0] if text else type(exc).__name__
    return Problem(ProblemKind.GENERAL, f"Something went wrong: {first[:160]}", detail)


def check_original(manifest: Path, original: Path | None, reference_trouble: str = "") -> Problem | None:
    """Before a trace: is the original where we will look for it? `reference_trouble`: why the job's
    saved reference could not stand in for it, said too."""
    path = original or manifest_original(manifest)
    if not path.exists():
        return Problem(
            ProblemKind.MISSING_ORIGINAL,
            f"The original video is not at {path}"
            + (f", and {reference_trouble}" if reference_trouble else "")
            + ". Relink it to trace against this job.",
            "",
            path,
        )
    return None


def reference_words(e: BaseException) -> str:
    """Why a job's saved reference could not stand in for its original, as part of a sentence."""
    if isinstance(e, ReferenceDamaged):
        return f"its saved reference can't be used ({e.why}), so it was not read"
    if isinstance(e, FileNotFoundError):
        return "its saved reference is not beside its key file"
    return f"its saved reference could not be opened ({type(e).__name__}: {str(e)[:100]})"


def reveal_target(path: Path) -> Path:
    return path if path.exists() else next((p for p in path.parents if p.exists()), Path(os.sep))
