"""ffmpeg plumbing: probe, one shared normalisation chain, raw frame readers and encoders.

Embed and detect read the source through the same chain (display orientation, interlace,
constant frame rate, even size, optional pre-filter), recorded in the manifest, so both count
the very same frames.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np

from .errors import FilterUnavailable, NoFfmpeg, NotAVideo, UnreadableVideo, UnsafeChain

MP4_AUDIO = {"aac", "mp3", "ac3", "eac3", "alac", "opus"}

# Windows: no console window flashes up. Elsewhere: children leave the terminal's process
# group, so Ctrl+C reaches only selamark, which cancels and then stops its own children.
_SPAWN = dict(creationflags=subprocess.CREATE_NO_WINDOW) if sys.platform == "win32" else dict(process_group=0)


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, **_SPAWN, **kw)


def _popen(cmd: list[str], **kw) -> subprocess.Popen:
    return subprocess.Popen(cmd, **_SPAWN, **kw)


class StderrTail:
    """A child's stderr, read on a thread as it comes, keeping only its last `limit` bytes.

    A pipe nobody reads fills up (4 KB on Windows, 64 KB on Linux) and then stops the child at
    its next message: an ffmpeg with a warning per frame would freeze a long render for ever.
    The tail is for the error message when the child fails."""

    def __init__(self, stream, limit: int = 1 << 14):
        self._buf, self._limit = bytearray(), limit
        self._thread = threading.Thread(
            target=self._read, args=(stream,), daemon=True, name="selamark-stderr"
        )
        self._thread.start()

    def _read(self, stream) -> None:
        read = getattr(stream, "read1", None)
        try:
            for chunk in iter(lambda: read(1 << 16), b"") if read else [stream.read()]:
                self._buf += chunk
                if len(self._buf) > 2 * self._limit:
                    del self._buf[: -self._limit]
        except (OSError, ValueError):  # closed under us: the child is gone
            pass
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def text(self, timeout: float = 5.0) -> str:
        """The last of what the child said, once it has finished saying it."""
        self._thread.join(timeout)
        return bytes(self._buf[-self._limit :]).decode(errors="replace").strip()


def bundle_dirs() -> list[Path]:
    """Where a frozen (PyInstaller) app keeps its own ffmpeg."""
    if not getattr(sys, "frozen", False):
        return []
    exe = Path(sys.executable).resolve().parent
    dirs = [Path(getattr(sys, "_MEIPASS", exe)), exe]
    if sys.platform == "darwin":  # Underprint.app/Contents/MacOS/selamark
        dirs += [exe.parent / "Frameworks", exe.parent / "Resources"]
    return dirs


@lru_cache(maxsize=1)
def ffmpeg_paths() -> tuple[str, str]:
    """(ffmpeg, ffprobe) in use: $SELAMARK_FFMPEG_DIR, then beside a frozen app, then PATH."""
    names = [t + (".exe" if sys.platform == "win32" else "") for t in ("ffmpeg", "ffprobe")]
    env = os.environ.get("SELAMARK_FFMPEG_DIR")
    if env:
        ff, fp = (Path(env) / n for n in names)
        if not (ff.is_file() and fp.is_file()):
            raise NoFfmpeg(f"SELAMARK_FFMPEG_DIR is {env}, which holds no {names[0]} and {names[1]}")
        return str(ff), str(fp)
    for d in bundle_dirs():
        ff, fp = d / names[0], d / names[1]
        if ff.is_file() and fp.is_file():
            return str(ff), str(fp)
    ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not (ff and fp):
        raise NoFfmpeg(
            "ffmpeg and ffprobe not found: install ffmpeg and put it on PATH, "
            "or set SELAMARK_FFMPEG_DIR to the folder that holds them"
        )
    return ff, fp


# Video encoder arguments for a quality given as an x264 crf. VideoToolbox's q:v 75 matched
# x264 crf 17 in PSNR on a 720p test clip (41.6 dB), and q:v 65 matched crf 23.
ENCODERS: dict[str, Callable[[int], list[str]]] = {
    "x264": lambda crf: ["-c:v", "libx264", "-crf", str(crf), "-preset", "medium"],
    "nvenc": lambda crf: [
        "-c:v",
        "h264_nvenc",
        "-preset",
        "p6",
        "-rc",
        "vbr",
        "-cq",
        str(crf + 2),
        "-b:v",
        "0",
    ],
    "videotoolbox": lambda crf: [
        "-c:v",
        "h264_videotoolbox",
        "-profile:v",
        "high",
        "-q:v",
        str(min(100, max(1, round(75 - 1.6 * (crf - 17))))),
    ],
}


@lru_cache(maxsize=1)
def available_encoders() -> list[str]:
    """The encoders that work on this machine, each proven by a real one-frame encode."""
    ok = []
    for name, args in ENCODERS.items():
        cmd = [
            ffmpeg_paths()[0],
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=256x144:r=24",
            "-frames:v",
            "1",
            *args(17),
            "-pix_fmt",
            "yuv420p",
            "-f",
            "null",
            "-",
        ]
        try:
            if _run(cmd, capture_output=True, timeout=60).returncode == 0:
                ok.append(name)
        except subprocess.TimeoutExpired:
            pass
    return ok


@lru_cache(maxsize=1)
def available_filters() -> frozenset[str]:
    """The filters the ffmpeg in use has (`ffmpeg -filters`)."""
    out = _run(
        [ffmpeg_paths()[0], "-hide_banner", "-filters"], capture_output=True, text=True, timeout=60
    ).stdout
    return frozenset(m.group(1) for m in re.finditer(r"^ [T.][S.] (\S+)", out, re.M))


def chain_filters(chain: str) -> list[str]:
    """The names of the filters in a filter chain or graph, in order: "[in]scale=w=1:h=2[a];[a]
    drawtext=text='x, y'" gives scale and drawtext. Commas and semicolons inside quotes, after a
    backslash or inside a link label do not split it."""
    parts, cur, quoted, label, i = [], [], False, False, 0
    while i < len(chain):
        c = chain[i]
        if c == "\\" and i + 1 < len(chain):
            cur.append(chain[i : i + 2])
            i += 2
            continue
        if c == "'":
            quoted = not quoted
        elif not quoted and c == "[":
            label = True
        elif not quoted and c == "]":
            label = False
        elif not quoted and not label and c in ",;":
            parts.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    parts.append("".join(cur))
    names = []
    for part in parts:
        m = re.match(r"\s*(?:\[[^\]]*\]\s*)*([A-Za-z0-9_]+)", part)
        if m:
            names.append(m.group(1))
    return names


def check_filters(chain: str) -> None:
    """Stop with FilterUnavailable, naming them, if `chain` uses filters the ffmpeg in use lacks."""
    have = available_filters()
    missing = [n for n in dict.fromkeys(chain_filters(chain)) if n not in have]
    if missing:
        raise FilterUnavailable(missing)


# The filters a picture chain may name. A key file comes from outside, and its chain goes to ffmpeg as a
# filter graph: a filter such as movie, metadata (file=), drawtext (textfile=) or sendcmd reads or writes
# files on this computer. Allowed: what Underprint writes itself (bwdif, fps, crop; setpts for a saved
# reference), and picture filters a Pre-filter may clean a master with that read and write no file, load
# no code and take one input (each one's options checked with `ffmpeg -h filter=NAME`, FFmpeg 8.1).
SAFE_FILTERS = frozenset(
    {
        # what Underprint writes (source_chain, reference.read_chain) and the readers append
        "bwdif", "fps", "crop", "setpts", "scale", "format",
        # deinterlacing and time
        "yadif", "w3fdif", "kerndeint", "estdif", "framerate", "trim", "fieldorder", "setfield", "null", "copy",
        # shape
        "pad", "hflip", "vflip", "transpose", "rotate", "setsar", "setdar", "fillborders", "lenscorrection",
        # colour
        "eq", "hue", "colorbalance", "colorchannelmixer", "colorlevels", "colorspace", "colormatrix",
        "colortemperature", "exposure", "vibrance", "lutyuv", "lutrgb", "lut", "negate", "zscale", "tonemap",
        "setparams",
        # clean-up
        "delogo", "drawbox", "hqdn3d", "nlmeans", "atadenoise", "removegrain", "unsharp", "gblur", "boxblur",
        "avgblur", "smartblur", "deblock", "dctdnoiz", "median", "bilateral", "cas", "deflicker", "chromanr",
        "gradfun", "deband",
    }
)  # fmt: skip
# Option names that read or write a file in any filter: refused even on an allowed filter.
FILE_OPTIONS = frozenset(
    {"file", "filename", "textfile", "fontfile", "fontsdir", "stats_file", "log_path", "psfile", "plot",
     "model", "weights", "result", "input", "movie", "amovie", "commands"}
)  # fmt: skip
# The signs a chain may hold: no quotes, escapes, link labels or ';', so it splits here as ffmpeg splits it.
_CHAIN_SIGNS = re.compile(r"[A-Za-z0-9_ .,:=+\-*/()@#^]*")
_FILTER = re.compile(r"\s*([A-Za-z0-9_]+)(?:@[A-Za-z0-9_]+)?\s*(?:=(.*))?", re.DOTALL)
_OPTION_NAME = re.compile(r"\s*[A-Za-z_][A-Za-z0-9_]*\s*")


def chain_problem(chain: object) -> str | None:
    """What makes a picture chain one Underprint does not run, as the end of a sentence (None: it may run).
    A chain is a list of filters joined by commas, each `name`, `name=a:b` or `name=key=value:...`, of
    the filters in SAFE_FILTERS; quotes, backslashes, link labels and ';' are refused, so the chain read
    here is the graph ffmpeg reads."""
    if not isinstance(chain, str):
        return "they are not text"
    if not chain.strip():
        return None
    if not _CHAIN_SIGNS.fullmatch(chain):
        sign = next(c for c in chain if not _CHAIN_SIGNS.fullmatch(c))
        return f"they hold the sign {sign!r}, which Underprint does not read in a picture filter"
    for part in chain.split(","):
        m = _FILTER.fullmatch(part)
        if not m:
            return f"“{part.strip()}” is not a filter" if part.strip() else "one of them is empty"
        name, args = m.group(1), m.group(2)
        if name not in SAFE_FILTERS:
            return (
                f"they use the filter “{name}”, which Underprint does not run: only filters that change the "
                "picture and read or write no file are allowed"
            )
        for option in (args or "").split(":") if args is not None else ():
            if "=" not in option:
                continue
            key, value = option.split("=", 1)
            if not _OPTION_NAME.fullmatch(key) or "=" in value:
                return f"the option “{option.strip()}” of “{name}” can't be read"
            if key.strip().lower() in FILE_OPTIONS:
                return f"the option “{key.strip()}” of “{name}” reads or writes a file"
    return None


def check_chain(chain: str) -> None:
    """Stop with UnsafeChain if `chain` is not one Underprint runs (`chain_problem`)."""
    if why := chain_problem(chain):
        raise UnsafeChain(why)


@dataclass
class Info:
    width: int  # as displayed (rotation applied)
    height: int
    fps: Fraction  # average frame rate
    duration: float
    has_audio: bool
    audio_codec: str | None
    interlaced: bool
    color: dict
    sar: Fraction = Fraction(1)  # pixel shape, as displayed
    av_delay: float = 0.0  # seconds the picture starts after the sound (negative: before)
    sound_tracks: int = 0  # how many sound tracks the file has (a copy keeps the first)


def _rotation(v: dict) -> int:
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    if not rot and "rotate" in (v.get("tags") or {}):
        rot = int(v["tags"]["rotate"])
    return rot % 360


def _seconds(value) -> float:
    """A length as ffprobe gives it: seconds ("12.5"), or a Matroska tag ("00:01:02.500000000");
    0 when it says nothing ("N/A", missing)."""
    if value in (None, "", "N/A"):
        return 0.0
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass
    m = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)", str(value).strip())
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def probe(path: str | Path) -> Info:
    run = _run(
        [ffmpeg_paths()[1], "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
    )
    if run.returncode:
        raise NotAVideo(Path(path), f"ffprobe cannot read it: {run.stderr.strip()[-300:]}")
    d = json.loads(run.stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise NotAVideo(Path(path), "no video stream")
    fps = Fraction(0)
    for k in ("avg_frame_rate", "r_frame_rate"):
        if v.get(k) and v[k] != "0/0" and Fraction(v[k]) > 0:
            fps = Fraction(v[k]).limit_denominator(1001)
            break
    if fps <= 0:
        raise NotAVideo(Path(path), "no frame rate")
    w, h = int(v["width"]), int(v["height"])
    sar = Fraction(1)
    if v.get("sample_aspect_ratio") not in (None, "0:1", "1:1", "N/A"):
        sar = Fraction(*map(int, v["sample_aspect_ratio"].split(":")))
    if _rotation(v) in (90, 270):
        w, h, sar = h, w, 1 / sar
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    delay = 0.0
    if a is not None and "start_time" in v and "start_time" in a:
        delay = float(v["start_time"]) - float(a["start_time"])
    color = {
        k: v[k]
        for k in ("color_primaries", "color_transfer", "color_space", "color_range")
        if v.get(k) and v[k] != "unknown"
    }
    # The container's length; some files (raw streams, some Matroska) give it only on the stream.
    tags = {k.lower(): t for k, t in (v.get("tags") or {}).items()}
    duration = (
        _seconds(d.get("format", {}).get("duration"))
        or _seconds(v.get("duration"))
        or _seconds(tags.get("duration"))
    )
    return Info(
        w,
        h,
        fps,
        duration,
        a is not None,
        a["codec_name"] if a else None,
        v.get("field_order", "progressive") not in ("progressive", "unknown", None),
        color,
        sar,
        delay if abs(delay) >= 0.001 else 0.0,
        sum(1 for s in d["streams"] if s["codec_type"] == "audio"),
    )


def frame_count(path: str | Path) -> int:
    """Video frames in a file, counted from its packets (no decode)."""
    out = _run(
        [
            ffmpeg_paths()[1],
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_packets",
            "-show_entries",
            "stream=nb_read_packets",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    return int(out.strip().split(",")[0])


def source_chain(info: Info, pre_filter: str | None = None) -> str:
    """The normalisation applied to a source before marking, and to the original when detecting."""
    f = []
    if info.interlaced:
        f.append("bwdif=mode=send_frame")
    f.append(f"fps={info.fps.numerator}/{info.fps.denominator}")
    if pre_filter:
        f.append(pre_filter)
    if info.width % 2 or info.height % 2:
        f.append(f"crop={info.width // 2 * 2}:{info.height // 2 * 2}:0:0")
    return ",".join(f)


def even_size(info: Info) -> tuple[int, int]:
    return info.width // 2 * 2, info.height // 2 * 2


def working_size(info: Info, width: int) -> tuple[int, int]:
    w = min(width, info.width) // 2 * 2
    h = max(2, round(w * info.height / info.width / 2) * 2)
    return w, h


def read_yuv(
    path: str | Path,
    chain: str,
    size: tuple[int, int],
    start: float | None = None,
    check: bool = True,
    threads: int | None = None,
) -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Yield (Y, U, V) uint8 planes, yuv420p, after `chain` then scaling to `size` if needed.

    `chain` must leave the picture at its natural (even) size; scaling is appended here.
    `threads` caps the decoder (the same frames, more slowly), for a read beside other work.
    Raises if ffmpeg fails, so a truncated decode never passes for a whole file.
    """
    check_chain(chain)  # never a chain Underprint does not run, whoever made it
    w, h = size
    filters = [chain] if chain else []
    filters += [f"scale={w}:{h}:flags=area", "format=yuv420p"]
    cmd = [ffmpeg_paths()[0], "-v", "error", "-nostdin"]
    if start:
        cmd += ["-ss", f"{start:.6f}"]
    if threads:
        cmd += ["-threads", str(threads), "-filter_threads", "1"]
    cmd += ["-i", str(path), "-map", "0:v:0", "-vf", ",".join(filters), "-f", "rawvideo", "-"]
    proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 22)
    err = StderrTail(proc.stderr)
    ysz, csz = w * h, (w // 2) * (h // 2)
    finished = False
    try:
        while True:
            buf = proc.stdout.read(ysz + 2 * csz)
            if len(buf) < ysz + 2 * csz:
                finished = True
                break
            a = np.frombuffer(buf, np.uint8)
            yield (
                a[:ysz].reshape(h, w),
                a[ysz : ysz + csz].reshape(h // 2, w // 2),
                a[ysz + csz :].reshape(h // 2, w // 2),
            )
    finally:
        rc = None
        if finished:  # the picture ended: ffmpeg may still be closing, let it exit
            try:
                rc = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if rc is None:  # stopped early (cancel, an error, enough frames read)
            proc.kill()
            rc = proc.wait()
        proc.stdout.close()
    if finished and check and rc != 0:
        raise UnreadableVideo(Path(path), err.text()[-400:])


def read_luma(
    path: str | Path,
    chain: str,
    size: tuple[int, int],
    start: float | None = None,
    threads: int | None = None,
) -> Iterator[np.ndarray]:
    for y, _, _ in read_yuv(path, chain, size, start, threads=threads):
        yield y


def grab_frame(
    path: str | Path,
    t_seconds: float,
    size: tuple[int, int],
    pre_filter: str | None = None,
    info: Info | None = None,
) -> np.ndarray:
    """The RGB frame (h, w, 3) at `t_seconds`, read through the source chain embed uses and
    scaled to `size`. Seeks before decoding, so any point of a long film comes back quickly.
    `info` is the file's `probe`, when the caller already holds it."""
    if info is None:
        info = probe(path)
    w, h = size
    chain = source_chain(info, pre_filter)
    check_chain(chain)
    vf = f"{chain},scale={w}:{h}:flags={'area' if w <= info.width else 'bicubic'},format=rgb24"
    out = _run(
        [
            ffmpeg_paths()[0],
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{max(0.0, t_seconds):.6f}",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
    )
    if out.returncode != 0 or len(out.stdout) < w * h * 3:
        raise ValueError(
            f"{path}: no frame at {t_seconds:.3f} s "
            f"{out.stderr.decode(errors='replace').strip()[-300:]}".rstrip()
        )
    return np.frombuffer(out.stdout, np.uint8, w * h * 3).reshape(h, w, 3)


def open_encoder(
    out: Path,
    size: tuple[int, int],
    info: Info,
    audio_from: Path | None,
    overlay_png: Path | None,
    encoder: str = "x264",
    crf: int = 17,
    sound: Path | None = None,
) -> subprocess.Popen:
    """Start an ffmpeg encoder that takes raw yuv420p frames on stdin. Its stderr is a pipe the
    caller must drain while it writes (`StderrTail`). `sound`, if given, is this copy's own sound
    track, already encoded (a marked sound): it takes the place of `audio_from`'s first track, as it
    is, starting where that track starts."""
    w, h = size
    fps = info.fps
    cmd = [ffmpeg_paths()[0], "-v", "error", "-y"]
    if audio_from and info.av_delay > 0:  # keep the source's sync offset
        cmd += ["-itsoffset", f"{info.av_delay:.6f}"]
    cmd += [
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        f"{w}x{h}",
        "-framerate",
        f"{fps.numerator}/{fps.denominator}",
        "-i",
        "-",
    ]
    n = 1
    fc = None
    vmap = "0:v"
    if overlay_png:
        cmd += ["-i", str(overlay_png)]
        vmap, fc = "[v]", "[0:v][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
        n += 1
    if sound:
        # Its first sample is the source track's first sample: placed as that one is (below).
        if info.av_delay < 0:
            cmd += ["-itsoffset", f"{-info.av_delay:.6f}"]
        cmd += ["-i", str(sound)]
    elif audio_from:
        # The audio keeps the source's own timestamps (ffmpeg shifts each input so it starts
        # at its earliest stream), so sound that starts after the picture is already late.
        cmd += ["-i", str(audio_from)]
    if fc:
        cmd += ["-filter_complex", fc]
    cmd += ["-map", vmap]
    if sound:
        cmd += ["-map", f"{n}:a:0", "-c:a", "copy"]
    elif audio_from:
        cmd += ["-map", f"{n}:a:0?"]
        cmd += ["-c:a", "copy"] if info.audio_codec in MP4_AUDIO else ["-c:a", "aac", "-b:a", "256k"]
        # No -shortest: it would drop the last video frames whenever the audio ends first.
    cmd += ENCODERS[encoder](crf)
    for k, flag in (
        ("color_primaries", "-color_primaries"),
        ("color_transfer", "-color_trc"),
        ("color_space", "-colorspace"),
        ("color_range", "-color_range"),
    ):
        if k in info.color:
            cmd += [flag, info.color[k]]
    if info.sar != 1:  # keep the display shape (e.g. 720x576 shown 16:9)
        dar = Fraction(w * info.sar.numerator, h * info.sar.denominator)
        cmd += ["-aspect", f"{dar.numerator}:{dar.denominator}"]
    cmd += ["-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", str(out)]
    return _popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 22)


# ---------- sound ----------

SOUND_RATE = 48000  # a marked sound is worked on and encoded at this rate
LAYOUTS = {1: "mono", 2: "stereo", 3: "3.0", 4: "4.0", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}


@dataclass
class Sound:
    """A file's first sound track."""

    channels: int
    layout: str  # ffmpeg's name for its channel layout ("stereo", "5.1(side)"), or ""
    rate: int
    codec: str
    start: float  # where its first sample is, in seconds from the file's start
    duration: float
    tracks: int  # how many sound tracks the file has


def probe_sound(path: str | Path) -> Sound | None:
    """The first sound track of a file, or None when it has none."""
    run = _run(
        [
            ffmpeg_paths()[1],
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-select_streams",
            "a",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if run.returncode:
        raise NotAVideo(Path(path), f"ffprobe cannot read it: {run.stderr.strip()[-300:]}")
    d = json.loads(run.stdout)
    streams = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
    if not streams:
        return None
    a = streams[0]
    try:
        channels = int(a.get("channels") or 0)
        rate = int(a.get("sample_rate") or 0)
    except ValueError:
        channels = rate = 0
    if channels <= 0 or rate <= 0:
        return None
    file_start = _seconds(d.get("format", {}).get("start_time"))
    start = float(a["start_time"]) - file_start if a.get("start_time") not in (None, "N/A") else 0.0
    duration = _seconds(a.get("duration")) or _seconds(d.get("format", {}).get("duration"))
    return Sound(
        channels,
        a.get("channel_layout") or "",
        rate,
        a.get("codec_name") or "",
        max(0.0, start),
        duration,
        len(streams),
    )


def sound_reader(
    path: str | Path, sound: Sound, rate: int = SOUND_RATE, block: int = SOUND_RATE
) -> Iterator[np.ndarray]:
    """The first sound track decoded from its first sample, at `rate`, its own channels kept:
    (n, channels) float32 blocks of `block` samples (the last may be shorter). Raises if ffmpeg
    fails, so a truncated decode never passes for a whole track."""
    cmd = [
        ffmpeg_paths()[0],
        "-v",
        "error",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-f",
        "f32le",
        "-ar",
        str(rate),
        "-",
    ]
    proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 20)
    err = StderrTail(proc.stderr)
    size = 4 * sound.channels
    finished = False
    try:
        while True:
            buf = proc.stdout.read(block * size)
            if buf:
                n = len(buf) // size
                yield np.frombuffer(buf[: n * size], "<f4").reshape(n, sound.channels)
            if len(buf) < block * size:
                finished = True
                break
    finally:
        rc = None
        if finished:
            try:
                rc = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if rc is None:
            proc.kill()
            rc = proc.wait()
        proc.stdout.close()
    if finished and rc != 0:
        raise UnreadableVideo(Path(path), err.text()[-400:])


SEEK_LEAD = 0.25  # s decoded and dropped before a sought stretch: the decoder settles


def read_sound(path: str | Path, sound: Sound, first: int, count: int, rate: int = SOUND_RATE) -> np.ndarray:
    """Samples `first` to `first + count - 1` of the first sound track at `rate` (counted from its
    first sample, as `sound_reader` counts them), (n, channels) float32; fewer past its end. Only
    that stretch is decoded: the file is sought to just before it."""
    first, count = max(0, int(first)), max(0, int(count))
    cmd = [ffmpeg_paths()[0], "-v", "error", "-nostdin"]
    at = sound.start + first / rate
    drop = first
    if first / rate > 2 * SEEK_LEAD:
        cmd += ["-ss", f"{at - SEEK_LEAD:.6f}"]
        drop = round(SEEK_LEAD * rate)
    cmd += [
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-t",
        f"{(drop + count) / rate + 0.1:.6f}",
        "-f",
        "f32le",
        "-ar",
        str(rate),
        "-",
    ]
    run = _run(cmd, capture_output=True)
    if run.returncode:
        raise UnreadableVideo(Path(path), run.stderr.decode(errors="replace").strip()[-400:])
    n = len(run.stdout) // (4 * sound.channels)
    x = np.frombuffer(run.stdout[: n * 4 * sound.channels], "<f4").reshape(n, sound.channels)
    return x[drop : drop + count]


def open_sound_encoder(
    out: Path, channels: int, layout: str, bitrate: str, rate: int = SOUND_RATE
) -> subprocess.Popen:
    """Start an ffmpeg AAC encoder that takes (n, channels) float32 samples at `rate` on stdin and
    writes an MP4 sound track. Its stderr is a pipe the caller must drain (`StderrTail`)."""
    cmd = [
        ffmpeg_paths()[0],
        "-v",
        "error",
        "-y",
        "-f",
        "f32le",
        "-ar",
        str(rate),
        "-ch_layout",
        layout or LAYOUTS.get(channels, f"{channels}c"),
        "-i",
        "-",
        "-c:a",
        "aac",
        "-b:a",
        bitrate,
        "-f",
        "mp4",
        str(out),
    ]
    return _popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 20)
