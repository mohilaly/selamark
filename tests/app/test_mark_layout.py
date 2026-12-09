"""The Mark page as it is laid out, in the order of work: the film and the people who get a copy on
the left, the preview between, the copy's settings down the right with nothing to scroll for, and
controls that are slid and clicked rather than typed."""

from dataclasses import replace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton

from selamark_app import model
from selamark_app.model import (
    CARD_PLACES,
    MARK_STRENGTHS,
    CardLook,
    parse_seconds,
    quality_name,
    seconds_text,
)
from selamark_app.viewer import SAMPLE_NAME
from selamark_app.widgets import Sheet


def shown(window, size=(1600, 1000)):
    w = window()
    w.resize(*size)
    w.show()
    QTest.qWait(50)
    return w, w.mark


def at(m, w):
    return w.mapTo(m, QPoint(0, 0))


def test_the_page_reads_in_the_order_of_work(window):
    """Names were typed under the preview and everything else about the job at the right: the eye
    went left, down, right and down again. The film and the people who get a copy are now one
    column on the left, the preview has the whole height, and the panels are numbered."""
    w, m = shown(window, (1440, 900))
    film, names, view, insp = (at(m, x) for x in (m.source_panel, m.recipients_panel, m.viewer, m.inspector))
    assert film.x() == names.x() == 0 and names.y() >= film.y() + m.source_panel.height(), (
        "names under the film"
    )
    assert view.x() >= m.source_panel.width() and view.y() == 0 and m.viewer.height() == m.main.height()
    assert (
        insp.x() >= view.x() + m.viewer.width() and insp.y() == 0 and m.inspector.height() == m.main.height()
    )
    assert [p.step.text() for p in (m.source_panel, m.recipients_panel, m.inspector)] == ["1", "2", "3"]
    assert m.recipients_panel.title.text() == "WHO GETS A COPY"
    assert m.table.isColumnHidden(2), "a narrow list: the file's name is in each row's tooltip"
    assert m.inspector_body.minimumSizeHint().width() <= m.inspector.minimumWidth(), "no control is cut off"


def test_everything_in_the_right_panel_is_in_sight_with_nothing_to_scroll(window, fake_source):
    """With its three sections open the panel needed 965 px of the 738 a 1440 by 900 window gave."""
    w, m = shown(window, (1440, 900))
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    for sec in m.sections:
        assert sec.head.isChecked(), "every section is open as the page comes"
    room = m.inspector_scroll.viewport().height()
    assert m.inspector_body.sizeHint().height() <= room, "as it comes"
    m.card_when.buttons[1].click()  # a name that comes and goes has two more rows
    m.fine_btn.click()  # and so has an exact position
    QTest.qWait(20)
    assert m.card_x.isVisible() and m.card_fade.isVisible()
    assert m.inspector_body.sizeHint().height() <= room, "with every row it can have"
    for i, (_, name, _) in enumerate(
        MARK_STRENGTHS
    ):  # and whichever hidden mark is chosen: each has its own note
        m.strength.buttons[i].click()
        for seg, tiles, pattern in model.MARK_PATTERNS:
            m.pattern.setValue((seg, tiles))
            QTest.qWait(20)
            # a wrapped note's own size hint guesses its width (half of 80 letters), and for a long note
            # says a line more than it takes here; the scroll area goes by the height at its real width
            need = m.inspector_body.heightForWidth(m.inspector_scroll.viewport().width())
            assert need <= room and m.inspector_scroll.verticalScrollBar().maximum() == 0, (
                f"{name}, {pattern}: {need}"
            )
    assert m.inspector_body.minimumSizeHint().width() <= m.inspector.minimumWidth(), (
        "and none of them cut off"
    )
    assert not m.inspector_scroll.verticalScrollBar().isVisible()


def test_panel_sizes_stored_for_an_older_layout_are_not_given_to_the_new_panels(window, make_store):
    scratch = window(make_store("scratch")).mark
    scratch.main.setSizes([40, 1400, 160])  # nothing like the new panels' own sizes
    old = scratch.main.saveState()
    store = make_store()
    for key in (
        "mark/top",
        "mark/split",
        "mark/top2",
        "mark/split2",
        "mark/main2",
    ):  # what 0.9.0 and 0.10.0 kept
        store.save_layout(key, old)
    again = window(store).mark
    fresh = window(make_store("fresh")).mark
    QTest.qWait(50)
    assert again.main.sizes() == fresh.main.sizes(), "an older layout's panel sizes are not used"
    assert again.left.sizes() == fresh.left.sizes(), "nor given to the panels on the left"
    again.main.setSizes([320, 700, 400])
    again.save_layout()
    third = window(store).mark
    assert abs(third.main.sizes()[2] - again.main.sizes()[2]) <= 2, "the right panel's width is remembered"


def test_names_are_typed_in_one_place_and_the_preview_says_whose_copy_it_shows(window, fake_source, qtbot):
    """A Name list sat above Header and Footer: it looked like the place to type a name, and only
    picked one. Names are typed in the list on the left; clicking one shows that person's copy."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    assert not [c for c in m.inspector.findChildren(QComboBox) if c is m.viewer.recipient]
    assert SAMPLE_NAME in m.viewer.who.text() and "sample" in m.viewer.who.text()
    m.add_input.setText("Name One")
    m.add_btn.click()
    m.add_names(["Name Two"])
    assert m.viewer.who.text() == "Copy for Name One" and m.viewer.card_spec.name == "Name One"
    m.table.selectRow(1)
    assert m.viewer.who.text() == "Copy for Name Two" and m.viewer.card_spec.name == "Name Two"
    said = " ".join(lb.text() for lb in m.card_form.findChildren(QLabel))
    assert "every copy" in said, "Header and Footer are the job's, not one person's"


def test_the_name_on_the_picture_is_switched_in_its_sections_header(window, fake_source, qtbot):
    w, m = shown(window)
    assert m.load_source(fake_source())
    sec = m.sections[0]
    assert (
        sec.head.text() == "NAME ON THE PICTURE"
        and sec.isAncestorOf(m.visible)
        and not m.card_form.isAncestorOf(m.visible)
    )
    assert m.visible.isChecked() and m.visible.toolTip()
    QTest.mouseClick(m.visible, Qt.MouseButton.LeftButton)
    assert not m.visible.isChecked() and not m.header.isEnabled() and not m.viewer.card_spec.visible
    m.add_names(["Name One"])
    assert m.current_job().visible is False


def test_the_hidden_mark_is_a_named_choice_that_says_what_was_tested(window, fake_source, qtbot):
    """It was "Strength 1.2 grey levels", "Segment 1.0 s" and a filter typed by hand."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    sec = m.sections[2]
    assert sec.head.text() == "HIDDEN MARK" and [b.text() for b in m.strength.buttons] == [
        n for _, n, _ in MARK_STRENGTHS
    ]
    assert m.strength.currentText() == "Standard" and m.mark_tag.text() == "TESTED"
    assert "simulated" in m.mark_note.text() and "mark not found" in m.mark_note.text()
    m.strength.buttons[2].click()
    assert m.current_job().alpha == 1.8 and m.mark_tag.text() == "TESTED" and "most" in m.mark_note.text()
    m.strength.buttons[0].click()
    assert m.current_job().alpha == 0.8 and m.mark_tag.text() == "TESTED" and "least" in m.mark_note.text()
    m.strength.buttons[1].click()
    assert m.current_job().alpha == 1.2 and m.mark_tag.text() == "TESTED"
    assert (
        m.adv_note.text() == ""
        and (m.current_job().seg_seconds, m.current_job().tiles) == model.MARK_TESTED[1:]
    )
    m.pattern.setValue((1.0, 2))
    assert (
        m.mark_tag.text() == "FAILED A TEST"
        and "Classic" in m.mark_note.text()
        and "4 parts" in m.mark_note.text()
    )
    assert "5 s and 2 s" in m.mark_note.text() and "5 s and 2 s" in m.mark_tag.toolTip(), (
        "what it cannot do is said"
    )
    assert (m.current_job().seg_seconds, m.current_job().tiles) == (1.0, 2)
    assert "one real one traced" in m.mark_note.text(), (
        "the one real recording was of a Standard, Classic copy"
    )
    assert "pattern" in m.adv_note.text(), "what Advanced holds that is not as it comes"
    m.pattern.setValue(model.MARK_TESTED[1:])
    assert "one real one" not in m.mark_note.text() and "simulated only" in m.mark_note.text()


def test_the_page_says_of_each_choice_what_the_bench_showed(window, fake_source, qtbot):
    """Lighter and Stronger said NOT TESTED, and Advanced took any strength from 0.6 to 2.4 and any
    segment from 0.5 to 4 s: the page offered what nobody had tried. Every strength it has now
    passed every case of the bench with the pattern a job starts with. The classic pattern is
    offered beside it as the one older jobs have, and says which cases it does not pass; a job
    from elsewhere with another number is shown as it is, with what is known of it."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    assert not hasattr(m, "alpha"), "no strength of one's own: the three choices are the strengths"
    assert m.pattern.values() == [(seg, n) for seg, n, _ in model.MARK_PATTERNS]
    assert [m.pattern.itemText(i).split(":")[0] for i in range(m.pattern.count())] == ["Fine", "Classic"]
    fine, classic = (p[:2] for p in model.MARK_PATTERNS)
    for i, (alpha, _, _) in enumerate(MARK_STRENGTHS):
        m.strength.buttons[i].click()
        m.pattern.setValue(fine)
        job = m.current_job()
        assert (job.alpha, job.seg_seconds, job.tiles) == (alpha, *fine) and model.mark_tested(alpha, *fine)
        assert m.mark_tag.text() == "TESTED" and m.mark_tag.property("state") == "", alpha
        assert "Not tested" not in m.mark_note.text() and "mark not found" in m.mark_note.text()
        m.pattern.setValue(classic)
        job = m.current_job()
        assert (job.alpha, job.seg_seconds, job.tiles) == (alpha, *classic)
        assert model.mark_bench(alpha, *classic) == model.CLASSIC_SHORT and not model.mark_tested(
            alpha, *classic
        )
        assert m.mark_tag.text() == "FAILED A TEST" and m.mark_tag.property("state") == "off", alpha
        assert "5 s and 2 s" in m.mark_note.text() and "Not tested" not in m.mark_note.text()
    assert all(model.MARK_BENCH[(a, *fine)] == "" for a, _, _ in MARK_STRENGTHS), (
        "what a job starts with passed all"
    )
    odd = replace(m.current_job(), alpha=1.5, seg_seconds=3.0, tiles=2)  # a queued job from an older version
    assert m.show_job(odd)
    assert m.strength.currentIndex() == -1 and m.pattern.currentText() == "4 parts, every 3 s (not offered)"
    assert (
        m.mark_tag.text() == "NOT TESTED"
        and "1.5" in m.mark_note.text()
        and "Not tested" in m.mark_note.text()
    )
    assert (m.current_job().alpha, m.current_job().seg_seconds) == (1.5, 3.0), "it is made as it was queued"
    long = replace(m.current_job(), alpha=1.8, seg_seconds=4.0)  # benched, and one case did not pass: said
    assert m.show_job(long)
    assert m.mark_tag.text() == "FAILED A TEST" and m.mark_tag.property("state") == "off"
    assert "20 s clip was too short" in m.mark_note.text() and "20 s clip" in m.mark_tag.toolTip()
    assert not model.mark_tested(1.8, 4.0), "tested means every case passed"
    assert model.mark_bench(1.8, 2.0) is None, "0.13's 19 cases are not this version's 23: not called tested"
    m.strength.buttons[1].click()
    m.pattern.setValue(fine)
    assert m.pattern.count() == len(model.MARK_PATTERNS) and m.mark_tag.text() == "TESTED", (
        "and the odd one is gone"
    )
    half = replace(
        m.current_job(), alpha=1.2, seg_seconds=0.5, tiles=2
    )  # what 0.13.0 offered as "Every 0.5 s"
    assert m.show_job(half) and "not offered" in m.pattern.currentText()
    assert (m.current_job().seg_seconds, m.current_job().tiles) == (0.5, 2)
    assert m.mark_tag.text() == "FAILED A TEST" and "2 s clip named nobody" in m.mark_note.text(), (
        "benched: said"
    )
    assert all(model.mark_bench(a, 0.5, 2) == model.HALF_SECOND_SHORT for a, _, _ in MARK_STRENGTHS)


def test_a_new_job_has_the_fine_pattern_and_an_older_one_keeps_its_own(window, fake_source, qtbot):
    """Four parts of the picture carried a bit each, once a second, so a clip of a few seconds held
    too little of a copy's code to name anyone. A job starts with the fine pattern; one made or
    queued before keeps the pattern it has, and says which it is."""
    from selamark_app import engine
    from selamark_app.model import job_from_raw, job_to_raw

    w, m = shown(window)
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    seg, fine = model.MARK_TESTED[1:]
    assert (seg, fine) == (0.5, 8) == model.MARK_PATTERNS[0][:2]
    job = m.current_job()
    assert (
        (job.seg_seconds, job.tiles) == (seg, fine)
        and m.mark_tag.text() == "TESTED"
        and m.adv_note.text() == ""
    )
    made = engine.settings_for(job)
    assert (made.seg_seconds, made.tiles_x, made.tiles_y) == (seg, fine, fine), (
        "the engine is given what the page shows"
    )
    assert m.pattern.currentText() == "Fine: 64 parts, every 0.5 s"
    m.pattern.setValue((1.0, 2))
    job = m.current_job()
    assert job.tiles == 2 and engine.settings_for(job).tiles_x == 2 and "Classic" in m.adv_note.text()
    assert m.mark_tag.text() == "FAILED A TEST"
    raw = job_to_raw(replace(job, tiles=fine))
    assert job_from_raw(raw).tiles == fine, "kept in the queue"
    del raw["tiles"]  # as 0.13.0 wrote a queued job
    old = job_from_raw(raw, m.store.data_dir / "cache")
    assert old is not None and old.tiles == 2, "a job queued before the fine pattern is made as it was queued"
    assert m.show_job(replace(job, seg_seconds=seg, tiles=fine)) and m.pattern.value() == (seg, fine)
    assert m.show_job(old) and m.pattern.value() == (1.0, 2) and m.current_job().tiles == 2
    for bad in (0, 17, 2.5, "8", True):
        assert job_from_raw({**raw, "tiles": bad}) is None, bad
    odd = replace(job, tiles=4)  # the command line can make any: shown as it is
    assert m.show_job(odd) and m.pattern.currentText() == "16 parts, every 1 s (not offered)"
    assert m.mark_tag.text() == "NOT TESTED" and m.current_job().tiles == 4


def test_expert_settings_are_one_click_away_and_out_of_the_first_view(window, fake_source, qtbot):
    w, m = shown(window)
    assert m.load_source(fake_source())
    hidden = (m.keys, m.encoder, m.pattern, m.pre_filter)
    assert not any(x.isVisible() for x in hidden)
    assert m.card_x.isHidden() and m.card_y.isHidden()
    m.more_btn.click()
    sheet = w.findChild(Sheet)
    assert sheet is not None and all(sheet.isAncestorOf(x) and x.isVisible() for x in (m.keys, m.encoder))
    said = " ".join(lb.text() for lb in sheet.findChildren(QLabel))
    assert "PRIVATE" in said and "Never" in said, "the warning about the key is said in full"
    m.set_encoders(["x264", "nvenc"], "x264")
    m.encoder.setCurrentIndex(m.encoder.findData("nvenc"))
    sheet.buttons["Done"].click()
    QTest.qWait(20)
    assert not m.keys.isVisible() and "NVENC" in m.more_note.text().upper(), "what is not as it comes is said"
    m.add_names(["Name One"])
    assert m.current_job().encoder == "nvenc" and m.current_job().keys_dir == m.keys.path()
    m.adv_btn.click()
    sheet = [s for s in w.findChildren(Sheet) if s.isVisible()][-1]
    assert all(sheet.isAncestorOf(x) and x.isVisible() for x in (m.pattern, m.pre_filter))
    assert "fine pattern passed every test" in sheet.text.text()
    sheet.buttons["Done"].click()
    assert m.fine_btn.text() == "Exact position"
    m.fine_btn.click()
    assert m.card_x.isVisible() and m.card_y.isVisible() and m.fine_btn.text() == "Hide exact position"
    m.card_x.setValue(33)
    assert m.look().x == 0.33


def test_the_main_button_counts_the_copies_and_the_bar_says_what_comes_next(window, fake_source, qtbot):
    """ "Render All", and "Open a source and add recipients to render" whatever was missing."""
    w, m = shown(window)
    assert (
        m.render_btn.text() == "Render Copies" and "film" in m.bar.stage.text() and "1" in m.bar.stage.text()
    )
    assert not m.render_btn.isEnabled() and not m.queue_btn.isEnabled(), (
        "nothing to make yet: nothing to press"
    )
    assert m.load_source(fake_source())
    assert (
        "who gets a copy" in m.bar.stage.text() and "2" in m.bar.stage.text() and not m.render_btn.isEnabled()
    )
    m.add_names(["Name One"])
    assert m.render_btn.text() == "Render 1 Copy" and m.bar.stage.text() == "Ready to make 1 copy"
    assert m.render_btn.isEnabled() and m.queue_btn.isEnabled()
    m.add_names(["Name Two", "Name Three"])
    assert m.render_btn.text() == "Render 3 Copies"


def test_size_opacity_and_fade_are_slid_or_typed(window, fake_source, qtbot):
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.card_size.slider.setValue(150)
    assert m.look().size == 150 and m.card_size.box.value() == 150
    m.card_opacity.box.setValue(80)
    assert m.look().opacity == 80 and m.card_opacity.slider.value() == 80
    m.card_when.setCurrentIndex(1)
    m.card_fade.slider.setValue(12)  # tenths of a second
    assert m.look().fade_s == 1.2
    seen = []
    m.card_size.valueChanged.connect(seen.append)
    m.card_size.setValue(150)
    assert seen == [], "the same value again is no change"


def test_a_click_on_the_little_picture_puts_the_name_there(window, fake_source, qtbot):
    w, m = shown(window)
    assert m.load_source(fake_source())
    g = m.card_place
    assert g.currentText() == "Left"
    for name, x, y in CARD_PLACES:
        QTest.mouseClick(g, Qt.MouseButton.LeftButton, pos=g._spot(name).toPoint())
        assert (m.look().x, m.look().y) == (x, y) and g.currentText() == name, name
    m.card_x.setValue(33)
    assert g.currentText() == "Custom"
    m.visible.setChecked(False)
    QTest.mouseClick(g, Qt.MouseButton.LeftButton, pos=g._spot("Centre").toPoint())
    assert m.look().x == 0.33, "no card: nothing to place"


def test_a_card_that_comes_and_goes_is_on_for_a_while_and_off_for_a_while(window, fake_source, qtbot):
    """ "For 600 s, every 601 s" was how a card on for ten minutes and off for a second had to be
    said, and ten minutes was the most it could stay."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    assert m.card_when.currentText() == "All the time" and m.card_show.isHidden()
    m.card_when.buttons[1].click()
    assert m.look().timed and m.card_show.isVisible() and m.card_off.isVisible() and m.card_fade.isVisible()
    assert at(m, m.card_show).y() == at(m, m.card_off).y(), "on for and off for are read as one line"
    for typed, want in (("1:30", 90.0), ("2 min", 120.0), ("45", 45.0), ("0:20:00", 1200.0)):
        m.card_show.lineEdit().setText(typed)
        m.card_show.interpretText()
        assert m.look().show_s == want and m.look().every_s == want + m.card_off.value(), typed
    m.card_off.setValue(1)
    assert (m.look().show_s, m.look().every_s) == (1200.0, 1201.0)
    m.add_names(["Name One"])
    from sela_mark.embed import check_card

    from selamark_app import engine

    check_card(engine.settings_for(m.current_job()))


def test_a_length_of_time_is_written_and_read_the_way_it_is_said():
    for v, text in (
        (5, "5 s"),
        (2.5, "2.5 s"),
        (59.9, "59.9 s"),
        (60, "1:00"),
        (90, "1:30"),
        (600, "10:00"),
        (3600, "1:00:00"),
        (3725.5, "1:02:05.5"),
    ):
        assert seconds_text(v) == text and parse_seconds(text) == v, v
    for text, v in (
        ("90", 90),
        ("90s", 90),
        ("1.5 min", 90),
        ("2 minutes", 120),
        ("1 h", 3600),
        ("0:05", 5),
        (" 10:00 ", 600),
        ("2,5", 2.5),
    ):
        assert parse_seconds(text) == v, text
    for text in ("", "soon", "1:75", "1:2:3:4", "-5", "5 days"):
        assert parse_seconds(text) is None, text


def test_quality_is_a_named_level_on_a_slider_that_is_better_to_the_right(window, fake_source, qtbot):
    """Quality was a bare "17", and a lower number was the better one."""
    w, m = shown(window)
    assert m.crf.value() == 17 and m.crf.name.text() == "High" and "17" in m.crf.name.toolTip()
    assert "same as the source" in m.quality_note.text() and "a copy" not in m.quality_note.text()
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    assert "a copy" in m.quality_note.text(), "what one copy will weigh, once there is a source"
    assert m.quality_note.sizeHint().height() < 2 * m.quality_note.fontMetrics().height(), "said in one line"
    before = m.quality_note.text()
    m.crf.slider.setValue(m.crf.slider.value() + 6)  # to the right
    assert m.crf.value() == 11 and m.crf.name.text() == "Master" and m.current_job().crf == 11
    assert m.quality_note.text() != before
    m.crf.slider.setValue(m.crf.slider.minimum())  # all the way left
    assert m.crf.value() == 30 and quality_name(30) == "Smallest"
    names = [quality_name(c) for c in range(model.CRF_RANGE[0], model.CRF_RANGE[1] + 1)]
    assert names == sorted(names, key=[n for _, n, _ in model.QUALITY_LEVELS].index), "one run of each level"
    m.crf.setValue(99)
    assert m.crf.value() == 30


def test_how_many_copies_are_made_at_once_says_so(window):
    """It was called "Parallel"."""
    w, m = shown(window)
    labels = [lb.text() for lb in m.save_form.findChildren(QLabel)]
    assert "At once" in labels and "Parallel" not in labels
    m.parallel.setValue(1)
    assert m.parallel.box.text() == "1 copy"
    m.parallel.setValue(8)
    assert m.parallel.box.text() == "8 copies"


def test_how_many_copies_are_made_at_once_is_on_the_page(window, fake_source, qtbot):
    """It was behind More settings: what decides how long a job takes was out of sight."""
    w, m = shown(window, (1440, 900))
    assert m.load_source(fake_source())
    sec = m.sections[1]
    assert sec.head.text() == "SAVE" and sec.isAncestorOf(m.parallel) and m.parallel.isVisible()
    assert not m.more_form.isAncestorOf(m.parallel)
    assert at(m, m.crf).y() < at(m, m.parallel).y(), "under Quality"
    assert sec.isAncestorOf(m.more_btn) and at(m, m.more_btn).y() < at(m, m.job_name).y(), (
        "More settings: in the header"
    )
    assert m.parallel.slider.toolTip() and m.parallel.box.toolTip()
    assert (m.parallel.slider.minimum(), m.parallel.slider.maximum()) == (1, 16)
    m.parallel.slider.setValue(3)  # slid
    assert m.parallel.box.text() == "3 copies"
    m.parallel.box.setFocus()  # or typed
    m.parallel.box.selectAll()
    QTest.keyClicks(m.parallel.box, "12")
    QTest.keyClick(m.parallel.box, Qt.Key.Key_Return)
    assert m.parallel.slider.value() == 12
    m.add_names(["Name One"])
    assert m.current_job().parallel == 12
    m.more_btn.click()
    sheet = w.findChild(Sheet)
    assert "At once" not in [lb.text() for lb in sheet.findChildren(QLabel)], "said once, on the page"
    assert not sheet.isAncestorOf(m.parallel)
    sheet.buttons["Done"].click()
    assert "at once" not in m.more_btn.toolTip()


def test_the_recipients_bar_says_what_can_be_done(window, fake_source, qtbot):
    """Its actions were small grey words in the panel's header."""
    w, m = shown(window)
    bar = m.add_input.parentWidget()
    assert bar.objectName() == "ToolRow" and bar.height() >= 70, (
        "two rows: a name to add, then the list's actions"
    )
    for b, text in (
        (m.add_btn, "Add"),
        (m.paste_btn, "Paste List"),
        (m.import_btn, "Import File"),
        (m.remove_btn, ""),
    ):
        assert (
            isinstance(b, QPushButton)
            and b.text() == text
            and not b.icon().isNull()
            and b.parentWidget() is bar
        )
        assert b.height() >= 26 and b.toolTip()
    assert bar.minimumSizeHint().width() <= m.left.minimumWidth(), (
        "nothing in it is cut off in the narrow column"
    )
    assert "type a name" in m.add_input.placeholderText().lower() and m.add_input.actions(), (
        "with its own picture"
    )
    m.add_input.setText("Name One")
    m.add_btn.click()
    assert [r.name for r in m.rows] == ["Name One"] and m.add_input.text() == ""
    assert m.recipients_panel.count.text() == "1"
    m.table.clearSelection()
    assert not m.remove_btn.isEnabled(), "nothing picked: nothing to remove"
    m.table.selectRow(0)
    assert m.remove_btn.isEnabled()
    m.remove_btn.click()
    assert not m.rows and not m.remove_btn.isEnabled()


def test_import_file_asks_for_a_file(window, monkeypatch, tmp_path):
    """The button passed its "checked" state where a file was expected."""
    w, m = shown(window)
    names = tmp_path / "names.txt"
    names.write_text("Name One\nName Two\n", encoding="utf-8")
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(names), ""))
    m.import_btn.click()
    assert [r.name for r in m.rows] == ["Name One", "Name Two"]


def test_the_default_look_is_still_the_card_every_copy_had(window):
    w, m = shown(window)
    assert m.look() == CardLook()


# ---- found in review ----


def test_a_time_is_typed_key_by_key_and_taken_when_it_is_whole(window, fake_source, qtbot):
    """Each key was taken as it came: the "1" of "1:30" made the card one second long, and the box
    was rewritten under the typing."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.card_when.buttons[1].click()
    for typed, want in (("1:30", 90.0), ("2 min", 120.0), ("45", 45.0)):
        box = m.card_show
        box.setFocus()
        box.selectAll()
        QTest.keyClicks(box, typed)
        assert box.lineEdit().text() == typed, "nothing rewrites the box while it is typed in"
        QTest.keyClick(box, Qt.Key.Key_Return)
        assert m.look().show_s == want, typed
    m.card_size.box.setFocus()
    m.card_size.box.selectAll()
    QTest.keyClicks(m.card_size.box, "15")
    assert m.look().size == 100, "a number is taken when it is whole, not digit by digit"
    QTest.keyClicks(m.card_size.box, "0")
    QTest.keyClick(m.card_size.box, Qt.Key.Key_Return)
    assert m.look().size == 150 and m.card_size.slider.value() == 150


# ---- found in the review of 0.11.0 ----


def test_a_name_still_in_the_box_is_part_of_the_job(window, fake_source, fake_render, qtbot):
    """The last name was typed and Render pressed without Enter: it was left out, and nothing said so."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    m.add_input.setText("Name Two")
    assert m.add_to_queue() and m.queue[0].names == ("Name One", "Name Two") and m.add_input.text() == ""
    m.clear_queue()
    m.add_input.setText("name one")  # a name the list has: the job waits, and says why
    assert not m.add_to_queue() and m.rows_msg.text.text() and m.add_input.text() == "name one"
    m.add_input.clear()
    m.show_job(m.current_job())
    m.add_input.setText("Name Nine")  # a queued job put on the page takes nothing typed for another
    m.show_job(m.current_job())
    assert m.add_input.text() == "" and [r.name for r in m.rows] == ["Name One", "Name Two"]


def test_the_strength_shows_nothing_that_reads_as_more_protection(window, fake_source):
    """Three bars lit for Stronger read as "best protected". Each choice says what its tests showed
    and no more: the phone recording was simulated, and a real one may not be traced."""
    w, m = shown(window)
    assert not hasattr(m, "mark_bars")
    said = " ".join(lb.text() for lb in m.sections[2].findChildren(QLabel))
    assert "nobody sees" not in said, "Stronger may be seen"
    for i in range(3):
        m.strength.buttons[i].click()
        note = m.mark_note.text()
        assert "mark not found" in note, "what a trace may answer is said for every choice"
        assert "simulated" in note.lower(), "and that no phone ever filmed a screen in these tests"
        assert m.mark_tag.text() == "TESTED" and m.mark_tag.property("state") == ""
        assert m.mark_tag.toolTip(), "what the tag stands on"
    assert "may show" in m.mark_note.text(), "Stronger: said plainly"


def test_what_is_wrong_with_a_field_in_a_sheet_is_said_in_the_sheet(window, fake_source, monkeypatch, qtbot):
    """The words came up on the page, under the sheet that had the field."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.more_btn.click()
    sheet = w.findChild(Sheet)
    m.keys.set_path(m.copies.path() / "keys", emit=True)
    assert (
        sheet.isAncestorOf(m.keys_msg)
        and m.keys_msg.isVisible()
        and "inside" in m.keys_msg.text.text().lower()
    )
    assert "More settings" in m.folder_msg.text.text(), "and the page says where the field is"
    sheet.close()  # closed any way at all, the form is the page's again
    QTest.qWait(20)
    assert m.more_form.parentWidget() is m and not m.more_form.isVisible()
    from selamark_app import mark_page

    monkeypatch.setattr(mark_page, "available_filters", lambda: {"scale"})
    m.adv_btn.click()
    sheet = [s for s in w.findChildren(Sheet) if s.isVisible()][-1]
    m.pre_filter.setText("nosuchfilter=1")
    m.pre_filter.editingFinished.emit()
    assert (
        sheet.isAncestorOf(m.filter_msg)
        and m.filter_msg.isVisible()
        and "nosuchfilter" in m.filter_msg.text.text()
    )
    m.pattern.setValue((1.0, 2))
    sheet.buttons["Done"].click()
    assert m.pattern.value() == (1.0, 2) and "Advanced" in m.pre_filter_msg.text.text()


def test_more_settings_says_only_what_is_not_as_it_comes(window, fake_source):
    w, m = shown(window)
    assert m.more_note.text() == "", "as it comes: nothing to say, and no encoder's name on the page"
    m.set_encoders(["x264", "nvenc"], "nvenc")  # found on this computer after the page opened
    assert "NVENC" in m.more_note.text().upper()
    m.set_encoders(["x264", "nvenc"], "x264")
    assert m.more_note.text() == ""
    m.parallel.setValue(2)
    assert m.more_note.text() == "", "how many at once is on the page: its own row says it"


def test_a_long_name_in_the_previews_title_widens_nothing(window, fake_source):
    w, m = shown(window, (1440, 900))
    assert m.load_source(fake_source())
    before = w.minimumSizeHint().width()
    m.add_names(["<b>Name</b> " + "Long " * 60])
    assert w.minimumSizeHint().width() == before
    assert m.viewer.who.textFormat() == Qt.TextFormat.PlainText and "<b>Name</b>" in m.viewer.who.text()
    for tip in (m.viewer.who.toolTip(), m.model.data(m.model.index(0, 1), Qt.ItemDataRole.ToolTipRole)):
        assert "&lt;b&gt;Name&lt;/b&gt;" in tip and "<b>" not in tip, (
            "a tooltip shows the name as written, too"
        )


def test_every_cell_of_a_row_names_its_copys_file(window, fake_source):
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    for col in (0, 1, 3):
        assert "NameOne" in m.model.data(m.model.index(0, col), Qt.ItemDataRole.ToolTipRole), col
    assert "rename" in m.model.data(m.model.index(0, 1), Qt.ItemDataRole.ToolTipRole)
    assert "see that person's copy" in m.names_hint.text() and m.names_hint.isVisible()


def test_a_message_closed_by_its_own_button_leaves_no_empty_strip(window, fake_source):
    w, m = shown(window)
    m.rows_msg.show_message("Something to say.", "info")
    m._sync_msg_wrap()
    assert m.msg_wrap.isVisible()
    m.rows_msg.close_btn.click()
    assert not m.msg_wrap.isVisible()


def test_the_settings_say_they_are_ready_as_they_come(window):
    """A first look at the third panel read as a form to fill in before anything could be made."""
    w, m = shown(window, (1440, 900))
    assert m.settings_hint.isVisible() and "ready" in m.settings_hint.text().lower()
    assert m.inspector.header.isAncestorOf(m.settings_hint), (
        "in the panel's header: no height taken from the settings"
    )
    assert m.inspector.minimumSizeHint().width() <= 320, "and no width asked for"


# ---- found in the last review of 0.11.0 ----


def test_the_first_name_typed_and_not_added_can_be_rendered(window, fake_source, fake_render, qtbot):
    """Render took a name still in the box, but with no one in the list yet it could not be pressed."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    assert not m.render_btn.isEnabled()
    m.add_input.setText("Name One")
    assert m.render_btn.isEnabled() and m.queue_btn.isEnabled()
    assert "Enter" in m.bar.stage.text(), "and the bar says what to do with it"
    m.add_input.setText("   ")
    assert not m.render_btn.isEnabled() and "who gets a copy" in m.bar.stage.text()
    m.add_input.setText("Name One")
    assert m.add_to_queue() and m.queue[0].names == ("Name One",)


def test_a_name_the_list_would_not_take_is_said_to_be_why(window, fake_source, fake_render, qtbot):
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    m.add_input.setText("name one")
    assert not m.add_to_queue()
    assert m.rows_msg.text.text().startswith("The name still in the box was not added")


def test_a_message_closed_in_a_sheet_gives_its_room_back(window, fake_source):
    w, m = shown(window)
    assert m.load_source(fake_source())
    m.more_btn.click()
    sheet = w.findChild(Sheet)
    QTest.qWait(20)
    plain = sheet.card.height()
    m.keys.set_path(m.copies.path() / "keys", emit=True)
    QTest.qWait(20)
    assert m.keys_msg.isVisible() and sheet.card.height() > plain
    m.keys_msg.close_btn.click()
    QTest.qWait(20)
    assert sheet.card.height() == plain


def test_the_tested_tip_says_what_was_tested_and_what_was_not():
    """TESTED stands for the strength and the pattern. It must not read as if every Quality, encoder
    and name size had been run with them."""
    tip = model.TESTED_TIP
    assert "this strength and pattern" in tip and "these settings" not in tip
    assert "Not every Quality, encoder and name size" in tip and "README" in tip
