"""The Mark page as it is laid out: the Inspector down the whole height, the recipient's name
among the card's own lines, controls that are slid and clicked rather than typed, the recipients'
bar, and the output's quality in words."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QPushButton

from selamark_app import model
from selamark_app.model import CARD_PLACES, CardLook, parse_seconds, quality_name, seconds_text
from selamark_app.viewer import SAMPLE_NAME


def shown(window, size=(1600, 1000)):
    w = window()
    w.resize(*size)
    w.show()
    QTest.qWait(50)
    return w, w.mark


def test_the_inspector_runs_the_whole_height_of_the_page(window):
    """It stopped where the recipients began, so its settings had half the window and had to be
    scrolled; the list of names ran under it, empty."""
    w, m = shown(window)
    top = m.inspector.mapTo(m, QPoint(0, 0))
    assert top.y() == 0 and m.inspector.height() == m.main.height(), "from the top of the page to the render bar"
    names = m.recipients_panel.mapTo(m, QPoint(0, 0))
    assert names.x() + m.recipients_panel.width() <= top.x(), "the recipients end where the Inspector starts"
    assert m.viewer.mapTo(m, QPoint(0, 0)).x() + m.viewer.width() <= top.x()
    assert m.inspector_body.minimumSizeHint().width() <= m.inspector.minimumWidth(), "no control is cut off"
    assert m.inspector_body.minimumSizeHint().height() <= m.inspector.height(), "nothing to scroll for at this height"


def test_panel_sizes_stored_for_the_old_row_of_three_are_not_given_to_the_new_panels(window, make_store):
    store = make_store()
    w = window(store)
    old = w.mark.split.saveState()
    w.close()
    store.save_layout("mark/top", old)              # what 0.9.0 kept: a row of three
    store.save_layout("mark/split", old)
    again = window(store).mark
    assert again.top.count() == 2 and again.main.count() == 2
    again.main.setSizes([900, 400])
    again.save_layout()
    third = window(store).mark
    assert abs(third.main.sizes()[1] - again.main.sizes()[1]) <= 2, "the Inspector's width is remembered"


def test_the_recipients_name_is_among_the_cards_own_lines(window, fake_source, qtbot):
    """The picture showed a name nobody had typed ("Recipient Name"), and whose card it was could
    only be picked in the viewer's header. The name is now the first of the card's lines in the
    Inspector, and says it is a sample until there are recipients."""
    w, m = shown(window)
    assert m.load_source(fake_source())
    assert m.card_name is m.viewer.recipient and m.inspector.isAncestorOf(m.card_name)
    assert not m.viewer.findChildren(QComboBox), "and no longer in the viewer's header"
    form = m.card_form.layout()
    rows = {w_: form.getItemPosition(form.indexOf(w_))[0] for w_ in (m.card_name, m.header, m.footer)}
    assert rows[m.card_name] < rows[m.header] < rows[m.footer]
    assert SAMPLE_NAME in m.card_name.placeholderText() and "sample" in m.card_name.placeholderText()
    assert m.card_name_hint.isVisible() and "sample" in m.card_name_hint.text().lower()
    m.add_names(["Name One", "Name Two"])
    assert not m.card_name_hint.isVisible() and m.card_name.isEnabled()
    m.card_name.setCurrentText("Name Two")
    assert m.viewer.card_spec.name == "Name Two", "picking a name here is picking whose card the viewer shows"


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
    for typed, want in (("1:30", 90.0), ("2 min", 120.0), ("45", 45.0), ("0:20:00", 1200.0)):
        m.card_show.lineEdit().setText(typed)
        m.card_show.interpretText()
        assert m.look().show_s == want and m.look().every_s == want + m.card_off.value(), typed
    m.card_off.setValue(1)
    assert (m.look().show_s, m.look().every_s) == (1200.0, 1201.0)
    assert "On for 20:00, then off for 1 s" in m.card_when_note.text()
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
    assert m.crf.value() == 17 and m.crf.name.text() == "High · 17"
    assert "same as the source" in m.quality_note.text() and "a copy" not in m.quality_note.text()
    assert m.load_source(fake_source())
    m.add_names(["Name One"])
    assert "a copy (estimate)" in m.quality_note.text(), "what one copy will weigh, once there is a source"
    before = m.quality_note.text()
    m.crf.slider.setValue(m.crf.slider.value() + 6)             # to the right
    assert m.crf.value() == 11 and m.crf.name.text() == "Master · 11" and m.current_job().crf == 11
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
    labels = [lb.text() for lb in m.inspector.findChildren(type(m.card_name_hint))]
    assert "At once" in labels and "Parallel" not in labels
    m.parallel.setValue(1)
    assert m.parallel.text() == "1 copy"
    m.parallel.setValue(8)
    assert m.parallel.text() == "8 copies"


def test_the_recipients_bar_says_what_can_be_done(window, fake_source, qtbot):
    """Its actions were small grey words in the panel's header."""
    w, m = shown(window)
    bar = m.add_input.parentWidget()
    assert bar.objectName() == "ToolRow" and bar.height() >= 40
    for b, text in ((m.add_btn, "Add"), (m.paste_btn, "Paste List"), (m.import_btn, "Import File"),
                    (m.remove_btn, "Remove")):
        assert isinstance(b, QPushButton) and b.text() == text and not b.icon().isNull() and b.parentWidget() is bar
        assert b.height() >= 26 and b.toolTip()
    assert "type a name" in m.add_input.placeholderText() and m.add_input.actions(), "with its own picture"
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
