"""One secret kept between launches, in the system's own store: on Windows a file only this Windows user
can open (DPAPI), on a Mac the login keychain, through Apple's `security` tool, which any version of
SELAMARK may ask. Elsewhere nothing is kept, and the person signs in again next time."""

from __future__ import annotations

import base64
import ctypes
import subprocess
import sys
from pathlib import Path

SERVICE = "SELAMARK online jobs"
ABOUT = b"SELAMARK online jobs 1"  # DPAPI's extra entropy: no other program's blob opens as this one


class CannotKeep(Exception):
    """The system's store refused the secret."""


def _dpapi(data: bytes, protect: bool) -> bytes | None:
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = (("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char)))

    def blob(b: bytes) -> Blob:
        return Blob(len(b), ctypes.create_string_buffer(b, len(b)))

    crypt32, kernel32 = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32")
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    work = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    out, no_ui = Blob(), 0x1
    ok = work(ctypes.byref(blob(data)), None, ctypes.byref(blob(ABOUT)), None, None, no_ui, ctypes.byref(out))
    if not ok:
        return None
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel32.LocalFree(out.data)


def _security(*args: str, said: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["/usr/bin/security", *args], input=said, capture_output=True, text=True, timeout=20
    )


def keep(place: Path, secret: str) -> None:
    """Keep `secret` under `place` (a file of the app's data folder; on a Mac its path is only the name)."""
    if sys.platform == "win32":
        sealed = _dpapi(secret.encode("utf-8"), True)
        if sealed is None:
            raise CannotKeep("Windows could not protect it")
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(sealed)
    elif sys.platform == "darwin":
        # On its standard input, never as an argument, which other programs can read. Base64 needs no quoting.
        line = base64.b64encode(secret.encode("utf-8")).decode("ascii")
        got = _security("-i", said=f'add-generic-password -U -s "{SERVICE}" -a "{place}" -w {line}\n')
        if got.returncode or load(place) != secret:
            raise CannotKeep("the keychain refused it")
    else:
        raise CannotKeep("this system has no store SELAMARK knows")


def load(place: Path) -> str | None:
    try:
        if sys.platform == "win32":
            plain = _dpapi(place.read_bytes(), False)
        elif sys.platform == "darwin":
            got = _security("find-generic-password", "-s", SERVICE, "-a", str(place), "-w")
            plain = base64.b64decode(got.stdout.strip()) if got.returncode == 0 else None
        else:
            plain = None
        return plain.decode("utf-8") if plain is not None else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def forget(place: Path) -> None:
    if sys.platform == "darwin":
        _security("delete-generic-password", "-s", SERVICE, "-a", str(place))
    place.unlink(missing_ok=True)
