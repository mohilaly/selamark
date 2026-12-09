"""The Inspector's controls for the visible name card: where it sits, how big, how strong, when it
shows; the viewer's preview of it; and the default a job starts with."""

from dataclasses import replace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from sela_mark.embed import Settings
from selamark_app import engine
from selamark_app.model import CardLook, Preferences, card_text
from selamark_app.prefs import PrefsDialog
from selamark_app.viewer import SAMPLE_NAME, card_qimage


def loaded(window, fake_source, qtbot):
    m = window().mark
    assert m.load_source(fake_source())
    qtbot.waitUntil(
        lambda: m.viewer.view.frame is not None and m.viewer.view.card is not None, timeout=10_000
    )
    return m


def test_a_job_starts_with_the_card_every_copy_had_before(window, fake_source, qtbot):
    """The new controls say what the card always was, and a job that touches none of them is
    rendered with the engine's own defaults."""
    m = loaded(window, fake_source, qtbot)
    assert m.look() == CardLook()
    assert (m.card_place.currentText(), m.card_both.isChecked()) == ("Left", True)
    assert (m.card_size.value(), m.card_opacity.value(), m.card_when.currentText()) == (
        100,
        41,
        "All the time",
    )
    assert m.card_show.isHidden() and m.card_off.isHidden() and m.card_fade.isHidden(), (
        "its times are shown only for a card that comes and goes"
    )
    assert m.inspector_body.minimumSizeHint().width() <= m.inspector.minimumWidth(), (
        "no control is cut off at the panel's edge"
    )
    m.add_names(["Name One"])
    s = engine.settings_for(m.current_job())
    assert s == replace(
        Settings(),
        crf=s.crf,
        parallel=s.parallel,
        encoder=s.encoder,
        seg_seconds=s.seg_seconds,
        tiles_x=s.tiles_x,
        tiles_y=s.tiles_y,
    ), "nothing but the output and the hidden pattern differs"
    assert (s.seg_seconds, s.tiles_x, s.tiles_y) == (0.5, 8, 8), "the fine pattern: the app's own, since 0.14"


def test_the_card_can_be_looked_at_before_anyone_is_added(window, fake_source, qtbot):
    """With no recipients the viewer showed no card at all, so its look could not be set first."""
    m = loaded(window, fake_source, qtbot)
    v = m.viewer
    assert not m.rows and v.card_spec.name is None
    assert v.view.card == card_qimage(SAMPLE_NAME, v._size(), m.preview_settings())
    assert SAMPLE_NAME in v.who.text() and "sample" in v.who.text(), (
        "and the preview says the name is a sample"
    )
    m.add_names(["Name One"])
    qtbot.waitUntil(
        lambda: v.view.card == card_qimage("Name One", v._size(), m.preview_settings()), timeout=5_000
    )
    m.visible.setChecked(False)
    assert v.view.card is None, "no card on the copies: none on the preview"


def test_each_control_reaches_the_preview_and_the_job(window, fake_source, qtbot):
    m = loaded(window, fake_source, qtbot)
    m.add_names(["Name One"])
    m.card_place.pick("Top right")
    m.card_both.setChecked(False)
    m.card_size.setValue(150)
    m.card_opacity.setValue(80)
    m.card_when.setCurrentIndex(1)
    assert not m.card_show.isHidden() and not m.card_off.isHidden() and not m.card_fade.isHidden()
    m.card_show.setValue(4)
    m.card_off.setValue(16)
    m.card_fade.setValue(1)
    want = CardLook(0.824, 0.2, False, 150, 80, True, 4.0, 20.0, 1.0)
    assert m.look() == want and m.current_job().card == want
    s = engine.settings_for(m.current_job())
    assert (s.card_x, s.card_y, s.card_both, s.card_size, s.card_opacity) == (0.824, 0.2, False, 150, 80)
    assert (s.card_show_s, s.card_every_s, s.card_fade_s) == (4.0, 20.0, 1.0)
    v = m.viewer
    assert v.card_spec.settings == m.preview_settings() and v.card_spec.settings.card_size == 150
    qtbot.waitUntil(
        lambda: v.view.card == card_qimage("Name One", v._size(), m.preview_settings()), timeout=5_000
    )
    assert "Play the preview" in m.card_when.buttons[1].toolTip()
    m.card_when.setCurrentIndex(0)
    s = engine.settings_for(m.current_job())
    assert (s.card_show_s, s.card_every_s) == (0.0, 0.0) and m.card_show.isHidden()
    assert m.look().show_s == 4.0, "its times are kept for when it is turned on again"


def test_a_typed_spot_is_custom_and_a_named_place_keeps_its_exact_spot(window, fake_source, qtbot):
    m = loaded(window, fake_source, qtbot)
    assert m.card_x.value() == 17.6 and round(m.card_y.value(), 1) in (51.2, 51.3)
    m.card_size.setValue(120)
    assert (m.look().x, m.look().y) == (0.176, 0.5125), "what the boxes round to is not read back"
    m.card_x.setValue(40)
    assert m.look().x == 0.4 and m.look().y == 0.5125 and m.card_place.currentText() == "Custom"
    m.card_x.setValue(50)
    assert m.card_place.currentText() == "Centre"
    for typed in (48, 52):  # typed, from the middle or from outside it, either side
        m.card_x.setValue(typed)
        assert m.look().x == 0.5 and m.card_x.value() == 50, (
            "with a name opposite, near the middle the two are one"
        )
        m.card_x.setValue(40)
        m.card_x.setValue(typed)
        assert m.look().x == 0.5 and m.card_x.value() == 50, typed
    m.card_both.setChecked(False)
    m.card_x.setValue(48)
    assert m.look().x == 0.48, "one name alone sits where it is put"
    m.card_both.setChecked(True)
    assert m.look().x == 0.5
    # The arrows step out of the middle to the nearest spot with room for two names, either way.
    m.card_x.stepUp()
    assert m.look().x == 0.55 and m.card_x.value() == 55, m.look()
    m.card_x.stepDown()
    assert m.look().x == 0.5
    m.card_x.stepDown()
    assert m.look().x == 0.45 and m.card_x.value() == 45, m.look()
    m.card_x.stepDown()
    assert m.look().x == 0.44
    m.card_x.setValue(2)
    assert m.look().x == 0.05, "never off the picture"


def test_dragging_the_name_in_the_viewer_places_it(window, fake_source, qtbot):
    m = loaded(window, fake_source, qtbot)
    view = m.viewer.view
    fr = view.frame_rect()

    def at(x, y):
        return QPoint(round(fr.left() + x * fr.width()), round(fr.top() + y * fr.height()))

    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=at(0.176, 0.5125))
    assert m.look() == CardLook(), "a click alone moves nothing"
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=at(0.2, 0.5))
    QTest.mouseMove(view, at(0.3, 0.35))
    QTest.mouseMove(view, at(0.4, 0.3))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=at(0.4, 0.3))
    look = m.look()
    assert abs(look.x - 0.376) < 0.01 and abs(look.y - 0.3125) < 0.01, look
    assert m.card_place.currentText() == "Custom" and look.both, "still on both sides"
    assert abs(m.card_x.value() - 37.6) < 1
    # The name on the opposite side is taken by its own spot, and its twin follows.
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=at(1 - look.x, look.y))
    QTest.mouseMove(view, at(1 - look.x + 0.05, look.y))
    QTest.mouseMove(view, at(0.8, 0.6))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=at(0.8, 0.6))
    assert abs(m.look().x - 0.2) < 0.01 and abs(m.look().y - 0.6) < 0.01, m.look()
    # Brought together, the two names are one in the middle (side by side they would have no room).
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=at(0.2, 0.6))
    QTest.mouseMove(view, at(0.3, 0.6))
    QTest.mouseMove(view, at(0.47, 0.6))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=at(0.47, 0.6))
    assert m.look().x == 0.5 and m.card_place.currentText() == "Custom"
    m.set_look(replace(m.look(), x=0.2))
    m.visible.setChecked(False)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=at(0.2, 0.6))
    QTest.mouseMove(view, at(0.5, 0.5))
    QTest.mouseMove(view, at(0.6, 0.5))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=at(0.6, 0.5))
    assert abs(m.look().x - 0.2) < 0.01, "no card: nothing to drag"


def test_a_card_that_comes_and_goes_does_so_while_the_viewer_plays(window, fake_source, qtbot):
    """Paused, the card is whole wherever the playhead is, so it can be designed; playing, it shows
    as the copies will."""
    m = loaded(window, fake_source, qtbot)
    m.set_look(CardLook(timed=True, show_s=2, every_s=5, fade_s=1))
    v = m.viewer
    v.pos = 96  # 4 s into a 24 fps clip: away
    assert v._card_strength() == 1.0, "paused"
    v.rate = 1
    assert v._card_strength() == 0.0
    v.pos = 12
    assert v._card_strength() == 0.5, "fading in"
    v.pos = 24
    assert v._card_strength() == 1.0
    v.rate = 0
    m.set_look(CardLook())
    v.rate, v.pos = 1, 96
    assert v._card_strength() == 1.0, "all the time"
    v.rate = 0


def test_the_times_always_make_a_card_that_can_be_shown(window, fake_source, qtbot):
    """The engine refuses a card on for longer than its own stretch, or a fade longer than half its
    stay: the controls never make one."""
    m = loaded(window, fake_source, qtbot)
    m.card_when.setCurrentIndex(1)
    m.card_show.setValue(60)
    assert m.look().every_s == 85 and m.card_off.value() == 25, "longer on: as long off as before"
    m.card_show.setValue(2)
    m.card_fade.setValue(5)
    assert m.look().fade_s == 1.0
    m.add_names(["Name One"])
    from sela_mark.embed import check_card

    check_card(engine.settings_for(m.current_job()))


def test_save_as_default_starts_new_jobs_with_this_card_and_reset_brings_the_first_one_back(
    window, make_store, fake_source, qtbot
):
    store = make_store()
    w = window(store)
    m = w.mark
    assert m.load_source(fake_source())
    look = CardLook(0.5, 0.8, False, 70, 55, True, 3.0, 12.0, 0.5)
    m.set_look(look)
    m.header.setText("Screener")
    m.card_default_act.trigger()  # Save as Default, in the section header's menu
    assert w.prefs.card == look and w.prefs.header == "Screener" and store.prefs().card == look
    assert "Saved" in m.rows_msg.text.text()
    again = window(store).mark
    assert again.look() == look and again.header.text() == "Screener", "the next time the app opens"
    again.card_reset_act.trigger()
    assert again.look() == CardLook() and store.prefs().card == look, (
        "Reset changes this job, not the default"
    )


def test_preferences_keep_the_card_and_take_any_stored_value(window, make_store):
    look = CardLook(0.3, 0.7, False, 150, 90, True, 4.0, 40.0, 2.0)
    store = make_store()
    base = store.prefs()
    store.save_prefs(replace(base, card=look))
    assert store.prefs().card == look
    raw = replace(base, card=look).to_raw()
    old = {k: v for k, v in raw.items() if not k.startswith("card_")}
    assert Preferences.from_raw(old, base).card == CardLook(), "preferences saved by an earlier version"
    odd = {
        **raw,
        "card_x": "9",
        "card_size": "nonsense",
        "card_opacity": "500",
        "card_show_s": "50",
        "card_every_s": "10",
        "card_fade_s": "nan",
    }
    got = Preferences.from_raw(odd, base).card
    assert (got.x, got.size, got.opacity) == (0.95, 100, 100) and got.every_s == 51 and got.fade_s == 0.5, got
    w = window(store)
    dlg = PrefsDialog(w.prefs, [w.prefs.encoder], w)
    assert card_text(look) in dlg.card_note.text()
    assert dlg.prefs().card == look, "saving the dialog does not lose the card set in the Inspector"
    dlg.deleteLater()


def test_a_look_says_itself_in_a_few_words():
    assert card_text(CardLook()) == "left and opposite, size 100%, opacity 41%, all the time"
    assert (
        card_text(CardLook(0.5, 0.2, True, 80, 60, True, 5.0, 30.0, 0.5))
        == "top centre, size 80%, opacity 60%, on for 5 s, off for 25 s"
    )
    assert card_text(CardLook(0.33, 0.4, False)).startswith("at 33% across, 40% down, size")


# ---- found in review ----


def test_saving_the_card_as_default_changes_nothing_else_of_the_job_in_hand(
    window, make_store, fake_source, qtbot
):
    """Save as Default applied every preference again: the job's encoder went back to the default one."""
    store = make_store()
    w = window(store)
    m = w.mark
    assert m.load_source(fake_source())
    m.set_encoders(["x264", "nvenc"], "nvenc")
    w.apply_prefs(replace(w.prefs, encoder="x264"))
    m.encoder.setCurrentIndex(m.encoder.findData("nvenc"))
    m.crf.setValue(23)
    m.set_look(CardLook(size=150))
    m.card_default_act.trigger()
    assert store.prefs().card == CardLook(size=150) and w.prefs.card == m.prefs.card == CardLook(size=150)
    assert m.encoder.currentData() == "nvenc" and m.crf.value() == 23, "this job keeps what was set for it"


def test_the_card_cannot_be_dragged_while_its_copies_are_being_made(window, fake_source, fake_render, qtbot):
    """The Inspector is locked during a render, but a drag in the viewer still moved the previewed
    card, away from the one the copies were getting."""
    m = loaded(window, fake_source, qtbot)
    m.add_names(["Name One"])
    assert m.render()
    assert m.driver.busy
    before = m.look()
    m.viewer.card_moved.emit(0.4, 0.3)
    assert m.look() == before
    qtbot.waitUntil(lambda: not m.driver.busy, timeout=20_000)
    m.viewer.card_moved.emit(0.4, 0.3)
    assert m.look().x == 0.4, "and can again once they are made"


def test_the_app_and_the_engine_agree_where_two_names_become_one():
    from sela_mark.embed import CARD_MEET as engines

    from selamark_app.model import CARD_MEET

    assert CARD_MEET == engines
