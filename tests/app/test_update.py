"""Updates: the app reads the latest release from GitHub's API and offers a newer one. Release Page
opens the release's page on github.com in the browser, and only a page under the
repository's releases;
Update Now (test_update_install.py) installs only what the release key signed. Every case runs
against a local HTTP server that answers as GitHub would; nothing here reaches the internet."""

import json
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import sela_mark
from selamark_app import update
from selamark_app.update import Problem, Release, UpdateError

from conftest import open_sheet

PAGE = "https://github.com/mohilaly/selamark/releases/tag/"


class GitHub:
    """A local stand-in for api.github.com."""

    def __init__(self):
        self.routes: dict[str, tuple[int, dict, bytes]] = {}
        self.hits: list[str] = []
        self.gate = threading.Event()  # cleared: the answer waits until the test sets it
        self.gate.set()
        gh = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                gh.hits.append(self.path)
                gh.gate.wait(30)
                code, headers, body = gh.routes.get(self.path, (404, {}, b'{"message": "Not Found"}'))
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def latest(self) -> str:
        return f"{self.url}/repos/owner/selamark/releases/latest"

    def publish(self, tag: str, body: str = "## Notes\n\n- One thing", page: str | None = None, **more):
        ver = tag.lstrip("v")
        raw = dict(
            tag_name=tag,
            name=f"selamark {ver}",
            draft=False,
            prerelease=False,
            published_at="2026-12-20T09:30:00Z",
            body=body,
            html_url=PAGE + tag if page is None else page,
            assets=[
                dict(
                    name=f"selamark-{ver}-win64-setup.exe",
                    size=1,
                    browser_download_url=f"https://github.com/mohilaly/selamark/releases/download/{tag}/x",
                )
            ],
            **more,
        )
        self.answer(200, json.dumps(raw).encode())

    def answer(
        self,
        code: int,
        body: bytes,
        headers: dict | None = None,
        path: str = "/repos/owner/selamark/releases/latest",
    ):
        self.routes[path] = (code, headers or {"Content-Type": "application/json"}, body)

    def close(self):
        self.gate.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def github():
    gh = GitHub()
    yield gh
    gh.close()


def closed_port_url() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}/repos/owner/selamark/releases/latest"


# ---------- reading a release ----------


@pytest.mark.parametrize(
    "tag, newer", [("v99.0.0", True), ("v0.8.2", False), ("v0.1.0", False), ("v0.8.10", True)]
)
def test_newer_same_and_older_releases(github, tag, newer):
    github.publish(tag)
    rel = update.fetch_latest(github.latest)
    assert rel.version == tag[1:]
    assert update.is_newer(rel, "0.8.2") is newer, "versions compare as numbers: 0.8.10 is after 0.8.2"
    assert rel.published == datetime(2026, 12, 20, 9, 30, tzinfo=timezone.utc)
    assert rel.page == PAGE + tag


def test_a_release_carries_its_files_and_the_app_installs_only_what_the_release_key_signed():
    """Until Update Now this test held that the app downloads nothing: with unsigned builds it had no
    way to tell who made an installer. Now each release's SHA256SUMS.txt is signed with a key kept off
    GitHub, and the app installs only a file that list gives (tests in test_update_install.py)."""
    assert [f.name for f in __import__("dataclasses").fields(Release)] == [
        "version",
        "published",
        "notes",
        "page",
        "tag",
        "assets",
    ]
    assert update.SUMS_SIG == "SHA256SUMS.txt.sig"
    assert update.RELEASE_KEYS, "the release key's public half is built in"
    for k in update.RELEASE_KEYS:
        point = update.signature._decompress(bytes.fromhex(k))
        assert point is not None, "a point on the curve"
        assert not update.signature._equal(update.signature._mul(8, point), (0, 1, 1, 0)), (
            "not a point of small order, which would take forged signatures"
        )


@pytest.mark.parametrize(
    "body",
    [
        b"<html>not json</html>",
        b"[]",
        b'{"name": "no tag"}',
        b'{"tag_name": "latest"}',
        b'{"tag_name": "v1.2"}',
        b'{"tag_name": "v1.0.0", "draft": true}',
        b'{"tag_name": "v1.0.0", "prerelease": true}',
    ],
)
def test_a_malformed_answer_is_not_a_release(github, body):
    github.answer(200, body)
    with pytest.raises(UpdateError) as e:
        update.fetch_latest(github.latest)
    assert e.value.problem is Problem.BAD_RELEASE


@pytest.mark.parametrize(
    "page",
    [
        "http://github.com/mohilaly/selamark/releases/tag/v99.0.0",  # not HTTPS
        "https://evil.example/mohilaly/selamark/releases/tag/v99.0.0",
        "https://github.com.evil.example/mohilaly/selamark/releases/tag/v99.0.0",
        "https://github.com/mohilaly/selamark-tools/releases/tag/v99.0.0",
        "https://github.com/someone/selamark/releases/tag/v99.0.0",
        "https://github.com/mohilaly/selamark/releases/../../evil/x",
        "https://github.com/mohilaly/selamark/releases/%2e%2e/%2e%2e/evil",
        "https://user" + "@github.com/mohilaly/selamark/releases/tag/v99.0.0",
        "https://github.com:8443/mohilaly/selamark/releases/tag/v99.0.0",
        "https://github.com/mohilaly/selamark/releases/tag/v99.0.0?next=https://evil.example",
        "https://github.com/mohilaly/selamark/releases/tag/v99.0.0#x",
        "https://github.com/mohilaly/selamark/releases/tag/v99 .0.0",
        "https://github.com/mohilaly/selamark/releases\\tag\\v99.0.0",
        "file:///C:/Windows/System32/calc.exe",
        "javascript:alert(1)",
        "https://github.com/mohilaly/selamark/releases/",
        "",
        # Only a release's own page, or the latest: never a file to download, nor any other page.
        "https://github.com/mohilaly/selamark/releases/download/v99.0.0/selamark-99.0.0-win64-setup.exe",
        "https://github.com/mohilaly/selamark/releases/download/v99.0.0/selamark-99.0.0-macos-arm64.dmg",
        "https://github.com/mohilaly/selamark/releases/download/v99.0.0/SHA256SUMS.txt",
        "https://github.com/mohilaly/selamark/releases/latest/download/selamark-win64-setup.exe",
        "https://github.com/mohilaly/selamark/releases/tag/v99.0.0/selamark-99.0.0-win64-setup.exe",
        "https://github.com/mohilaly/selamark/releases/tag/v99.0.0/",
        "https://github.com/mohilaly/selamark/releases/tag/",
        "https://github.com/mohilaly/selamark/releases/tag",
        "https://github.com/mohilaly/selamark/releases",
        "https://github.com/mohilaly/selamark/releases/latest/",
        "https://github.com/mohilaly/selamark/releases/latest?x=1",
        "https://github.com/mohilaly/selamark/releases/latest#x",
        "https://github.com/mohilaly/selamark/releases/edit/v99.0.0",
        "https://github.com/mohilaly/selamark/releases/new",
        "https://github.com/mohilaly/selamark/releases/v99.0.0",
        "https://github.com/mohilaly/selamark/releases/tag/..",
        "https://github.com/mohilaly/selamark/releases/tag/v99.0.0?download=1",
        "http://github.com/mohilaly/selamark/releases/latest",
        "https://objects.githubusercontent.com/github-production-release-asset/1/x?response-content-disposition=x",
        "https://api.github.com/repos/mohilaly/selamark/releases/latest",
        "https://GITHUB.com/mohilaly/selamark/releases/latest",
    ],
)
def test_a_release_whose_page_is_not_under_the_repositorys_releases_is_refused(github, page):
    github.publish("v99.0.0", page=page)
    with pytest.raises(UpdateError) as e:
        update.fetch_latest(github.latest)
    assert e.value.problem is Problem.BAD_RELEASE
    with pytest.raises(ValueError):
        update.checked_page(page)


def test_a_release_page_under_the_repositorys_releases_is_accepted():
    for page in (
        PAGE + "v0.8.0",
        "https://github.com/mohilaly/selamark/releases/latest",
        "https://github.com/mohilaly/selamark/releases/tag/v1.2.3-rc.1",
    ):
        assert update.checked_page(page) == page


def test_a_release_without_a_page_points_to_the_latest_release(github):
    github.answer(200, json.dumps(dict(tag_name="v99.0.0", published_at=None, body="")).encode())
    assert update.fetch_latest(github.latest).page == "https://github.com/mohilaly/selamark/releases/latest"


def test_opening_a_page_refuses_anything_off_the_releases(monkeypatch):
    opened = []
    monkeypatch.setattr(update, "_browse", opened.append)
    update.open_page(PAGE + "v99.0.0")
    update.open_page("https://github.com/mohilaly/selamark/releases/latest")
    for off in (
        "https://evil.example/selamark/releases/tag/v99.0.0",
        "https://github.com/mohilaly/selamark/releases/download/v99.0.0/selamark-99.0.0-win64-setup.exe",
        "https://github.com/mohilaly/selamark/releases/latest/download/SHA256SUMS.txt",
    ):
        with pytest.raises(ValueError):
            update.open_page(off)
    assert opened == [PAGE + "v99.0.0", "https://github.com/mohilaly/selamark/releases/latest"]


# ---------- the request ----------


@pytest.mark.parametrize(
    "url",
    [
        "http://api.github.com/repos/mohilaly/selamark/releases/latest",  # HTTPS only
        "https://api.github.com.evil.example/repos/mohilaly/selamark/releases/latest",
        "https://evil.example/repos/mohilaly/selamark/releases/latest",
        "ftp://api.github.com/x",
        "file:///etc/passwd",
    ],
)
def test_the_request_goes_only_to_the_github_api_over_https(url):
    with pytest.raises(UpdateError) as e:
        update.fetch_latest(url, timeout=1)
    assert e.value.problem is Problem.SERVER and "api.github.com" in e.value.detail


def test_the_real_address_is_the_github_api_over_https():
    assert update.LATEST_URL == "https://api.github.com/repos/mohilaly/selamark/releases/latest"
    assert update.allowed_api_url(update.LATEST_URL)


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/latest",
        "http://api.github.com/repos/x/releases/latest",
        "https://api.github.com.evil.example/x",
    ],
)
def test_a_redirect_off_the_github_api_is_refused(github, target):
    github.answer(302, b"", {"Location": target})
    with pytest.raises(UpdateError) as e:
        update.fetch_latest(github.latest)
    assert e.value.problem is Problem.SERVER and "redirected" in e.value.detail
    assert github.hits == ["/repos/owner/selamark/releases/latest"]


def test_github_cannot_redirect_the_check_to_this_computer():
    """The local stand-in's address was allowed as a redirect target from anywhere, so an answer
    from api.github.com could have sent the check to a plain-HTTP port on this computer."""
    import urllib.request

    stay = update._StayOnTheApi()
    from_github = urllib.request.Request(update.LATEST_URL)
    with pytest.raises(UpdateError) as e:
        stay.redirect_request(from_github, None, 302, "Found", {}, "http://127.0.0.1:8080/latest")
    assert e.value.problem is Problem.SERVER and "redirected" in e.value.detail
    moved = stay.redirect_request(
        from_github, None, 301, "Moved", {}, "https://api.github.com/repositories/1/releases/latest"
    )
    assert moved.full_url == "https://api.github.com/repositories/1/releases/latest", "a renamed repository"
    from_stand_in = urllib.request.Request("http://127.0.0.1:8080/old")
    assert (
        stay.redirect_request(from_stand_in, None, 302, "Found", {}, "/latest").full_url
        == "http://127.0.0.1:8080/latest"
    ), "the stand-in may still redirect within itself"


def test_a_redirect_that_stays_on_the_api_is_followed(github):
    github.publish("v99.0.0")
    github.answer(301, b"", {"Location": github.latest}, path="/repos/owner/old-name/releases/latest")
    assert update.fetch_latest(f"{github.url}/repos/owner/old-name/releases/latest").version == "99.0.0"


def test_offline_is_said_so():
    with pytest.raises(UpdateError) as e:
        update.fetch_latest(closed_port_url(), timeout=3)
    assert e.value.problem is Problem.OFFLINE
    assert "internet connection" in e.value.message


@pytest.mark.parametrize(
    "code, headers, body, problem, words",
    [
        (404, {}, b'{"message": "x"}', Problem.NOT_FOUND, "not public"),
        (
            403,
            {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "{reset}"},
            b'{"message": "x"}',
            Problem.RATE_LIMITED,
            "Try again in about 15 minutes",
        ),
        (
            403,
            {"Retry-After": "120"},
            b'{"message": "x"}',
            Problem.RATE_LIMITED,
            "Try again in about 2 minutes",
        ),
        (
            403,
            {},
            b'{"message": "You have exceeded a secondary rate limit."}',
            Problem.RATE_LIMITED,
            "Try again later",
        ),
        (429, {"Retry-After": "30"}, b"", Problem.RATE_LIMITED, "Try again in about 1 minute"),
        (
            403,
            {"X-RateLimit-Remaining": "59", "X-RateLimit-Reset": "{reset}"},
            b'{"message": "Forbidden"}',
            Problem.SERVER,
            "GitHub answered with an error",
        ),
        (500, {}, b'{"message": "x"}', Problem.SERVER, "GitHub answered with an error"),
    ],
)
def test_github_errors_are_named(github, code, headers, body, problem, words):
    reset = str(int(time.time()) + 15 * 60 - 5)
    github.answer(code, body, {k: v.replace("{reset}", reset) for k, v in headers.items()})
    with pytest.raises(UpdateError) as e:
        update.fetch_latest(github.latest)
    assert e.value.problem is problem and words in e.value.message, e.value.message


def test_the_check_runs_at_most_once_a_day():
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    assert update.due(None, now)
    assert not update.due(now - timedelta(hours=23), now)
    assert update.due(now - timedelta(hours=24), now)
    assert update.due(now + timedelta(hours=2), now), "a clock set back does not stop checks for good"


def test_notes_are_shortened_to_plain_lines():
    rel = Release(
        "1.0.0",
        None,
        "## What's new\r\n\r\n\r\n- **Faster** traces\n" + "".join(f"- line {i}\n" for i in range(30)),
        PAGE + "v1.0.0",
    )
    short = rel.short_notes()
    assert short.startswith("What's new\n\n- Faster traces\n") and short.endswith("…")
    assert "\n\n\n" not in short


# ---------- in the window ----------


@pytest.fixture
def updating(window, github, monkeypatch):
    opened = []
    monkeypatch.setattr(update, "_browse", opened.append)
    w = window()
    w.update_url = github.latest
    return w, opened


def sheet_title(w):
    s = open_sheet(w)
    return s.title.text() if s is not None else None


def test_check_for_updates_names_an_unsigned_release_and_leads_nowhere_near_it(updating, github, qtbot):
    """This release carries no signature (test_update_install.py has signed ones): anyone holding the
    repository could have published it, so it is named as not signed, its notes are not shown, and
    neither its page nor its files are offered."""
    w, opened = updating
    github.publish("v99.0.0", body="## Faster traces\n\n- Get it from the release page")
    w.check_for_updates()
    qtbot.waitUntil(lambda: sheet_title(w) == "SELAMARK 99.0.0 is not signed", timeout=10000)
    s = open_sheet(w)
    assert list(s.buttons) == ["OK"]
    text = s.text.text()
    assert f"You have {sela_mark.__version__}." in text
    assert "not signed with SELAMARK's release key" in text and "Do not install it by hand" in text
    assert "release page" not in text, "an unsigned release's notes are not shown"
    s.buttons["OK"].click()
    assert opened == [] and github.hits == ["/repos/owner/selamark/releases/latest"], "nothing is downloaded"


@pytest.mark.parametrize("tag", [f"v{sela_mark.__version__}", "v0.1.0"])
def test_check_for_updates_says_when_it_is_up_to_date(updating, github, qtbot, tag):
    w, _ = updating
    github.publish(tag)
    w.check_for_updates()
    qtbot.waitUntil(lambda: sheet_title(w) == "SELAMARK is up to date", timeout=10000)
    assert f"You have {sela_mark.__version__}" in open_sheet(w).text.text()


def test_check_for_updates_offline_says_so(updating, qtbot):
    w, _ = updating
    w.update_url = closed_port_url()
    w.check_for_updates()
    qtbot.waitUntil(lambda: sheet_title(w) == "Could not check for updates", timeout=10000)
    assert "internet connection" in open_sheet(w).text.text()


def test_check_for_updates_while_the_repository_is_private(updating, github, qtbot):
    w, _ = updating  # GitHub answers 404 for a private repository's releases
    w.check_for_updates()
    qtbot.waitUntil(lambda: sheet_title(w) == "Could not check for updates", timeout=10000)
    assert "not public" in open_sheet(w).text.text()


def test_check_for_updates_when_rate_limited_says_try_later(updating, github, qtbot):
    w, _ = updating
    github.answer(403, b'{"message": "x"}', {"Retry-After": "600"})
    w.check_for_updates()
    qtbot.waitUntil(lambda: sheet_title(w) == "Could not check for updates", timeout=10000)
    assert "Try again in about 10 minutes" in open_sheet(w).text.text()


def test_the_launch_check_is_silent_unless_there_is_something_newer(updating, github, qtbot):
    w, _ = updating
    github.answer(500, b"{}")
    assert w.check_updates_on_launch()
    qtbot.waitUntil(lambda: w._checker is None, timeout=10000)
    assert open_sheet(w) is None and github.hits


def test_the_launch_check_offers_a_newer_release(updating, github, qtbot):
    w, _ = updating
    github.publish("v99.0.0")
    assert w.check_updates_on_launch()
    qtbot.waitUntil(lambda: sheet_title(w) == "SELAMARK 99.0.0 is not signed", timeout=10000)


@pytest.mark.parametrize(
    "answer, title", [("up to date", "SELAMARK is up to date"), ("failure", "Could not check for updates")]
)
def test_a_manual_check_during_the_launch_check_shows_its_answer(updating, github, qtbot, answer, title):
    """The launch check is silent; Help > Check for Updates pressed while it runs waits for the same
    answer and shows it, without a second request."""
    w, _ = updating
    if answer == "up to date":
        github.publish(f"v{sela_mark.__version__}")
    else:
        github.answer(500, b"{}")
    github.gate.clear()
    assert w.check_updates_on_launch()
    qtbot.waitUntil(lambda: len(github.hits) == 1, timeout=10000)
    w.check_for_updates()
    assert sheet_title(w) == "Checking for updates…"
    github.gate.set()
    qtbot.waitUntil(lambda: sheet_title(w) == title, timeout=10000)
    assert len(github.hits) == 1 and w._checker is None


def test_the_launch_check_runs_once_a_day_and_never_when_turned_off(updating, github, qtbot):
    w, _ = updating
    github.answer(500, b"{}")
    assert w.check_updates_on_launch()
    qtbot.waitUntil(lambda: w._checker is None, timeout=10000)
    assert not w.check_updates_on_launch(), "the same day: no second request"
    hits = len(github.hits)
    w.store.save_last_update_check(update.now_utc() - timedelta(days=2))
    w.apply_prefs(update_prefs(w.prefs, False))
    assert not w.check_updates_on_launch() and len(github.hits) == hits, "turned off: nothing is sent"


def update_prefs(p, on: bool):
    from dataclasses import replace

    return replace(p, check_updates=on)


def test_preferences_keep_the_update_setting(window, qtbot):
    from selamark_app.prefs import PrefsDialog

    w = window()
    assert w.prefs.check_updates, "on unless turned off"
    dlg = PrefsDialog(w.prefs, ["x264"], w)
    qtbot.addWidget(dlg)
    assert dlg.check_updates.isChecked()
    dlg.check_updates.setChecked(False)
    dlg.accept()
    w.apply_prefs(dlg.result_prefs)
    assert w.store.prefs().check_updates is False
