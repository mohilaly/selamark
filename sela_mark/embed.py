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
import threading
import unicodedata
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import audio
from . import pattern as pt
from .errors import (
    BadJobName,
    DamagedKeyFile,
    DiskFull,
    EncoderFailed,
    JobLocked,
    KeysInsideCopies,
    OtherScheme,
    SourceChanged,
    Unmarkable,
    WouldOverwrite,
    WrongDuration,
)
from .keys import SCHEME, biases, codeword
from .progress import CancelToken, Meter, Reporter
from .video import (
    ENCODERS,
    SOUND_RATE,
    Sound,
    StderrTail,
    chain_problem,
    check_chain,
    check_filters,
    even_size,
    frame_count,
    open_encoder,
    open_sound_encoder,
    probe,
    probe_sound,
    read_yuv,
    sound_reader,
    source_chain,
)

MANIFEST_VERSION = 2
MIN_MARK_RMS = 0.25  # grey levels: a second below this carries almost no hidden mark
MIN_MARKABLE_SEGS = 8  # and at least this many seconds (or 25%, or all of a short clip) must carry it
STAGES = {
    "prepare": 1,
    "encode": 92,
    "verify": 6,
    "publish": 1,
    "reference": 4,
}  # rough share of the time each takes
LOW_SPACE = 256 << 20  # bytes: an encoder that stops with less than this free most likely ran out of room
NO_SPACE = ("no space left", "not enough space", "enospc", "disk quota exceeded")
SOUND_VERSION = 1  # how a marked sound is described in the key file (settings["audio"])
SOUND_SHARE = 0.1  # of a batch's encode, the share its sound takes, when the sound is marked


@dataclass
class Settings:
    seg_seconds: float = 1.0
    alpha: float = 1.2  # mark strength, in 8-bit luma levels (RMS before masking)
    ramp_frames: int = 3
    tardos_cutoff: float = 0.05
    tiles_x: int = 2  # each tile carries its own bit per segment
    tiles_y: int = 2
    pre_filter: str | None = None  # ffmpeg filter applied to the source first, e.g. delogo=...
    header: str | None = None  # small line above the name
    footer: str | None = None  # line in the bottom bar; {name} is replaced
    encoder: str = "x264"  # a key of video.ENCODERS: x264, nvenc, videotoolbox
    crf: int = 17
    parallel: int = 8  # encoders fed by one decode
    font_bold: str | None = None  # font files for the name, and for header and footer;
    font_regular: str | None = None  # None: the bundled IBM Plex Sans Arabic
    # The visible card: where the name sits, how big, how strong, and when it shows.
    card_x: float = 0.176  # the name's centre, as a share of the width (0 left, 1 right)
    card_y: float = 0.5125  # and of the height (0 top, 1 bottom); the header sits above it
    card_both: bool = True  # a second name, mirrored on the opposite side
    card_size: int = 100  # percent: at 100 the name is 11% of the picture's height
    card_opacity: int = 41  # percent, the name's; header and footer stay a little stronger
    card_show_s: float = 0.0  # 0: all the time. Else it shows for this long ...
    card_every_s: float = 0.0  # ... at the start of every stretch this long,
    card_fade_s: float = 0.5  # fading in and out over this long (0: it cuts)
    save_reference: bool = True  # save a small encrypted reference of the film beside the key file
    audio: bool = False  # also mark the first sound track (re-encoded as AAC); off: copied as it is


CARD_SIZES, CARD_OPACITIES = (25, 400), (5, 100)  # percent
CARD_MEET = 0.05  # two names nearer the middle than this are drawn as one, in the middle


def check_card(s: Settings) -> None:
    """Refuse a card setting out of range, by name, before anything is drawn or encoded."""
    bad = []
    numbers = (s.card_x, s.card_y, s.card_size, s.card_opacity, s.card_show_s, s.card_every_s, s.card_fade_s)
    try:
        fine = all(isinstance(v, (int, float)) and math.isfinite(v) for v in numbers)
    except OverflowError:  # a whole number too large to be a float
        fine = False
    if not fine:
        raise ValueError("the visible card's settings: every card_ value must be a finite number")
    if not (0 <= s.card_x <= 1 and 0 <= s.card_y <= 1):
        bad.append("card_x and card_y run from 0 to 1")
    if not CARD_SIZES[0] <= s.card_size <= CARD_SIZES[1]:
        bad.append(f"card_size runs from {CARD_SIZES[0]} to {CARD_SIZES[1]} percent")
    if not CARD_OPACITIES[0] <= s.card_opacity <= CARD_OPACITIES[1]:
        bad.append(f"card_opacity runs from {CARD_OPACITIES[0]} to {CARD_OPACITIES[1]} percent")
    if s.card_show_s < 0 or s.card_fade_s < 0:
        bad.append("card_show_s and card_fade_s cannot be negative")
    elif s.card_show_s > 0:
        if s.card_every_s <= s.card_show_s:
            bad.append("card_every_s must be longer than card_show_s (or card_show_s 0: all the time)")
        if 2 * s.card_fade_s > s.card_show_s:
            bad.append("card_fade_s can be at most half of card_show_s")
    if bad:
        raise ValueError("the visible card's settings: " + "; ".join(bad))


def card_level(t: float, s: Settings) -> float:
    """How strongly the visible card shows `t` seconds into the film: 1 all the time, unless it is
    set to come and go; then 0 while it is away and in between while it fades."""
    check_card(s)
    if s.card_show_s <= 0:
        return 1.0
    u = t % s.card_every_s
    if u >= s.card_show_s:
        return 0.0
    if s.card_fade_s <= 0:
        return 1.0
    return max(0.0, min(1.0, u / s.card_fade_s, (s.card_show_s - u) / s.card_fade_s))


@dataclass
class Recipient:
    id: str
    name: str
    file: str
    sha256: str = ""


# A path a key file names may hold no control character: a NUL makes os.stat raise ValueError,
# which code that expects a missing file (OSError) does not catch.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _usable_path(p: object) -> bool:
    """A path the file system takes on every system SELAMARK runs on: no control character, and
    encodable as macOS and Linux encode a name (UTF-8, surrogateescape), so a lone surrogate such as
    JSON's \\ud800 cannot make os.stat raise UnicodeEncodeError (a ValueError) there."""
    if not isinstance(p, str) or _CONTROL.search(p):
        return False
    try:
        p.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return False
    return True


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
    chain: str = ""  # ffmpeg normalisation applied to the source (see video.py)
    # The film's saved reference beside the key file (sela_mark/reference.py): its file name, SHA-256 and
    # size as saved, the SHA-256 of what it holds, the chain to read it with, and its picture size. None:
    # the job has none (made before it, or with it switched off); such a key file is written as before.
    reference: dict | None = None

    def save(self, path: Path, exclusive: bool = False, claim: bytes = b"") -> None:
        """Write the key file. `exclusive`: never over a file already there (`publish`; `claim` is the
        run id). It is staged beside its name as <name>.<run id>.tmp, created only if no file has
        that name, so a file a stop leaves there is provably the run's, like a partial copy."""
        run = claim.decode("ascii") if re.fullmatch(rb"[0-9a-f]{8}", claim) else os.urandom(4).hex()
        tmp = path.with_name(f"{path.name}.{run}.tmp")
        d = asdict(self)
        if d["reference"] is None:
            del d["reference"]  # a job without one reads exactly as before
        with open(tmp, "x", encoding="utf-8") as f:  # only a file this run made carries its name
            f.write(json.dumps(d, ensure_ascii=False, indent=2))
        try:
            if exclusive:
                publish(tmp, path, claim)
            else:
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def load(path: Path) -> Manifest:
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
        except (ValueError, TypeError, KeyError) as e:  # not JSON, not text, or not a job's fields
            raise DamagedKeyFile(f"it can't be read ({type(e).__name__}: {e}).", Path(path)) from e
        return m

    def check(self) -> None:
        """Every field a search or a read relies on, so a damaged key file is refused when it is
        loaded (one job's problem), never half way through a search."""
        bad = [
            k
            for k in ("width", "height", "n_frames", "seg_frames", "n_bits")
            if not isinstance(getattr(self, k), int)
            or isinstance(getattr(self, k), bool)
            or getattr(self, k) <= 0
        ]
        try:
            if not isinstance(self.fps, str) or not Fraction(self.fps) > 0:
                bad.append("fps")
        except (ValueError, ZeroDivisionError):
            bad.append("fps")
        if not isinstance(self.source_sha256, str) or not re.fullmatch(
            r"[0-9a-fA-F]{64}", self.source_sha256
        ):
            bad.append("source_sha256")
        try:
            if not bytes.fromhex(self.key_hex):
                bad.append("key_hex")
        except (TypeError, ValueError):
            bad.append("key_hex")
        if not isinstance(self.version, int) or isinstance(self.version, bool):
            bad.append("version")
        if not self.source or not _usable_path(self.source):
            bad.append("source")
        if not isinstance(self.recipients, list) or not all(
            isinstance(r, Recipient)
            and all(isinstance(v, str) for v in (r.id, r.name, r.file, r.sha256))
            and _usable_path(r.file)
            and r.id
            for r in self.recipients
        ):
            bad.append("recipients")
        if not isinstance(self.exclude, list) or not all(
            isinstance(b, list)
            and len(b) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)
            for b in self.exclude
        ):
            bad.append("exclude")
        if not (
            isinstance(self.settings, dict)
            and isinstance(self.chain, str)
            and isinstance(self.job, str)
            and self.job
            and isinstance(self.scheme, str)
        ):
            bad.append("job, settings or chain")
        else:
            bad += mark_settings_bad(self.settings)
            if not sound_described(self.settings.get("audio")):
                bad.append("the marked sound")
        if self.reference is not None:
            from .reference import check_field

            bad += check_field(self.reference)
        if bad:
            raise DamagedKeyFile(f"{', '.join(bad)} can't be read.")
        # Its chains go to ffmpeg: one that could read or write files is never run (video.SAFE_FILTERS).
        chains = [self.chain, self.settings.get("pre_filter") or ""]
        if self.reference is not None:
            chains.append(self.reference["chain"])
        for chain in chains:
            if why := chain_problem(chain):
                raise DamagedKeyFile(f"its picture filters can't be used: {why}.")

    @property
    def key(self) -> bytes:
        return bytes.fromhex(self.key_hex)

    @property
    def sound(self) -> dict | None:
        """How the job's sound was marked (`settings["audio"]`), or None when it was not."""
        a = self.settings.get("audio")
        return a if isinstance(a, dict) else None


def mark_settings_bad(s: dict) -> list[str]:
    """The settings a trace reads (detect: the pattern's tiles, the ramp, the strength, the Tardos
    cutoff) that a key file holds but that can't be read; each may be absent (its default then)."""

    def present(k: str) -> bool:
        return k in s

    def whole(v: object, lo: int, hi: int) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi

    def number(v: object) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    bad = [k for k in ("tiles_x", "tiles_y") if present(k) and not whole(s[k], 1, 64)]
    if present("ramp_frames") and not whole(s["ramp_frames"], 0, 10_000):
        bad.append("ramp_frames")
    if present("alpha") and not (number(s["alpha"]) and s["alpha"] > 0):
        bad.append("alpha")
    if present("tardos_cutoff") and not (number(s["tardos_cutoff"]) and 0 < s["tardos_cutoff"] < 0.5):
        bad.append("tardos_cutoff")
    return bad


def sound_described(a: object) -> bool:
    """Whether a key file's settings["audio"] can be read: absent or false (the sound was not
    marked), or the marked sound's description, every number of its kind."""
    if a is None or a is False:
        return True
    if not isinstance(a, dict):
        return False

    def whole(k: str, lo: int = 1) -> bool:
        v = a.get(k)
        return isinstance(v, int) and not isinstance(v, bool) and v >= lo

    def number(k: str) -> bool:
        v = a.get(k)
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    band = a.get("band")
    return (
        whole("version")
        and whole("rate")
        and whole("channels")
        and a["channels"] <= 64
        and whole("samples", 0)
        and whole("bits", 0)
        and whole("frame")
        and whole("bits_per_second")
        and whole("track", 0)
        and number("level_db")
        and number("cutoff")
        and 0 < a["cutoff"] < 0.5
        and isinstance(band, list)
        and len(band) == 2
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in band)
        and isinstance(a.get("layout", ""), str)
        and isinstance(a.get("bitrate", ""), str)
    )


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
        if err in (80, 183):  # ERROR_FILE_EXISTS, ERROR_ALREADY_EXISTS
            raise FileExistsError(errno.EEXIST, "File exists", d)
        raise ctypes.WinError(err)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        fn = getattr(libc, "renamex_np", None)
        args = (os.fsencode(s), os.fsencode(d), ctypes.c_uint(0x4))  # RENAME_EXCL
    else:
        fn = getattr(libc, "renameat2", None)
        args = (-100, os.fsencode(s), -100, os.fsencode(d), ctypes.c_uint(1))  # AT_FDCWD, RENAME_NOREPLACE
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
        fd = os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY)  # FileExistsError if taken
        made = True
        try:
            os.write(fd, claim)
        finally:
            os.close(fd)
        os.replace(src, dst)
        made = False  # it is the file now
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
    s = re.sub(r"[^\w]+|_", "", unicodedata.normalize("NFC", name))  # letters and digits of any script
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


def _runs(used: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """The stretches of `used` (rows or columns holding ink), each widened to even bounds; those
    nearer than `gap` to each other are one."""
    at = np.flatnonzero(used)
    out: list[list[int]] = []
    for i in at:
        a, b = int(i) // 2 * 2, int(i) // 2 * 2 + 2
        if out and a - out[-1][1] < gap:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, min(b, len(used) // 2 * 2)) for a, b in out]


class _Stamp:
    """One recipient's card, ready to be laid over a frame at any strength: a card that comes and
    goes is put on by the engine itself, frame by frame (one that is always on is ffmpeg's to lay).

    Kept as the patches that hold ink: the card's luma and its alpha at full and at half size, as
    ffmpeg's own overlay sees a card on a yuv420p picture (limited range, neutral chroma)."""

    def __init__(self, card: Image.Image):
        rgba = np.asarray(card.convert("RGBA"), dtype=np.float32)
        a = rgba[..., 3] / 255
        luma = 16 + 219 / 255 * (0.299 * rgba[..., 0] + 0.587 * rgba[..., 1] + 0.114 * rgba[..., 2])
        self.patches = []
        for y0, y1 in _runs(a.any(1), 2):
            for x0, x1 in _runs(a[y0:y1].any(0), 32):
                ay = np.ascontiguousarray(a[y0:y1, x0:x1])
                ac = ay.reshape((y1 - y0) // 2, 2, (x1 - x0) // 2, 2).mean((1, 3))
                self.patches.append((y0, y1, x0, x1, ay, np.ascontiguousarray(luma[y0:y1, x0:x1]), ac))

    def over(self, planes: tuple, level: float) -> tuple:
        """The frame's planes with the card on them at `level` (0 to 1). The planes given are left
        as they are: copies share them."""
        y, u, v = (np.array(p) for p in planes)
        for y0, y1, x0, x1, ay, luma, ac in self.patches:
            part = y[y0:y1, x0:x1]
            part[...] = np.rint(part + (luma - part) * (ay * level))
            for plane in (u, v):
                part = plane[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2]
                was = part.astype(np.float32)  # not uint8: 128 less a bigger value would wrap
                part[...] = np.rint(was + (128 - was) * (ac * level))
        return y, u, v


class _Stopped(Exception):
    """An encoder stopped taking frames (its pipe broke); its own words say why."""


class _Feed:
    """One encoder and the thread that writes its frames, so the encoders take frames side by
    side instead of one after another."""

    def __init__(self, proc, stamp: _Stamp | None = None):
        self.proc, self.failed, self.stamp = proc, None, stamp
        self.err = StderrTail(proc.stderr)  # drained as it comes, so a chatty encoder never stalls
        self._q: queue.Queue = queue.Queue(maxsize=4)
        self._thread = threading.Thread(target=self._write, daemon=True)
        self._thread.start()

    def _write(self) -> None:
        while (item := self._q.get()) is not None:
            if self.failed is None:
                planes, level = item
                try:
                    if self.stamp is not None and level > 0:
                        planes = self.stamp.over(planes, level)
                    for p in planes:
                        self.proc.stdin.write(p)
                except OSError as e:
                    self.failed = e  # keep taking frames, so the decode never waits on a dead encoder

    def put(self, planes: tuple, level: float = 0.0) -> None:
        """One frame; `level` is how strongly this copy's own card (if the engine lays it) shows on it."""
        if self.failed is not None:
            raise _Stopped() from self.failed
        self._q.put((planes, level))

    def close(self, kill: bool) -> None:
        if kill:
            self.proc.kill()
        self._q.put(None)
        self._thread.join()
        try:
            self.proc.stdin.close()  # after a kill, the unwritten frames cannot be flushed
        except OSError:
            pass


def _mark_frame(y, gain, keep, pat, windows, size):
    """One decoded frame's luma marked with each distinct sign pattern, and the mark's mean
    energy on the grid."""
    gh, gw = keep.shape
    base_g = gain * pt.visibility_mask(pt.to_grid(y, gw, gh)) * keep * pat
    # cv2.add rounds half to even and saturates: exactly clip(rint(y + field), 0, 255).
    marked = [
        cv2.add(y, cv2.resize(base_g * win, size, interpolation=cv2.INTER_CUBIC), dtype=cv2.CV_8U)
        for win in windows
    ]
    return float(np.mean(base_g * base_g)), marked


def _encode_batch(
    source, chain, size, info, batch, codes, key, s, keep, tiles, seg_frames, max_segs, tick, sounds=None
):
    """One decode of the source feeding this batch's encoders; `codes` holds the batch's
    codewords (recipients, segments, tiles) and `tick` runs once per frame. `sounds`, if given,
    holds each copy's own marked sound track (else the source's is copied).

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
        seg, which, marking, u, v, level = pending.popleft()
        e, marked = marking.result()
        energy[seg] += e
        counted[seg] += 1
        for feed, k in zip(feeds, which):
            feed.put((marked[k], u, v), level)

    frames = read_yuv(source, chain, size)
    fps, timed = float(info.fps), any(stamp is not None for _, _, stamp in batch)
    broken: _Stopped | None = None
    try:
        try:
            for k, (part, png, stamp) in enumerate(batch):
                kw = {"sound": sounds[k]} if sounds else {}
                feeds.append(
                    _Feed(
                        open_encoder(
                            part, size, info, source if info.has_audio else None, png, s.encoder, s.crf, **kw
                        ),
                        stamp,
                    )
                )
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
                pending.append(
                    (
                        seg,
                        which,
                        pool.submit(_mark_frame, y, gain, keep, pat, windows, size),
                        u,
                        v,
                        card_level(n / fps, s) if timed else 0.0,
                    )
                )
                if len(pending) > workers + 2:
                    hand_over()
                n += 1
            while pending:
                hand_over()
            ok = True
        except _Stopped as e:  # an encoder stopped taking frames: its own words (below) say why
            broken = e
    finally:
        frames.close()  # stops the decoder now, not when the generator is collected
        pool.shutdown(cancel_futures=True)
        cv2.setNumThreads(threads)
        errs = []
        for feed in feeds:
            feed.close(kill=not ok)
        for feed in feeds:
            if rc := feed.proc.wait():
                errs.append(feed.err.text()[-300:] or f"exit code {rc}")
    if errs:
        said = [
            e for e in errs if not e.startswith("exit code")
        ] or errs  # the one that stopped, not those stopped after
        raise EncoderFailed(said, s.encoder) from broken
    if broken is not None:
        raise broken.__cause__
    used = counted > 0
    return n, np.sqrt(energy[used] / counted[used])


def sound_bitrate(channels: int) -> str:
    """The AAC bit rate a marked sound is encoded at: 256k for mono and stereo, 512k for more."""
    return "256k" if channels <= 2 else "512k"


def _mark_sound(
    source: Path,
    sound: Sound,
    key: bytes,
    codes: list[np.ndarray],
    outs: list[Path],
    tick: Callable[[float], None],
) -> int:
    """Decode the source's first sound track once, mark it for each of this batch's recipients
    (`codes`: their audio codewords) and encode each into its own file in `outs`. Returns the
    samples the track holds. The per-film work is done once per stretch (`audio.Marker`); per
    recipient only its signs, side by side, each on its own encoder. `tick` hears the samples
    decoded (and so the cancel token)."""
    layout = sound.layout
    encs, errs = [], []
    ok = False
    pool = ThreadPoolExecutor(max(1, len(outs)), thread_name_prefix="selamark-sound")
    reader = sound_reader(source, sound)
    n = 0

    def feed(enc, stretch, code) -> None:
        enc.stdin.write(stretch.signed(code).astype("<f4").tobytes())

    def hand_over(stretches) -> None:
        for st in stretches:
            for f in [pool.submit(feed, e, st, c) for (e, _), c in zip(encs, codes)]:
                try:
                    f.result()
                except OSError as e:  # an encoder stopped taking samples: its own words say why
                    raise _Stopped() from e

    broken = None
    try:
        try:
            for out in outs:
                proc = open_sound_encoder(out, sound.channels, layout, sound_bitrate(sound.channels))
                encs.append((proc, StderrTail(proc.stderr)))
            marker = audio.Marker(SOUND_RATE, key, sound.channels)
            for block in reader:
                tick(len(block))
                n += len(block)
                hand_over(marker.push(block))
            hand_over(marker.close())
            ok = True
        except _Stopped as e:
            broken = e
    finally:
        reader.close()
        pool.shutdown(cancel_futures=True)
        for proc, _ in encs:
            if not ok:
                proc.kill()
            try:
                proc.stdin.close()
            except OSError:
                pass
        for proc, err in encs:
            if rc := proc.wait():
                errs.append(err.text()[-300:] or f"exit code {rc}")
    if errs and (ok or broken is not None):
        said = [e for e in errs if not e.startswith("exit code")] or errs
        raise EncoderFailed(said, "aac") from broken
    if broken is not None:
        raise broken.__cause__
    return n


def sound_settings(sound: Sound, samples: int) -> dict:
    """How a job's marked sound is described in its key file (settings["audio"]): what a trace
    needs to read it."""
    return dict(
        version=SOUND_VERSION,
        track=0,
        rate=SOUND_RATE,
        channels=sound.channels,
        layout=sound.layout,
        samples=samples,
        bits=audio.n_bits(samples, SOUND_RATE),
        bits_per_second=audio.BITS_PER_SECOND,
        band=list(audio.BAND),
        level_db=audio.LEVEL_DB,
        frame=audio.FRAME_48K,
        cutoff=audio.CUTOFF,
        codec="aac",
        bitrate=sound_bitrate(sound.channels),
    )


def embed(
    source: Path,
    out_dir: Path,
    names: list[str],
    job: str,
    s: Settings,
    keys_dir: Path,
    visible: bool = True,
    key: bytes | None = None,
    progress: Reporter | None = None,
    cancel: CancelToken | None = None,
    run_id: str | None = None,
) -> Path:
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
    meter = Meter(
        STAGES if s.save_reference else {k: v for k, v in STAGES.items() if k != "reference"},
        progress,
        cancel,
    )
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
        try:
            film = identity(source)  # the film as it is before a frame of it is read
        except OSError:
            film = None  # not there: refused below, in the words it always had
        manifest_path = _embed_locked(
            source, out_dir, names, job, s, files, manifest_path, visible, key, meter, token
        )
        if s.save_reference:
            _save_reference(source, film, manifest_path, meter, cancel, token)
    finally:
        for lock in held:
            lock.unlink(missing_ok=True)
    meter.finish()
    return manifest_path


REFERENCE_NOT_SAVED = "The small reference of the film could not be saved"


def _save_reference(
    source: Path,
    film: tuple | None,
    manifest_path: Path,
    meter: Meter,
    cancel: CancelToken | None,
    token: str,
) -> None:
    """The job is made: its copies and key file are published. Now its reference is saved and named in
    the key file. A failure here never undoes the job: it is reported (the "reference" stage's message,
    starting REFERENCE_NOT_SAVED, says why) and the key file is left without one, as an older job's.

    `film` is the source's identity from before its copies were made. The reference is read from the
    source's path again: a file put there since is another film, and would be saved as this job's
    and later stand in for its original. So the source must still be that file, before the read and
    after it; otherwise no reference is kept."""
    from .errors import ReferenceNotMade
    from .progress import Cancelled
    from .reference import FILM_CHANGED, file_name, write

    meter.at("reference")
    out = manifest_path.parent / file_name(manifest_path)
    try:
        m = Manifest.load(manifest_path)
        if identity(source) != film:
            raise ReferenceNotMade(FILM_CHANGED)
        info = probe(source)
        tick = meter.counter("reference", max(info.duration, 1e-3))

        def still() -> None:
            if identity(source) != film:
                raise ReferenceNotMade(FILM_CHANGED)

        m.reference = write(source, m.chain, info, out, m.key, tick, cancel, token, before_naming=still)
        try:
            m.save(manifest_path)  # a new file put in place of the old in one step
        except OSError as e:
            out.unlink(missing_ok=True)
            if (full := _disk_full(manifest_path.parent, str(e))) is not None:
                raise full from e
            raise
    except Cancelled:
        meter.note(
            "reference", f"{REFERENCE_NOT_SAVED}: it was stopped by Cancel. The copies and the key are made."
        )
    except Exception as e:
        meter.note("reference", f"{REFERENCE_NOT_SAVED}: {e}. The copies and the key are made.")


def _embed_locked(source, out_dir, names, job, s, files, manifest_path, visible, key, meter, token) -> Path:
    meter.at("prepare")
    clash = [f for _, f in files if (out_dir / f).exists()] + (
        [manifest_path.name] if manifest_path.exists() else []
    )
    if clash:
        raise WouldOverwrite(clash)

    info = probe(source)
    # The film the copies are made from, fixed before it is decoded and checked again before
    # anything is published, so the manifest's hash is the file that was encoded.
    made_from = identity(source)
    source_hash = sha256(source, meter.counter("prepare", source.stat().st_size, 0, 0.8))
    chain = source_chain(info, s.pre_filter)
    check_filters(chain)  # before any work: a filter this ffmpeg lacks stops here, by its name
    check_chain(chain)  # and one SELAMARK does not run (a key file holding it would be refused)
    check_card(s)  # and a card setting out of range, by its own
    if bad := mark_settings_bad(asdict(s)):  # and a hidden-mark setting its key file could not hold
        raise ValueError(f"the hidden mark's settings: {', '.join(bad)} out of range")
    w, h = even_size(info)
    seg_frames = max(2 * s.ramp_frames + 2, round(s.seg_seconds * float(info.fps)))
    key = key or new_key()
    gw, gh = pt.grid_size(w, h)

    # Bits for the longest the source could be; the manifest keeps the real count.
    n_tiles = s.tiles_x * s.tiles_y
    max_segs = math.ceil((info.duration * float(info.fps) + 10 * float(info.fps)) / seg_frames) + 1
    tiles = pt.tile_windows(gw, gh, s.tiles_x, s.tiles_y)
    p = biases(key, max_segs * n_tiles, s.tardos_cutoff)
    # The sound: marked only when asked and there is one; else copied as it always was.
    sound = probe_sound(source) if s.audio and info.has_audio else None
    sound_bits = (
        audio.n_bits(round((max(info.duration, sound.duration) + 10) * SOUND_RATE), SOUND_RATE)
        if sound
        else 0
    )
    p_sound = audio.biases(key, sound_bits) if sound else None

    parts: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="selamark_") as tmp:
        recipients, jobs, codes, exclude, sound_codes, sound_parts = [], [], [], [], [], []
        tick = meter.counter("prepare", len(names), 0.8, 1.0)
        for (rid, fname), name in zip(files, names):
            tick()
            png = stamp = None
            if visible and s.card_show_s > 0:
                # A card that comes and goes: the engine lays it on each frame at that moment's strength.
                from .card import draw

                card, boxes = draw(name, (w, h), s)
                stamp, exclude = _Stamp(card), exclude + boxes
            elif visible:
                png = Path(tmp) / f"{rid}.png"
                exclude += render_visible(name, (w, h), s, png)
            part = out_dir / f"{fname}.{token}.partial"
            parts.append(part)
            recipients.append(Recipient(rid, name, fname))
            codes.append(
                np.where(codeword(key, rid, p), 1.0, -1.0).astype(np.float32).reshape(max_segs, n_tiles)
            )
            jobs.append((part, png, stamp))
            if sound:
                sound_codes.append(audio.codeword(key, rid, p_sound))
        # All copies share the exclusion union, so no copy's mark sits under any name card.
        keep = pt.keep_mask(gw, gh, exclude)
        published: list[Path] = []
        wrote_manifest = False
        try:
            counts, sound_counts = set(), set()
            # Batches of even size: a small last batch would leave the encoders waiting on the marking.
            batches = math.ceil(len(jobs) / max(1, s.parallel))
            b = math.ceil(len(jobs) / batches)
            frames_guess = max(1, round(info.duration * float(info.fps)))
            for i in range(0, len(jobs), b):
                k = i // b
                lo, hi = k / batches, (k + 1) / batches
                which = range(i, min(i + b, len(jobs)))
                sounds = None
                try:
                    if sound:
                        # Each copy's own sound first, into a partial file beside its copy, named with
                        # the run id like the copy; the picture's encoder then takes it as it is.
                        sounds = [out_dir / f"{recipients[j].file}.sound.{token}.partial" for j in which]
                        sound_parts += sounds
                        mid = lo + SOUND_SHARE * (hi - lo)
                        sound_counts.add(
                            _mark_sound(
                                source,
                                sound,
                                key,
                                sound_codes[i : i + b],
                                sounds,
                                meter.counter("encode", max(1, sound.duration * SOUND_RATE), lo, mid, which),
                            )
                        )
                        lo = mid
                    cnt, rms = _encode_batch(
                        source,
                        chain,
                        (w, h),
                        info,
                        jobs[i : i + b],
                        np.stack(codes[i : i + b]),
                        key,
                        s,
                        keep,
                        tiles,
                        seg_frames,
                        max_segs,
                        meter.counter("encode", frames_guess, lo, hi, which),
                        sounds,
                    )
                except (EncoderFailed, OSError) as e:
                    if (full := _disk_full(out_dir, str(e))) is None:
                        raise
                    raise full from e
                finally:
                    for f in sounds or []:  # in the copies now, or not needed: never left behind
                        f.unlink(missing_ok=True)
                counts.add(cnt)
                if i == 0:
                    markable = int(np.sum(rms >= MIN_MARK_RMS))
                    need = min(len(rms), max(MIN_MARKABLE_SEGS, math.ceil(0.25 * len(rms))))
                    if markable < need:
                        raise Unmarkable(
                            f"source leaves no room for the hidden mark: {markable} of {len(rms)} seconds "
                            f"can carry it, {need} needed (black, flat or almost white picture)",
                            markable,
                            len(rms),
                        )
            if len(counts) != 1:
                raise RuntimeError(f"source decoded to different lengths: {sorted(counts)}")
            if len(sound_counts) > 1:
                raise RuntimeError(f"source sound decoded to different lengths: {sorted(sound_counts)}")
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
                raise Unmarkable(
                    "two copies came out byte-identical (the picture leaves no room for the "
                    "hidden mark, e.g. black or flat); they could not be told apart"
                )
            if identity(source) != made_from:
                raise SourceChanged(source)
            meter.at("publish")
            settings = asdict(s)
            del settings["audio"]  # a job whose sound was not marked: its key file as it always was
            if sound:
                settings["audio"] = sound_settings(sound, sound_counts.pop())
            m = Manifest(
                MANIFEST_VERSION,
                job,
                key.hex(),
                str(source.resolve()),
                source_hash,
                w,
                h,
                f"{info.fps.numerator}/{info.fps.denominator}",
                n,
                seg_frames,
                math.ceil(n / seg_frames) * n_tiles,
                exclude,
                settings,
                recipients,
                SCHEME,
                chain,
            )
            # Key first: a copy never exists without its manifest. Like a copy, it is staged under the
            # run id and takes its name in one step (`publish`), so a stop leaves the run's own file or
            # a whole key file, never one that only looks like a key.
            m.save(manifest_path, exclusive=True, claim=token.encode("ascii"))
            wrote_manifest = True
            for r, part in zip(recipients, parts):
                final = out_dir / r.file
                publish(part, final, token.encode("ascii"))  # fails rather than overwrite
                published.append(final)
        except BaseException:
            # Leave nothing half done: no stray parts, no copies without a manifest, and no
            # manifest whose copies are missing. Only what this run made is removed.
            for f in parts + sound_parts + published:
                f.unlink(missing_ok=True)
            if wrote_manifest:
                manifest_path.unlink(missing_ok=True)
            raise
    return manifest_path
