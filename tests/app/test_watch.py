"""The Trace page's watched folder and its link box. A video that lands in the watched folder is
traced by itself once it has stopped growing, once, also across a restart; what was there before
is traced only when asked. A link to a video file is fetched, traced, and its answer names the
link. Searches are faked (test_trace_many's `searches`); links are served from 127.0.0.1."""
import threading

from conftest import wait_idle
from test_fetch import VIDEO, server  # noqa: F401 - a fixture
from test_trace_many import named, nothing, page, said, searches  # noqa: F401 - a fixture

from selamark_app import fetch


def fast(t) -> list:
    """A watch that settles in a fraction of a second, and the desktop notices it gives."""
    t.watch.settle_s = 0.3
    t.watch.timer.setInterval(50)
    notices = []
    t.notify = lambda title, text: notices.append((title, text))
    return notices


def inbox(tmp_path, *before: str):
    folder = tmp_path / "inbox"
    folder.mkdir(exist_ok=True)
    for name in before:
        (folder / name).write_bytes(b"there before")
    return folder


def test_a_video_that_lands_in_the_folder_is_traced_once_it_is_still_and_once_only(
        window, fake_source, searches, monkeypatch, qtbot, tmp_path):
    answers, held, asked = searches
    folder = inbox(tmp_path, "before.mp4")
    w, t = page(window, monkeypatch)
    notices = fast(t)
    assert not t.watch_stop_btn.isVisible() and t.watch_btn.isVisible()
    t.watch_folder(folder)
    assert t.watch_label.isVisible() and "inbox" in t.watch_label.text() and t.watch_stop_btn.isVisible()
    assert t.watch_there_btn.isVisible() and not t.watch_btn.isVisible()
    answers.update({"new.mp4": named("Name One"), "plain.mp4": nothing()})
    (folder / "new.mp4").write_bytes(b"a video")
    (folder / "notes.txt").write_bytes(b"not a video")
    qtbot.waitUntil(lambda: asked == ["new.mp4"], timeout=5_000)
    wait_idle(qtbot, t)
    assert said(t) == [("new.mp4", "Match · Name One")] and t.files_view.isVisible(), "marked in the list"
    assert t.card.head.text() == "Name One" and "watched folder" in t.card.source.text()
    assert len(notices) == 1 and "new.mp4" in notices[0][1], notices
    assert "Name One" not in " ".join(notices[0]), "the notice leaves the name on the Trace page"
    (folder / "plain.mp4").write_bytes(b"another")
    qtbot.waitUntil(lambda: asked == ["new.mp4", "plain.mp4"], timeout=5_000)
    wait_idle(qtbot, t)
    assert said(t) == [("new.mp4", "Match · Name One"), ("plain.mp4", "Not our film")], "it joins the list"
    assert len(notices) == 1, "a file that names nobody gives no notice"
    qtbot.wait(600)
    assert asked == ["new.mp4", "plain.mp4"], "each traced once; the one there before not at all"


def test_a_file_still_growing_waits_until_it_is_still(window, fake_source, searches, monkeypatch, qtbot, tmp_path):
    answers, held, asked = searches
    folder = inbox(tmp_path)
    w, t = page(window, monkeypatch)
    fast(t)
    t.watch_folder(folder)
    answers["copying.mp4"] = nothing()
    p = folder / "copying.mp4"
    for _ in range(12):                     # 1.2 s of a file growing; the watch waits 0.3 s of stillness
        with open(p, "ab") as f:
            f.write(b"x" * 1000)
        qtbot.wait(100)
        assert asked == [], "a file still being written is not traced"
    qtbot.waitUntil(lambda: asked == ["copying.mp4"], timeout=5_000)
    wait_idle(qtbot, t)
    assert t.files[0].facts.size_bytes == 12_000, "traced whole"


def test_a_file_joins_the_queue_while_another_is_traced(window, fake_source, searches, monkeypatch, qtbot,
                                                        tmp_path):
    answers, held, asked = searches
    folder = inbox(tmp_path)
    w, t = page(window, monkeypatch)
    fast(t)
    t.watch_folder(folder)
    dropped = fake_source("dropped.mp4")
    answers.update({"dropped.mp4": named("Name Two"), "landed.mp4": named("Name One")})
    held["dropped.mp4"] = threading.Event()
    assert t.load_suspect(dropped)
    (folder / "landed.mp4").write_bytes(b"a video")
    qtbot.waitUntil(lambda: len(t.files) == 2, timeout=5_000)
    assert said(t) == [("dropped.mp4", "Tracing…"), ("landed.mp4", "Waiting")]
    held["dropped.mp4"].set()
    wait_idle(qtbot, t)
    assert said(t) == [("dropped.mp4", "Match · Name Two"), ("landed.mp4", "Match · Name One")]
    assert asked == ["dropped.mp4", "landed.mp4"]


def test_a_restart_keeps_the_folder_and_does_not_trace_a_file_again(window, make_store, fake_source, searches,
                                                                     monkeypatch, qtbot, tmp_path):
    answers, held, asked = searches
    folder = inbox(tmp_path, "before.mp4")
    w = window(make_store())
    w.show_page(1)
    t = w.trace
    monkeypatch.setattr(t, "jobs", lambda: ("a job",))
    fast(t)
    t.watch_folder(folder)
    answers.update({"first.mp4": nothing(), "second.mp4": nothing()})
    (folder / "first.mp4").write_bytes(b"a video")
    qtbot.waitUntil(lambda: asked == ["first.mp4"], timeout=5_000)
    wait_idle(qtbot, t)
    t.watch.shutdown()                      # the app is closed

    w2 = window(make_store())               # and opened again over what it saved
    t2 = w2.trace
    monkeypatch.setattr(t2, "jobs", lambda: ("a job",))
    fast(t2)
    assert t2.watch.folder == folder and "inbox" in t2.watch_label.text(), "the folder is still watched"
    (folder / "second.mp4").write_bytes(b"another")
    qtbot.waitUntil(lambda: asked == ["first.mp4", "second.mp4"], timeout=5_000)
    wait_idle(qtbot, t2)
    qtbot.wait(600)
    assert asked == ["first.mp4", "second.mp4"], "nothing traced before is traced again; nothing there before"


def test_a_file_still_waiting_its_turn_when_the_app_closes_is_traced_at_the_next_start(
        window, make_store, fake_source, searches, monkeypatch, qtbot, tmp_path):
    """A file was written down as traced the moment it was handed to the page. One waiting behind
    another trace when the app closed was then skipped for good: at the next start, and by Trace
    What Is There."""
    answers, held, asked = searches
    folder = inbox(tmp_path)
    w = window(make_store())
    w.show_page(1)
    t = w.trace
    monkeypatch.setattr(t, "jobs", lambda: ("a job",))
    fast(t)
    t.watch_folder(folder)
    answers.update({"long.mp4": nothing(), "waiting.mp4": named("Name One"), "broken.mp4": nothing()})
    held["long.mp4"] = threading.Event()
    (folder / "long.mp4").write_bytes(b"a long film")
    qtbot.waitUntil(lambda: asked == ["long.mp4"], timeout=5_000)
    (folder / "waiting.mp4").write_bytes(b"a video")
    qtbot.waitUntil(lambda: len(t.files) == 2, timeout=5_000)
    assert said(t) == [("long.mp4", "Tracing…"), ("waiting.mp4", "Waiting")]
    assert t.watch.there() == (0, 0), "what is waiting its turn is not handed over a second time"
    t.watch.shutdown()                      # the app is closed with one traced half-way and one waiting
    held["long.mp4"].set()
    wait_idle(qtbot, t)

    del asked[:]
    w2 = window(make_store())
    t2 = w2.trace
    monkeypatch.setattr(t2, "jobs", lambda: ("a job",))
    fast(t2)
    qtbot.waitUntil(lambda: "waiting.mp4" in asked, timeout=5_000)
    wait_idle(qtbot, t2)
    assert ("waiting.mp4", "Match · Name One") in said(t2)
    qtbot.wait(600)
    assert asked.count("waiting.mp4") == 1
    t2.watch.shutdown()

    del asked[:]
    w3 = window(make_store())               # once its trace has ended it is not traced again
    t3 = w3.trace
    monkeypatch.setattr(t3, "jobs", lambda: ("a job",))
    fast(t3)
    qtbot.wait(900)
    assert "waiting.mp4" not in asked


def test_a_watched_file_whose_trace_was_stopped_is_traced_at_the_next_start(
        window, make_store, fake_source, searches, monkeypatch, qtbot, tmp_path):
    """Stop and Quit while a watched file is traced: it has no answer, so it is not written down as
    traced, and the next start traces it."""
    answers, held, asked = searches
    folder = inbox(tmp_path)
    w = window(make_store())
    w.show_page(1)
    t = w.trace
    monkeypatch.setattr(t, "jobs", lambda: ("a job",))
    fast(t)
    t.watch_folder(folder)
    answers["half.mp4"] = named("Name One")
    held["half.mp4"] = threading.Event()
    (folder / "half.mp4").write_bytes(b"a video")
    qtbot.waitUntil(lambda: asked == ["half.mp4"], timeout=5_000)
    t.driver.cancel()                       # as Stop and Quit asks
    wait_idle(qtbot, t)
    assert said(t) == [("half.mp4", "Not traced")]
    qtbot.wait(600)
    assert asked == ["half.mp4"], "not handed over a second time while the app is open"
    t.watch.shutdown()

    del asked[:], held["half.mp4"]
    w2 = window(make_store())
    t2 = w2.trace
    monkeypatch.setattr(t2, "jobs", lambda: ("a job",))
    fast(t2)
    qtbot.waitUntil(lambda: "half.mp4" in asked, timeout=5_000)
    wait_idle(qtbot, t2)
    assert ("half.mp4", "Match · Name One") in said(t2)
    t2.watch.shutdown()


def test_trace_what_is_there_and_stop_watching(window, fake_source, searches, monkeypatch, qtbot, tmp_path):
    answers, held, asked = searches
    folder = inbox(tmp_path, "one.mp4", "two.mov")
    w, t = page(window, monkeypatch)
    fast(t)
    t.watch_folder(folder)
    answers.update({"one.mp4": nothing(), "two.mov": named("Name One"), "late.mp4": nothing()})
    qtbot.wait(500)
    assert asked == [], "what was there before is not traced by itself"
    t.watch_there_btn.click()
    qtbot.waitUntil(lambda: sorted(asked) == ["one.mp4", "two.mov"], timeout=5_000)
    wait_idle(qtbot, t)
    t.watch_there_btn.click()
    assert "already" in t.suspect_msg.text.text(), "each file is traced once"
    qtbot.wait(300)
    assert len(asked) == 2

    t.watch_stop_btn.click()
    assert t.watch.folder is None and t.store.watch_folder() is None and t.watch_btn.isVisible()
    (folder / "late.mp4").write_bytes(b"a video")
    qtbot.wait(600)
    assert len(asked) == 2, "a folder no longer watched is left alone"


def test_choosing_the_folder_opens_a_folder_window(window, fake_source, searches, monkeypatch, qtbot, tmp_path):
    folder = inbox(tmp_path)
    w, t = page(window, monkeypatch)
    fast(t)
    from selamark_app import trace_page
    monkeypatch.setattr(trace_page.QFileDialog, "getExistingDirectory", lambda *a, **k: str(folder))
    t.watch_btn.click()
    assert t.watch.folder == folder and t.store.watch_folder() == folder


def test_a_link_is_fetched_then_traced_and_its_answer_names_the_link(window, fake_source, searches, monkeypatch,
                                                                    qtbot, server):  # noqa: F811
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    t.link_refuse_local = False             # the test's server is on this computer
    assert "address" in t.link_field.toolTip(), "the field says the site sees this computer's address"
    url = f"{server.url}/film.mp4"
    answers["film.mp4"] = named("Name One")
    t.link_field.setText(url)
    t.fetch_btn.click()
    assert t.fetch_row.isVisible() and not t.fetch_btn.isEnabled()
    qtbot.waitUntil(lambda: asked == ["film.mp4"], timeout=10_000)
    wait_idle(qtbot, t)
    assert not t.fetch_row.isVisible() and t.fetch_btn.isEnabled() and t.link_field.text() == ""
    got = t.files[0].facts.path
    assert got.read_bytes() == VIDEO and got.parent == t.links_dir
    assert t.links_dir.parent == t.store.data_dir / "cache" / "links", "a folder of this window's own in the cache"
    assert t.card.head.text() == "Name One" and url in t.card.source.text()
    assert t.files_view.item(0).toolTip().endswith(url)


def test_a_page_link_is_refused_in_plain_words(window, fake_source, searches, monkeypatch, qtbot):
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    t.link_field.setText("https://www.youtube.com/watch?v=abc")
    t.fetch_link()
    assert t.suspect_msg.text.text() == fetch.PAGE_WORDS and not t.fetch_row.isVisible() and not asked


def test_cancel_stops_a_fetch_and_leaves_nothing(window, fake_source, searches, monkeypatch, qtbot,
                                                 server):  # noqa: F811
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    t.link_refuse_local = False
    t.link_field.setText(f"{server.url}/slow")
    t.fetch_link()
    qtbot.waitUntil(lambda: t.fetch_bar.value() > 0 or "MB" in t.fetch_words.text(), timeout=10_000)
    t.fetch_cancel_btn.click()
    qtbot.waitUntil(lambda: not t.fetch_row.isVisible(), timeout=10_000)
    assert "cancelled" in t.suspect_msg.text.text().lower() and not asked
    links = t.links_dir
    assert not links.exists() or not list(links.iterdir()), "no partial file is left"


def test_files_fetched_before_are_cleared_when_the_app_starts(window, make_store, fake_source, searches, monkeypatch):
    store = make_store()
    """Also what a window that is gone left in its own folder. A folder whose process still runs is
    another SELAMARK window's: its files are being traced or shown there, and stay."""
    import subprocess
    import sys
    store = make_store()
    links = store.data_dir / "cache" / "links"
    links.mkdir(parents=True)
    (links / "old.mp4").write_bytes(b"fetched last time")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    other = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        for pid in (gone.pid, other.pid):
            (links / str(pid)).mkdir()
            (links / str(pid) / "film.mp4").write_bytes(b"fetched there")
        window(store)
        assert not (links / "old.mp4").exists() and not (links / str(gone.pid)).exists()
        assert (links / str(other.pid) / "film.mp4").exists(), "a window still open keeps what it fetched"
    finally:
        other.communicate(b"")


def test_the_left_column_still_fits_the_window(window, tmp_path):
    w = window()
    w.resize(1100, 700)
    w.show_page(1)
    t = w.trace
    t.watch_folder(inbox(tmp_path))
    left = t.split.widget(0)
    assert left.minimumSizeHint().height() <= left.height(), (left.minimumSizeHint(), left.size())
    assert left.minimumSizeHint().width() <= left.width()


def test_what_was_asked_for_and_not_traced_when_the_app_closes_is_traced_at_the_next_start(
        window, make_store, fake_source, searches, monkeypatch, qtbot, tmp_path):
    """Trace What Is There hands over the files that were there before. They stayed written down as
    "there before", so one still waiting its turn when the app closed was skipped at the next start."""
    answers, held, asked = searches
    folder = inbox(tmp_path, "a.mp4", "b.mp4")
    w = window(make_store())
    w.show_page(1)
    t = w.trace
    monkeypatch.setattr(t, "jobs", lambda: ("a job",))
    fast(t)
    t.watch_folder(folder)
    answers.update({"a.mp4": nothing(), "b.mp4": named("Name One")})
    held["a.mp4"] = threading.Event()
    t.trace_what_is_there()
    qtbot.waitUntil(lambda: asked == ["a.mp4"], timeout=5_000)
    t.watch.shutdown()                      # closed with a.mp4 traced half-way and b.mp4 waiting
    t.driver.cancel()
    wait_idle(qtbot, t)

    del asked[:], held["a.mp4"]
    w2 = window(make_store())
    t2 = w2.trace
    monkeypatch.setattr(t2, "jobs", lambda: ("a job",))
    fast(t2)
    qtbot.waitUntil(lambda: sorted(asked) == ["a.mp4", "b.mp4"], timeout=5_000)
    wait_idle(qtbot, t2)
    assert ("b.mp4", "Match · Name One") in said(t2)
    t2.watch.shutdown()


def test_a_second_version_that_lands_while_the_first_is_traced_is_traced_too(
        window, fake_source, searches, monkeypatch, qtbot, tmp_path):
    """A new upload over a file being traced took the first one's place in the watch's books: when
    the first trace ended, the second version was written down as traced, and never was."""
    answers, held, asked = searches
    folder = inbox(tmp_path)
    w, t = page(window, monkeypatch)
    fast(t)
    t.watch_folder(folder)
    answers["up.mp4"] = nothing()
    held["up.mp4"] = threading.Event()
    (folder / "up.mp4").write_bytes(b"the first upload")
    qtbot.waitUntil(lambda: asked == ["up.mp4"], timeout=5_000)
    (folder / "up.mp4").write_bytes(b"the second upload, longer")
    qtbot.wait(900)
    assert asked == ["up.mp4"], "not handed over while its first version is traced"
    held.pop("up.mp4").set()
    qtbot.waitUntil(lambda: asked == ["up.mp4", "up.mp4"], timeout=8_000)
    wait_idle(qtbot, t)
    qtbot.wait(700)
    assert asked == ["up.mp4", "up.mp4"], "each version once"
    t.watch.shutdown()


def test_after_cancel_another_upload_at_the_same_name_is_traced(window, fake_source, searches, monkeypatch, qtbot,
                                                                tmp_path):
    """A watched file whose trace was cancelled kept its name held for as long as the app was open:
    another upload at that name was skipped, and Trace What Is There said everything was traced."""
    answers, held, asked = searches
    folder = inbox(tmp_path)
    w, t = page(window, monkeypatch)
    fast(t)
    t.watch_folder(folder)
    answers.update({"up.mp4": named("Name One"), "next.mp4": nothing()})
    held["up.mp4"] = threading.Event()
    (folder / "up.mp4").write_bytes(b"the first upload")
    qtbot.waitUntil(lambda: asked == ["up.mp4"], timeout=5_000)
    (folder / "next.mp4").write_bytes(b"waiting behind it")
    qtbot.waitUntil(lambda: len(t.files) == 2, timeout=5_000)
    t.cancel()
    wait_idle(qtbot, t)
    assert said(t) == [("up.mp4", "Not traced"), ("next.mp4", "Not traced")]
    qtbot.wait(700)
    assert asked == ["up.mp4"], "the same files are not handed over again by themselves"
    held.pop("up.mp4").set()
    del asked[:]
    (folder / "up.mp4").write_bytes(b"another upload at the same name, longer")
    qtbot.waitUntil(lambda: asked == ["up.mp4"], timeout=8_000)
    wait_idle(qtbot, t)
    qtbot.wait(700)
    assert asked == ["up.mp4"], "the new upload is traced; the stopped one beside it still waits to be asked for"
    assert t.watch.there() == (1, 0), "and Trace What Is There still knows it was not traced"
    qtbot.waitUntil(lambda: asked == ["up.mp4", "next.mp4"], timeout=8_000)
    wait_idle(qtbot, t)
    t.watch.shutdown()
