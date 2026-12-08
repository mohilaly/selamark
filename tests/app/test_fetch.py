"""Trace a link: a direct link to a video file is fetched into the app's own cache, over http or
https only. A page (YouTube and the like, or any HTML) is refused before its body is read, a
redirect to this computer or the local network is refused, a file over the size cap stops with a
sentence, and Cancel leaves no partial file. Served from a local server on 127.0.0.1: no network."""
import http.server
import threading
import time

import pytest

import sela_mark
from selamark_app import fetch

VIDEO = b"\x00\x00\x00\x18ftypmp42" + bytes(300_000)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a) -> None:
        pass

    def head(self, code: int, kind: str | None, length: int | None = None, extra: dict | None = None) -> None:
        self.send_response(code)
        if kind:
            self.send_header("Content-Type", kind)
        if length is not None:
            self.send_header("Content-Length", str(length))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.flush()

    def do_GET(self) -> None:
        s = self.server
        s.seen.append((self.path, dict(self.headers)))
        base = f"http://127.0.0.1:{s.server_port}"
        if self.path == "/film.mp4":
            self.head(200, "video/mp4", len(VIDEO))
            self.wfile.write(VIDEO)
        elif self.path == "/go":                                    # a redirect on the same server
            self.head(302, None, 0, {"Location": f"{base}/film.mp4"})
        elif self.path == "/to-video-site":
            self.head(302, None, 0, {"Location": "https://www.youtube.com/watch?v=abc"})
        elif self.path in ("/page", "/big"):     # headers now; the body only once the test lets it go
            self.head(200, "text/html; charset=utf-8" if self.path == "/page" else "video/mp4", 50_000_000)
            s.release.wait(10)
            try:
                self.wfile.write(b"<html>" + bytes(1000))
                s.body_sent.set()
            except OSError:
                pass
        elif self.path == "/html-as-file":
            self.head(200, "application/octet-stream", 1000)
            self.wfile.write(b"<!DOCTYPE html><html>" + bytes(979))
        elif self.path in ("/endless", "/slow"):             # no length given: chunks until the client goes
            self.head(200, "video/mp4")
            try:
                for _ in range(10_000):
                    self.wfile.write(bytes(64_000))
                    self.wfile.flush()
                    if self.path == "/slow":
                        time.sleep(0.05)
            except OSError:
                pass


@pytest.fixture
def server():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.daemon_threads = True
    s.seen, s.release, s.body_sent = [], threading.Event(), threading.Event()
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.url = f"http://127.0.0.1:{s.server_port}"
    yield s
    s.release.set()
    s.shutdown()
    s.server_close()


def test_a_direct_link_is_fetched_with_a_generic_name_and_nothing_about_the_user(server, tmp_path):
    seen = []
    got = fetch.fetch(f"{server.url}/go", tmp_path, progress=lambda n, total: seen.append((n, total)),
                      refuse_local=False)
    assert got.read_bytes() == VIDEO and got.parent == tmp_path and got.name == "film.mp4"
    assert seen and seen[-1] == (len(VIDEO), len(VIDEO)), "progress is told as the bytes come in"
    assert [p for p, _ in server.seen] == ["/go", "/film.mp4"], "the redirect was followed"
    headers = {k.lower(): v for k, v in server.seen[-1][1].items()}
    assert headers["user-agent"] == f"SELAMARK/{sela_mark.__version__}"
    assert set(headers) <= {"host", "user-agent", "accept", "accept-encoding", "connection"}, headers
    again = fetch.fetch(f"{server.url}/film.mp4", tmp_path, refuse_local=False)
    assert again != got and again.read_bytes() == VIDEO, "a second fetch of the same name does not overwrite"


@pytest.mark.parametrize("url", ["ftp://example.com/film.mp4", "file:///C:/film.mp4", "javascript:alert(1)",
                                 "example.com/film.mp4", "https://user:secret@example.com/film.mp4", "https://"])
def test_only_http_and_https_links_to_a_file_are_taken(url, tmp_path):
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(url, tmp_path)
    assert "http" in str(e.value)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("url", ["https://www.youtube.com/watch?v=abc", "https://youtu.be/abc",
                                 "https://m.facebook.com/x/videos/1", "https://www.instagram.com/reel/x/",
                                 "https://www.tiktok.com/@x/video/1", "https://x.com/x/status/1",
                                 "https://twitter.com/x/status/1", "https://t.me/x/1", "https://vimeo.com/1"])
def test_a_video_site_is_refused_without_asking_it_anything(url, tmp_path):
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(url, tmp_path)
    assert str(e.value) == fetch.PAGE_WORDS
    assert "This is a page, not a video file. SELAMARK does not download from video sites." in fetch.PAGE_WORDS
    assert "then drop the file here" in fetch.PAGE_WORDS


def test_a_page_is_refused_before_its_body_is_read(server, tmp_path):
    t0 = time.monotonic()
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(f"{server.url}/page", tmp_path, refuse_local=False)
    assert str(e.value) == fetch.PAGE_WORDS
    assert time.monotonic() - t0 < 5, "it did not wait for the body"
    assert not server.body_sent.is_set() and not list(tmp_path.iterdir())


def test_a_redirect_to_a_video_site_or_a_file_that_is_html_is_refused(server, tmp_path):
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(f"{server.url}/to-video-site", tmp_path, refuse_local=False)
    assert str(e.value) == fetch.PAGE_WORDS
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(f"{server.url}/html-as-file", tmp_path, refuse_local=False)
    assert str(e.value) == fetch.PAGE_WORDS and not list(tmp_path.iterdir())


def test_a_link_to_this_computer_is_refused_before_anything_is_asked_of_it(server, tmp_path):
    """The rule itself, on. It was kept for redirects only: a link straight to 127.0.0.1 (or a
    machine on the local network) was fetched. Nothing is asked of such an address now."""
    for link in (f"{server.url}/film.mp4", f"{server.url}/go", f"http://localhost:{server.server_port}/film.mp4"):
        with pytest.raises(fetch.FetchError) as e:
            fetch.fetch(link, tmp_path)
        assert "this computer or the local network" in str(e.value), link
    assert server.seen == [] and not list(tmp_path.iterdir())
    for host in ("127.0.0.1", "localhost", "10.1.2.3", "192.168.1.20", "169.254.1.1", "[::1]", "0.0.0.0"):
        assert not fetch.address_ok(host), host
    assert fetch.address_ok("8.8.8.8") and fetch.address_ok("[2001:4860:4860::8888]")
    for inside in ("64:ff9b::a00:1", "::127.0.0.1", "::ffff:10.0.0.1", "2002:c0a8:101::1", "64:ff9b::7f00:1"):
        assert not fetch.address_ok(f"[{inside}]"), f"{inside} carries a local IPv4 address"
    assert fetch.address_ok("[64:ff9b::808:808]"), "NAT64 of a public address is a public address"


def test_a_redirect_to_this_computer_is_refused():
    import urllib.request
    handler = fetch._Redirects(refuse_local=True)
    req = urllib.request.Request("http://films.example/a.mp4")
    for target in ("http://127.0.0.1:8000/x.mp4", "http://192.168.1.20/x.mp4", "http://[::1]/x.mp4"):
        with pytest.raises(fetch.FetchError) as e:
            handler.redirect_request(req, None, 302, "Found", {}, target)
        assert "this computer or the local network" in str(e.value)


def test_the_address_that_was_checked_is_the_address_connected_to(monkeypatch):
    """A name looked up twice can answer differently each time (a public address for the check, a
    local one for the connection). It is looked up once, where the connection is made: every
    address it has must be outside, and the connection goes to one of those very addresses."""
    import socket
    asked, connected = [], []
    answers = iter([[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))],
                    [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]])

    def lookup(host, port, *a, **k):
        asked.append(host)
        return next(answers)

    class Sock:
        def __init__(self, *a):
            pass

        def settimeout(self, t):
            pass

        def connect(self, address):
            connected.append(address)

        def close(self):
            pass
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(fetch.socket, "socket", Sock)
    fetch.connect("films.example", 80, 5.0, True)
    assert asked == ["films.example"] and connected == [("93.184.216.34", 80)]
    with pytest.raises(fetch.FetchError):          # the second answer is local: refused, nothing connected
        fetch.connect("films.example", 80, 5.0, True)
    assert connected == [("93.184.216.34", 80)]


def test_a_name_with_one_local_address_among_others_is_refused(monkeypatch):
    import socket
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 443))])
    monkeypatch.setattr(fetch.socket, "socket", lambda *a: pytest.fail("nothing is connected"))
    with pytest.raises(fetch.FetchError) as e:
        fetch.connect("films.example", 443, 5.0, True)
    assert str(e.value) == fetch.LOCAL_WORDS


def test_a_fetch_goes_through_no_proxy(server, tmp_path, monkeypatch):
    """A proxy would look the name up itself, out of sight of the rule above."""
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    path = fetch.fetch(f"{server.url}/film.mp4", tmp_path, refuse_local=False)
    assert path.exists()


def test_a_file_over_the_cap_stops_with_a_sentence(server, tmp_path):
    with pytest.raises(fetch.FetchError) as e:                  # it says its size: refused before the body
        fetch.fetch(f"{server.url}/big", tmp_path, cap=1_000_000, refuse_local=False)
    assert str(e.value) == fetch.too_big_words(1_000_000, False)
    assert not server.body_sent.is_set()
    with pytest.raises(fetch.FetchError) as e:                  # it does not: stopped once past the cap
        fetch.fetch(f"{server.url}/endless", tmp_path, cap=1_000_000, refuse_local=False)
    assert str(e.value) == fetch.too_big_words(1_000_000, False) and not list(tmp_path.iterdir())
    assert "larger than SELAMARK fetches" in fetch.too_big_words(20e9, False) and "20 GB" in fetch.too_big_words(20e9, False)
    assert "free space" in fetch.too_big_words(3e9, True)


def test_the_cap_is_the_free_space_less_a_margin_and_never_over_20_gb(tmp_path):
    assert fetch.size_cap(tmp_path, free=500e9) == (fetch.HARD_CAP, False)
    assert fetch.size_cap(tmp_path, free=6e9) == (6e9 - fetch.KEEP_FREE, True)
    assert fetch.size_cap(tmp_path, free=1e9) == (0, True)
    assert fetch.HARD_CAP == 20e9


def test_cancel_stops_the_download_and_leaves_no_partial_file(server, tmp_path):
    cancel = threading.Event()
    seen = []

    def progress(n, total):
        seen.append(n)
        if n > 200_000:
            cancel.set()
    with pytest.raises(fetch.FetchCancelled):
        fetch.fetch(f"{server.url}/slow", tmp_path, cancel=cancel, progress=progress, refuse_local=False)
    assert seen and seen[-1] < 2_000_000 and not list(tmp_path.iterdir())
