"""Updates from the project's GitHub Releases.

The app asks GitHub's API for the latest published release (one HTTPS request to api.github.com,
no token, no account, nothing sent but the request itself), compares its version with its own, and
when it is newer offers it. It downloads nothing and opens no installer: the builds are not
code-signed, so the app could not prove an installer's origin any better than a person checking
it. Get It opens the release's page on github.com in the browser (only this repository's
/releases/tag/<tag> or /releases/latest page), where the installers and SHA256SUMS.txt are;
SECURITY.md says how to check a download.

Everything here but the Qt worker is plain Python, so it is tested against a local server.
"""
from __future__ import annotations

import email.utils
import json
import math
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from sela_mark import __version__

REPO = "mohilaly/selamark"
API_HOST = "api.github.com"
LATEST_URL = f"https://{API_HOST}/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
LATEST_PAGE = f"{RELEASES_PAGE}/latest"
TIMEOUT_S = 8.0                     # a check never waits longer than this for GitHub
EVERY = timedelta(days=1)           # the check on launch runs at most once a day
HEADERS = {"User-Agent": "selamark", "Accept": "application/vnd.github+json",
           "X-GitHub-Api-Version": "2022-11-28"}
LOOPBACK = "127.0.0.1"              # a local stand-in for the API (tests, self-test): never leaves the computer


class Problem(Enum):
    OFFLINE = "offline"             # no connection, a timeout, or TLS could not be set up
    NOT_FOUND = "not_found"         # no release published yet, or the repository is not public
    RATE_LIMITED = "rate_limited"   # GitHub's limit for requests without a token
    SERVER = "server"               # GitHub answered with another error, or the request would go elsewhere
    BAD_RELEASE = "bad_release"     # not a release this app can read, or its page is not a release page (checked_page)


class UpdateError(Exception):
    def __init__(self, problem: Problem, detail: str = "", retry_after: float | None = None):
        super().__init__(f"{problem.value}: {detail}" if detail else problem.value)
        self.problem, self.detail, self.retry_after = problem, detail, retry_after

    @property
    def message(self) -> str:
        """What the user is told on a check they asked for."""
        return {
            Problem.OFFLINE: "selamark could not reach GitHub. Check the internet connection and try again.",
            Problem.NOT_FOUND: "No release of selamark is published on GitHub yet, or its page is not public. "
                               f"Releases appear at {RELEASES_PAGE}.",
            Problem.RATE_LIMITED: "GitHub is limiting requests from this network for now. " + self._later(),
            Problem.SERVER: "GitHub answered with an error. Try again later.",
            Problem.BAD_RELEASE: "The latest release on GitHub could not be read, so it is not offered. "
                                 f"See {RELEASES_PAGE}.",
        }[self.problem] + (f"\n\n({self.detail})" if self.detail and self.problem in
                           (Problem.OFFLINE, Problem.SERVER) else "")

    def _later(self) -> str:
        if self.retry_after is None:
            return "Try again later."
        minutes = max(1, math.ceil(self.retry_after / 60))
        return f"Try again in about {minutes} minute{'s' if minutes != 1 else ''}."


@dataclass(frozen=True)
class Release:
    version: str                    # "0.8.0": the tag without its "v"
    published: datetime | None
    notes: str
    page: str                       # its page on github.com: .../releases/tag/<tag> or .../releases/latest (checked_page)

    @staticmethod
    def from_github(raw: object) -> "Release":
        """A release as GitHub's REST API gives it; anything else is BAD_RELEASE."""
        try:
            if not isinstance(raw, dict) or raw.get("draft") or raw.get("prerelease"):
                raise ValueError("not a published release")
            tag = raw["tag_name"]
            if not isinstance(tag, str):
                raise ValueError("tag_name")
            version = ".".join(map(str, parse_version(tag)))
            published = raw.get("published_at")
            when = datetime.fromisoformat(published.replace("Z", "+00:00")) if isinstance(published, str) else None
            page = raw.get("html_url", LATEST_PAGE)
            if not isinstance(page, str):
                raise ValueError("html_url")
            return Release(version, when, str(raw.get("body") or ""), checked_page(page))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise UpdateError(Problem.BAD_RELEASE, str(e)) from None

    def short_notes(self, max_lines: int = 10, max_chars: int = 700) -> str:
        """The notes as plain lines, cut short with a pointer to the release page."""
        lines = [re.sub(r"^#+\s*", "", ln).replace("**", "").rstrip() for ln in self.notes.strip().splitlines()]
        lines = [ln for i, ln in enumerate(lines) if ln or (i and lines[i - 1])]
        text = "\n".join(lines[:max_lines])
        if len(text) > max_chars:
            text = text[:max_chars].rsplit(" ", 1)[0] + "…"
        elif len(lines) > max_lines:
            text += "\n…"
        return text


def parse_version(text: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise ValueError(f"not a version: {text!r}")
    return tuple(int(g) for g in m.groups())


def is_newer(release: Release, current: str = __version__) -> bool:
    return parse_version(release.version) > parse_version(current)


def due(last: datetime | None, now: datetime) -> bool:
    """The check on launch: at most once a day (a clock set back counts as due)."""
    return last is None or not (last <= now < last + EVERY)


# A release's page, and nothing else: https://github.com/<REPO>/releases/tag/<tag> or
# .../releases/latest. Never a file to download (.../releases/download/...), another page of the
# repository, another host, user or port, a query or fragment, "..", escapes, spaces or backslashes.
_PAGE = re.compile(re.escape(RELEASES_PAGE) + r"/(?:latest|tag/[A-Za-z0-9][A-Za-z0-9._+-]*)")


def checked_page(url: str) -> str:
    """The URL itself when it is a release's page on github.com over HTTPS (this repository's
    /releases/tag/<tag> or /releases/latest); otherwise ValueError. Nothing else is ever opened in
    the browser."""
    if not isinstance(url, str) or not _PAGE.fullmatch(url) or any(s in (".", "..") for s in url.split("/")):
        raise ValueError(f"not a page of {RELEASES_PAGE}: {url!r}")
    parts = urllib.parse.urlsplit(url)
    if (parts.scheme, parts.hostname, parts.port, parts.username, parts.query, parts.fragment) != \
            ("https", "github.com", None, None, "", ""):
        raise ValueError(f"not a page of {RELEASES_PAGE}: {url!r}")
    return url


def allowed_api_url(url: str) -> bool:
    """Where the check may ask: GitHub's API over HTTPS, or a local stand-in on the loopback address."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.username or parts.password:
        return False
    if parts.scheme == "https" and parts.hostname == API_HOST and port in (None, 443):
        return True
    return parts.scheme == "http" and parts.hostname == LOOPBACK and port is not None


def _local(url: str) -> bool:
    """Whether an address is the local stand-in (plain HTTP on the loopback address)."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "http" and parts.hostname == LOOPBACK


def tls() -> ssl.SSLContext:
    """The system's trusted roots. A frozen Python may not know where they are on macOS: use the
    system's own bundle there."""
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs() and not Path(ssl.get_default_verify_paths().capath or "/nonexistent").is_dir():
        for f in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
            if Path(f).is_file():
                ctx.load_verify_locations(f)
                break
    return ctx


class _StayOnTheApi(urllib.request.HTTPRedirectHandler):
    """A redirect is followed only to another address the check may ask (a renamed repository's
    API address); anything else ends the check. GitHub's API never sends the check to this
    computer: the local stand-in is reached only by a request that started on it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not allowed_api_url(target) or (_local(target) and not _local(req.full_url)):
            raise UpdateError(Problem.SERVER, f"redirected off {API_HOST} to {target}")
        return super().redirect_request(req, fp, code, msg, headers, target)


def _retry_after(headers, now: float) -> float | None:
    """Seconds until GitHub takes requests again: its Retry-After (seconds or a date), else its
    X-RateLimit-Reset (a Unix time); None when it does not say."""
    value = (headers.get("Retry-After") or "").strip()
    if value:
        if value.isdigit():
            return float(value)
        try:
            return max(0.0, email.utils.parsedate_to_datetime(value).timestamp() - now)
        except (TypeError, ValueError):
            pass
    reset = (headers.get("X-RateLimit-Reset") or "").strip()
    return max(0.0, float(reset) - now) if reset.isdigit() else None


def _rate_limited(code: int, headers, body: bytes) -> bool:
    """429, or a 403 that says it is a rate limit: a Retry-After, no requests left, or the words."""
    if code == 429:
        return True
    return code == 403 and (bool(headers.get("Retry-After")) or headers.get("X-RateLimit-Remaining") == "0"
                            or b"rate limit" in body.lower())


def _open(url: str, timeout: float):
    if not allowed_api_url(url):
        raise UpdateError(Problem.SERVER, f"not {API_HOST} over HTTPS: {url}")
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()), _StayOnTheApi())
    try:
        return opener.open(urllib.request.Request(url, headers=HEADERS), timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            body = e.read(1 << 16) or b""
        except OSError:
            body = b""
        if e.code == 404:
            raise UpdateError(Problem.NOT_FOUND, f"HTTP 404 from {url}") from None
        if _rate_limited(e.code, e.headers, body):
            raise UpdateError(Problem.RATE_LIMITED, f"HTTP {e.code}", _retry_after(e.headers, time.time())) from None
        raise UpdateError(Problem.SERVER, f"HTTP {e.code} from {url}") from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, ssl.SSLError) as e:
        raise UpdateError(Problem.OFFLINE, str(getattr(e, "reason", e))) from None


def fetch_latest(url: str = LATEST_URL, timeout: float = TIMEOUT_S) -> Release:
    try:
        with _open(url, timeout) as r:
            body = r.read(1 << 20)
    except (socket.timeout, TimeoutError, ConnectionError) as e:
        raise UpdateError(Problem.OFFLINE, str(e)) from None
    try:
        raw = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise UpdateError(Problem.BAD_RELEASE, f"not JSON: {e}") from None
    return Release.from_github(raw)


def _browse(url: str) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl(url, QUrl.ParsingMode.StrictMode))


def open_page(url: str) -> None:
    """Open a release's page in the browser; anything but a release's page (checked_page) is refused
    (ValueError)."""
    _browse(checked_page(url))


# ---------- Qt: the check on its own thread ----------

class Checker(QObject):
    """One check on a thread of its own; the answer comes back on the window's thread."""
    found = Signal(object)          # Release (newer or not: the caller compares)
    failed = Signal(object)         # UpdateError

    def __init__(self, url: str = LATEST_URL, parent: QObject | None = None):
        super().__init__(parent)
        self.url = url

    def start(self) -> None:
        def work():
            try:
                self.found.emit(fetch_latest(self.url))
            except UpdateError as e:
                self.failed.emit(e)
            except Exception as e:                                  # noqa: BLE001 (never take the app down)
                self.failed.emit(UpdateError(Problem.BAD_RELEASE, repr(e)))
        threading.Thread(target=work, daemon=True, name="selamark-update-check").start()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
