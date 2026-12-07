"""The render queue: a job set up on the Mark page is kept for later, the next one is set up in
its place, and Render Queue makes them one after another. Only what the window shows and does is
tested here: sources and renders are fakes (conftest)."""
from conftest import open_sheet, wait_idle

from PySide6.QtCore import QTimer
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


def for_copies(m) -> bool:
    """The main button makes this page's copies (and says how many), not the queue."""
    text = m.render_btn.text()
    return text.startswith("Render ") and text.endswith(("Copy", "Copies"))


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
    assert m.render_btn.text() == "Render 2 Copies" and m.queue_btn.text() == "Add to Queue" and m.queue_view_btn.isHidden()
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
    assert not m.add_to_queue() and "Open the film first" in m.rows_msg.text.text()
    assert m.load_source(fake_source())
    assert not m.add_to_queue() and "Add who gets a copy" in m.rows_msg.text.text()
    assert m.queue == [] and for_copies(m)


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
    assert m.queue == [] and store.queue() == [] and for_copies(m)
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
    assert store.queue() == [] and window(store).mark.render_btn.text() == "Render Copies", "a damaged file is no queue"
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
    assert m.queue == [] and store.queue() == [] and for_copies(m)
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
    """The first job is made; the window shuts down before the next one's turn comes."""
    seen = made(monkeypatch)
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    turns = []

    class Held(QTimer):                 # the next job's turn is held until the window has gone
        @staticmethod
        def singleShot(ms, *args):
            if getattr(args[-1], "__func__", None) is mark_page.MarkPage._queue_next:
                turns.append(args[-1])
            else:
                QTimer.singleShot(ms, *args)
    monkeypatch.setattr(mark_page, "QTimer", Held)
    assert m.render_queue()
    qtbot.waitUntil(lambda: bool(turns), timeout=30_000)
    w.shutdown()
    for turn in turns:
        turn()
    qtbot.wait(300)
    assert [j.source.name for j in seen] == ["Fake Clip.mp4"] and not m.driver.busy, \
        "the second job was not started after the window went"
    assert [j.source.name for j in store.queue()] == ["Second Film.mp4"], "and it is still in the queue"


# ---- found in review ----

def test_cancel_stops_the_queue_even_if_the_job_in_hand_finishes(window, make_store, fake_source, fake_render,
                                                               monkeypatch, qtbot):
    """A render in its last step when Cancel came ends as finished: the next job was started anyway."""
    seen = []

    def render(job, q, cancel, key=None):
        seen.append(job)
        fake_engine.finishes_though_cancelled(job, q, cancel, key)
    monkeypatch.setattr(mark_page, "run_render", render)
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    assert m.render_queue()
    qtbot.waitUntil(lambda: m.driver.run.phase is Phase.RUNNING, timeout=10_000)
    m.driver.cancel()                       # as Cancel does, and as Stop and Quit does
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    qtbot.wait(200)
    assert [j.source.name for j in seen] == ["Fake Clip.mp4"], "the second job was not started"
    assert [j.source.name for j in m.queue] == ["Second Film.mp4"] == [j.source.name for j in store.queue()], \
        "the one that finished is out of the queue; the other waits"
    assert "Queue stopped: 1 job made. 1 job still in the queue" in m.rows_msg.text.text()


def test_a_job_stopped_hard_with_all_its_copies_made_leaves_the_queue(window, make_store, fake_source, fake_render,
                                                                    monkeypatch, qtbot):
    """It went into the library but stayed in the queue, where the next try refused it: its copies
    were already there."""
    seen = []

    def render(job, q, cancel, key=None):
        seen.append(job)
        (fake_engine.publishes_then_crashes if len(seen) == 1 else fake_engine.renders)(job, q, cancel, key)
    monkeypatch.setattr(mark_page, "run_render", render)
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    assert m.render_queue()
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy and len(seen) == 2, timeout=30_000)
    assert m.queue == [] and store.queue() == [], m.rows_msg.text.text()
    assert len(w.library.entries) == 2 and "Queue finished: 2 jobs made" in m.rows_msg.text.text()


def test_a_queue_file_that_was_damaged_or_changed_by_hand_stops_nothing(window, make_store, fake_source, fake_render,
                                                                       monkeypatch, qtbot, tmp_path):
    import json
    good = job_to_raw(MarkJob(fake_source(), "good_job", ("Name One",), tmp_path / "copies", tmp_path / "keys"))
    bad = [{**good, "header": 7}, {**good, "job": "no good/name"}, {**good, "job": ""}, {**good, "crf": 1e400},
           {**good, "crf": 99}, {**good, "parallel": 0}, {**good, "alpha": float("nan")}, {**good, "names": ["  "]},
           {**good, "names": ["Name One", "Name One"]}, {**good, "source": ""}, {**good, "copies_dir": 5},
           {**good, "encoder": "magic"}, {**good, "card": {"x": float("inf")}}, {**good, "pre_filter": ["x"]},
           {**good, "visible": "yes"}, {**good, "names": "Al"}, {**good, "names": {"a": 1}},
           {**good, "names": ["Name One", "NAME ONE"]}, {**good, "names": ["Name  One"]}]
    for raw in bad:
        assert job_from_raw(json.loads(json.dumps(raw))) is None, raw
    assert job_from_raw(json.loads(json.dumps(good))) is not None
    store = make_store()
    store.data_dir.mkdir(parents=True, exist_ok=True)
    store.queue_path.write_text(json.dumps([*bad, good]), encoding="utf-8")
    assert [j.job for j in store.queue()] == ["good_job"], "what is no job is left out; the rest stays"
    m = window(store).mark
    assert m.render_btn.text() == "Render Queue (1)", "and the app opens"


def test_a_queued_job_is_checked_again_when_its_turn_comes(window, make_store, fake_source, fake_render, monkeypatch,
                                                         qtbot):
    """Room on the drive and the Pre-filter were checked when it was queued, not when it was made:
    jobs before it may have used the room, and a filter this ffmpeg lacks went to the engine."""
    seen = made(monkeypatch)
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    queue_up(m, fake_source, "Third Film.mp4", ["Name Four"])
    from dataclasses import replace
    m.queue[1] = replace(m.queue[1], pre_filter="nosuchfilter=1")
    monkeypatch.setattr(mark_page, "available_filters", lambda: {"delogo", "scale"})
    room = iter([10 ** 12])         # plenty for the first; the second is stopped at its filter; none for the third
    monkeypatch.setattr(mark_page, "free_space", lambda folder: next(room, 1))
    assert m.render_queue(False)
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert [j.source.name for j in seen] == ["Fake Clip.mp4"], "neither was sent to the engine"
    text = m.rows_msg.text.text()
    assert "1 of 3 jobs made" in text and "nosuchfilter" in text and "Not enough free space" in text
    assert [j.source.name for j in m.queue] == ["Second Film.mp4", "Third Film.mp4"]


def test_a_job_that_cannot_even_be_prepared_does_not_stop_the_ones_after_it(window, make_store, fake_source,
                                                                           fake_render, monkeypatch, qtbot):
    seen = made(monkeypatch)
    w, m = page(window, fake_source, make_store())
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    real = m.show_job

    def show(job):
        if job.source.name == "Fake Clip.mp4":
            raise RuntimeError("no such thing")
        return real(job)
    monkeypatch.setattr(m, "show_job", show)
    assert m.render_queue(False)
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert [j.source.name for j in seen] == ["Second Film.mp4"]
    assert "1 of 2 jobs made" in m.rows_msg.text.text() and "no such thing" in m.rows_msg.text.text()


def test_the_job_made_last_is_not_taken_for_a_new_one_when_the_queue_is_tried_again(window, make_store, fake_source,
                                                                                   fake_render, monkeypatch, qtbot):
    """After a queue with a failure, the page shows the last job made. Render Queue asked whether to
    add "the job on this page", and adding it failed: its copies were there."""
    seen = made(monkeypatch)
    w, m = page(window, fake_source, make_store(), name="A black film.mp4")       # the fake engine refuses it
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    assert m.render_queue(False)
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert m.facts.path.name == "Second Film.mp4" and len(m.queue) == 1
    assert "not in the queue" not in m.bar.detail.text()
    assert m.render_queue(), "it goes straight on with what is left"
    assert open_sheet(w) is None
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert [j.source.name for j in seen] == ["A black film.mp4", "Second Film.mp4", "A black film.mp4"]


def test_the_menu_and_the_messages_name_the_button_as_it_reads(window, make_store, fake_source, fake_render):
    from PySide6.QtGui import QAction
    w, m = page(window, fake_source, make_store())
    act = next(a for a in w.findChildren(QAction) if a.text() in ("Render Copies", "Render Queue"))
    assert act.text() == "Render Copies" and for_copies(m)
    assert m.add_to_queue()
    assert act.text() == "Render Queue" == m.render_btn.text().split(" (")[0]
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    m.edit_queued(m.queue[1])
    assert "render it now" not in m.rows_msg.text.text(), "one job still waits: the button is Render Queue"
    m.clear_queue()
    assert act.text() == "Render Copies"


def test_an_engine_that_cannot_be_started_does_not_hold_the_queue(window, make_store, fake_source, monkeypatch, qtbot):
    """The run was called running before its engine had started: when starting failed, nothing ever
    ended it, and no later job could start."""
    from conftest import InlineEngine
    seen = made(monkeypatch)
    starts = []

    class FailsOnce(InlineEngine):
        def start(self) -> None:
            starts.append(self.request)
            if len(starts) == 1:
                raise OSError("cannot start the engine")
            super().start()
    monkeypatch.setattr(mark_page, "EngineProcess", FailsOnce)
    w, m = page(window, fake_source, make_store())
    assert m.add_to_queue()
    queue_up(m, fake_source, "Second Film.mp4", ["Name Three"])
    assert m.render_queue(False)
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy, timeout=30_000)
    assert [j.source.name for j in seen] == ["Second Film.mp4"], "the job after it was made"
    assert "1 of 2 jobs made" in m.rows_msg.text.text() and "cannot start the engine" in m.rows_msg.text.text()
    assert [j.source.name for j in m.queue] == ["Fake Clip.mp4"] and m.render_btn.isEnabled()


def test_a_number_still_being_typed_is_taken_before_the_job_is_read(window, make_store, fake_source, fake_render,
                                                                  monkeypatch, qtbot):
    """A typed number is taken at Enter or on leaving its box. Ctrl+R leaves no box: the job was
    made, or queued, with the number the box had before."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    seen = made(monkeypatch)
    w, m = page(window, fake_source, make_store())
    w.activateWindow()
    m.card_size.box.setFocus()
    m.card_size.box.selectAll()
    QTest.keyClicks(m.card_size.box, "150")
    assert m.look().size == 100, "not taken yet"
    assert m.add_to_queue() and m.queue[0].card.size == 150
    m.clear_queue()
    m.card_when.setCurrentIndex(1)
    m.card_show.setFocus()
    m.card_show.selectAll()
    QTest.keyClicks(m.card_show, "1:30")
    assert m.render()
    qtbot.waitUntil(lambda: not m.driver.busy and len(seen) == 1, timeout=30_000)
    assert (seen[0].card.size, seen[0].card.show_s) == (150, 90.0)


def test_a_second_start_while_a_run_is_on_starts_no_second_engine(qapp):
    """The run refuses the second start before its engine is started: an engine started first
    would run with nothing holding it."""
    import pytest
    from selamark_app.driver import RunDriver
    from selamark_app.model import IllegalTransition

    class Engine:
        started = 0

        def start(self) -> None:
            Engine.started += 1
    d = RunDriver()
    try:
        d.start(Engine())
        with pytest.raises(IllegalTransition):
            d.start(Engine())
        assert Engine.started == 1 and d.busy
    finally:
        d.timer.stop()


def test_a_name_the_page_would_not_take_does_not_hold_the_queue(window, make_store, fake_source, fake_render,
                                                                monkeypatch, qtbot):
    """A name typed twice on the page stopped Render Queue before it asked whether the page's job
    was wanted at all."""
    seen = made(monkeypatch)
    w, m = page(window, fake_source, make_store())
    assert m.add_to_queue()
    assert m.load_source(fake_source("Second Film.mp4"))
    m.add_input.setText(m.rows[0].name)             # already in the list
    assert not m.render_queue() and not m.driver.busy
    sheet = open_sheet(w)
    assert sheet is not None and "Render the Queue Only" in sheet.buttons
    sheet.buttons["Render the Queue Only"].click()
    qtbot.waitUntil(lambda: m._queue_run is None and not m.driver.busy and len(seen) == 1, timeout=30_000)
    assert [j.source.name for j in seen] == ["Fake Clip.mp4"]


def test_a_name_in_the_box_that_no_job_would_take_holds_the_queue(window, make_store, fake_source, fake_render,
                                                                  monkeypatch, qtbot):
    """A saved queue, no film on the page, a name typed: Render Queue put the queued job on the page
    and the name was gone, with nothing said."""
    seen = made(monkeypatch)
    store = make_store()
    w, m = page(window, fake_source, store)
    assert m.add_to_queue()
    m2 = window(store).mark
    assert len(m2.queue) == 1 and m2.facts is None
    m2.add_input.setText("Name Nine")
    assert not m2.render_queue() and not m2.driver.busy and seen == []
    assert "Name Nine" in m2.rows_msg.text.text() and m2.add_input.text() == "Name Nine"
    m2.add_input.clear()
    assert m2.render_queue()
    qtbot.waitUntil(lambda: m2._queue_run is None and not m2.driver.busy and len(seen) == 1, timeout=30_000)

