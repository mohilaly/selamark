"""An S3 bucket on this computer, for tests: what SELAMARK's online vault asks of one, no more. It
checks that every request is signed over the bytes it carries, and can be told to fail."""

import hashlib
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape


class FakeBucket:
    KEY_ID, SECRET, NAME = "test-key-id", "test-secret", "vault"

    def __init__(self, page: int = 1000):
        self.objects: dict[str, bytes] = {}
        self.uploads: dict[str, dict[int, bytes]] = {}
        self.log: list[tuple[str, str]] = []  # (method, key and query)
        self.fail = lambda method, key, query: None  # an HTTP status to answer with, or None
        self.page = page
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _answer(self, code: int, body: bytes = b"", **headers):
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _handle(self):
                url = urlsplit(self.path)
                key = unquote(url.path).removeprefix(f"/{outer.NAME}").removeprefix("/")
                q = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.log.append((self.command, key + ("?" + url.query if url.query else "")))
                auth = self.headers.get("Authorization", "")
                if f"Credential={outer.KEY_ID}/" not in auth or not re.search(
                    r"Signature=[0-9a-f]{64}$", auth
                ):
                    return self._error(403, "SignatureDoesNotMatch")
                if self.headers["x-amz-content-sha256"] != hashlib.sha256(body).hexdigest():
                    return self._error(400, "XAmzContentSHA256Mismatch")
                if code := outer.fail(self.command, key, q):
                    return self._error(code, "Told")
                return getattr(outer, f"_{self.command.lower()}")(self, key, q, body)

            def _error(self, code, name):
                self._answer(code, f"<Error><Code>{name}</Code></Error>".encode())

            do_GET = do_PUT = do_POST = do_HEAD = do_DELETE = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @staticmethod
    def etag(data: bytes) -> str:
        return f'"{hashlib.md5(data).hexdigest()}"'

    def _get(self, h, key, q, body):
        if not key:
            return self._list(h, q)
        if key not in self.objects:
            return h._error(404, "NoSuchKey")
        data = self.objects[key]
        etag = self.etag(data)
        if h.headers.get("If-Match", etag) != etag:
            return h._error(412, "PreconditionFailed")
        if m := re.fullmatch(r"bytes=(\d+)-", h.headers.get("Range", "")):
            return h._answer(206, data[int(m[1]) :], ETag=etag)
        return h._answer(200, data, ETag=etag)

    def _head(self, h, key, q, body):
        if key not in self.objects:
            return h._answer(404)
        data = self.objects[key]
        h.send_response(200)
        h.send_header("Content-Length", str(len(data)))
        h.send_header("ETag", self.etag(data))
        h.end_headers()

    def _list(self, h, q):
        keys = sorted(k for k in self.objects if k.startswith(q.get("prefix", "")))
        start = int(q.get("continuation-token", 0))
        part, more = keys[start : start + self.page], start + self.page < len(keys)
        rows = "".join(
            f"<Contents><Key>{escape(k)}</Key><Size>{len(self.objects[k])}</Size>"
            f"<ETag>{escape(self.etag(self.objects[k]))}</ETag></Contents>"
            for k in part
        )
        token = f"<NextContinuationToken>{start + self.page}</NextContinuationToken>" if more else ""
        h._answer(
            200,
            f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>'
            f"{str(more).lower()}</IsTruncated>{token}{rows}</ListBucketResult>".encode(),
        )

    def _blocked(self, h, key) -> bool:
        have = self.etag(self.objects[key]) if key in self.objects else None
        return (h.headers.get("If-None-Match") == "*" and have is not None) or (
            h.headers.get("If-Match") not in (None, have)
        )

    def _put(self, h, key, q, body):
        if "uploadId" in q:
            self.uploads[q["uploadId"]][int(q["partNumber"])] = body
            return h._answer(200, ETag=self.etag(body))
        if self._blocked(h, key):
            return h._error(412, "PreconditionFailed")
        self.objects[key] = body
        return h._answer(200, ETag=self.etag(body))

    def _post(self, h, key, q, body):
        if "uploads" in q:
            uid = f"u{len(self.uploads) + 1}"
            self.uploads[uid] = {}
            return h._answer(200, f"<R><UploadId>{uid}</UploadId></R>".encode())
        if self._blocked(h, key):
            return h._error(412, "PreconditionFailed")
        parts = self.uploads.pop(q["uploadId"])
        told = re.findall(rb"<PartNumber>(\d+)</PartNumber>", body)
        assert [int(n) for n in told] == sorted(parts), "every part named, in order"
        self.objects[key] = b"".join(parts[n] for n in sorted(parts))
        return h._answer(200, b"<R></R>")

    def _delete(self, h, key, q, body):
        if "uploadId" in q:
            self.uploads.pop(q["uploadId"], None)
        else:
            self.objects.pop(key, None)
        h._answer(204)
