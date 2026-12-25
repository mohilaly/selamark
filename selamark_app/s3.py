"""The few requests the online vault makes of a Cloudflare R2 bucket, in the S3 protocol: put, get,
list, delete, and large files in parts. Signed with AWS Signature Version 4, over https alone, with
Python's own urllib as in update.py. Plain Python, no Qt: it runs in the engine's process.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import http.client
import os
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from sela_mark.progress import CancelToken, check

from . import update

EMPTY = hashlib.sha256(b"").hexdigest()
PART = 16 << 20  # bytes per part of a large file (S3 takes 5 MiB to 5 GiB, at most 10,000 parts)
READ = 1 << 20  # bytes read at once from a download
SMALL = 32 << 20  # the most `get` reads into memory
TIMEOUT_S = 60.0  # no answer for this long: the request failed
PAUSES_S = (1, 3, 9)  # before each new try of a request the network or the server failed
LOOPBACK = "127.0.0.1"  # a stand-in bucket (tests): the one place plain http may go


class Why(enum.Enum):
    OFFLINE = "offline"  # no connection, or it broke and stayed broken
    DENIED = "denied"  # the key is wrong, was withdrawn, or may not do this
    NOT_FOUND = "not found"
    CHANGED = "changed"  # another computer wrote it first
    SERVER = "server"  # the service failed, or answered with something else
    DAMAGED = "damaged"  # not the size it was sent at


class BucketError(Exception):
    def __init__(self, why: Why, detail: str = ""):
        super().__init__(f"{why.value}: {detail}" if detail else why.value)
        self.why = why

    @property
    def words(self) -> str:
        """What went wrong and what to do, in one or two sentences."""
        return {
            Why.OFFLINE: "SELAMARK could not reach your online storage. Check the internet connection.",
            Why.DENIED: "Your online storage refused SELAMARK's key. It may be mistyped, withdrawn, or not "
            "allowed to read and write this bucket; a wrong clock on this computer does it too.",
            Why.NOT_FOUND: "Your online storage has no such bucket or file.",
            Why.CHANGED: "Another computer changed it first. Try again.",
            Why.SERVER: "Your online storage answered with an error. Try again later.",
            Why.DAMAGED: "What your online storage holds is not what was saved, so it was not used.",
        }[self.why]


@dataclass(frozen=True)
class Object:
    key: str
    size: int
    etag: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A signed request goes where it was signed for, never on to another address."""

    def redirect_request(self, *a, **k):
        return None


def signature(
    method: str,
    path: str,
    query: str,
    headers: dict[str, str],
    body_sha256: str,
    secret: str,
    region: str,
    when: datetime,
) -> str:
    """AWS Signature Version 4 of a request whose `headers` (lower case) are all signed."""
    names = ";".join(sorted(headers))
    lines = "".join(f"{k}:{headers[k].strip()}\n" for k in sorted(headers))
    request = "\n".join((method, path, query, lines, names, body_sha256))
    day = when.strftime("%Y%m%d")
    text = "\n".join(
        (
            "AWS4-HMAC-SHA256",
            when.strftime("%Y%m%dT%H%M%SZ"),
            f"{day}/{region}/s3/aws4_request",
            hashlib.sha256(request.encode()).hexdigest(),
        )
    )
    key = f"AWS4{secret}".encode()
    for part in (day, region, "s3", "aws4_request", text):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key.hex()


def _why(code: int) -> Why:
    return {401: Why.DENIED, 403: Why.DENIED, 404: Why.NOT_FOUND, 409: Why.CHANGED, 412: Why.CHANGED}.get(
        code, Why.SERVER
    )


def _find(xml: bytes, name: str) -> list[ET.Element]:
    try:
        return [e for e in ET.fromstring(xml).iter() if e.tag.rpartition("}")[2] == name]
    except ET.ParseError as e:
        raise BucketError(Why.SERVER, "its answer could not be read") from e


def _text(xml: bytes | ET.Element, name: str) -> str:
    found = _find(xml if isinstance(xml, bytes) else ET.tostring(xml), name)
    return (found[0].text or "") if found else ""


class BadAddress(ValueError):
    """The address or the bucket's name cannot be one; its text is for the person who typed it."""


@dataclass(frozen=True)
class Bucket:
    endpoint: str  # https://<account>.r2.cloudflarestorage.com
    name: str
    key_id: str
    secret: str = field(repr=False)
    region: str = "auto"

    def __post_init__(self):
        u = urlsplit(self.endpoint)
        if (
            not u.hostname
            or not (u.scheme == "https" or (u.scheme == "http" and u.hostname == LOOPBACK))
            or u.username is not None
            or u.path.strip("/")
            or u.query
            or u.fragment
        ):
            raise BadAddress(
                "The address must be https:// and a host name, as in https://<account>.r2.cloudflarestorage.com."
            )
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", self.name):
            raise BadAddress("That is not a bucket's name: small letters, digits, dots and hyphens.")

    # ---------- one request ----------

    def _open(self, method: str, key: str, query: dict[str, str], body: bytes, extra: dict[str, str]):
        base = self.endpoint.rstrip("/")
        path = "/" + quote(self.name) + ("/" + quote(key, safe="/-_.~") if key else "")
        q = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items()))
        now, digest = datetime.now(UTC), hashlib.sha256(body).hexdigest()
        headers = {
            "host": urlsplit(base).netloc,
            "x-amz-content-sha256": digest,
            "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"),
        } | extra
        sig = signature(method, path, q, headers, digest, self.secret, self.region, now)
        headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.key_id}/{now:%Y%m%d}/{self.region}/s3/aws4_request,"
            f"SignedHeaders={';'.join(sorted(k for k in headers))},Signature={sig}"
        )
        headers["User-Agent"] = "selamark"
        req = urllib.request.Request(
            f"{base}{path}{'?' + q if q else ''}", body or None, headers, method=method
        )
        roots = urllib.request.HTTPSHandler(context=update.tls())  # a packaged Mac app finds none by itself
        return urllib.request.build_opener(_NoRedirect, roots).open(req, timeout=TIMEOUT_S)

    def _tried(self, work: Callable, cancel: CancelToken | None = None):
        """`work`, again after a pause when the network or the server failed; any other answer is final."""
        for pause in (*PAUSES_S, None):
            check(cancel)
            try:
                return work()
            except urllib.error.HTTPError as e:
                with e:
                    err = BucketError(_why(e.code), f"HTTP {e.code} {_code(e)}")
                again = e.code >= 500 or e.code == 429
            except (OSError, http.client.HTTPException) as e:
                err, again = BucketError(Why.OFFLINE, f"{type(e).__name__}: {e}"), True
            if not again or pause is None:
                raise err
            time.sleep(pause)
        raise AssertionError("the last pause is None")

    def _ask(
        self, method: str, key: str, query=None, body: bytes = b"", cancel: CancelToken | None = None, **extra
    ) -> tuple[bytes, dict[str, str]]:
        headers = {k.replace("_", "-"): v for k, v in extra.items() if v is not None}

        def once():
            with self._open(method, key, query or {}, body, headers) as r:
                data = r.read(SMALL + 1)
                if len(data) > SMALL:
                    raise BucketError(Why.DAMAGED, "larger than anything SELAMARK keeps there")
                return data, {k.lower(): v for k, v in r.headers.items()}

        return self._tried(once, cancel)

    # ---------- small objects ----------

    def get(self, key: str) -> bytes:
        return self._ask("GET", key)[0]

    def get_tagged(self, key: str) -> tuple[bytes, str]:
        data, h = self._ask("GET", key)
        return data, h.get("etag", "")

    def put(self, key: str, data: bytes, only_new: bool = False, replacing: str | None = None) -> str:
        """Write an object and return its ETag. `only_new`: never over one that is there. `replacing`:
        only over the one with this ETag. `Why.CHANGED` otherwise, with nothing written."""
        return self._ask("PUT", key, body=data, if_none_match="*" if only_new else None, if_match=replacing)[
            1
        ].get("etag", "")

    def head(self, key: str) -> Object | None:
        try:
            _, h = self._ask("HEAD", key)
        except BucketError as e:
            if e.why is Why.NOT_FOUND:
                return None
            raise
        return Object(key, int(h.get("content-length", 0)), h.get("etag", ""))

    def delete(self, key: str) -> None:
        self._ask("DELETE", key)

    def list(self, prefix: str) -> list[Object]:
        out, token = [], None
        while True:
            q = {"list-type": "2", "prefix": prefix} | ({"continuation-token": token} if token else {})
            xml, _ = self._ask("GET", "", q)
            for c in _find(xml, "Contents"):
                out.append(Object(_text(c, "Key"), int(_text(c, "Size") or 0), _text(c, "ETag")))
            token = _text(xml, "NextContinuationToken")
            if _text(xml, "IsTruncated") != "true" or not token:
                return out

    # ---------- large files ----------

    def upload(
        self,
        key: str,
        path: Path,
        tick: Callable[[int], None] = lambda n: None,
        cancel: CancelToken | None = None,
    ) -> None:
        """Send a file in parts; the object appears whole or not at all. `tick` hears the bytes sent."""
        size = Path(path).stat().st_size
        with open(path, "rb") as f:
            if size <= PART:
                self.put(key, f.read())
                tick(size)
                return
            uid = _text(self._ask("POST", key, {"uploads": ""}, cancel=cancel)[0], "UploadId")
            if not uid:
                raise BucketError(Why.SERVER, "it did not start the upload")
            try:
                etags = []
                while part := f.read(PART):
                    n = {"partNumber": str(len(etags) + 1), "uploadId": uid}
                    etags.append(self._ask("PUT", key, n, part, cancel)[1].get("etag", ""))
                    tick(len(part))
                check(cancel)
                rows = "".join(
                    f"<Part><PartNumber>{i}</PartNumber><ETag>{t}</ETag></Part>"
                    for i, t in enumerate(etags, 1)
                )
                body = f"<CompleteMultipartUpload>{rows}</CompleteMultipartUpload>".encode()
                said, _ = self._ask("POST", key, {"uploadId": uid}, body)
                if _find(said, "Error"):  # S3 can say 200 and then that it failed
                    raise BucketError(Why.SERVER, "it could not put the parts together")
            except BaseException:
                self._give_up(key, uid)
                raise

    def _give_up(self, key: str, uid: str) -> None:
        """Parts of an upload that ended are paid for until dropped; the bucket drops them itself in time."""
        try:
            with self._open("DELETE", key, {"uploadId": uid}, b"", {}):
                pass
        except (OSError, http.client.HTTPException):
            return

    def download(
        self,
        key: str,
        to: Path,
        size: int,
        tick: Callable[[int], None] = lambda n: None,
        cancel: CancelToken | None = None,
    ) -> None:
        """Fetch an object of `size` bytes to the file `to` (its caller's to name), going on from where
        a broken connection stopped. Nothing is left when it fails."""
        to = Path(to)
        etag: list[str] = []
        try:
            with open(to, "wb") as f:

                def go_on():
                    at = f.tell()
                    extra = {"range": f"bytes={at}-", "if-match": etag[0]} if at else {}
                    with self._open("GET", key, {}, b"", extra) as r:
                        if at and r.status != 206:
                            raise BucketError(Why.SERVER, "it sent the file from its start again")
                        etag[:] = [r.headers.get("ETag", "")]
                        while block := r.read(READ):
                            check(cancel)
                            if f.tell() + len(block) > size:
                                raise BucketError(Why.DAMAGED, "longer than it was sent")
                            f.write(block)
                            tick(len(block))
                    if f.tell() < size:
                        raise http.client.IncompleteRead(b"", size - f.tell())

                self._tried(go_on, cancel)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            to.unlink(missing_ok=True)
            raise


def _code(e: urllib.error.HTTPError) -> str:
    """The service's own word for what went wrong ("AccessDenied"), when it gave one."""
    try:
        return _text(e.read(1 << 16), "Code")
    except (OSError, BucketError, http.client.HTTPException):
        return ""
