"""The render queue: a job set up on the Mark page is kept for later, the next one is set up in
its place, and Render Queue makes them one after another. Only what the window shows and does is
tested here: sources and renders are fakes (conftest)."""
from conftest import open_sheet, wait_idle

from PySide6.QtWidgets import QMenu

import fake_engine
from selamark_app import mark_page
from selamark_app.model import CardLook, MarkJob, Phase, job_from_raw, job_to_raw


def page(window, fake_source, store=None, name="Fake Clip.mp4", names=("Name One", "Name Two")):
    w = window(store) if store is not None else window()
    m = w.mark
    assert m.load_source(fake_source(name))
    m.add_names(list(names))
    return w, m


def queue_up(m, fake_source, clip: str, names) -> None:
    """Set up another job on the page and queue it."""
    assert m.load_source(fake_source(clip))
    m._set_rows(())
    m.add_names(list(names))
    assert m.add_to_queue(), m.rows_msg.text.text()


def made(monkeypatch) -> list:
    """The jobs the fake engine was asked to make, in order."""
    seen = []

    def renders(job, q, cancel, key=None):
        seen.append(job)
        fake_engine.renders(job, q, cancel, key)
    monkeypatch.setattr(mark_page, "run_render", renders)
    return seen


def test_a_job_is_kept_for_later_and_the_page_is_free_for_the_next(window, make_store, fake_source, fake_render):
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.render_btn.text() == "Render All" and m.queue_btn.text() == "Add to Queue" and m.queue_view_btn.isHidden()
    assert m.add_to_queue()
    job = m.queue[0]
    assert job == m.current_job() and [j.job for j in store.queue()] == [job.job], "kept on disk too"
    assert m.render_btn.text() == "Render Queue (1)" and m.queue_view_btn.isVisible()
    assert m.queue_view_btn.text() == "Queue: 1"
    assert "is in the queue (2 copies)" in m.rows_msg.text.text() and "Set up the next job" in m.rows_msg.text.text()
    assert m.bar.stage.text().startswith("1 job in the queue") and "2 copies" in m.bar.stage.text()
    assert not m.driver.busy and len(m.rows) == 2, "nothing is made yet, and the page keeps what it had"
    assert not m.add_to_queue() and "already in the queue" in m.rows_msg.text.text() and len(m.queue) == 1
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    assert [j.source.name for j in m.queue] == ["Fake Clip.mp4", "Second Film.mp4"]
    assert m.render_btn.text() == "Render Queue (2)" and "3 copies" in m.bar.stage.text()


def test_a_job_that_cannot_be_made_is_not_queued(window, fake_source, fake_render):
    w = window()
    m = w.mark
    assert not m.add_to_queue() and "Open a source video first" in m.rows_msg.text.text()
    assert m.load_source(fake_source())
    assert not m.add_to_queue() and "Add at least one recipient" in m.rows_msg.text.text()
    assert m.queue == [] and m.render_btn.text() == "Render All"


def test_render_queue_makes_every_job_in_order(window, make_store, fake_source, fake_render, monkeypatch, qtbot):
    seen = made(monkeypatch)
    store = make_store()
    w, m = page(window, fake_source, store)
    m.header.setText("First")
    m.set_look(CardLook(size=150))
    m.crf.setValue(20)
    assert m.add_to_queue()
    m.header.setText("Second")
    m.set_look(CardLook(0.5, 0.8, False))
    m.crf.setValue(17)
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    queue_up(m, fake_source, "Third Film.mp4", ["Name Four", "Name Five"])
    stages = []
    m.driver.changed.connect(lambda run, ev: stages.append(m.bar.stage.text()))
    assert m.render(), "the main button is Render Queue while there is one"
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert [j.source.name for j in seen] == ["Fake Clip.mp4", "Second Film.mp4", "Third Film.mp4"]
    assert (seen[0].header, seen[0].card.size, seen[0].crf, seen[0].names) == ("First", 150, 20, ("Name One", "Name Two"))
    assert (seen[1].header, seen[1].card, seen[1].crf) == ("Second", CardLook(0.5, 0.8, False), 17)
    assert m.queue == [] and store.queue() == [] and m.render_btn.text() == "Render All"
    assert "Queue finished: 3 jobs made" in m.rows_msg.text.text()
    assert len(w.library.entries) == 3, "each is a job in the library, as after any render"
    assert any(s.startswith("Job 2 of 3") and "Second_Film" in s for s in stages), stages[:6]
    assert m.facts.path.name == "Third Film.mp4" and [r.name for r in m.rows] == ["Name Four", "Name Five"], \
        "the page shows the job made last"
    assert m.driver.run.phase is Phase.DONE and m.reveal_btn.isVisible()


def test_a_job_that_fails_stays_in_the_queue_and_the_rest_are_made(window, make_store, fake_source, fake_render,
                                                                  monkeypatch, qtbot):
    seen = made(monkeypatch)
    store = make_store()
    w, m = page(window, fake_source, store, name="A black film.mp4")       # the fake engine refuses it
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    queue_up(m, fake_source, "Gone Film.mp4", ["Name Four"])
    m.queue[2].source.unlink()
    assert m.render_queue()
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert [j.source.name for j in seen] == ["A black film.mp4", "Second Film.mp4"]
    text = m.rows_msg.text.text()
    assert "Queue finished: 1 of 3 jobs made" in text and "Still in the queue" in text
    assert "A_black_film" in text and "Gone_Film" in text and "not there any more" in text
    assert [j.source.name for j in m.queue] == ["A black film.mp4", "Gone Film.mp4"] == \
        [j.source.name for j in store.queue()]
    assert m.render_btn.text() == "Render Queue (2)"


def test_cancel_stops_the_queue_and_keeps_what_is_left(window, make_store, fake_source, fake_render, monkeypatch,
                                                      qtbot):
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    monkeypatch.setattr(mark_page, "run_render", fake_engine.checks_cancel_then_says_so)
    assert m.render_queue()
    qtbot.waitUntil(lambda: m.driver.run.phase is Phase.RUNNING, timeout=10_000)
    m.cancel()
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert "Queue stopped: 0 jobs made. 2 jobs still in the queue" in m.rows_msg.text.text()
    assert len(m.queue) == 2 == len(store.queue()) and m.render_btn.text() == "Render Queue (2)"


def test_the_queue_is_there_the_next_time_the_app_opens(window, make_store, fake_source, fake_render):
    store = make_store()
    w, m = page(window, fake_source, store)
    m.set_look(CardLook(0.5, 0.2, False, 120, 80, True, 90.0, 100.0, 1.0))
    assert m.add_to_queue()
    again = window(store).mark
    assert again.queue == m.queue and again.render_btn.text() == "Render Queue (1)"
    assert again.queue[0].card == CardLook(0.5, 0.2, False, 120, 80, True, 90.0, 100.0, 1.0)
    assert again.queue[0].cache_dir == store.data_dir / "cache"
    store.queue_path.write_text("not json", encoding="utf-8")
    assert store.queue() == [] and window(store).mark.render_btn.text() == "Render All", "a damaged file is no queue"
    store.queue_path.write_text('[{"job": "x"}, 7, {"card": {}}]', encoding="utf-8")
    assert store.queue() == []


def test_a_job_is_the_same_after_it_is_written_and_read(tmp_path):
    job = MarkJob(tmp_path / "a film.mp4", "a_film_20261207", ("Name One", "اسم"), tmp_path / "c", tmp_path / "k",
                  False, "Header", None, CardLook(0.3, 0.7, False, 80, 60, True, 4.0, 40.0, 2.0), "nvenc", 21, 4,
                  1.4, 2.0, "delogo=x=1:y=2:w=3:h=4")
    assert job_from_raw(job_to_raw(job)) == job
    import json
    assert job_from_raw(json.loads(json.dumps(job_to_raw(job)))) == job
    for bad in (None, [], {}, {"job": "x"}, {**job_to_raw(job), "names": []}, {**job_to_raw(job), "crf": "high"},
                {**job_to_raw(job), "card": {"x": "left"}}):
        assert job_from_raw(bad) is None, bad


def test_the_queues_menu_takes_a_job_out_or_back_onto_the_page(window, make_store, fake_source, fake_render):
    store = make_store()
    w, m = page(window, fake_source, store)
    m.header.setText("First")
    assert m.add_to_queue()
    m.header.setText("Second")
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    queue_up(m, fake_source, "Third Film.mp4", ["Name Four"])
    menu = m.show_queue()
    assert isinstance(menu, QMenu)
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts[0].startswith("3 jobs in the queue") and "Fake_Clip" in texts[1] and "2 copies" in texts[1]
    assert texts[-1] == "Clear the Queue"
    menu.close()
    first, second = m.queue[0], m.queue[1]
    m.remove_queued(second)
    assert [j.source.name for j in m.queue] == ["Fake Clip.mp4", "Third Film.mp4"] == \
        [j.source.name for j in store.queue()]
    m.edit_queued(first)
    assert m.facts.path.name == "Fake Clip.mp4" and m.header.text() == "First"
    assert [r.name for r in m.rows] == ["Name One", "Name Two"] and m.current_job() == first
    assert [j.source.name for j in m.queue] == ["Third Film.mp4"] and "out of the queue" in m.rows_msg.text.text()
    m.clear_queue()
    assert m.queue == [] and store.queue() == [] and m.render_btn.text() == "Render All"
    assert m.queue_view_btn.isHidden()


def test_a_job_on_the_page_that_is_not_queued_is_asked_about(window, make_store, fake_source, fake_render,
                                                           monkeypatch, qtbot):
    seen = made(monkeypatch)
    w, m = page(window, fake_source, make_store())
    assert m.add_to_queue()
    assert m.load_source(fake_source("Second Film.mp4"))
    assert "the job on this page is not in the queue" in m.bar.detail.text()
    assert not m.render_queue() and not m.driver.busy
    sheet = open_sheet(w)
    assert sheet is not None and "is not in the queue" in sheet.title.text() and "Second_Film" in sheet.text.text()
    assert list(sheet.buttons) == ["Cancel", "Render the Queue Only", "Add It and Render"]
    sheet.buttons["Add It and Render"].click()
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy and len(seen) == 2, timeout=30_000)
    assert [j.source.name for j in seen] == ["Fake Clip.mp4", "Second Film.mp4"] and m.queue == []


def test_nothing_queued_starts_in_a_window_that_is_closing(window, make_store, fake_source, fake_render, monkeypatch,
                                                         qtbot):
    seen = made(monkeypatch)
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    assert m.render_queue()
    w.shutdown()
    qtbot.wait(300)
    assert len(seen) <= 1 and not m.driver.busy, "the second job was not started after the window went"
    assert len(store.queue()) >= 1, "and it is still in the queue"
