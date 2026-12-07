"""Updates from the project's GitHub Releases.

The app asks GitHub's API for the latest published release (one HTTPS request to api.github.com,
no token, no account, nothing sent but the request itself), compares its version with its own, and
when it is newer offers it.

Update Now installs it, and only what SELAMARK's release key signed. The builds are not
code-signed, and a checksum file on the same release proves nothing about who made the files, so
each release also carries SHA256SUMS.txt.sig: an Ed25519 signature of SHA256SUMS.txt made with a
key that is kept off GitHub (tools/sign_release.py), whose public half is built in here
(RELEASE_KEYS). The app downloads SHA256SUMS.txt and its signature, checks the signature, then
downloads this computer's installer and keeps it only if its SHA-256 is the one the signed list
gives. Someone who took over the GitHub account could publish a release, but not one this app
installs. Then the app hands over and quits: on Windows the Setup.exe waits for it to close,
installs over it and opens it again; on macOS a small helper waits for it to close, puts the new
SELAMARK.app in its place and opens it. Jobs, keys and settings live elsewhere and stay.

A release this app cannot install (not signed, no installer for this computer, a copy run from
source) is offered as before: Get It opens the release's page on github.com in the browser (only
this repository's /releases/tag/<tag> or /releases/latest page); SECURITY.md says how to check a
download by hand.

Everything here but the Qt workers is plain Python, so it is tested against a local server.
"""
from __future__ import annotations

import email.utils
import hashlib
import json
import math
import os
import platform
import plistlib
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from sela_mark import __version__

from . import signature

REPO = "mohilaly/selamark"
API_HOST = "api.github.com"
LATEST_URL = f"https://{API_HOST}/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
LATEST_PAGE = f"{RELEASES_PAGE}/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
# Where github.com sends a release's file to be downloaded from.
DOWNLOAD_HOSTS = ("release-assets.githubusercontent.com", "objects.githubusercontent.com")
TIMEOUT_S = 8.0                     # a check never waits longer than this for GitHub
DOWNLOAD_TIMEOUT_S = 30.0           # a download gives up when GitHub sends nothing for this long
EVERY = timedelta(days=1)           # the check on launch runs at most once a day
HEADERS = {"User-Agent": "selamark", "Accept": "application/vnd.github+json",
           "X-GitHub-Api-Version": "2022-11-28"}
LOOPBACK = "127.0.0.1"              # a local stand-in for the API (tests, self-test): never leaves the computer

SUMS = "SHA256SUMS.txt"
SUMS_SIG = "SHA256SUMS.txt.sig"     # the release key's Ed25519 signature of SUMS, as hex
MAX_SUMS = 1 << 16                  # SHA256SUMS.txt is a few dozen lines
MAX_INSTALLER = 1 << 30             # no SELAMARK installer comes near 1 GiB
# The public half of SELAMARK's release key (Ed25519, hex). The secret half signs each release's
# SHA256SUMS.txt (tools/sign_release.py) and is never on GitHub. A new key needs a new version of
# the app, with the new key added here.
RELEASE_KEYS: tuple[str, ...] = ("5f45bb40615e61e4edc3ddec2fbdb9a6d07224e219966b4b92fb46761a920b4c",)


class Problem(Enum):
    OFFLINE = "offline"             # no connection, a timeout, or TLS could not be set up
    NOT_FOUND = "not_found"         # no release published yet, or the repository is not public
    RATE_LIMITED = "rate_limited"   # GitHub's limit for requests without a token
    SERVER = "server"               # GitHub answered with another error, or the request would go elsewhere
    BAD_RELEASE = "bad_release"     # not a release this app can read, or its page is not a release page (checked_page)
    NO_INSTALLER = "no_installer"   # the release has no installer for this computer
    NOT_SIGNED = "not_signed"       # no valid signature of the release key, or the installer is not in the signed list
    DAMAGED = "damaged"             # the download is not the file the signed list gives
    CANCELLED = "cancelled"         # the person stopped the download
    INSTALL = "install"             # the installer could not be readied or started


class UpdateError(Exception):
    def __init__(self, problem: Problem, detail: str = "", retry_after: float | None = None):
        super().__init__(f"{problem.value}: {detail}" if detail else problem.value)
        self.problem, self.detail, self.retry_after = problem, detail, retry_after

    @property
    def message(self) -> str:
        """What the user is told on a check they asked for."""
        return {
            Problem.OFFLINE: "SELAMARK could not reach GitHub. Check the internet connection and try again.",
            Problem.NOT_FOUND: "No release of SELAMARK is published on GitHub yet, or its page is not public. "
                               f"Releases appear at {RELEASES_PAGE}.",
            Problem.RATE_LIMITED: "GitHub is limiting requests from this network for now. " + self._later(),
            Problem.SERVER: "GitHub answered with an error. Try again later.",
            Problem.BAD_RELEASE: "The latest release on GitHub could not be read, so it is not offered. "
                                 f"See {RELEASES_PAGE}.",
            Problem.NO_INSTALLER: "This release has no installer for this computer. "
                                  f"See {RELEASES_PAGE}.",
            Problem.NOT_SIGNED: "This release is not signed with SELAMARK's release key, so SELAMARK will not "
                                "install it. Its page on GitHub has the installers; SECURITY.md there says how "
                                "to check one by hand.",
            Problem.DAMAGED: "The download is not the file the release's signed list gives, so it was deleted. "
                             "Try again; if it happens again, get the installer from the release's page.",
            Problem.CANCELLED: "The download was stopped.",
            Problem.INSTALL: "SELAMARK could not start the installer. Nothing was changed.",
        }[self.problem] + (f"\n\n({self.detail})" if self.detail and self.problem in
                           (Problem.OFFLINE, Problem.SERVER, Problem.INSTALL) else "")

    def _later(self) -> str:
        if self.retry_after is None:
            return "Try again later."
        minutes = max(1, math.ceil(self.retry_after / 60))
        return f"Try again in about {minutes} minute{'s' if minutes != 1 else ''}."


@dataclass(frozen=True)
class Asset:
    """A file attached to a release, downloadable only from that release's own address."""
    name: str
    url: str
    size: int


@dataclass(frozen=True)
class Release:
    version: str                    # "0.8.0": the tag without its "v"
    published: datetime | None
    notes: str
    page: str                       # its page on github.com: .../releases/tag/<tag> or .../releases/latest (checked_page)
    tag: str = ""
    assets: tuple[Asset, ...] = ()  # only files whose address is this release's own (asset_url_ok)

    @staticmethod
    def from_github(raw: object, local: bool = False) -> "Release":
        """A release as GitHub's REST API gives it; anything else is BAD_RELEASE. `local`: it came from
        the local stand-in, whose files may be on the stand-in too."""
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
            assets = []
            for a in raw.get("assets") or ():
                if not isinstance(a, dict):
                    continue
                name, url, size = a.get("name"), a.get("browser_download_url"), a.get("size")
                if (isinstance(name, str) and isinstance(size, int) and not isinstance(size, bool) and size >= 0
                        and asset_url_ok(url, tag, name, local)):
                    assets.append(Asset(name, url, size))
            return Release(version, when, str(raw.get("body") or ""), checked_page(page), tag, tuple(assets))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise UpdateError(Problem.BAD_RELEASE, str(e)) from None

    def asset(self, name: str | None) -> Asset | None:
        return next((a for a in self.assets if a.name == name), None) if name else None

    def installable(self) -> bool:
        """Whether the release has what Update Now needs: this computer's installer, the list of
        files and the list's signature. Whether the signature is right is known only once read."""
        return all(self.asset(n) for n in (installer_name(self.version), SUMS, SUMS_SIG))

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


def _here() -> tuple[str, str]:
    """This computer: its system and processor, as sys.platform and platform.machine() say."""
    return sys.platform, platform.machine()


def installer_name(version: str) -> str | None:
    """The release file that installs SELAMARK on this computer (the names release.yml gives them);
    None where there is none (an Intel Mac, Linux)."""
    system, machine = _here()
    if system == "win32" and machine.lower() in ("amd64", "x86_64"):
        return f"selamark-{version}-win64-setup.exe"
    if system == "darwin" and machine.lower() == "arm64":
        return f"selamark-{version}-macos-arm64.dmg"
    return None


# A file of this repository's release <tag>: https://github.com/<REPO>/releases/download/<tag>/<name>
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")


def asset_url_ok(url: object, tag: str, name: str, local: bool = False) -> bool:
    """Whether a release file's address is that release's own download address on github.com (or,
    for a release the local stand-in gave, an address on the stand-in)."""
    if not isinstance(url, str) or not _NAME.fullmatch(name) or not _NAME.fullmatch(tag):
        return False
    if local:
        return _local(url) and urllib.parse.urlsplit(url).path.endswith(f"/{tag}/{name}")
    return url == f"{DOWNLOADS}{tag}/{name}"


def parse_sums(text: bytes) -> dict[str, str]:
    """SHA256SUMS.txt as sha256sum writes it ("<hash>  <name>" or "<hash> *<name>"): name to hash.
    Anything else in it is BAD_RELEASE."""
    out: dict[str, str] = {}
    try:
        lines = text.decode("ascii").splitlines()
    except UnicodeDecodeError:
        raise UpdateError(Problem.BAD_RELEASE, f"{SUMS} is not plain text") from None
    for ln in lines:
        if not ln.strip():
            continue
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](" + _NAME.pattern + ")", ln)
        if m is None or m.group(2) in out:
            raise UpdateError(Problem.BAD_RELEASE, f"{SUMS}: {ln[:80]!r}")
        out[m.group(2)] = m.group(1)
    return out


def signed_sums(sums: bytes, sig: bytes, keys: tuple[str, ...] | None = None) -> dict[str, str]:
    """The release's list of files, once its signature is checked against the release key."""
    keys = RELEASE_KEYS if keys is None else keys
    try:
        raw = bytes.fromhex(sig.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError):
        raw = b""
    if not any(signature.verify(bytes.fromhex(k), sums, raw) for k in keys):
        raise UpdateError(Problem.NOT_SIGNED, f"{SUMS_SIG} is not the release key's signature of {SUMS}")
    return parse_sums(sums)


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


def download_redirect_ok(source: str, target: str) -> bool:
    """Where a release file's download may be sent: GitHub's file hosts over HTTPS; from the local
    stand-in, only the stand-in."""
    try:
        parts = urllib.parse.urlsplit(target)
        port = parts.port
    except ValueError:
        return False
    if _local(source):
        return _local(target) and port == urllib.parse.urlsplit(source).port
    return (parts.scheme == "https" and parts.hostname in DOWNLOAD_HOSTS and port in (None, 443)
            and not parts.username and not parts.password)


class _StayOnGitHubFiles(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not download_redirect_ok(req.full_url, target):
            raise UpdateError(Problem.SERVER, f"a download redirected to {target}")
        return super().redirect_request(req, fp, code, msg, headers, target)


def _open(url: str, timeout: float, download: bool = False):
    if download:
        if not (url.startswith(DOWNLOADS) or _local(url)):
            raise UpdateError(Problem.SERVER, f"not a file of {RELEASES_PAGE}: {url}")
        redirects, headers = _StayOnGitHubFiles(), {"User-Agent": HEADERS["User-Agent"], "Accept": "application/octet-stream"}
    elif not allowed_api_url(url):
        raise UpdateError(Problem.SERVER, f"not {API_HOST} over HTTPS: {url}")
    else:
        redirects, headers = _StayOnTheApi(), HEADERS
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()), redirects)
    try:
        return opener.open(urllib.request.Request(url, headers=headers), timeout=timeout)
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
    return Release.from_github(raw, local=_local(url))


# ---------- Update Now: download what the release key signed ----------

def _get(url: str, cap: int, sink: Callable[[bytes], None], progress: Callable[[int, int], None] | None = None,
         cancel: threading.Event | None = None, size: int | None = None) -> None:
    """Stream one release file to `sink`. More than `cap` bytes, or than the release said it has,
    is DAMAGED; `cancel` set stops it (CANCELLED)."""
    try:
        with _open(url, DOWNLOAD_TIMEOUT_S, download=True) as r:
            got, total = 0, size or int(r.headers.get("Content-Length") or 0) or 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateError(Problem.CANCELLED)
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                got += len(chunk)
                if got > cap or (size is not None and got > size):
                    raise UpdateError(Problem.DAMAGED, f"{url.rsplit('/', 1)[-1]} is larger than the release says")
                sink(chunk)
                if progress is not None:
                    progress(got, max(total, got))
    except (socket.timeout, TimeoutError, ConnectionError) as e:
        raise UpdateError(Problem.OFFLINE, str(e)) from None


def _small(rel: Release, name: str, cap: int) -> bytes:
    a = rel.asset(name)
    if a is None:
        raise UpdateError(Problem.NOT_SIGNED, f"the release has no {name}")
    parts: list[bytes] = []
    _get(a.url, cap, parts.append, size=a.size)
    return b"".join(parts)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_installer(rel: Release, folder: Path, progress: Callable[[int, int], None] | None = None,
                       cancel: threading.Event | None = None) -> Path:
    """This computer's installer of `rel`, in `folder`, once the release key's signature of
    SHA256SUMS.txt is checked and the installer's SHA-256 is the one it gives. Nothing else is
    kept: a file that does not match is deleted. A file already there and matching is used again."""
    name = installer_name(rel.version)
    inst = rel.asset(name)
    if inst is None:
        raise UpdateError(Problem.NO_INSTALLER, f"no {name or 'installer for this computer'} in release {rel.tag}")
    sums = signed_sums(_small(rel, SUMS, MAX_SUMS), _small(rel, SUMS_SIG, 1024))
    want = sums.get(name)
    if want is None:
        raise UpdateError(Problem.NOT_SIGNED, f"{name} is not in the signed {SUMS}")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / name
    if dest.is_file() and sha256_of(dest) == want:
        if progress is not None:
            progress(inst.size, inst.size)
        return dest
    part = folder / (name + ".part")
    h = hashlib.sha256()
    try:
        with open(part, "wb") as f:
            def sink(chunk: bytes) -> None:
                f.write(chunk)
                h.update(chunk)
            _get(inst.url, MAX_INSTALLER, sink, progress, cancel, inst.size)
        if h.hexdigest() != want:
            raise UpdateError(Problem.DAMAGED, f"{name}: SHA-256 {h.hexdigest()}, the signed list gives {want}")
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


# ---------- Update Now: hand over to the installer, then quit ----------

PENDING = "pending.json"            # in the update folder: what was handed over, read at the next start
MAC_RESULT = "result.txt"           # the macOS helper's last word
MAC_HELPER = r"""#!/bin/sh
# SELAMARK's update helper (selamark_app/update.py): wait for SELAMARK to quit, put the new
# SELAMARK.app in its place, open it. If the new one cannot go in, the old one is put back.
pid=$1; staged=$2; target=$3; result=$4; opener=$5
n=0
while kill -0 "$pid" 2>/dev/null; do
  sleep 0.2
  n=$((n + 1))
  if [ "$n" -ge 600 ]; then
    echo "SELAMARK did not quit within 2 minutes, so the new version was not put in place." > "$result"
    exit 1
  fi
done
old="$target.old-$$"
if ! mv "$target" "$old" 2>>"$result.log"; then
  echo "macOS did not let the old SELAMARK be moved aside, so the new version was not put in place." > "$result"
  "$opener" "$target"
  exit 1
fi
if ! mv "$staged" "$target" 2>>"$result.log"; then
  mv "$old" "$target"
  echo "macOS did not let the new SELAMARK be put in place; the old one is back." > "$result"
  "$opener" "$target"
  exit 1
fi
rm -rf "$old"
echo "installed" > "$result"
"$opener" "$target"
"""


def _writable(folder: Path) -> bool:
    try:
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def running_bundle() -> Path | None:
    """On macOS, the SELAMARK.app this copy runs from (sys.executable is .../Contents/MacOS/selamark)."""
    exe = Path(sys.executable).resolve()
    return exe.parents[2] if len(exe.parents) > 2 and exe.parents[2].suffix == ".app" else None


def cannot_install_here() -> str | None:
    """Why this copy cannot update itself, in plain words; None when it can."""
    if not getattr(sys, "frozen", False):
        return "This SELAMARK runs from its source code, not from an installed copy."
    if installer_name(__version__) is None:
        return "SELAMARK has no installer for this computer."
    if _here()[0] == "darwin":
        bundle = running_bundle()
        if bundle is None:
            return "SELAMARK is not running from its SELAMARK.app."
        if "AppTranslocation" in bundle.parts:
            return ("macOS is running SELAMARK from a temporary place. Move SELAMARK to Applications, open it "
                    "from there, and try again.")
        if not _writable(bundle.parent):
            return f"SELAMARK cannot write to {bundle.parent}, where it is installed."
    elif not _writable(Path(sys.executable).parent):
        return f"SELAMARK cannot write to {Path(sys.executable).parent}, where it is installed."
    return None


def _run(cmd: list[str], what: str) -> None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UpdateError(Problem.INSTALL, f"{what}: {e}") from None
    if r.returncode:
        raise UpdateError(Problem.INSTALL, f"{what}: {(r.stderr or r.stdout).strip()[:300]}")


def stage_mac(dmg: Path, folder: Path, version: str) -> Path:
    """The SELAMARK.app inside a downloaded (and checked) dmg, copied out beside it, its signature
    and version checked: what the helper will put in place."""
    mnt, staged = folder / "mnt", folder / "SELAMARK.app"
    shutil.rmtree(staged, ignore_errors=True)
    mnt.mkdir(parents=True, exist_ok=True)
    _run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mnt), str(dmg)],
         "opening the disk image")
    try:
        apps = [p for p in mnt.iterdir() if p.suffix == ".app"]
        if len(apps) != 1:
            raise UpdateError(Problem.INSTALL, f"the disk image holds {len(apps)} apps")
        _run(["ditto", str(apps[0]), str(staged)], "copying SELAMARK.app out of the disk image")
    finally:
        subprocess.run(["hdiutil", "detach", str(mnt), "-force"], capture_output=True, timeout=120)
    _run(["codesign", "--verify", "--deep", "--strict", str(staged)], "checking the new SELAMARK.app")
    try:
        got = plistlib.loads((staged / "Contents" / "Info.plist").read_bytes()).get("CFBundleShortVersionString")
    except (OSError, plistlib.InvalidFileException, ValueError) as e:
        raise UpdateError(Problem.INSTALL, f"reading the new SELAMARK.app: {e}") from None
    if got != version:
        raise UpdateError(Problem.INSTALL, f"the disk image holds SELAMARK {got}, not {version}")
    return staged


def ready_to_install(rel: Release, folder: Path, progress: Callable[[int, int], None] | None = None,
                     cancel: threading.Event | None = None) -> Path:
    """Download and check, then (macOS) take the app out of the dmg: what hand_over starts from."""
    path = download_installer(rel, folder, progress, cancel)
    return stage_mac(path, folder, rel.version) if _here()[0] == "darwin" else path


def windows_command(setup: Path, pid: int, log: Path) -> list[str]:
    """Setup.exe with a progress window and no questions; it waits for this app (pid) to quit,
    installs where SELAMARK is, and opens it again (packaging/installer.iss)."""
    return [str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", f"/waitpid={pid}", "/relaunch=yes",
            f"/LOG={log}"]


def hand_over(rel: Release, ready: Path, folder: Path, pid: int | None = None) -> None:
    """Start what installs `ready` once this app has quit, and note it for the next start. The
    caller quits right after."""
    pid = os.getpid() if pid is None else pid
    log, result = folder / f"install-{rel.version}.log", folder / MAC_RESULT
    result.unlink(missing_ok=True)
    (folder / PENDING).write_text(json.dumps({"from": __version__, "to": rel.version, "log": str(log)}),
                                  encoding="utf-8")
    try:
        if _here()[0] == "darwin":
            target = running_bundle()
            if target is None:
                raise UpdateError(Problem.INSTALL, "SELAMARK is not running from its SELAMARK.app")
            helper = folder / "update-helper.sh"
            helper.write_text(MAC_HELPER, encoding="utf-8")
            subprocess.Popen(["/bin/sh", str(helper), str(pid), str(ready), str(target), str(result), "/usr/bin/open"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        else:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(windows_command(ready, pid, log), cwd=str(folder), close_fds=True, creationflags=flags)
    except OSError as e:
        (folder / PENDING).unlink(missing_ok=True)
        raise UpdateError(Problem.INSTALL, str(e)) from None
    except UpdateError:
        (folder / PENDING).unlink(missing_ok=True)
        raise


def outcome(folder: Path, current: str = __version__) -> tuple[bool, str] | None:
    """After an update was handed over: whether this start is the new version, in plain words.
    Read once; on success the downloaded files go."""
    pending = folder / PENDING
    if not pending.is_file():
        return None
    try:
        data = json.loads(pending.read_text(encoding="utf-8"))
        to = str(data["to"])
        log = Path(str(data.get("log") or ""))
    except (OSError, ValueError, KeyError, TypeError):
        pending.unlink(missing_ok=True)
        return None
    pending.unlink(missing_ok=True)
    if current == to:
        for p in folder.iterdir():
            if p.name.startswith("selamark-") or p.name in ("SELAMARK.app", "mnt"):
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        return True, f"SELAMARK is updated to {to}. Your jobs, keys and settings are as they were."
    try:
        why = (folder / MAC_RESULT).read_text(encoding="utf-8").strip()
    except OSError:
        why = ""
    text = f"SELAMARK {to} was not installed; this is still {current}."
    if why and why != "installed":
        text += f"\n\n{why}"
    if log.is_file():
        text += f"\n\nThe installer's log: {log}"
    return False, text + f"\n\nYou can try Update Now again, or get the installer from {RELEASES_PAGE}."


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


class Downloader(QObject):
    """Update Now's download, check and (macOS) unpacking, on a thread of its own."""
    progress = Signal(int, int)     # bytes so far, bytes in all
    done = Signal(object)           # Path: what hand_over starts from
    failed = Signal(object)         # UpdateError

    def __init__(self, release: Release, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.release, self.folder = release, folder
        self.stop = threading.Event()
        self._shown = 0

    def _progress(self, got: int, total: int) -> None:
        if got - self._shown >= (1 << 20) or got == total:     # about once a megabyte
            self._shown = got
            self.progress.emit(got, total)

    def start(self) -> None:
        def work():
            try:
                self.done.emit(ready_to_install(self.release, self.folder, self._progress, self.stop))
            except UpdateError as e:
                self.failed.emit(e)
            except Exception as e:                                  # noqa: BLE001 (never take the app down)
                self.failed.emit(UpdateError(Problem.INSTALL, repr(e)))
        threading.Thread(target=work, daemon=True, name="selamark-update-download").start()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
