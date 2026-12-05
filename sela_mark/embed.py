"""Make one marked copy per recipient: visible name (optional) plus the hidden fingerprint.

One decode of the source feeds a batch of recipients' encoders, so N copies cost N / batch
decodes and N encodes. Copies are written as .partial files and renamed only when every copy
of the job has been encoded and checked; the manifest (which holds the secret key) goes to a
separate keys folder, never next to the copies.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import math
import os
import queue
import re
import shutil
import sys
import tempfile
import unicodedata
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image

from . import pattern as pt
from .errors import (BadJobName, DamagedKeyFile, DiskFull, EncoderFailed, JobLocked, KeysInsideCopies, OtherScheme,
                     SourceChanged, Unmarkable, WouldOverwrite, WrongDuration)
from .keys import SCHEME, biases, codeword
from .progress import CancelToken, Meter, Reporter
from .video import (ENCODERS, StderrTail, check_filters, even_size, frame_count, open_encoder, probe, read_yuv,
                    source_chain)

MANIFEST_VERSION = 2
MIN_MARK_RMS = 0.25         # grey levels: a second below this carries almost no hidden mark
MIN_MARKABLE_SEGS = 8      # and at least this many seconds (or 25%, or all of a short clip) must carry it
STAGES = {"prepare": 1, "encode": 92, "verify": 6, "publish": 1}   # rough share of the time each takes
LOW_SPACE = 256 << 20      # bytes: an encoder that stops with less than this free most likely ran out of room
NO_SPACE = ("no space left", "not enough space", "enospc", "disk quota exceeded")


@dataclass
class Settings:
    seg_seconds: float = 1.0
    alpha: float = 1.2          # mark strength, in 8-bit luma levels (RMS before masking)
    ramp_frames: int = 3
    tardos_cutoff: float = 0.05
    tiles_x: int = 2               # each tile carries its own bit per segment
    tiles_y: int = 2
    pre_filter: str | None = None   # ffmpeg filter applied to the source first, e.g. delogo=...
    header: str | None = None       # small line above the name
    footer: str | None = None       # line in the bottom bar; {name} is replaced
    encoder: str = "x264"           # a key of video.ENCODERS: x264, nvenc, videotoolbox
    crf: int = 17
    parallel: int = 8               # encoders fed by one decode
    font_bold: str | None = None    # font files for the name, and for header and footer;
    font_regular: str | None = None  # None: the bundled IBM Plex Sans Arabic


@dataclass
class Recipient:
    id: str
    name: str
    file: str
    sha256: str = ""


@dataclass
class Manifest:
    version: int
    job: str
    key_hex: str
    source: str
    source_sha256: str
    width: int
    height: int
    fps: str
    n_frames: int
    seg_frames: int
    n_bits: int
    exclude: list[list[float]]
    settings: dict
    recipients: list[Recipient] = field(default_factory=list)
    scheme: str = SCHEME
    chain: str = ""                 # ffmpeg normalisation applied to the source (see video.py)

    def save(self, path: Path, exclusive: bool = False, claim: bytes = b"") -> None:
        """Write the key file. `exclusive`: never over a file already there (`publish`; `claim` is the
        run id). It is staged beside its name as <name>.<run id>.tmp, created only if no file has
        that name, so a file a stop leaves there is provably the run's, like a partial copy."""
        run = claim.decode("ascii") if re.fullmatch(rb"[0-9a-f]{8}", claim) else os.urandom(4).hex()
        tmp = path.with_name(f"{path.name}.{run}.tmp")
        with open(tmp, "x", encoding="utf-8") as f:       # only a file this run made carries its name
            f.write(json.dumps(asdict(self), ensure_ascii=False, indent=2))
        try:
            if exclusive:
                publish(tmp, path, claim)
            else:
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def load(path: Path) -> "Manifest":
        """The job a key file holds. A file that is not there is the caller's to say (OSError); one
        that is there but is not a key file selamark wrote is DamagedKeyFile, naming what is wrong."""
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise DamagedKeyFile("it holds no job.")
            if not isinstance(d.get("scheme", SCHEME), str) or not d.get("scheme", SCHEME):
                raise DamagedKeyFile("its scheme can't be read.")
            if d.get("scheme", SCHEME) != SCHEME:
                raise OtherScheme(d["scheme"], SCHEME)
            d["recipients"] = [Recipient(**r) for r in d["recipients"]]
            m = Manifest(**d)
            m.check()
        except DamagedKeyFile as e:
            e.path = Path(path)
            raise
        except OtherScheme:
            raise
        except (ValueError, TypeError, KeyError) as e:      # not JSON, not text, or not a job's fields
            raise DamagedKeyFile(f"it can't be read ({type(e).__name__}: {e}).", Path(path)) from e
        return m

    def check(self) -> None:
        """Every field a search or a read relies on, so a damaged key file is refused when it is
        loaded (one job's problem), never half way through a search."""
        bad = [k for k in ("width", "height", "n_frames", "seg_frames", "n_bits")
               if not isinstance(getattr(self, k), int) or isinstance(getattr(self, k), bool) or getattr(self, k) <= 0]
        try:
            if not isinstance(self.fps, str) or not Fraction(self.fps) > 0:
                bad.append("fps")
        except (ValueError, ZeroDivisionError):
            bad.append("fps")
        if not isinstance(self.source_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", self.source_sha256):
            bad.append("source_sha256")
        try:
            if not bytes.fromhex(self.key_hex):
                bad.append("key_hex")
        except (TypeError, ValueError):
            bad.append("key_hex")
        if not isinstance(self.version, int) or isinstance(self.version, bool):
            bad.append("version")
        if not isinstance(self.source, str) or not self.source:
            bad.append("source")
        if not isinstance(self.recipients, list) or not all(
                isinstance(r, Recipient) and all(isinstance(v, str) for v in (r.id, r.name, r.file, r.sha256)) and r.id
                for r in self.recipients):
            bad.append("recipients")
        if not isinstance(self.exclude, list) or not all(
                isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                            for v in b) for b in self.exclude):
            bad.append("exclude")
        if not (isinstance(self.settings, dict) and isinstance(self.chain, str) and isinstance(self.job, str)
                and self.job and isinstance(self.scheme, str)):
            bad.append("job, settings or chain")
        if bad:
            raise DamagedKeyFile(f"{', '.join(bad)} can't be read.")

    @property
    def key(self) -> bytes:
        return bytes.fromhex(self.key_hex)


def sha256(path: Path, tick: Callable[[float], None] | None = None) -> str:
    """Hex SHA-256 of a file; `tick` hears the bytes read, a megabyte at a time."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            if tick:
                tick(len(chunk))
    return h.hexdigest()


def free_space(folder: Path) -> int | None:
    """Bytes free on the drive holding `folder`, or None if it cannot be read."""
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def _disk_full(folder: Path, said: str) -> DiskFull | None:
    """Whether a stopped encode ran out of disk: the encoder says so, or the drive is all but full."""
    free = free_space(folder)
    if free is not None and (free < LOW_SPACE or any(w in said.lower() for w in NO_SPACE)):
        return DiskFull(folder, free)
    return None


def publish(src: Path, dst: Path, claim: bytes = b"") -> None:
    """Move `src` to `dst` but never over a file already there: FileExistsError instead. (On macOS
    and Linux a plain rename replaces silently.) `src` is the run's staged file, named with its run
    id, so until the name is taken a stop leaves only a file that is provably the run's. The name is
    taken in one step: by a hard link, or where a drive has none (FAT, exFAT, some shares) by the
    system's rename that never replaces (`_move_no_replace`). Only a drive with neither has the
    name reserved first (`_reserve`, holding `claim`, the run id)."""
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        if not _move_no_replace(src, dst):
            _reserve(src, dst, claim)
        return
    os.unlink(src)


_UNSUPPORTED = {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}


def _move_no_replace(src: Path, dst: Path) -> bool:
    """Rename `src` to `dst` in one step that fails on a file already at `dst` (FileExistsError):
    MoveFileExW without MOVEFILE_REPLACE_EXISTING on Windows, renamex_np with RENAME_EXCL on macOS,
    renameat2 with RENAME_NOREPLACE on Linux. False, with nothing moved, where this system or drive
    has no such rename."""
    import ctypes
    s, d = os.fspath(src), os.fspath(dst)
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        if k32.MoveFileExW(s, d, 0):
            return True
        err = ctypes.get_last_error()
        if err in (80, 183):                          # ERROR_FILE_EXISTS, ERROR_ALREADY_EXISTS
            raise FileExistsError(errno.EEXIST, "File exists", d)
        raise ctypes.WinError(err)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        fn = getattr(libc, "renamex_np", None)
        args = (os.fsencode(s), os.fsencode(d), ctypes.c_uint(0x4))                   # RENAME_EXCL
    else:
        fn = getattr(libc, "renameat2", None)
        args = (-100, os.fsencode(s), -100, os.fsencode(d), ctypes.c_uint(1))         # AT_FDCWD, RENAME_NOREPLACE
    if fn is None:
        return False
    if fn(*args) == 0:
        return True
    err = ctypes.get_errno()
    if err == errno.EEXIST:
        raise FileExistsError(err, os.strerror(err), d)
    if err in _UNSUPPORTED:
        return False
    raise OSError(err, os.strerror(err), d)


def _reserve(src: Path, dst: Path, claim: bytes) -> None:
    """Publish on a drive with neither hard links nor a rename that never replaces: the name is
    created exclusively (FileExistsError if anyone has it), the run id written in it, then `src`
    renamed over it. A stop right after the create leaves an empty file, which proves nothing about
    who made it: it is never taken for the run's, and the app names it instead of removing it. An
    error on the way gives the name back."""
    made = False
    try:
        fd = os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY)       # FileExistsError if taken
        made = True
        try:
            os.write(fd, claim)
        finally:
            os.close(fd)
        os.replace(src, dst)
        made = False                       # it is the file now
    except BaseException:
        if made:
            with contextlib.suppress(OSError):
                os.unlink(dst)
        raise


def new_key() -> bytes:
    """A job's secret key: 32 bytes from the operating system's random source. (Tests replace this
    to give the command line a fixed key.)"""
    return os.urandom(32)


def identity(path: Path) -> tuple[int, int, int]:
    """What changes when a file is written to or replaced: size, modified time, file number."""
    st = Path(path).stat()
    return st.st_size, st.st_mtime_ns, st.st_ino


def slug(name: str) -> str:
    s = re.sub(r"[^\w]+|_", "", unicodedata.normalize("NFC", name))   # letters and digits of any script
    return s[:40] or hashlib.sha1(name.encode()).hexdigest()[:8]


def output_names(job: str, names: list[str]) -> list[tuple[str, str]]:
    """(recipient id, file name) per recipient. The id makes every name unique."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job):
        raise BadJobName()
    return [(f"r{i + 1:03d}", f"{job}_r{i + 1:03d}_{slug(n)}.mp4") for i, n in enumerate(names)]


def preview_card(name: str, size: tuple[int, int], s: Settings) -> Image.Image:
    """The RGBA overlay embed puts on this recipient's copy, at the source's even size."""
    from .card import draw
    return draw(name, size, s)[0]


def render_visible(name: str, size: tuple[int, int], s: Settings, out: Path) -> list[list[float]]:
    """Write the visible name card to `out` (PNG); return the rectangles it covers (normalised)."""
    from .card import draw
    im, boxes = draw(name, size, s)
    im.save(out)
    return boxes


class _Stopped(Exception):
    """An encoder stopped taking frames (its pipe broke); its own words say why."""


class _Feed:
    """One encoder and the thread that writes its frames, so the encoders take frames side by
    side instead of one after another."""

    def __init__(self, proc):
        self.proc, self.failed = proc, None
        self.err = StderrTail(proc.stderr)     # drained as it comes, so a chatty encoder never stalls
        self._q: queue.Queue = queue.Queue(maxsize=4)
        self._thread = threading.Thread(target=self._write, daemon=True)
        self._thread.start()

    def _write(self) -> None:
        while (planes := self._q.get()) is not None:
            if self.failed is None:
                try:
                    for p in planes:
                        self.proc.stdin.write(p)
                except OSError as e:
                    self.failed = e           # keep taking frames, so the decode never waits on a dead encoder

    def put(self, planes: tuple) -> None:
        if self.failed is not None:
            raise _Stopped() from self.failed
        self._q.put(planes)

    def close(self, kill: bool) -> None:
        if kill:
            self.proc.kill()
        self._q.put(None)
        self._thread.join()
        try:
            self.proc.stdin.close()            # after a kill, the unwritten frames cannot be flushed
        except OSError:
            pass


def _mark_frame(y, gain, keep, pat, windows, size):
    """One decoded frame's luma marked with each distinct sign pattern, and the mark's mean
    energy on the grid."""
    gh, gw = keep.shape
    base_g = gain * pt.visibility_mask(pt.to_grid(y, gw, gh)) * keep * pat
    # cv2.add rounds half to even and saturates: exactly clip(rint(y + field), 0, 255).
    marked = [cv2.add(y, cv2.resize(base_g * win, size, interpolation=cv2.INTER_CUBIC), dtype=cv2.CV_8U)
              for win in windows]
    return float(np.mean(base_g * base_g)), marked


def _encode_batch(source, chain, size, info, batch, codes, key, s, keep, tiles, seg_frames, max_segs, tick):
    """One decode of the source feeding this batch's encoders; `codes` holds the batch's
    codewords (recipients, segments, tiles) and `tick` runs once per frame.

    Returns the frame count and, per segment, the RMS strength of the mark in grey levels.
    """
    gw, gh = keep.shape[1], keep.shape[0]
    feeds: list[_Feed] = []
    n = 0
    ok = False
    energy = np.zeros(max_segs)
    counted = np.zeros(max_segs)
    # Frames are marked side by side, each on one core: OpenCV's own thread pool spins on every
    # core for each small call, which starves CPU encoders of the cores they need.
    threads = cv2.getNumThreads()
    cv2.setNumThreads(1)
    workers = min(8, os.cpu_count() or 1)
    pool = ThreadPoolExecutor(workers)
    pending: deque = deque()

    def hand_over() -> None:
        seg, which, marking, u, v = pending.popleft()
        e, marked = marking.result()
        energy[seg] += e
        counted[seg] += 1
        for feed, k in zip(feeds, which):
            feed.put((marked[k], u, v))

    frames = read_yuv(source, chain, size)
    broken: _Stopped | None = None
    try:
        try:
            for part, png in batch:
                feeds.append(_Feed(open_encoder(part, size, info, source if info.has_audio else None, png,
                                                s.encoder, s.crf)))
            cur_seg = -1
            for y, u, v in frames:
                tick()
                seg, pos = divmod(n, seg_frames)
                if seg >= max_segs:
                    raise WrongDuration()
                if seg != cur_seg:
                    # Recipients whose bits agree in this segment get the very same frame: at most
                    # 2**n_tiles distinct frames per input frame, however many recipients there are.
                    cur_seg, pat = seg, pt.segment_pattern(key, seg, gw, gh)
                    signs, which = np.unique(codes[:, seg], axis=0, return_inverse=True)
                    windows = [np.tensordot(sg, tiles, axes=1) for sg in signs]
                    which = which.reshape(-1)
                gain = s.alpha * pt.ramp(pos, seg_frames, s.ramp_frames)
                pending.append((seg, which, pool.submit(_mark_frame, y, gain, keep, pat, windows, size), u, v))
                if len(pending) > workers + 2:
                    hand_over()
                n += 1
            while pending:
                hand_over()
            ok = True
        except _Stopped as e:       # an encoder stopped taking frames: its own words (below) say why
            broken = e
    finally:
        frames.close()            # stops the decoder now, not when the generator is collected
        pool.shutdown(cancel_futures=True)
        cv2.setNumThreads(threads)
        errs = []
        for feed in feeds:
            feed.close(kill=not ok)
        for feed in feeds:
            if rc := feed.proc.wait():
                errs.append(feed.err.text()[-300:] or f"exit code {rc}")
    if errs:
        said = [e for e in errs if not e.startswith("exit code")] or errs     # the one that stopped, not those stopped after
        raise EncoderFailed(said, s.encoder) from broken
    if broken is not None:
        raise broken.__cause__
    used = counted > 0
    return n, np.sqrt(energy[used] / counted[used])


def embed(source: Path, out_dir: Path, names: list[str], job: str, s: Settings, keys_dir: Path,
          visible: bool = True, key: bytes | None = None, progress: Reporter | None = None,
          cancel: CancelToken | None = None, run_id: str | None = None) -> Path:
    """Make the copies; return the manifest's path. `progress` hears the stages (prepare, encode,
    verify, publish) and the share of the whole job done. Setting `cancel` stops the job at the
    next frame with `Cancelled`, leaving no copies, partial files, manifest or locks. `run_id`
    (8 hex digits, else one is drawn) names this run's partial copies and is written in its locks,
    so what a run left can be told from anyone else's."""
    source, out_dir, keys_dir = Path(source), Path(out_dir).resolve(), Path(keys_dir).resolve()
    if not names:
        raise ValueError("no recipients: give at least one name to make a copy for")
    if s.encoder not in ENCODERS:
        raise ValueError(f"encoder {s.encoder!r}: choose one of {', '.join(ENCODERS)}")
    if keys_dir == out_dir or keys_dir.is_relative_to(out_dir):
        raise KeysInsideCopies()
    files = output_names(job, names)
    out_dir.mkdir(parents=True, exist_ok=True)
    keys_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = keys_dir / f"{job}.manifest.json"
    # One run per job at a time, in both folders: a second run with another keys folder
    # (or another output folder) stops here too.
    meter = Meter(STAGES, progress, cancel)
    token = run_id if run_id and re.fullmatch(r"[0-9a-f]{8}", run_id) else os.urandom(4).hex()
    held: list[Path] = []
    try:
        for lock in (keys_dir / f"{job}.lock", out_dir / f".{job}.lock"):
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                raise JobLocked(job, lock) from None
            held.append(lock)
            try:
                os.write(fd, token.encode("ascii"))
            finally:
                os.close(fd)
        manifest_path = _embed_locked(source, out_dir, names, job, s, files, manifest_path, visible, key, meter,
                                      token)
    finally:
        for lock in held:
            lock.unlink(missing_ok=True)
    meter.finish()
    return manifest_path


def _embed_locked(source, out_dir, names, job, s, files, manifest_path, visible, key, meter, token) -> Path:
    meter.at("prepare")
    clash = [f for _, f in files if (out_dir / f).exists()] + ([manifest_path.name] if manifest_path.exists() else [])
    if clash:
        raise WouldOverwrite(clash)

    info = probe(source)
    # The film the copies are made from, fixed before it is decoded and checked again before
    # anything is published, so the manifest's hash is the file that was encoded.
    made_from = identity(source)
    source_hash = sha256(source, meter.counter("prepare", source.stat().st_size, 0, 0.8))
    chain = source_chain(info, s.pre_filter)
    check_filters(chain)            # before any work: a filter this ffmpeg lacks stops here, by its name
    w, h = even_size(info)
    seg_frames = max(2 * s.ramp_frames + 2, round(s.seg_seconds * float(info.fps)))
    key = key or new_key()
    gw, gh = pt.grid_size(w, h)

    # Bits for the longest the source could be; the manifest keeps the real count.
    n_tiles = s.tiles_x * s.tiles_y
    max_segs = math.ceil((info.duration * float(info.fps) + 10 * float(info.fps)) / seg_frames) + 1
    tiles = pt.tile_windows(gw, gh, s.tiles_x, s.tiles_y)
    p = biases(key, max_segs * n_tiles, s.tardos_cutoff)

    parts: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="selamark_") as tmp:
        recipients, jobs, codes, exclude = [], [], [], []
        tick = meter.counter("prepare", len(names), 0.8, 1.0)
        for (rid, fname), name in zip(files, names):
            tick()
            png = None
            if visible:
                png = Path(tmp) / f"{rid}.png"
                exclude += render_visible(name, (w, h), s, png)
            part = out_dir / f"{fname}.{token}.partial"
            parts.append(part)
            recipients.append(Recipient(rid, name, fname))
            codes.append(np.where(codeword(key, rid, p), 1.0, -1.0).astype(np.float32).reshape(max_segs, n_tiles))
            jobs.append((part, png))
        # All copies share the exclusion union, so no copy's mark sits under any name card.
        keep = pt.keep_mask(gw, gh, exclude)
        published: list[Path] = []
        wrote_manifest = False
        try:
            counts = set()
            # Batches of even size: a small last batch would leave the encoders waiting on the marking.
            batches = math.ceil(len(jobs) / max(1, s.parallel))
            b = math.ceil(len(jobs) / batches)
            frames_guess = max(1, round(info.duration * float(info.fps)))
            for i in range(0, len(jobs), b):
                k = i // b
                try:
                    cnt, rms = _encode_batch(source, chain, (w, h), info, jobs[i:i + b], np.stack(codes[i:i + b]),
                                             key, s, keep, tiles, seg_frames, max_segs,
                                             meter.counter("encode", frames_guess, k / batches, (k + 1) / batches,
                                                           range(i, min(i + b, len(jobs)))))
                except (EncoderFailed, OSError) as e:
                    if (full := _disk_full(out_dir, str(e))) is None:
                        raise
                    raise full from e
                counts.add(cnt)
                if i == 0:
                    markable = int(np.sum(rms >= MIN_MARK_RMS))
                    need = min(len(rms), max(MIN_MARKABLE_SEGS, math.ceil(0.25 * len(rms))))
                    if markable < need:
                        raise Unmarkable(
                            f"source leaves no room for the hidden mark: {markable} of {len(rms)} seconds "
                            f"can carry it, {need} needed (black, flat or almost white picture)", markable, len(rms))
            if len(counts) != 1:
                raise RuntimeError(f"source decoded to different lengths: {sorted(counts)}")
            n = counts.pop()
            # Each copy is read twice (frame count, hash).
            tick = meter.counter("verify", 2 * sum(f.stat().st_size for f in parts))
            for part in parts:
                tick(0)
                got = frame_count(part)
                if got != n:
                    raise RuntimeError(f"{part.name}: {got} frames written, expected {n}")
                tick(part.stat().st_size)
            for r, part in zip(recipients, parts):
                r.sha256 = sha256(part, tick)
            if len({r.sha256 for r in recipients}) != len(recipients):
                raise Unmarkable("two copies came out byte-identical (the picture leaves no room for the "
                                 "hidden mark, e.g. black or flat); they could not be told apart")
            if identity(source) != made_from:
                raise SourceChanged(source)
            meter.at("publish")
            m = Manifest(MANIFEST_VERSION, job, key.hex(), str(source.resolve()), source_hash, w, h,
                         f"{info.fps.numerator}/{info.fps.denominator}", n, seg_frames,
                         math.ceil(n / seg_frames) * n_tiles, exclude, asdict(s), recipients, SCHEME, chain)
            # Key first: a copy never exists without its manifest. Like a copy, it is staged under the
            # run id and takes its name in one step (`publish`), so a stop leaves the run's own file or
            # a whole key file, never one that only looks like a key.
            m.save(manifest_path, exclusive=True, claim=token.encode("ascii"))
            wrote_manifest = True
            for r, part in zip(recipients, parts):
                final = out_dir / r.file
                publish(part, final, token.encode("ascii"))     # fails rather than overwrite
                published.append(final)
        except BaseException:
            # Leave nothing half done: no stray parts, no copies without a manifest, and no
            # manifest whose copies are missing. Only what this run made is removed.
            for f in parts + published:
                f.unlink(missing_ok=True)
            if wrote_manifest:
                manifest_path.unlink(missing_ok=True)
            raise
    return manifest_path
