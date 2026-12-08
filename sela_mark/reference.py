"""The saved reference: a small copy of the film kept with its job, so a trace can run after the original
film was moved, archived or deleted.

The detector reads the original only at its working size (`detect.WORK_W` wide), so the reference is the
source through the job's own chain (the frames every copy was made from), scaled to that size and
encoded with H.264, with the film's first sound track copied untouched, in a Matroska file. It is an
unmarked copy of the film, so it is kept as secret as the job's key: it is ENCRYPTED, and only ever
exists unencrypted for the length of one trace, in a private temporary folder that is removed after it.

The encrypted file (`seal`, `unseal`):

    header   MAGIC (16 bytes: the format and its version) | salt (16 random bytes)
    chunks   nonce (12 random bytes) | AES-256-GCM of up to CHUNK bytes | tag (16 bytes)

Every chunk but the last holds exactly CHUNK bytes. The key is HKDF-SHA256 of the job's key with the
file's salt and a fixed info string, so each file has its own key and a job's key opens no other job's
reference. Each chunk's associated data is the header, the chunk's number and whether it is the last,
so a changed byte, a chunk moved, repeated or taken from another file, and a file cut short at any point
(even between chunks) all fail with `ReferenceDamaged`. A chunk is handed out only once it is proven.

The encoder writes to a pipe, never to a file: Matroska is written as a stream when its output cannot
seek (no index at the end), which ffmpeg still seeks in quickly at this size; it also carries any sound
the source has, which MPEG-TS would not (PCM, for one).
"""
from __future__ import annotations

import contextlib
import enum
import errno
import hashlib
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Iterable, Iterator

from .errors import DiskFull, ReferenceDamaged, ReferenceFailed
from .progress import Cancelled, CancelToken, check

MAGIC = b"SELAMARK-REF\x00\x00\x00\x01"       # the format, version 1
SALT, NONCE, TAG = 16, 12, 16
HEADER_LEN = len(MAGIC) + SALT
CHUNK = 1 << 20                              # bytes of the film per sealed chunk
INFO = b"selamark saved reference v1"        # HKDF's info: a reference key is used for nothing else
PREFIX = "selamark-reference-"               # the private folders an open reference lives in
OWNER = "owner.pid"                          # in each: the process that opened it

# The encode, chosen by measurement (work notes in the commit): CRF 20 with the veryfast preset keeps
# the trace's score within a few percent of the original's and costs about 5 s per 2 minutes of 2K film
# on the PC; the quantiser ceiling (qpmax 26) is the floor under the quality, so a hard, grainy film is
# never starved of bits (x264 has no minimum bit rate in its constant-quality mode).
CRF, PRESET, QP_MAX = 20, "veryfast", 26

FIELDS = {"file": str, "sha256": str, "size": int, "plain_sha256": str, "chain": str, "width": int, "height": int}


# ---------- the encrypted format ----------


def _key(job_key: bytes, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=INFO).derive(job_key)


def _aad(header: bytes, index: int, last: bool) -> bytes:
    return header + struct.pack(">QB", index, 1 if last else 0)


def seal(parts: Iterable[bytes], out: BinaryIO, job_key: bytes, between: Callable[[], None] | None = None) -> int:
    """Encrypt the bytes `parts` gives, in order, to `out`; return the bytes written. Streamed: at most
    two chunks are held. `between` runs once per part read (a cancel check, progress)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    header = MAGIC + os.urandom(SALT)
    aes = AESGCM(_key(job_key, header[len(MAGIC):]))
    out.write(header)
    written, index, buf = len(header), 0, bytearray()

    def put(data: bytes, last: bool) -> int:
        nonce = os.urandom(NONCE)
        sealed = nonce + aes.encrypt(nonce, data, _aad(header, index, last))
        out.write(sealed)
        return len(sealed)

    for part in parts:
        if between:
            between()
        buf += part
        while len(buf) > CHUNK:                 # strictly more: the chunk that ends the film is sealed last
            written += put(bytes(buf[:CHUNK]), False)
            del buf[:CHUNK]
            index += 1
    written += put(bytes(buf), True)
    return written


def unseal(src: BinaryIO, job_key: bytes) -> Iterator[bytes]:
    """The film's bytes, chunk by chunk, each given out only once proven. `ReferenceDamaged` for a
    file that is not a reference, was changed, cut short or reordered, or is not this job's."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    header = src.read(HEADER_LEN)
    if len(header) < HEADER_LEN or not header.startswith(MAGIC[:12]):
        raise ReferenceDamaged("it is not a saved reference")
    if not header.startswith(MAGIC):
        raise ReferenceDamaged("it was saved by a later version of SELAMARK")
    aes = AESGCM(_key(job_key, header[len(MAGIC):]))
    step = NONCE + CHUNK + TAG
    index, record = 0, src.read(step)
    while True:
        if len(record) < NONCE + TAG:
            raise ReferenceDamaged("it is cut short")
        nxt = src.read(step) if len(record) == step else b""
        last = not nxt
        try:
            data = aes.decrypt(record[:NONCE], record[NONCE:], _aad(header, index, last))
        except InvalidTag:
            raise ReferenceDamaged("it was changed or cut short since it was saved, or it is another job's "
                                   "(its key does not open it)" if index == 0 else
                                   "it was changed or cut short since it was saved") from None
        yield data
        if last:
            return
        index, record = index + 1, nxt


# ---------- the key file's field ----------


def check_field(d) -> list[str]:
    """What is wrong with a key file's `reference` field (empty: nothing)."""
    if not isinstance(d, dict):
        return ["reference"]
    bad = [k for k, t in FIELDS.items() if not isinstance(d.get(k), t) or isinstance(d.get(k), bool)]
    name = d.get("file")
    if isinstance(name, str) and (not name or name in (".", "..") or any(c in name for c in "/\\:\0")
                                  or Path(name).name != name):
        bad.append("file")
    for k in ("sha256", "plain_sha256"):
        if isinstance(d.get(k), str) and not re.fullmatch(r"[0-9a-f]{64}", d[k]):
            bad.append(k)
    for k in ("size", "width", "height"):
        if isinstance(d.get(k), int) and not isinstance(d.get(k), bool) and d[k] <= 0:
            bad.append(k)
    return [f"reference {k}" for k in dict.fromkeys(bad)]


def file_name(manifest_path: Path) -> str:
    """The reference's name beside its key file: `<job>.reference` for `<job>.manifest.json`."""
    name = Path(manifest_path).name
    return (name[:-len(".manifest.json")] if name.endswith(".manifest.json") else Path(name).stem) + ".reference"


class Status(enum.Enum):
    NONE = "none"           # the job has no reference (made before it, or with it switched off)
    SAVED = "saved"         # there, of the size it was saved at (proven only when opened)
    MISSING = "missing"     # the key file names one that is not beside it
    DAMAGED = "damaged"     # there, but not of the size it was saved at


def status(manifest_path: Path) -> Status:
    """Whether a job's reference is there, at a glance (no decryption: a trace proves it)."""
    from .embed import Manifest
    recover(manifest_path)
    m = Manifest.load(manifest_path)
    if m.reference is None:
        return Status.NONE
    try:
        size = (Path(manifest_path).parent / m.reference["file"]).stat().st_size
    except FileNotFoundError:
        return Status.MISSING
    return Status.SAVED if size == m.reference["size"] else Status.DAMAGED


# ---------- making one ----------


@dataclass
class _Progress:
    """ffmpeg's `-progress` lines, read on a thread: how far the encode is, and the last of what it said."""
    seconds: float = 0.0

    def start(self, stream) -> None:
        self._tail: list[str] = []
        self._thread = threading.Thread(target=self._read, args=(stream,), daemon=True, name="selamark-reference")
        self._thread.start()

    def _read(self, stream) -> None:
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode(errors="replace").strip()
                if line.startswith("out_time_us="):
                    with contextlib.suppress(ValueError):
                        self.seconds = max(self.seconds, int(line.split("=", 1)[1]) / 1e6)
                elif line and not re.fullmatch(r"[a-z_0-9]+=.*", line):
                    self._tail = (self._tail + [line])[-20:]
        except (OSError, ValueError):
            pass

    def said(self) -> str:
        self._thread.join(5)
        return " | ".join(self._tail)[-400:]


def encoder_args() -> list[str]:
    return ["-c:v", "libx264", "-preset", PRESET, "-crf", str(CRF), "-x264-params", f"qpmax={QP_MAX}",
            "-pix_fmt", "yuv420p"]


def write(source: Path, chain: str, info, out_path: Path, key: bytes, tick: Callable[[float], None] | None = None,
          cancel: CancelToken | None = None, run_id: str | None = None,
          before_naming: Callable[[], None] | None = None) -> dict:
    """Make the encrypted reference of `source` at `out_path`; return the key file's field for it.

    `chain` is the job's own (the frames every copy was made from) and `info` the source's `probe`.
    The encoder's output goes through a pipe into the encryption: nothing unencrypted touches a disk.
    The file is written beside `out_path` under a temporary name (`<name>.<run_id>.tmp`, created only if no
    file has it, so what a killed run left is provably its own) and takes its name only when whole.
    `tick` hears the seconds of film done; `cancel` stops it (`Cancelled`), leaving nothing.
    `before_naming` runs when the file is whole and before it takes its name: what it raises stops the
    reference there, and a reference the job already had stays as it was.
    `DiskFull` when the drive fills, `ReferenceFailed` when ffmpeg cannot make it."""
    from .detect import WORK_W
    from .video import _popen, ffmpeg_paths, working_size
    out_path = Path(out_path)
    w, h = working_size(info, WORK_W)
    vf = ",".join(([chain] if chain else []) + [f"scale={w}:{h}:flags=area", "format=yuv420p"])
    cmd = [ffmpeg_paths()[0], "-v", "error", "-nostdin", "-nostats", "-progress", "pipe:2", "-i", str(source),
           "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, *encoder_args(), "-c:a", "copy", "-sn", "-dn",
           "-map_metadata", "-1", "-map_chapters", "-1",
           # The film's own timeline, unshifted: Matroska would otherwise move the picture later by the
           # encoder's or the sound's lead-in, and a whole read would then begin with a repeated frame.
           "-avoid_negative_ts", "disabled", "-f", "matroska", "pipe:1"]
    run = run_id if run_id and re.fullmatch(r"[0-9a-f]{8}", run_id) else os.urandom(4).hex()
    tmp = out_path.with_name(f"{out_path.name}.{run}.tmp")
    proc = _popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    said = _Progress()
    said.start(proc.stderr)
    plain = hashlib.sha256()
    done = [0.0]
    ok = False

    def parts() -> Iterator[bytes]:
        read = proc.stdout.read1
        while chunk := read(1 << 16):
            plain.update(chunk)
            yield chunk

    def between() -> None:
        check(cancel)
        if tick and said.seconds > done[0]:
            tick(said.seconds - done[0])
            done[0] = said.seconds

    try:
        try:
            with open(tmp, "xb") as f:
                seal(parts(), f, key, between)
                f.flush()
                os.fsync(f.fileno())
        except OSError as e:
            if e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)) or _full(out_path.parent):
                from .embed import free_space
                raise DiskFull(out_path.parent, free_space(out_path.parent) or 0) from e
            raise
        rc = proc.wait()
        if rc != 0:
            raise ReferenceFailed(said.said() or f"ffmpeg stopped (exit code {rc})")
        enc = hashlib.sha256()
        with open(tmp, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                enc.update(block)
        size = tmp.stat().st_size
        if before_naming is not None:
            before_naming()
        os.replace(tmp, out_path)
        ok = True
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        if not ok:
            tmp.unlink(missing_ok=True)
    fps = info.fps
    return {"file": out_path.name, "sha256": enc.hexdigest(), "size": size, "plain_sha256": plain.hexdigest(),
            "chain": read_chain(fps), "width": w, "height": h}


def read_chain(fps) -> str:
    """How a reference is read: its picture from its first frame (Matroska starts the timeline at the
    sound's lead-in when the sound starts first, which a whole read would fill with a repeated frame),
    on the film's clock. Its frames are already the job's chain's own."""
    return f"setpts=PTS-STARTPTS,fps={fps.numerator}/{fps.denominator}"


def _full(folder: Path) -> bool:
    try:
        return shutil.disk_usage(folder).free < (64 << 20)
    except OSError:
        return False


FILM_CHANGED = "the film was changed or replaced while it was read"
BUSY = "another SELAMARK window is making this job's reference now"


def _lock_now(f) -> bool:
    """Take the system's own lock on an open file without waiting; False when another holder has it.
    The system lets go of it when its holder closes the file or dies, so no lock is ever left by a
    process that is gone, and none is taken from one that lives."""
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        if e.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK, getattr(errno, "EWOULDBLOCK", errno.EAGAIN)):
            return False
        # a drive that cannot lock at all (some network shares): as before there was a lock
    return True


@contextlib.contextmanager
def making(manifest_path: Path) -> Iterator[None]:
    """One reference of a job is made at a time on this computer. A second maker (another window)
    is refused (`ReferenceNotMade`) before it writes anything: it would put its file over the
    first one's, and whichever finished second would undo the other. The lock is the system's, on
    a file beside the key file: it ends with its holder, so a maker that was killed leaves none.
    With the lock held, a half-written reference a killed maker left (`<name>.<8 hex digits>.tmp`:
    only a maker writes one, and it holds the lock while it does) is removed."""
    from .errors import ReferenceNotMade
    lock = Path(manifest_path).parent / (file_name(manifest_path) + ".lock")
    f = None
    for _ in range(20):
        f = open(lock, "a+b")
        if not _lock_now(f):
            f.close()
            raise ReferenceNotMade(BUSY)
        try:        # the file locked is the one at the name: not one a holder before removed as it left
            if os.name == "nt" or os.fstat(f.fileno()).st_ino == os.stat(lock).st_ino:
                break
        except OSError:
            pass
        f.close()
        f = None
    if f is None:
        raise ReferenceNotMade(BUSY)
    try:
        left = re.compile(re.escape(file_name(manifest_path)) + "[.][0-9a-f]{8}[.]tmp")
        with contextlib.suppress(OSError):
            for q in lock.parent.iterdir():
                if left.fullmatch(q.name):
                    q.unlink(missing_ok=True)
        yield
    finally:
        if os.name == "nt":             # an open file cannot be removed there: closed first, and a
            f.close()                   # holder that took it meanwhile keeps it (the removal fails)
            with contextlib.suppress(OSError):
                lock.unlink()
        else:                           # removed while still held: who locks it next checks the name
            with contextlib.suppress(OSError):
                lock.unlink()
            f.close()


def _is_named(path: Path, field: dict | None) -> bool:
    """Whether `path` is the very file the key file names as the job's reference (its size, then its SHA-256)."""
    try:
        if field is None or path.stat().st_size != field["size"]:
            return False
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while b := f.read(1 << 20):
                h.update(b)
        return h.hexdigest() == field["sha256"]
    except OSError:
        return False


def _put_back(manifest_path: Path, m) -> None:
    """With the job's lock held: settle what a maker killed between naming its new file and saving the key
    file left. The key file names one reference by its SHA-256 (two encryptions of one film are the same
    size): if that is the one set aside (`<name>.prev`), it takes its name back; either way nothing is
    left set aside."""
    out = Path(manifest_path).parent / file_name(manifest_path)
    kept = out.with_name(out.name + ".prev")
    if not kept.exists():
        return
    if not _is_named(out, m.reference) and _is_named(kept, m.reference):
        os.replace(kept, out)
    else:
        kept.unlink(missing_ok=True)


def recover(manifest_path: Path) -> None:
    """Before a job's reference is read or reported on: if a killed maker left one set aside, settle it
    (`_put_back`). Costs one look in the folder when there is none; skipped while a maker is at work."""
    from .embed import Manifest
    from .errors import ReferenceNotMade
    manifest_path = Path(manifest_path)
    out = manifest_path.parent / file_name(manifest_path)
    if not out.with_name(out.name + ".prev").exists():
        return
    try:
        with making(manifest_path):
            _put_back(manifest_path, Manifest.load(manifest_path))
    except (ReferenceNotMade, OSError, ValueError):
        pass


def make(manifest_path: Path, original: Path | None = None, progress=None, cancel: CancelToken | None = None,
         force: bool = False) -> dict:
    """Save a reference for a job, from its original film (the file its copies were made from:
    checked by its SHA-256 first, `OriginalDiffers` otherwise). A job that has one gets a new one in
    its place. The film must be the same file from the moment it is checked until the reference is
    whole (`ReferenceNotMade` otherwise, and nothing is kept): a film replaced in between would be
    saved as this job's. One reference of a job is made at a time (`making`). The key file is updated
    safely: a new file is written and put in its place in one step, never truncated or written over
    where it is; a key file that changed meanwhile is left as it is (`RuntimeError`). Returns the
    field. `progress` hears the stages "hash" and "reference"."""
    from .embed import Manifest, identity, sha256
    from .errors import OriginalDiffers, ReferenceNotMade
    from .progress import Meter
    from .video import probe, source_chain
    manifest_path = Path(manifest_path)
    with making(manifest_path):
        m = Manifest.load(manifest_path)
        _put_back(manifest_path, m)     # before the film is looked at: this needs the key file only
        before = identity(manifest_path)
        original = Path(original or m.source)
        meter = Meter({"hash": 15, "reference": 85}, progress, cancel)
        meter.at("hash")
        film = identity(original)
        if sha256(original, meter.counter("hash", original.stat().st_size)) != m.source_sha256 and not force:
            raise OriginalDiffers()
        info = probe(original)
        chain = m.chain or source_chain(info, m.settings.get("pre_filter"))
        out = manifest_path.parent / file_name(manifest_path)
        # The reference the job has is set aside when the new one takes its name, and put back if the
        # key file then cannot be saved: the key file and the file it names never part.
        kept = out.with_name(out.name + ".prev")

        def still() -> None:
            if identity(original) != film:
                raise ReferenceNotMade(FILM_CHANGED)
            if identity(manifest_path) != before:
                raise RuntimeError("the key file changed while its reference was made; nothing was changed")
            if out.exists():
                os.replace(out, kept)

        try:
            field = write(original, chain, info, out, m.key, meter.counter("reference", max(info.duration, 1e-3)),
                          cancel, before_naming=still)
            m.reference = field
            m.save(manifest_path)                 # a new file, then replace: the old one is whole until then
        except BaseException:
            if kept.exists():
                os.replace(kept, out)             # the key file still names the one it had
            raise
        kept.unlink(missing_ok=True)
        meter.finish()
        return field


# ---------- reading one, for one trace ----------


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87           # ERROR_INVALID_PARAMETER: no such process
        try:
            code = wintypes.DWORD()
            return not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value == 259   # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _remove(folder: Path) -> bool:
    """Remove an open reference's folder; a reader that has just been stopped may hold its file for a
    moment on Windows, so it is tried for up to two seconds. False if it could not be (`sweep` will)."""
    for late in [f for f in _LEFT if f != folder]:      # one that could not be removed before: tried again
        if _remove_now(late):
            _LEFT.remove(late)
    for _ in range(20):
        if _remove_now(folder):
            if folder in _LEFT:
                _LEFT.remove(folder)
            return True
        time.sleep(0.1)
    if folder not in _LEFT:
        _LEFT.append(folder)
    return False


_LEFT: list[Path] = []          # folders of an opened reference that could not be removed yet


def _remove_now(folder: Path) -> bool:
    """One try. The film goes first and the owner's mark last, and only once the film is gone: a
    folder that still holds the film is still marked as its opener's, so `sweep` removes it when that
    process has ended and never takes it for one being opened."""
    try:
        for f in folder.iterdir():
            if f.name != OWNER:
                shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink()
        shutil.rmtree(folder, ignore_errors=True)
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return not folder.exists()


@contextlib.contextmanager
def opened(manifest_path: Path) -> Iterator[Path]:
    """The job's reference, unencrypted, for the length of one trace: a Matroska file in a private
    temporary folder that is removed when the block ends, whether it ends well, with an error or with
    a cancel. `ReferenceDamaged` when it does not open as this job's reference (changed, cut short,
    another job's), FileNotFoundError when it is not there, ValueError when the job has none."""
    from .embed import Manifest
    recover(manifest_path)
    m = Manifest.load(manifest_path)
    if m.reference is None:
        raise ValueError(f"job {m.job} has no saved reference")
    sealed = Path(manifest_path).parent / m.reference["file"]
    if sealed.stat().st_size != m.reference["size"]:
        raise ReferenceDamaged("it is not the size it was saved at", sealed)
    folder = Path(tempfile.mkdtemp(prefix=PREFIX))          # private: only this user may enter it
    try:
        (folder / OWNER).write_text(str(os.getpid()), encoding="ascii")
        path = folder / "reference.mkv"
        enc, plain = hashlib.sha256(), hashlib.sha256()

        class Hashed:
            def __init__(self, f):
                self.f = f

            def read(self, n: int) -> bytes:
                b = self.f.read(n)
                enc.update(b)
                return b
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        with open(sealed, "rb") as src, os.fdopen(fd, "wb") as out:
            try:
                for data in unseal(Hashed(src), m.key):
                    plain.update(data)
                    out.write(data)
            except ReferenceDamaged as e:
                e.path = sealed
                raise
        if enc.hexdigest() != m.reference["sha256"] or plain.hexdigest() != m.reference["plain_sha256"]:
            raise ReferenceDamaged("it is not the file this job saved", sealed)
        yield path
    finally:
        _remove(folder)


def sweep(root: Path | None = None) -> list[Path]:
    """Remove what a crashed or killed run left of an opened reference (its folder in the temporary
    folder, if the process that opened it is gone); return the folders removed. Call it as the app starts."""
    root = Path(root or tempfile.gettempdir())
    removed = []
    try:
        found = [p for p in root.iterdir() if p.name.startswith(PREFIX) and p.is_dir()]
    except OSError:
        return removed
    for folder in found:
        try:
            pid = int((folder / OWNER).read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            pid = None
            with contextlib.suppress(OSError):        # one being opened this moment has no owner yet
                if time.time() - folder.stat().st_mtime < 60:
                    continue
        if pid is not None and (pid == os.getpid() or _alive(pid)):
            continue
        if _remove(folder):
            removed.append(folder)
    return removed


__all__ = ["CHUNK", "Status", "make", "opened", "seal", "status", "sweep", "unseal", "write", "Cancelled"]
