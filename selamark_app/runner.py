"""Engine runs in a spawn child process, so the UI never freezes and Cancel is clean.

The child calls `embed` or `detect` with a progress reporter and a `CancelFlag` as the cancel
token, and puts `EngineEvent`s on a queue. The parent side (`EngineProcess`) is Qt-free: the UI
drains it on a timer. Cancel sets the flag; only if the child is still alive after a grace
period is it killed. Whenever the child ends without its own last word (killed, crashed),
the files this run can prove its own (`owned`) are removed here. The child keeps the computer awake while it works
(`awake`), so that ends with it too.
"""

from __future__ import annotations

import itertools
import json
import multiprocessing as mp
import os
import queue
import re
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from sela_mark.embed import REFERENCE_NOT_SAVED, embed, output_names
from sela_mark.progress import Cancelled
from sela_mark.reference import make

from . import child, engine, vault
from .awake import keep_awake
from .copies import find_copies
from .model import (
    CancelledEv,
    EngineEvent,
    Failed,
    Finished,
    Kept,
    Logged,
    MarkJob,
    Problem,
    ProblemKind,
    Progressed,
    RenderOutcome,
    SearchRequest,
    Started,
)
from .s3 import BadAddress, BucketError
from .search import SourceTrack, search

GRACE_S = 10.0  # after Cancel, how long the engine gets to stop on its own
CLEANUP_S = 10.0  # after a hard stop, how long to keep trying to remove the run's files
STOP_S = 3.0  # at exit, how long the engine gets to stop on its own before it is killed
LOG_DIR: Path | None = None  # where engine logs go: the main window sets the app data folder's logs/
KEEP_LOGS = 20  # logs of engines that died, newest first; older ones are removed
_runs = itertools.count()


def new_log(folder: Path | None) -> Path:
    """A fresh log file's path for one engine run, in `folder` (else LOG_DIR, else the temp folder),
    after removing all but the newest KEEP_LOGS - 1 logs there."""
    folder = Path(folder or LOG_DIR or Path(tempfile.gettempdir()) / "selamark-logs")
    folder.mkdir(parents=True, exist_ok=True)
    old = sorted(folder.glob("engine-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP_LOGS - 1 :]:
        p.unlink(missing_ok=True)
    return folder / f"engine-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{next(_runs)}.log"


class CancelFlag:
    """The cancel token shared with the child: one byte of shared memory and no lock.

    The engine checks it every frame. A multiprocessing Event takes a lock to check, and a child
    killed while holding it would leave the window waiting on it for ever."""

    def __init__(self, ctx):
        self._v = ctx.RawValue("b", 0)

    def set(self) -> None:
        self._v.value = 1

    def is_set(self) -> bool:
        return bool(self._v.value)


def _reporter(q):
    """The engine's Meter already reports at most every 0.5% or 0.25 s; pass each on."""
    return lambda p: q.put(Progressed(p.stage, float(p.done), p.message, p.batch))


def reference_note(said: str) -> str:
    """What the render says when the film's small reference could not be saved, from the engine's own
    words for its "reference" stage (empty for any other message)."""
    if not said.startswith(REFERENCE_NOT_SAVED):
        return ""
    return (
        said.rstrip(".") + ". Use Make Reference on the Jobs page while the original film is at hand, so a "
        "trace can still run after it is moved."
    )


def failed(e: BaseException, original: Path | None = None) -> Failed:
    """A target's last word for a failure: the sentence the window shows, and the whole traceback on
    stderr, which in an engine process is its log, kept because the run failed (child.run)."""
    traceback.print_exception(e, file=sys.stderr)
    return Failed(engine.explain(e, original=original))


def run_render(job: MarkJob, q, cancel, key: bytes | None = None) -> bool:
    """`key` is for tests and the self-test (a fixed key per job); the app leaves it to embed,
    which draws a fresh one."""
    q.put(Started(os.getpid()))
    film = None
    note = []
    report = _reporter(q)

    def heard(p) -> None:
        if p.stage == "reference" and reference_note(p.message):
            note.append(reference_note(p.message))
        report(p)

    try:
        with keep_awake():
            if job.cache_dir is not None:
                film = SourceTrack(job.source, job.pre_filter, cancel)
            manifest = embed(
                job.source,
                job.copies_dir,
                list(job.names),
                job.job,
                engine.settings_for(job),
                job.keys_dir,
                visible=job.visible,
                key=key,
                progress=heard,
                cancel=cancel,
                run_id=job.run_id,
            )
            if film is not None:
                film.keep(Path(manifest), job.cache_dir)
        q.put(
            Finished(
                RenderOutcome(
                    Path(manifest), tuple(engine.expected_outputs(job)[:-1]), note[-1] if note else ""
                )
            )
        )
    except Cancelled:
        q.put(CancelledEv())
    except BaseException as e:
        q.put(failed(e))
        return False
    finally:
        if film is not None:
            film.stop()
    return True


def run_make_reference(request: tuple[Path, Path | None], q, cancel) -> bool:
    """Save the small reference of an older job's film (`request`: its key file, and its original if
    relinked). The key file is replaced whole only once the reference is saved."""
    manifest, original = request
    q.put(Started(os.getpid()))
    try:
        with keep_awake():
            field = make(manifest, original, progress=_reporter(q), cancel=cancel)
        q.put(Finished(field))
    except Cancelled:
        q.put(CancelledEv())
    except BaseException as e:
        q.put(failed(e, original=original))
        return False
    return True


def _online_run(q, work: Callable[[], object]) -> bool:
    """An online run's events: its outcome, or its failure in the vault's own words."""
    q.put(Started(os.getpid()))
    try:
        q.put(Finished(work()))
    except Cancelled:
        q.put(CancelledEv())
    except (vault.VaultError, BucketError) as e:
        q.put(Failed(Problem(ProblemKind.GENERAL, vault.fault_words(e), str(e))))
        return False
    except BadAddress as e:
        q.put(Failed(Problem(ProblemKind.INPUT, str(e), "")))
        return False
    except BaseException as e:
        q.put(failed(e))
        return False
    return True


def run_sync(req: vault.SyncRequest, q, cancel) -> bool:
    return _online_run(q, lambda: vault.sync(req, _reporter(q), cancel))


def run_open_vault(req, q, cancel) -> bool:
    """`req`: online.OpenRequest. The outcome: (Access, sign-in code, recovery key or ""). An empty bucket
    gets a new vault; one that holds a vault is signed in to."""

    def work() -> tuple[vault.Access, str, str]:
        said = req.passphrase
        if req.code:
            conn = vault.read_code(req.code, said)
            return vault.sign_in(conn, said), "".join(req.code.split()), ""
        conn, recovery = vault.Connection(*req.details), ""
        try:
            access = vault.sign_in(conn, said)
        except vault.VaultError as e:
            if e.why is not vault.Why.NO_VAULT:
                raise
            access, recovery = vault.create(conn, said)
        return access, vault.sign_in_code(conn, said), recovery

    return _online_run(q, work)


def run_find_copies(request: tuple[Path, Path], q, cancel) -> bool:
    """`request`: a job's key file and its copies folder."""
    q.put(Started(os.getpid()))
    try:
        with keep_awake():
            found = find_copies(*request, tick=lambda done: q.put(Progressed("copies", done)), cancel=cancel)
        q.put(Finished(found))
    except Cancelled:
        q.put(CancelledEv())
    except BaseException as e:
        q.put(failed(e))
        return False
    return True


def run_search(req: SearchRequest, q, cancel) -> bool:
    q.put(Started(os.getpid()))
    try:
        with keep_awake():
            out = search(req, progress=_reporter(q), cancel=cancel, log=lambda s: q.put(Logged(str(s))))
        q.put(Finished(out))
    except Cancelled:
        q.put(CancelledEv())
    except BaseException as e:
        q.put(failed(e))
        return False
    return True


@dataclass
class EngineProcess:
    """One engine run. `poll()` returns new events; the last one is always terminal."""

    target: Callable
    request: object
    leftovers_of: Callable[[], Iterable[Path]] = lambda: []  # files to remove after a hard stop
    grace_s: float = GRACE_S
    log_dir: Path | None = None  # where its log goes (default: LOG_DIR)
    log: Path | None = None  # this run's log, once started
    _proc: mp.Process | None = None
    _q: object = None
    _cancel: object = None
    _cancel_deadline: float | None = None
    _cleanup: tuple[float, Callable[[tuple[Path, ...]], EngineEvent]] | None = (
        None  # since when, the last event
    )
    _done: bool = False

    def start(self) -> None:
        ctx = mp.get_context("spawn")
        self._q, self._cancel = ctx.Queue(), CancelFlag(ctx)
        self.log = new_log(self.log_dir)
        self._proc = ctx.Process(
            target=child.run,
            args=(self.target, self.request, self._q, self._cancel, str(self.log)),
            daemon=True,
            name="selamark-engine",
        )
        self._proc.start()

    @property
    def done(self) -> bool:
        return self._done

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def cancel(self, now: float | None = None) -> None:
        if self._done or self._cancel_deadline is not None:
            return
        self._cancel.set()
        self._cancel_deadline = (time.monotonic() if now is None else now) + self.grace_s

    def _drain(self) -> list[EngineEvent]:
        out = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                return out
            except (EOFError, OSError):
                return out

    def poll(self, now: float | None = None) -> list[EngineEvent]:
        if self._done:
            return []
        now = time.monotonic() if now is None else now
        if self._cleanup is not None:
            return self._finish_cleanup(now)
        events = self._drain()
        if (last := through_last_word(events)) is not None:
            self._close()
            return last
        if not self._proc.is_alive():
            events += self._drain_after_exit()
            if (last := through_last_word(events)) is not None:
                self._close()
                return last
            if self._cancel.is_set():
                return events + self._begin_cleanup(now, CancelledEv)
            code = self._proc.exitcode
            said = (
                self.log if self.log is not None and self.log.exists() and self.log.stat().st_size else None
            )
            where = f" What it said last is in {said}." if said else ""
            return events + self._begin_cleanup(
                now,
                lambda left: Failed(
                    Problem(
                        ProblemKind.ENGINE_CRASHED,
                        f"The engine stopped unexpectedly.{where} Try again; if it keeps happening, restart SELAMARK"
                        + (" and keep that file." if said else "."),
                        f"exit code {code}",
                        said,
                    ),
                    left,
                ),
            )
        if self._cancel_deadline is not None and now >= self._cancel_deadline:
            self._proc.kill()
            self._proc.join(5)
            return events + self._begin_cleanup(now, CancelledEv)
        return events

    def _drain_after_exit(self) -> list[EngineEvent]:
        out = []
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            try:
                out.append(self._q.get(timeout=0.05))
            except queue.Empty:
                break
            except (EOFError, OSError):
                break
        return out

    def _begin_cleanup(
        self, now: float, last: Callable[[tuple[Path, ...]], EngineEvent]
    ) -> list[EngineEvent]:
        """The child ended without its last word, so it could not remove what it made: do it here."""
        self._cleanup = (now, last)
        return self._finish_cleanup(now)

    def _finish_cleanup(self, now: float) -> list[EngineEvent]:
        """Remove what this run made, retrying while ffmpeg lets go of the files."""
        since, last = self._cleanup
        left = self._remove_leftovers()
        if left and now - since < CLEANUP_S:
            return []
        self._close()
        return [last(left)]

    def _remove_leftovers(self) -> tuple[Path, ...]:
        left = []
        for p in self.leftovers_of():  # render_leftovers proves each file the run's as it gives it
            try:
                p.unlink(missing_ok=True)
            except OSError:
                left.append(p)
        return tuple(left)

    def _close(self) -> None:
        self._done = True
        try:
            self._q.close()
        except (OSError, ValueError):
            pass

    def kill_now(self) -> tuple[Path, ...]:
        """When no event loop is left to wait in: stop at once, remove what the run made, and
        return the files that could not be removed."""
        if self._done or self._proc is None:
            return ()
        self._cancel.set()
        self._proc.join(STOP_S)
        if self._proc.is_alive():
            self._proc.kill()
            self._proc.join(3)
        if through_last_word(self._drain()) is not None:
            self._close()
            return ()
        deadline = time.monotonic() + CLEANUP_S
        while (left := self._remove_leftovers()) and time.monotonic() < deadline:
            time.sleep(0.1)
        self._close()
        return left


def through_last_word(events: list[EngineEvent]) -> list[EngineEvent] | None:
    """The events up to and including the run's last word, once it has come."""
    for i, ev in enumerate(events):
        if isinstance(ev, (Finished, Failed, CancelledEv)):
            return events[: i + 1]
    return None


RUN_ID = re.compile(r"[0-9a-f]{8}")


def owned(path: Path, run: str | None) -> bool:
    """Whether a file is provably the render run `run`'s own: a partial copy or a staged key file
    named with its run id (each created only if no file had that name), or a lock or a name it
    reserved holding exactly its run id. Never by a timestamp, and never an empty file: an empty
    file proves nothing about who made it. A published copy, a key file, or another run's file never
    is. Asked again right before anything is removed."""
    if not isinstance(run, str) or not RUN_ID.fullmatch(run):
        return False
    path = Path(path)
    if path.name.endswith((f".{run}.partial", f".{run}.tmp")):
        return path.exists()
    try:
        if not path.is_file():
            return False
        st = path.stat()
        return 0 < st.st_size <= 64 and path.read_bytes().strip() == run.encode("ascii")
    except OSError:
        return False


def unproven(job: str, copies_dir: Path, keys_dir: Path, files: Iterable[str]) -> list[Path]:
    """The names a render puts its files at (each copy, the key file) that hold an empty file after
    it stopped: on a drive with neither hard links nor an exclusive rename, the run reserves a name
    by creating it, and a stop before it wrote in it leaves such a file. Nothing proves it the
    run's, so it is never removed, only named."""
    names = [Path(copies_dir) / f for f in files] + [Path(keys_dir) / f"{job}.manifest.json"]
    out = []
    for p in names:
        try:
            if p.is_file() and p.stat().st_size == 0:
                out.append(p)
        except OSError:
            pass
    return out


def run_files(
    job: str, copies_dir: Path, keys_dir: Path, files: Iterable[str], run: str | None
) -> Iterator[Path]:
    """What one render run left unfinished, each file proved its own (`owned`) as it is given: for
    each name it publishes (each copy, then the key file), the name if it reserved it and wrote its
    run id in it, and the partial copy or staged key file; then its locks. Never a published copy
    or a key file. A caller that removes each as it comes removes nothing that changed hands since."""
    copies_dir, keys_dir = Path(copies_dir), Path(keys_dir)
    names = [(copies_dir / f, "partial") for f in files] + [(keys_dir / f"{job}.manifest.json", "tmp")]
    names += [
        (copies_dir / f"{f}.sound", "partial") for f in files
    ]  # a copy's marked sound, before it is muxed
    for name, staged in names:
        for p in (name, name.with_name(f"{name.name}.{run}.{staged}")):
            if owned(p, run):
                yield p
    staged = keys_dir / f"{job}.reference.{run}.tmp"  # the film's reference, still being saved
    if owned(staged, run):
        yield staged
    for p in (keys_dir / f"{job}.lock", copies_dir / f".{job}.lock"):
        if owned(p, run):
            yield p


def kept_after_stop(job: MarkJob) -> Kept:
    """What a stopped render left published: its key file and the copies at their own names. None
    of them was there when it started (Render refuses a job whose files exist) and its locks kept
    other runs of the job out, so they are this run's; a name it reserved and never filled holds
    only its run id (`owned`), or nothing if it stopped in between (named in `unproven`, and left
    alone), and is neither a copy nor a key.
    A copy is published only once it is encoded and checked, and the key file before any copy: a
    key is reported only when the file loads as this job's key file."""
    key = job.keys_dir / f"{job.job}.manifest.json"
    made, missing = [], []
    files = output_names(job.job, list(job.names))
    for (_, f), name in zip(files, job.names):
        p = job.copies_dir / f
        if p.is_file() and p.stat().st_size > 0 and not owned(p, job.run_id):
            made.append(p)
        else:
            missing.append(name)
    empty = unproven(job.job, job.copies_dir, job.keys_dir, [f for _, f in files])
    return Kept(key if _usable_key(key, job.job) else None, tuple(made), tuple(missing), tuple(empty))


def _usable_key(path: Path, job: str) -> bool:
    """Whether `path` is a key file of `job` that a trace can use (it loads and checks)."""
    from sela_mark.embed import Manifest

    try:
        return path.is_file() and Manifest.load(path).job == job
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def render_leftovers(job: MarkJob) -> Callable[[], Iterator[Path]]:
    """The files a stopped render leaves that are its own (`run_files`, by the job's run id)."""
    files = [f for _, f in output_names(job.job, list(job.names))]
    return lambda: run_files(job.job, job.copies_dir.resolve(), job.keys_dir.resolve(), files, job.run_id)


# ---- the record of a running render, for when the app dies with it ----
#
# A render killed together with its app (the computer stopped, the app was force quit) cannot
# clean up after itself. While it runs the app keeps a record of it in its data folder: the job,
# the folders it writes to, the file names it publishes, when it started and which processes run
# it. A clean end removes the record; a record still there at the next launch, whose processes
# are all gone, names exactly the files that render made.

SESSION = os.urandom(8).hex()  # this app's run: tells its own records from a dead app's with a reused pid


def record_render(folder: Path, job: MarkJob, pids, started: float) -> Path:
    """Write the record of a render that is starting; return its path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{job.job}.{os.getpid()}.{next(_runs)}.json"
    rec = dict(
        job=job.job,
        copies_dir=str(job.copies_dir.resolve()),
        keys_dir=str(job.keys_dir.resolve()),
        files=[f for _, f in output_names(job.job, list(job.names))],
        started=started,
        pids=[p for p in pids if p],
        session=SESSION,
        run=job.run_id,
    )
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def pid_alive(pid: int) -> bool:
    """Whether a process with this id is running. Asks without touching it: on Windows,
    os.kill(pid, 0) would end it."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such process
        try:
            code = wintypes.DWORD()
            return not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _running(rec: dict) -> bool:
    """Whether any process of a recorded render may still be running. A process id can be given
    to a new process once the old one ends; that errs on the side of leaving files alone."""
    for pid in rec.get("pids", []):
        if pid == os.getpid():
            if rec.get("session") == SESSION:
                return True
            continue
        if pid_alive(pid):
            return True
    return False


def _made_by(rec: dict) -> list[tuple[Path, str]]:
    """The files a recorded render claimed and never finished, each with the run id that proves it
    its own (`run_files`). A record without a run id proves nothing."""
    run = rec.get("run")
    if not isinstance(run, str) or not RUN_ID.fullmatch(run):
        return []
    return [
        (p, run)
        for p in run_files(rec["job"], Path(rec["copies_dir"]), Path(rec["keys_dir"]), rec["files"], run)
    ]


def interrupted_renders(folder: Path) -> tuple[list[tuple[Path, str]], list[Path], list[Path]]:
    """(files, records, unproven) of recorded renders that are no longer running: the files they
    made, each with its run id; the records to remove once those files are in the leftovers list;
    and the empty files at their names that nothing proves theirs (`unproven`), to be named, never
    removed. A render still running (an engine that outlived its window, another selamark) is left
    alone, and so is any dead one sharing a job and folder with it."""
    recs = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            rec["job"], rec["copies_dir"], rec["keys_dir"], rec["files"], rec["started"]
        except (OSError, ValueError, TypeError, KeyError):
            recs.append((path, None, False))  # unreadable: nothing to go on
            continue
        recs.append((path, rec, _running(rec)))
    busy = {(r["job"], d) for _, r, live in recs if live for d in (r["copies_dir"], r["keys_dir"])}
    files, done, empty = [], [], []
    for path, rec, live in recs:
        if live:
            continue
        if rec is not None:
            if {(rec["job"], rec["copies_dir"]), (rec["job"], rec["keys_dir"])} & busy:
                continue
            files += _made_by(rec)
            empty += unproven(rec["job"], Path(rec["copies_dir"]), Path(rec["keys_dir"]), rec["files"])
        done.append(path)
    return list(dict.fromkeys(files)), done, list(dict.fromkeys(empty))
