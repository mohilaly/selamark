"""Find whose copy a file is, across every job this computer knows, fastest test first.

1. Exact copy: the file's SHA-256 against every issued copy's in every manifest, and each job's
   source. The suspect is read whole every search; an original's hash is kept by path, size and
   modified time, and trusted only while a sample of its content still matches; before a mark is
   read against an original, the original is read whole once in the search. A file that is a
   job's source is a fact about that job: the other jobs are still searched (it may be another
   job's copy), and it answers only when no mark is found in them.
2. Same film: the file's activity over a few stretches, lined up with each job's film (its
   activity track, kept once made) and then checked as pictures. Jobs of other films are left out.
3. Hidden mark: detect against each job left, the one the file name points to first. The error
   chance is split over every job planned for reading (Bonferroni), so the chance of naming anyone
   who did not leak stays within it however many jobs are read; the search stops at the first job
   whose mark names someone (a mark that names nobody is kept, and the next job is read). Each read
   is recorded in that job's checks log.

The file name only orders the search; it is never evidence. Steps 1 and 2 never look at a key or
a codeword, so choosing which jobs to read cannot bias a verdict.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from sela_mark import film
from sela_mark.checks import checks_log, checks_of, record_check
from sela_mark.detect import activity_track, detect, exact_result
from sela_mark.embed import Manifest, sha256
from sela_mark.errors import EngineError, FilterUnavailable, OriginalDiffers, ReferenceDamaged, TooShort
from sela_mark.progress import Cancelled, CancelToken, Meter, Progress, Reporter
from sela_mark.reference import opened
from sela_mark.video import check_filters, probe, source_chain

from . import engine
from .model import (
    ORIGINAL_GAPS,
    Answer,
    ByHash,
    Film,
    Library,
    LibraryEntry,
    Problem,
    ProblemKind,
    SearchOutcome,
    SearchRequest,
    Tried,
    Verdict,
    not_read,
    original_gap,
    size_text,
    unchecked,
)
from .s3 import BucketError

SHARES = {"exact": 12, "film": 18, "mark": 70}  # rough share of a search's time per step


# ---------- what the search keeps between runs ----------


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{os.urandom(3).hex()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


SAMPLE = 4 << 20  # bytes read at the start, middle and end of a file to check a kept hash
TRACKS = "tracks-v2"  # v2: kept only after the original's hash was checked; older ones never used


def sample_sha256(path: Path) -> str:
    """SHA-256 of a file's size and its first, middle and last SAMPLE bytes: cheap enough to read
    every search, and changed by any other file put in its place."""
    size = Path(path).stat().st_size
    h = hashlib.sha256(str(size).encode("ascii"))
    with open(path, "rb") as f:
        for at in (0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)):
            f.seek(at)
            h.update(f.read(SAMPLE))
    return h.hexdigest()


class DiskMemo:
    """Hashes by file (path, size, modified time) and activity tracks by content (SHA-256 and the
    chain the film was read through), one small file each, so engine processes share the folder
    without a lock. Gives detect exactly what `sha256` and `activity_track` give.

    A file another file replaced in place can keep its size and time, so a kept hash is used only
    while a sample of the file's content (its size and three stretches) is still the one recorded
    with it; otherwise the file is read whole again. The suspect's own digest is read from its
    bytes once per search and pinned here for that search."""

    def __init__(self, root: Path, log: Callable[[str], None] = lambda s: None):
        self.root, self._log = root, log
        self._pinned: dict[Path, str] = {}
        self._checked: dict[Path, str] = {}  # kept hashes whose sample matched in this search
        self.alignments: dict = {}  # detect's time maps and frame registrations, shared by
        self.registrations: dict = {}  # the jobs of one film in this search

    def trust(self, path: Path, h: str) -> None:
        """`h` is the digest of `path` for this search, proven another way (an opened saved reference is
        checked as it is decrypted), and kept nowhere on disk."""
        self._pinned[Path(path).resolve()] = h

    def pin(self, path: Path, h: str) -> None:
        """This search read `path` itself: its digest is `h`, whatever was kept."""
        self._pinned[Path(path).resolve()] = h
        self.put_sha256(path, h)

    def _hash_path(self, path: Path) -> Path:
        st = path.stat()
        key = f"{Path(path).resolve()}|{st.st_size}|{st.st_mtime_ns}"
        return self.root / "hashes" / hashlib.sha1(key.encode("utf-8")).hexdigest()

    def known_sha256(self, path: Path) -> str | None:
        """The kept hash of this very file, or None: none kept, kept before samples were (an
        older build), or the content is no longer what was hashed."""
        try:
            key = self._hash_path(path)
            if key in self._checked:
                return self._checked[key]
            full, sample = self._hash_path(path).read_text(encoding="ascii").split()
            if sample != sample_sha256(path):
                return None
        except (OSError, ValueError):
            return None
        self._checked[key] = full
        return full

    def whole_sha256(self, path: Path, tick: Callable[[float], None] | None = None) -> str:
        """The file's SHA-256 read from all of its bytes, once in this search (then pinned): a
        sample cannot see a change between its stretches, so a mark is never read against a kept
        hash alone."""
        h = self._pinned.get(Path(path).resolve())
        if h is None:
            h = sha256(path, tick)
            self.pin(path, h)
        return h

    def sha256(self, path: Path, tick: Callable[[float], None] | None = None) -> str:
        known = self._pinned.get(Path(path).resolve()) or self.known_sha256(path)
        if known:
            return known
        h = sha256(path, tick)
        self.put_sha256(path, h)
        return h

    def put_sha256(self, path: Path, h: str) -> None:
        """Keep `h` as the hash of the file now at `path`, with a sample of its content."""
        try:
            entry, data = self._hash_path(path), f"{h} {sample_sha256(path)}".encode("ascii")
        except OSError:
            return  # the file is not there to sample: nothing is kept, and its reader says why
        self._keep(entry, data)

    def _keep(self, path: Path, data: bytes) -> None:
        """Write a cache file. The cache only saves time: a write that fails (a full drive, a file
        where the folder should be) is said in the log and the search goes on without it."""
        try:
            _write(path, data)
        except OSError as e:
            self._log(f"Could not keep {path.name} in the search's cache at {self.root}: {e}")

    def _track_path(self, sha: str, chain: str) -> Path:
        return self.root / TRACKS / f"{sha[:32]}_{hashlib.sha1(chain.encode('utf-8')).hexdigest()[:12]}.npy"

    def known_track(self, sha: str, chain: str) -> np.ndarray | None:
        try:
            with open(self._track_path(sha, chain), "rb") as f:
                return np.load(f, allow_pickle=False)
        except (OSError, ValueError):
            return None

    def put_track(self, sha: str, chain: str, track: np.ndarray) -> None:
        import io

        buf = io.BytesIO()
        np.save(buf, track, allow_pickle=False)
        self._keep(self._track_path(sha, chain), buf.getvalue())

    def track(self, path: Path, chain: str, tick: Callable[[float], None]) -> np.ndarray:
        sha = self.sha256(path)
        t = self.known_track(sha, chain)
        if t is None:
            t = activity_track(path, chain, tick)
            self.put_track(sha, chain, t)
        return t


TRACK_THREADS = 2  # the render-time track's decoder: beside the render, not racing it


class SourceTrack:
    """A new job's film track, made while its copies render (a second decode on its own thread,
    capped at TRACK_THREADS so it does not race the render), so the job's first search need not
    read the whole film again. If it fails or is stopped, the search makes it later."""

    def __init__(self, source: Path, pre_filter: str | None, cancel: CancelToken | None):
        self.source, self.chain, self.track, self._stop = Path(source), "", None, False

        def tick(_n: float) -> None:
            if self._stop or (cancel is not None and cancel.is_set()):
                raise Cancelled()

        self._thread = threading.Thread(
            target=self._make, args=(pre_filter, tick), daemon=True, name="selamark-film"
        )
        self._thread.start()

    def _make(self, pre_filter: str | None, tick) -> None:
        try:
            self.chain = source_chain(probe(self.source), pre_filter)
            self.track = activity_track(self.source, self.chain, tick, threads=TRACK_THREADS)
        except Exception:
            self.track = None

    def stop(self) -> None:
        self._stop = True
        self._thread.join()

    def keep(self, manifest: Path, cache_dir: Path) -> None:
        """Once the copies are made: keep the track, and the source's hash embed computed. A
        failure here costs the first search some time, never the render."""
        self._thread.join()
        try:
            m = Manifest.load(manifest)
            memo = DiskMemo(cache_dir)
            memo.put_sha256(self.source, m.source_sha256)
            if self.track is not None and m.chain == self.chain:
                memo.put_track(m.source_sha256, m.chain, self.track)
        except (OSError, ValueError):
            pass


# ---------- the jobs ----------


@dataclass(frozen=True)
class Job:
    """A job the search may read: its manifest, and its original if it was relinked."""

    manifest: Path
    original: Path | None = None


def known_jobs(library: Library, keys_dir: Path | None) -> tuple[Job, ...]:
    """Every job this computer knows: the library's (found or not: a key file on an unplugged drive
    is still a job, which the search lists as not checked), then manifests in the keys folder that
    are not in it (made with the command line, or before the library), newest first."""
    jobs = [Job(e.manifest, e.original) for e in library.entries]
    seen = {j.manifest.resolve() for j in jobs}
    try:
        found = sorted(Path(keys_dir).glob("*.manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except (OSError, TypeError):
        found = []
    jobs += [Job(p.resolve()) for p in found if p.resolve() not in seen]
    return tuple(jobs)


def relink_plan(
    library: Library, jobs: tuple[Job, ...], tried: tuple[Tried, ...], manifest: Path, path: Path
) -> tuple[LibraryEntry, ...]:
    """The library entries to keep after pointing `manifest`'s job at the film `path`: that job, and
    every other job made from the same film (the same source SHA-256 in its key file, wherever its
    source was) whose original the last search could not use (missing, not the same file, or
    unreadable) or is not there. A job known only from the keys folder joins the library, so its
    new original is kept. A wrong pick and then the right one leaves them all on the right one."""

    def source_sha(m: Path) -> str | None:
        try:
            return Manifest.load(m).source_sha256
        except Exception:
            return None

    def entry(m: Path) -> LibraryEntry | None:
        try:
            return (
                library.find(m)
                or next((e for e in library.entries if e.manifest.resolve() == m.resolve()), None)
                or engine.entry_from_manifest(m, None)
            )
        except Exception:
            return None

    film_sha = source_sha(manifest)
    gaps = {t.manifest.resolve() for t in tried if original_gap(t)}
    target = Path(manifest).resolve()
    out = []
    for m in dict.fromkeys([Path(manifest)] + [j.manifest for j in jobs]):
        e = entry(m)
        if e is None:
            continue
        if m.resolve() != target:
            if film_sha is None or source_sha(m) != film_sha:
                continue
            if m.resolve() not in gaps and e.original_path.exists():
                continue
        out.append(replace(e, original=None if path.resolve() == e.source else path.resolve()))
    return tuple(out)


def named_in(file_name: str, job: str) -> bool:
    """Whether a file name reads like one of this job's copies (`<job>_r001_...`)."""
    return re.match(rf"{re.escape(job)}_r\d{{3,}}(?:[_.]|$)", file_name) is not None


@dataclass
class _Loaded:
    job: Job
    m: Manifest
    original: Path
    ref: Path | None = None  # its saved reference, opened for this search
    ref_trouble: str = ""  # why its saved reference could not stand in for the original
    wrong_original: Problem | None = None  # why the file where its original was cannot be read as its film

    @property
    def by_reference(self) -> bool:
        """Its original is not found, or the file in its place is not the job's film, and it has a saved
        reference, not yet found unusable: its film is that."""
        return (
            self.m.reference is not None
            and not self.ref_trouble
            and (self.wrong_original is not None or not self.original.exists())
        )

    @property
    def film_sha(self) -> str:
        """The SHA-256 of the film this job is compared with: its original's, or its reference's content."""
        return self.m.reference["plain_sha256"] if self.by_reference else self.m.source_sha256

    @property
    def chain(self) -> str | None:
        if self.by_reference:
            return self.m.reference["chain"]
        if self.m.chain:
            return self.m.chain
        try:
            return source_chain(probe(self.original), self.m.settings.get("pre_filter"))
        except Exception:
            return None


class _References:
    """The saved references a search opens, each once, all removed when the search ends (`opened`)."""

    def __init__(
        self,
        stack: contextlib.ExitStack,
        memo: DiskMemo,
        fetch: Callable[..., None] | None = None,
        cancel: CancelToken | None = None,
    ):
        self._stack, self._memo, self._fetch, self._cancel = stack, memo, fetch, cancel
        self.say: Callable[[str], None] = lambda text: None  # the search's own line, once it has one

    def online(self, j: _Loaded) -> bool:
        """Whether reading this job's film means downloading its reference first."""
        if self._fetch is None or not j.by_reference or j.ref is not None:
            return False
        try:  # one of another size is from before the job's reference was made anew
            return self._file(j).stat().st_size != j.m.reference["size"]
        except OSError:
            return True

    @staticmethod
    def _file(j: _Loaded) -> Path:
        return j.job.manifest.parent / j.m.reference["file"]

    def _bring(self, j: _Loaded) -> None:
        size, got = j.m.reference["size"], [0]

        def tick(n: int) -> None:
            got[0] += n
            self.say(f"Downloading the reference of {j.m.job}: {size_text(got[0])} of {size_text(size)}")

        tick(0)
        self._fetch(j.job.manifest, tick, self._cancel)

    def _open(self, j: _Loaded) -> Path:
        try:
            return self._stack.enter_context(opened(j.job.manifest))
        except ReferenceDamaged:
            if self._fetch is None:
                raise
            self._bring(j)  # damaged here, or from before the job's reference was made anew
            return self._stack.enter_context(opened(j.job.manifest))

    def film(self, j: _Loaded) -> Path | None:
        """The file to read as this job's film: its original, or its saved reference opened now (None
        when neither can be: `j.ref_trouble` then says why)."""
        if not j.by_reference:
            return j.original if j.original.exists() else None
        if j.ref is None:
            try:
                if self.online(j):
                    self._bring(j)
                j.ref = self._open(j)
            except BucketError as e:
                j.ref_trouble = (
                    f"its saved reference is online and could not be downloaded. {e.words}".rstrip(".")
                )
                return None
            except FAILURES as e:
                j.ref_trouble = engine.reference_words(e)
                return None
            self._memo.trust(j.ref, j.m.reference["plain_sha256"])  # proven as it was decrypted
        return j.ref


# ---------- progress ----------


class _Steps:
    """The search's progress: each step's share of the time, and one line saying what is happening
    now, carried on every report so the window always shows it."""

    def __init__(self, progress: Reporter | None, cancel: CancelToken | None):
        self.stage, self.text = "exact", ""
        self._out = progress
        self.meter = Meter(SHARES, self._emit, cancel)

    def _emit(self, p: Progress) -> None:
        if self._out:
            self._out(Progress(p.stage, p.done, p.message or self.text))

    def now(self, text: str) -> None:
        """What is happening, with the step and how far it is left as they are."""
        self.say(self.stage, text)

    def say(self, stage: str, text: str, frac: float = 0.0) -> None:
        self.stage, self.text = stage, text
        self.meter.at(stage, frac, text)


# ---------- the search ----------


def search(
    req: SearchRequest,
    progress: Reporter | None = None,
    cancel: CancelToken | None = None,
    log: Callable[[str], None] = lambda s: None,
) -> SearchOutcome:
    """A job whose original film is not found is compared and read against its saved reference, if it
    has one that opens as its own; each reference opened is removed when the search ends, however it
    ends."""
    memo = DiskMemo(req.cache_dir, log)
    with contextlib.ExitStack() as stack:
        return _search(req, progress, cancel, log, memo, _References(stack, memo, req.fetch, cancel))


def _search(
    req: SearchRequest,
    progress: Reporter | None,
    cancel: CancelToken | None,
    log: Callable[[str], None],
    memo: DiskMemo,
    refs: _References,
) -> SearchOutcome:
    steps = _Steps(progress, cancel)
    refs.say = steps.now
    suspect = Path(req.suspect)
    info = probe(suspect)  # not a video: stop before reading it whole

    loaded, unread = [], []
    for job in req.jobs:
        try:  # every field checked as it loads: a damaged key file is this job's problem only
            m = Manifest.load(job.manifest)
            loaded.append(_Loaded(job, m, Path(job.original or m.source)))
        except Exception as e:
            unread.append(
                Tried(
                    job.manifest,
                    job.manifest.name.replace(".manifest.json", ""),
                    problem=_key_problem(job.manifest, e),
                )
            )

    # 1. exact copy
    size = suspect.stat().st_size
    steps.say("exact", f"Looking for an exact copy: reading the file ({size_text(size)})")
    h = sha256(suspect, steps.meter.counter("exact", size))  # its bytes now: never a kept hash
    memo.pin(suspect, h)
    if not loaded:
        steps.meter.finish()
        return SearchOutcome(decide(tuple(unread))[0], tuple(unread), 0, req.epsilon, suspect_sha256=h)
    first = Path(req.first).resolve() if req.first else None
    loaded.sort(key=lambda j: (j.job.manifest.resolve() != first, not named_in(suspect.name, j.m.job)))
    exact = _exact(loaded, h, req, suspect)  # every job's issued copies, whichever job comes first
    if exact is not None:
        steps.meter.finish()
        return replace(exact, tried=exact.tried + tuple(unread), suspect_sha256=h)
    log("No issued copy has this file's SHA-256.")
    # The untouched source of a job: a fact about that job, which is not searched. It may still be
    # another job's copy (re-encoded, then used as a source), so the others are.
    sources = tuple(
        Tried(j.job.manifest, j.m.job, by_hash=ByHash.SOURCE) for j in loaded if j.m.source_sha256 == h
    )
    if sources:
        log(
            f"This file is the source of {', '.join(t.job for t in sources)}; the other jobs are still searched."
        )
    loaded = [j for j in loaded if j.m.source_sha256 != h]

    # 2. same film
    tried = _films(loaded, suspect, info.duration, memo, steps, refs, req.force) if loaded else {}
    log("Film: " + "; ".join(f"{j.m.job}: {tried[id(j)].film.value}" for j in loaded))

    # 3. hidden mark
    plan = [j for j in loaded if tried[id(j)].film in (Film.SAME, Film.UNKNOWN)]
    for j in plan:
        # A reference still online is downloaded only when its job's turn to be read comes: the search
        # may have named someone before.
        if tried[id(j)].problem is None and not refs.online(j) and refs.film(j) is None:
            tried[id(j)] = replace(tried[id(j)], problem=_no_film(j))
    plan = [j for j in plan if tried[id(j)].problem is None]
    plan.sort(
        key=lambda j: (
            j.job.manifest.resolve() != first,
            not named_in(suspect.name, j.m.job),
            -tried[id(j)].seconds,
        )
    )
    k = len(plan)
    outcomes, warnings = {}, ()

    def read_mark(j: _Loaded, t: Tried, i: int) -> tuple:
        if j.ref is None:
            steps.say("mark", f"Checking the original film of {j.m.job}: reading it whole", i / k)
            actual = memo.whole_sha256(
                j.original, lambda n: steps.meter.at("mark", i / k)
            )  # pinned: detect's too
            if actual != j.m.source_sha256 and not req.force:
                raise OriginalDiffers()
            t = replace(t, differs=t.differs or actual != j.m.source_sha256)  # read anyway: the card says so
        steps.say(
            "mark",
            f"Reading the hidden mark: job {i + 1} of {k}, {j.m.job}"
            + (", against its saved reference" if j.ref is not None else ""),
            i / k,
        )
        return detect(
            j.job.manifest,
            suspect,
            None if j.ref is not None else j.original,
            req.frames_per_segment,
            req.epsilon,
            k,
            req.force,
            log=log,
            progress=lambda p, i=i: steps.meter.at("mark", (i + p.done) / k),
            cancel=cancel,
            memo=memo,
            reference=j.ref,
        ), t

    for i, j in enumerate(plan):
        if refs.film(j) is None:  # it was online, and could not be downloaded or opened
            tried[id(j)] = replace(tried[id(j)], problem=_no_film(j))
            continue
        t = tried[id(j)]
        try:
            try:
                res, t = read_mark(j, t, i)
            except FAILURES as e:
                # The file where the original was is not the job's film, or cannot be read: the job's
                # saved reference stands in for it, as it does for an original that is not found.
                at_fault = isinstance(e, OriginalDiffers) or _about_original(j, e)
                if j.ref is not None or not at_fault or not _stand_in(j, refs, _read_problem(j, e)):
                    raise
                log(
                    f"{j.m.job}: the file at {j.original} could not be used as this job's film "
                    f"({type(e).__name__}); reading the job's saved reference instead."
                )
                res, t = read_mark(j, t, i)
        except OriginalDiffers as e:
            tried[id(j)] = replace(t, problem=_and_reference(j, engine.explain(e)))
            continue
        except TooShort:
            tried[id(j)] = replace(t, verdict=Verdict.NOT_ENOUGH)
            continue
        except FAILURES as e:  # this job only: the others are still read
            p = _read_problem(j, e)
            tried[id(j)] = replace(t, problem=_and_reference(j, p) if _about_original(j, e) else p)
            log(f"{j.m.job}: {type(e).__name__}: {e}")
            continue
        except Cancelled:
            raise
        except Exception as e:  # a fault nobody foresaw: still this job's only, kept whole in the log
            tried[id(j)] = replace(t, problem=engine.explain(e))
            log(f"{j.m.job}: {''.join(traceback.format_exception(e)).rstrip()}")
            continue
        outcomes[id(j)], warning = _outcome(j, res, req, suspect, h)
        warnings += (warning,) if warning else ()
        tried[id(j)] = replace(t, verdict=Verdict(res.verdict))
        if res.verdict == "match":  # a mark that names nobody is kept, and the next job read
            break
    order = plan + [j for j in loaded if j not in plan]
    for j in order:  # its film was its saved reference: the card says so
        if j.ref is not None:
            tried[id(j)] = replace(tried[id(j)], reference=True)
    rows = sources + tuple(tried[id(j)] for j in order) + tuple(unread)
    answer, by = decide(rows)
    steps.meter.finish()
    source_file = by is not None and by.by_hash is ByHash.SOURCE
    deciding = next((j for j in loaded if by is not None and j.job.manifest == by.manifest), None)
    return SearchOutcome(
        answer,
        rows,
        k,
        req.epsilon,
        by.manifest if source_file else deciding.job.manifest if deciding else None,
        outcomes.get(id(deciding)) if deciding else None,
        source_file=source_file,
        suspect_sha256=h,
        warnings=warnings,
        duration_s=info.duration,
    )


def _by_hash(j: _Loaded, h: str, film: str | None = None) -> ByHash | None:
    """What the file's hash says about this job: its source, or another job's copy of its film."""
    if j.m.source_sha256 == h:
        return ByHash.SOURCE
    return ByHash.SAME_SOURCE if film is not None and j.m.source_sha256 == film else None


def _exact(loaded: list[_Loaded], h: str, req: SearchRequest, suspect: Path) -> SearchOutcome | None:
    """The answer the file's SHA-256 alone gives, if any: an issued copy. Every job's issued copies
    are compared, so the order of the jobs never decides; identical bytes recorded for different
    people are said to be so, and nobody is named. (A job's source answers only once the other jobs
    are searched: `search`.)"""
    hits = [(j, r) for j in loaded for r in j.m.recipients if r.sha256 == h]
    people = list(dict.fromkeys(r.name for _, r in hits))
    hit_jobs = {id(j) for j, _ in hits}
    if len(people) > 1:
        rows = tuple(
            Tried(j.job.manifest, j.m.job, verdict=Verdict.EXACT)
            if id(j) in hit_jobs
            else Tried(j.job.manifest, j.m.job, by_hash=_by_hash(j, h))
            for j in loaded
        )
        same = tuple(sorted((j.m.job, r.name, r.file) for j, r in hits))
        return SearchOutcome(Answer.IDENTICAL, rows, 0, req.epsilon, same_bytes=same)
    if hits:
        j, r = hits[0]
        rows = tuple(
            Tried(x.job.manifest, x.m.job, verdict=Verdict.EXACT)
            if id(x) in hit_jobs
            else Tried(x.job.manifest, x.m.job, by_hash=_by_hash(x, h, j.m.source_sha256))
            for x in [j] + [x for x in loaded if x is not j]
        )
        out, warning = _outcome(j, exact_result(j.m, r, req.epsilon), req, suspect, h)
        return SearchOutcome(
            Answer.EXACT, rows, 0, req.epsilon, j.job.manifest, out, warnings=(warning,) if warning else ()
        )
    return None


def _films(
    loaded: list[_Loaded],
    suspect: Path,
    duration: float,
    memo: DiskMemo,
    steps: _Steps,
    refs: _References,
    force: bool = False,
) -> dict[int, Tried]:
    """For each job, whether the suspect is its film: the source's activity track (made once and
    kept), lined up with a few stretches of the suspect, then the best moments checked as pictures.

    A track is kept under the hash of the file it was made from. One made from the original path
    is checked first to be the job's own film: a wrong original needs the right one (or, with
    "use originals that differ", its track is kept under its own hash), so it can never stand for
    the job's film in a later search."""
    keys: dict[int, tuple] = {}
    problems: dict[int, Problem] = {}
    differs: set[int] = set()

    def film_key(j: _Loaded) -> tuple:
        k = (j.film_sha, j.chain)
        if k[1]:
            try:  # before any work: a filter this ffmpeg lacks is named, and is no fault of the original
                check_filters(k[1])
            except FilterUnavailable as e:
                problems[id(j)], k = engine.explain(e), (k[0], None)  # nor is a track kept earlier used
        return k

    for j in loaded:
        k = film_key(j)
        if k[1] and memo.known_track(*k) is None and j.original.exists() and not j.by_reference:
            steps.say("film", f"Checking the original film of {j.m.job}")
            trouble = None
            try:
                actual = memo.sha256(j.original, lambda n: steps.meter.at("film"))
            except FAILURES as e:
                actual, trouble = None, _original_problem(j, e)
            if actual is not None and actual != j.m.source_sha256 and not force:
                trouble = engine.explain(OriginalDiffers())
            if trouble is not None and j.m.reference is not None and not j.ref_trouble:
                # Not the job's film, or not to be read: the job's saved reference stands in for it.
                j.wrong_original = trouble
                k = film_key(j)
            elif trouble is not None:
                problems[id(j)] = trouble
            elif actual != j.m.source_sha256:  # "use originals that differ": read as it is, and said
                k = (actual, k[1])
                differs.add(id(j))
            if id(j) in problems:
                k = (k[0], None)  # no track to make from this file
        keys[id(j)] = k
    tracks = {k: memo.known_track(*k) for k in set(keys.values()) if k[1]}
    make = {
        k: j
        for j in loaded
        for k in [keys[id(j)]]
        if k in tracks and tracks[k] is None and (j.original.exists() or j.by_reference)
    }
    rates = {Fraction(j.m.fps) for j in loaded if tracks.get(keys[id(j)]) is not None or keys[id(j)] in make}
    seen_frames = film.looked_at(duration)
    tick = steps.meter.counter(
        "film", sum(j.m.n_frames for j in make.values()) + sum(seen_frames * float(r) for r in rates)
    )
    failed: dict[tuple, Problem] = {}
    for k, j in make.items():
        steps.say(
            "film",
            f"Preparing {j.m.job} for searching (only once): reading its film"
            + (" (its saved reference)" if j.by_reference else ""),
        )
        path = refs.film(j)
        if path is None:
            failed[k] = _no_film(j) or _original_problem(j)
            continue
        try:
            tracks[k] = activity_track(path, k[1], tick)
        except FAILURES as e:  # this job's film only: the others are still compared
            failed[k] = _original_problem(j, e)
            continue
        memo.put_track(*k, tracks[k])
    n = len(loaded)
    steps.say("film", f"Comparing the picture with {n} {'job' if n == 1 else 'jobs'}")
    looks = {r: film.look(suspect, r, duration, tick) for r in rates}
    telling: dict[Fraction, bool] = {}
    lineups: dict[tuple, film.Lineup] = {}  # one line-up per film (track and clock), shared by its jobs
    pictures: dict[tuple, bool] = {}  # one picture check per original, chain and line-up
    out = {}
    for j in loaded:
        base, track = Tried(j.job.manifest, j.m.job, differs=id(j) in differs), tracks.get(keys[id(j)])
        if track is None:
            p = problems.get(id(j)) or failed.get(keys[id(j)]) or _no_film(j) or _original_problem(j)
            # Only a gap an original fills asks for one; any other reason is said in its own words.
            out[id(j)] = replace(
                base, film=Film.NO_ORIGINAL if p.kind in ORIGINAL_GAPS else Film.UNKNOWN, problem=p
            )
            continue
        seen = looks[Fraction(j.m.fps)]
        if not seen.tracks:
            out[id(j)] = replace(base, film=Film.UNKNOWN)
            continue
        film_key = (keys[id(j)], seen.fps)
        if film_key not in lineups:
            lineups[film_key] = film.lined_up(track, seen)
        lineup = lineups[film_key]
        base = replace(base, seconds=lineup.seconds)
        if film.enough(lineup, seen) or film.partial(lineup):
            # The motion lines up (or one stretch of it does). Pictures that confirm it make it the
            # same film; pictures that do not (a fade, a dark scene, a crop) say nothing: the mark is
            # read. Never "another film".
            path = refs.film(j)
            look_key = ((path or j.original).resolve(), keys[id(j)][1], Fraction(j.m.fps), lineup.moments)
            if look_key not in pictures:
                try:  # no original, no picture to check: the motion alone says nothing more
                    pictures[look_key] = path is not None and film.same_picture(
                        suspect, path, keys[id(j)][1], Fraction(j.m.fps), lineup
                    )
                except FAILURES:
                    pictures[look_key] = False
            same = pictures[look_key]
            out[id(j)] = replace(base, film=Film.SAME if same else Film.UNKNOWN)
            continue
        if lineup.ambiguous:  # it fits this film at more than one moment: never another film
            out[id(j)] = replace(base, film=Film.UNKNOWN)
            continue
        if seen.fps not in telling:  # asked only when a job does not line up
            telling[seen.fps] = film.telling(seen)
        out[id(j)] = replace(base, film=Film.OTHER if telling[seen.fps] else Film.UNKNOWN)
    return out


def _outcome(j: _Loaded, res, req: SearchRequest, suspect: Path, h: str):
    """The check as the card shows it, recorded in the job's checks log. A log that cannot be
    written (a read-only keys folder) leaves the verdict as it is, and the answer says so; one that
    cannot be read (damaged) only says its earlier checks could not be read."""
    relinked = j.job.original if j.job.original and j.job.original != Path(j.m.source) else None
    unread = False
    try:
        earlier = tuple(checks_of(j.job.manifest, h))  # this file's checks before this one
    except FileNotFoundError:
        earlier = ()  # no check of this job yet
    except Exception:
        earlier, unread = (), True
    try:
        record, n = record_check(
            j.job.manifest, suspect, res, relinked, req.force, req.frames_per_segment, suspect_sha256=h
        )
    except OSError as e:
        return engine.trace_outcome(res, {}, 0, earlier, unread), (
            f"Could not record this check in {checks_log(j.job.manifest)}: {e.strerror or e}. The answer stands; "
            "make the keys folder writable so later checks are counted."
        )
    return engine.trace_outcome(res, record, n, earlier, unread), None


# One job's failure, never the whole search's.
FAILURES = (EngineError, OSError, RuntimeError, ValueError, cv2.error)


def _about_original(j: _Loaded, e: BaseException) -> bool:
    """Whether a failure carries this job's original as the file it is about (never read from its
    message)."""
    about = getattr(e, "path", None) or getattr(e, "filename", None)
    return about is not None and Path(about) == j.original


def _stand_in(j: _Loaded, refs: _References, why: Problem) -> bool:
    """Open this job's saved reference in place of the file at its original's path, which is not its
    film or cannot be read (`why`). False when it has none, or it cannot be opened (`j.ref_trouble`
    says why)."""
    if j.m.reference is None or j.ref_trouble:
        return False
    j.wrong_original = why
    return refs.film(j) is not None


def _and_reference(j: _Loaded, p: Problem) -> Problem:
    """`p`: why the file at this job's original's place could not be used. With it, why the job's saved
    reference did not stand in, when it has one that could not."""
    return replace(p, message=f"{p.message} Also, {j.ref_trouble}.") if j.ref_trouble else p


def _no_film(j: _Loaded) -> Problem | None:
    """Why this job has no film to read, when it has none: its original is not found, or the file in
    its place could not be used, and in either case why its saved reference did not stand in."""
    p = engine.check_original(j.job.manifest, j.original, j.ref_trouble)
    if p is None and j.wrong_original is not None:
        return _and_reference(j, j.wrong_original)
    return p


def _original_problem(j: _Loaded, e: BaseException | None = None) -> Problem:
    """Why this job's original film could not be used. A named engine failure that is not about the
    original (a filter this ffmpeg lacks, no ffmpeg) keeps its own sentence: relinking would not help."""
    p = engine.explain(e, original=j.original) if e is not None else None
    if p is not None and (
        p.kind in (ProblemKind.MISSING_ORIGINAL, ProblemKind.WRONG_ORIGINAL)
        or (isinstance(e, EngineError) and not _about_original(j, e))
    ):
        return p
    return Problem(
        ProblemKind.BAD_ORIGINAL,
        f"The original video at {j.original} can't be read as this job's film. "
        "Relink it to trace against this job.",
        p.detail if p else "",
        j.original,
    )


def _read_problem(j: _Loaded, e: BaseException) -> Problem:
    """Why reading this job's mark failed: its original, or something else (said in full in the log)."""
    if _about_original(j, e):
        return _original_problem(j, e)
    return engine.explain(e, original=j.original)


def _key_problem(manifest: Path, e: Exception) -> Problem:
    if isinstance(e, FileNotFoundError):
        return Problem(
            ProblemKind.MISSING_KEY,
            f"Its key file was not found at {manifest}. Plug in the drive that "
            "holds it and trace again, or remove the job on the Jobs page.",
            str(e),
            manifest,
        )
    if isinstance(
        e, OSError
    ):  # there, but not to be read (no permission, a failing drive): never "can't write"
        return Problem(
            ProblemKind.INPUT,
            f"Its key file at {manifest} could not be opened "
            f"({e.strerror or type(e).__name__}). Check that you may read it and that its drive is "
            "connected, then trace again.",
            str(e),
            manifest,
        )
    return engine.explain(e)


def decide(tried: tuple[Tried, ...]) -> tuple[Answer, Tried | None]:
    """The answer, strongest first, and the job it comes from. Once nothing is found, a job the
    search could not check rules out every answer that would clear it."""
    for answer, verdict in (
        (Answer.EXACT, Verdict.EXACT),
        (Answer.MATCH, Verdict.MATCH),
        (Answer.MIXED, Verdict.NO_MATCH),
    ):
        hit = next((t for t in tried if t.verdict is verdict), None)
        if hit:
            return answer, hit
    # The file is a job's untouched source, and no other job's mark was found in it.
    source = next((t for t in tried if t.by_hash is ByHash.SOURCE), None)
    if source:
        return Answer.NOT_OURS, source
    blocked = next((t for t in tried if t.film in (Film.SAME, Film.UNKNOWN) and original_gap(t)), None)
    if blocked:
        return Answer.NEEDS_ORIGINAL, blocked
    missing = next((t for t in tried if original_gap(t)), None)
    if missing:
        return Answer.NEEDS_ORIGINAL, missing
    if any(unchecked(t) for t in tried):
        return Answer.INCOMPLETE, None
    # Too little read says "too damaged" only of our film, its pictures confirmed; of a file whose
    # motion merely lined up it says nothing (no mark of ours found, nobody cleared).
    damaged = next((t for t in tried if t.film is Film.SAME and t.verdict is Verdict.NOT_ENOUGH), None)
    if damaged:
        return Answer.DAMAGED, damaged
    compared = [t for t in tried if t.film in (Film.SAME, Film.OTHER, Film.UNKNOWN)]
    clean = next((t for t in tried if t.film is Film.SAME and t.verdict is Verdict.NOT_FOUND), None)
    if clean:
        return Answer.NOT_OURS, clean
    read = next((t for t in tried if t.verdict is Verdict.NOT_ENOUGH), None) or next(
        (t for t in tried if t.verdict is not None), None
    )
    if read:
        return Answer.UNMARKED, read
    if any(not_read(t) for t in tried):  # its film lined up, its mark was never read: not checked
        return Answer.INCOMPLETE, None
    return (Answer.OTHER_FILM if compared else Answer.NO_JOBS), None
