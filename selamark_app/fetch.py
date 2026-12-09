"""Trace a link: fetch one direct link to a video file into the app's own cache.

Only http and https, with a generic User-Agent and nothing about the user or the job (no cookies,
no login, no referrer). A page is refused before its body is read: any HTML, and the known video
sites, whose terms forbid downloading. A redirect is followed, but never to this computer or the
local network (`refuse_local`; a test serving from 127.0.0.1 turns it off), nor to a video site. A
file larger than the cap (the free space less a margin, at most 20 GB) stops with a sentence, and
a fetch that fails or is cancelled leaves no partial file."""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .model import size_text

HARD_CAP = 20e9  # bytes: never more than this, whatever the free space
KEEP_FREE = 2e9  # bytes left free on the cache's disk after a fetch
TIMEOUT_S = 20.0
PAGE_HOSTS = (
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "fb.watch",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "t.me",
    "vimeo.com",
    "dailymotion.com",
)
PAGE_WORDS = (
    "This is a page, not a video file. SELAMARK does not download from video sites. Download the video "
    "yourself where the site allows it, then drop the file here."
)
LINK_WORDS = (
    "Paste a direct link to a video file, starting with http:// or https://, with no name or password in it."
)
LOCAL_WORDS = (
    "The link sent SELAMARK on to this computer or the local network, which it does not follow. Download "
    "the file yourself, then drop it here."
)
NO_FILE_WORDS = "This link does not give a video file. Paste a link that ends at the file itself."


class FetchError(Exception):
    """Why a link was not fetched, in a plain sentence."""


class FetchCancelled(Exception):
    pass


def user_agent() -> str:
    from sela_mark import __version__

    return f"SELAMARK/{__version__}"


def too_big_words(cap: float, by_disk: bool) -> str:
    if by_disk:
        return (
            f"The file at this link is larger than this computer's free space leaves room for ({size_text(cap)} "
            "now, keeping some space free). Make room, or download it yourself to a drive with more space, "
            "then drop it here."
        )
    return (
        f"The file at this link is larger than SELAMARK fetches (at most {size_text(cap)}). Download it "
        "yourself, then drop it here."
    )


def size_cap(folder: Path, free: float | None = None) -> tuple[float, bool]:
    """The most a fetch may write into `folder`, and whether the disk's free space set it."""
    if free is None:
        probe = folder
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        free = shutil.disk_usage(probe).free
    room = max(0.0, free - KEEP_FREE)
    return (room, True) if room < HARD_CAP else (HARD_CAP, False)


def page_host(host: str | None) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in PAGE_HOSTS)


def _outside(address: str) -> bool:
    """Whether an address is out on the internet: not this computer, not the local network."""
    a = ipaddress.ip_address(address.split("%")[0])
    if a.version == 6:
        # An IPv4 address carried inside an IPv6 one (mapped, 6to4, NAT64's 64:ff9b::/96, the old
        # "compatible" ::a.b.c.d) leads where that address leads: it is judged too.
        n = int(a)
        inner = a.ipv4_mapped or a.sixtofour
        if inner is None and n >> 32 in (0, 0x64FF9B << 64):
            inner = ipaddress.IPv4Address(n & 0xFFFFFFFF)
        if inner is not None and not (inner.is_global and not inner.is_multicast):
            return False
    return a.is_global and not a.is_multicast


def address_ok(host: str) -> bool:
    """Whether every address the name has is out on the internet: not this computer, not the
    local network. A name that cannot be looked up is left to the request (which then fails)."""
    host = host.strip("[]")
    try:
        found = {str(ipaddress.ip_address(host))}
    except ValueError:
        try:
            found = {a[4][0] for a in socket.getaddrinfo(host, None)}
        except (OSError, UnicodeError, ValueError):
            return True
    return all(_outside(a) for a in found)


def checked_link(url: str) -> urllib.parse.SplitResult:
    """The link, when it is one SELAMARK fetches; FetchError otherwise. A video site is a page."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        parts.port  # noqa: B018 - a port that is not a number raises
    except ValueError:
        raise FetchError(LINK_WORDS) from None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise FetchError(LINK_WORDS)
    if page_host(parts.hostname):
        raise FetchError(PAGE_WORDS)
    return parts


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, refuse_local: bool):
        super().__init__()
        self.refuse_local = refuse_local

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        parts = checked_link(target)
        if self.refuse_local and not address_ok(parts.hostname):
            raise FetchError(LOCAL_WORDS)
        new = super().redirect_request(req, fp, code, msg, headers, target)
        if fp is not None:
            fp.close()  # its body is never read
        return new


def _tls() -> ssl.SSLContext:
    from .update import tls  # the system's trusted roots, also in a frozen app on macOS

    return tls()


def file_name(url: str, folder: Path) -> Path:
    """A name in `folder` for the link's file, from the link's last part; never one already there."""
    raw = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .") or "link"
    stem, dot, ext = name.rpartition(".")
    stem, ext = (stem, f".{ext}") if dot and stem and len(ext) <= 5 else (name, ".mp4")
    stem = stem[:80]
    path, n = folder / f"{stem}{ext}", 2
    while path.exists() or path.with_name(path.name + ".part").exists():
        path, n = folder / f"{stem}_{n}{ext}", n + 1
    return path


def _not_video(kind: str) -> str | None:
    """Why a response of this Content-Type is not a video file, if it says so."""
    kind = kind.split(";")[0].strip().lower()
    if kind in ("text/html", "application/xhtml+xml"):
        return PAGE_WORDS
    if kind.startswith("text/") or kind in ("application/json", "application/xml"):
        return NO_FILE_WORDS
    return None


def fetch(
    url: str,
    folder: Path,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    cap: float | None = None,
    refuse_local: bool = True,
    timeout: float = TIMEOUT_S,
) -> Path:
    """Fetch the video file at `url` into `folder` and give its path. FetchError says why not;
    FetchCancelled when `cancel` was set. Either way nothing is left in `folder`."""
    checked_link(url)
    folder.mkdir(parents=True, exist_ok=True)
    by_disk = False
    if cap is None:
        cap, by_disk = size_cap(folder)
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_tls()), _Redirects(refuse_local)
    )
    request = urllib.request.Request(url.strip(), headers={"User-Agent": user_agent(), "Accept": "*/*"})
    part: Path | None = None
    try:
        with opener.open(request, timeout=timeout) as r:
            final = r.geturl()
            if page_host(urllib.parse.urlsplit(final).hostname):
                raise FetchError(PAGE_WORDS)
            if (why := _not_video(r.headers.get("Content-Type") or "")) is not None:
                raise FetchError(why)
            total = (
                int(r.headers.get("Content-Length") or 0)
                if (r.headers.get("Content-Length") or "").isdigit()
                else 0
            )
            if total > cap:
                raise FetchError(too_big_words(cap, by_disk))
            path = file_name(final, folder)
            part = path.with_name(path.name + ".part")
            got = 0
            with open(part, "xb") as out:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise FetchCancelled()
                    chunk = r.read1(1 << 20)
                    if not chunk:
                        break
                    if got == 0 and chunk.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
                        raise FetchError(PAGE_WORDS)
                    got += len(chunk)
                    if got > cap:
                        raise FetchError(too_big_words(cap, by_disk))
                    out.write(chunk)
                    if progress is not None:
                        progress(got, max(total, got))
            if cancel is not None and cancel.is_set():
                raise FetchCancelled()
            if got == 0:
                raise FetchError(NO_FILE_WORDS)
            if total and got < total:
                raise FetchError("The download ended before the whole file came. Try the link again.")
            part.replace(path)
            part = None
            return path
    except urllib.error.HTTPError as e:
        raise FetchError(
            f"The site answered {e.code} ({e.reason}): there is no file to fetch at this link."
        ) from None
    except (urllib.error.URLError, OSError, ssl.SSLError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (FetchError, FetchCancelled)):
            raise reason from None
        raise FetchError(
            f"The link could not be reached: {reason}. Check the link and the connection, and try again."
        ) from None
    finally:
        if part is not None:
            part.unlink(missing_ok=True)
