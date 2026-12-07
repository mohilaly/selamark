"""The Mark page as it is laid out, in the order of work: the film and the people who get a copy on
the left, the preview between, the copy's settings down the right with nothing to scroll for, and
controls that are slid and clicked rather than typed."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton

from selamark_app import model
from selamark_app.model import (CARD_PLACES, MARK_STRENGTHS, CardLook, parse_seconds, quality_name,
                                seconds_text)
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
    assert film.x() == names.x() == 0 and names.y() >= film.y() + m.source_panel.height(), "names under the film"
    assert view.x() >= m.source_panel.width() and view.y() == 0 and m.viewer.height() == m.main.height()
    assert insp.x() >= view.x() + m.viewer.width() and insp.y() == 0 and m.inspector.height() == m.main.height()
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
    m.card_when.buttons[1].click()                  # a name that comes and goes has two more rows
    m.fine_btn.click()                              # and so has an exact position
    QTest.qWait(20)
    assert m.card_x.isVisible() and m.card_fade.isVisible()
    assert m.inspector_body.sizeHint().height() <= room, "with every row it can have"
    assert m.inspector_body.minimumSizeHint().width() <= m.inspector.minimumWidth(), "and none of them cut off"
    assert not m.inspector_scroll.verticalScrollBar().isVisible()


def test_panel_sizes_stored_for_an_older_layout_are_not_given_to_the_new_panels(window, make_store):
    store = make_store()
    w = window(store)
    old = w.mark.main.saveState()
    w.close()
    for key in ("mark/top", "mark/split", "mark/top2", "mark/split2", "mark/main2"):    # what 0.9.0 and 0.10.0 kept
        store.save_layout(key, old)
    again = window(store).mark
    assert again.main.count() == 3 and again.left.count() == 2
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
    assert sec.head.text() == "NAME ON THE PICTURE" and sec.isAncestorOf(m.visible) and not m.card_form.isAncestorOf(m.visible)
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
    assert sec.head.text() == "HIDDEN MARK" and [b.text() for b in m.strength.buttons] == [n for _, n, _ in MARK_STRENGTHS]
    assert m.strength.currentText() == "Standard" and m.mark_tag.text() == "TESTED"
    assert "simulated" in m.mark_note.text() and "mark not found" in m.mark_note.text()
    m.strength.buttons[2].click()
    assert m.current_job().alpha == 1.8 and m.mark_tag.text() == "NOT TESTED" and "Not tested" in m.mark_note.text()
    m.strength.buttons[0].click()
    assert m.current_job().alpha == 0.8 and m.mark_tag.text() == "NOT TESTED"
    m.alpha.setValue(1.5)                            # an expert's own number, in Advanced
    assert m.strength.currentIndex() == -1 and "1.5" in m.mark_note.text() and m.mark_tag.text() == "NOT TESTED"
    m.strength.buttons[1].click()
    assert m.current_job().alpha == 1.2 and m.mark_tag.text() == "TESTED"
    m.seg.setValue(2.0)
    assert m.mark_tag.text() == "NOT TESTED" and "2 s" in m.mark_note.text(), "only 1.2 with 1 s was tested"
    assert "segment" in m.adv_note.text(), "what Advanced holds that is not as it comes"


def test_expert_settings_are_one_click_away_and_out_of_the_first_view(window, fake_source, qtbot):
    w, m = shown(window)
    assert m.load_source(fake_source())
    hidden = (m.keys, m.encoder, m.parallel, m.alpha, m.seg, m.pre_filter)
    assert not any(x.isVisible() for x in hidden)
    assert m.card_x.isHidden() and m.card_y.isHidden()
    m.more_btn.click()
    sheet = w.findChild(Sheet)
    assert sheet is not None and all(sheet.isAncestorOf(x) and x.isVisible() for x in (m.keys, m.encoder, m.parallel))
    said = " ".join(lb.text() for lb in sheet.findChildren(QLabel))
    assert "PRIVATE" in said and "Never" in said, "the warning about the key is said in full"
    m.parallel.setValue(4)
    sheet.buttons["Done"].click()
    QTest.qWait(20)
    assert not m.keys.isVisible() and "4 at once" in m.more_note.text()
    m.add_names(["Name One"])
    assert m.current_job().parallel == 4 and m.current_job().keys_dir == m.keys.path()
    m.adv_btn.click()
    sheet = [s for s in w.findChildren(Sheet) if s.isVisible()][-1]
    assert all(sheet.isAncestorOf(x) and x.isVisible() for x in (m.alpha, m.seg, m.pre_filter))
    sheet.buttons["Done"].click()
    m.fine_btn.click()
    assert m.card_x.isVisible() and m.card_y.isVisible()
    m.card_x.setValue(33)
    assert m.look().x == 0.33


def test_the_main_button_counts_the_copies_and_the_bar_says_what_comes_next(window, fake_source, qtbot):
    """"Render All", and "Open a source and add recipients to render" whatever was missing."""
    w, m = shown(window)
    assert m.render_btn.text() == "Render Copies" and "film" in m.bar.stage.text() and "1" in m.bar.stage.text()
    assert m.load_source(fake_source())
    assert "who gets a copy" in m.bar.stage.text() and "2" in m.bar.stage.text()
    m.add_names(["Name One"])
    assert m.render_btn.text() == "Render 1 Copy" and m.bar.stage.text() == "Ready to make 1 copy"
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
    m.card_fade.slider.setValue(12)                 # tenths of a second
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
    """"For 600 s, every 601 s" was how a card on for ten minutes and off for a second had to be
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
    for v, text in ((5, "5 s"), (2.5, "2.5 s"), (59.9, "59.9 s"), (60, "1:00"), (90, "1:30"), (600, "10:00"),
                    (3600, "1:00:00"), (3725.5, "1:02:05.5")):
        assert seconds_text(v) == text and parse_seconds(text) == v, v
    for text, v in (("90", 90), ("90s", 90), ("1.5 min", 90), ("2 minutes", 120), ("1 h", 3600), ("0:05", 5),
                    (" 10:00 ", 600), ("2,5", 2.5)):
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
    m.crf.slider.setValue(m.crf.slider.value() + 6)             # to the right
    assert m.crf.value() == 11 and m.crf.name.text() == "Master" and m.current_job().crf == 11
    assert m.quality_note.text() != before
    m.crf.slider.setValue(m.crf.slider.minimum())               # all the way left
    assert m.crf.value() == 30 and quality_name(30) == "Smallest"
    names = [quality_name(c) for c in range(model.CRF_RANGE[0], model.CRF_RANGE[1] + 1)]
    assert names == sorted(names, key=[n for _, n, _ in model.QUALITY_LEVELS].index), "one run of each level"
    m.crf.setValue(99)
    assert m.crf.value() == 30


def test_how_many_copies_are_made_at_once_says_so(window):
    """It was called "Parallel"."""
    w, m = shown(window)
    labels = [lb.text() for lb in m.more_form.findChildren(QLabel)]
    assert "At once" in labels and "Parallel" not in labels
    m.parallel.setValue(1)
    assert m.parallel.text() == "1 copy"
    m.parallel.setValue(8)
    assert m.parallel.text() == "8 copies"


def test_the_recipients_bar_says_what_can_be_done(window, fake_source, qtbot):
    """Its actions were small grey words in the panel's header."""
    w, m = shown(window)
    bar = m.add_input.parentWidget()
    assert bar.objectName() == "ToolRow" and bar.height() >= 70, "two rows: a name to add, then the list's actions"
    for b, text in ((m.add_btn, "Add"), (m.paste_btn, "Paste List"), (m.import_btn, "Import File"),
                    (m.remove_btn, "")):
        assert isinstance(b, QPushButton) and b.text() == text and not b.icon().isNull() and b.parentWidget() is bar
        assert b.height() >= 26 and b.toolTip()
    assert bar.minimumSizeHint().width() <= m.left.minimumWidth(), "nothing in it is cut off in the narrow column"
    assert "type a name" in m.add_input.placeholderText().lower() and m.add_input.actions(), "with its own picture"
    m.add_input.setText("Name One")
    m.add_btn.click()
    assert [r.name for r in m.rows] == ["Name One"] and m.add_input.text() == ""
    assert m.recipients_panel.count.text() == "1"
    m.table.selectRow(0)
    m.remove_btn.click()
    assert not m.rows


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
