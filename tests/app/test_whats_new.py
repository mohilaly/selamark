"""What's new: the first start of a new version shows its notes from CHANGELOG.md, once, and Help
> What's New shows them again. A first install shows nothing; it has nothing to compare."""

from PySide6.QtWidgets import QTextBrowser

import sela_mark
from selamark_app import changelog

V = sela_mark.__version__


def _browser(sheet):
    return sheet.findChild(QTextBrowser, "WhatsNew")


def test_a_first_install_shows_nothing_and_remembers_this_version(window, make_store):
    store = make_store()
    store.settings.clear()  # never opened before: no settings at all
    w = window(store)
    assert w.show_whats_new_on_launch() is None
    assert store.last_seen_version() == V


def test_an_update_from_a_version_before_this_feature_shows_this_versions_notes(window, make_store):
    store = make_store()  # used before (its settings hold Preferences), no version seen recorded
    w = window(store)
    sheet = w.show_whats_new_on_launch()
    assert sheet is not None and sheet.title.text() == f"What's new in Underprint {V}"
    text = _browser(sheet).toPlainText()
    first = changelog.notes(V, changelog.read()).splitlines()[0]
    assert first.replace("**", "").strip()[:40] in text
    assert store.last_seen_version() == V
    sheet.dismiss()
    assert window(store).show_whats_new_on_launch() is None, "once"


def test_an_update_across_versions_shows_each_versions_notes(window, make_store):
    store = make_store()
    store.save_last_seen_version("0.13.0")
    w = window(store)
    sheet = w.show_whats_new_on_launch()
    text = _browser(sheet).toPlainText()
    for h, _ in changelog.since("0.13.0", V, changelog.read()):
        assert h in text
    assert "0.13.0 (" not in text
    sheet.dismiss()


def test_the_same_version_again_shows_nothing(window, make_store):
    store = make_store()
    store.save_last_seen_version(V)
    assert window(store).show_whats_new_on_launch() is None


def test_an_older_copy_opened_after_a_newer_one_shows_nothing_and_keeps_the_newer(window, make_store):
    store = make_store()
    store.save_last_seen_version("99.0.0")
    assert window(store).show_whats_new_on_launch() is None
    assert store.last_seen_version() == "99.0.0"


def test_help_whats_new_shows_this_versions_notes(window):
    """Through the menu item itself: a QAction hands its slot `checked`, which is not a version."""
    from PySide6.QtWidgets import QMenu

    from selamark_app.widgets import Sheet

    w = window()
    acts = [
        a
        for m in w.menuBar().findChildren(QMenu)
        for a in m.actions()
        if a.text() == "What's New in Underprint"
    ]
    assert len(acts) == 1
    acts[0].trigger()
    sheet = [s for s in w.findChildren(Sheet) if s.isVisible()][-1]
    assert sheet.title.text() == f"What's new in Underprint {V}"
    assert _browser(sheet).toPlainText().strip()
    sheet.dismiss()


def test_a_first_install_in_the_systems_own_settings_is_not_used_before(tmp_path):
    """On macOS the native settings also answer with the system's global preferences, so a first
    install looked used before and showed What's new over an empty window. Read only: nothing is
    written to the system's settings."""
    from PySide6.QtCore import QSettings

    from selamark_app.store import Store

    settings = QSettings("SELA-test-never-written", "selamark-test")
    assert not Store(settings, tmp_path / "data").used_before()
    assert settings.fallbacksEnabled(), "the fallback is the settings' own again"


def test_a_copy_opened_while_an_update_installs_shows_nothing(window, make_store, monkeypatch):
    from selamark_app import update

    monkeypatch.setattr(update, "install_running", lambda folder: "99.0.0")
    store = make_store()
    assert window(store).show_whats_new_on_launch() is None
    assert store.last_seen_version() is None


def test_no_changelog_shows_nothing(window, make_store, monkeypatch):
    monkeypatch.setattr(changelog, "read", lambda: None)
    store = make_store()
    assert window(store).show_whats_new_on_launch() is None
    assert store.last_seen_version() == V


def test_the_first_start_after_update_now_on_windows_shows_the_notes(window, make_store, monkeypatch):
    """Setup.exe starts the new version and can still be ending: install_running names this version."""
    from selamark_app import update

    monkeypatch.setattr(update, "install_running", lambda folder: V)
    store = make_store()
    sheet = window(store).show_whats_new_on_launch()
    assert sheet is not None and store.last_seen_version() == V
    sheet.dismiss()


def test_a_version_that_is_not_x_y_z_shows_nothing_and_keeps_the_newer_seen(window, make_store, monkeypatch):
    from selamark_app import engine

    monkeypatch.setattr(engine, "ENGINE_VERSION", "0.15.0rc1")
    store = make_store()
    store.save_last_seen_version("99.0.0")
    assert window(store).show_whats_new_on_launch() is None
    assert store.last_seen_version() == "99.0.0"


def test_the_update_outcome_comes_first_and_the_notes_when_it_is_closed(
    window, make_store, monkeypatch, qapp
):
    from PySide6.QtCore import QEvent

    from selamark_app.widgets import Sheet

    store = make_store()
    w = window(store)
    outcome = Sheet(w, "Underprint is updated", "", [("OK", None)])
    monkeypatch.setattr(w, "show_update_outcome", lambda: outcome)
    w.show_launch_sheets()

    def titles():
        return [s.title.text() for s in w.findChildren(Sheet) if s.isVisible()]

    assert titles() == ["Underprint is updated"]
    outcome.buttons["OK"].click()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # the closed sheet is deleted, as the loop would
    assert titles() == [f"What's new in Underprint {V}"]
    assert store.last_seen_version() == V


def test_with_no_update_outcome_the_notes_show_at_once(window, make_store, monkeypatch):
    from selamark_app.widgets import Sheet

    store = make_store()
    w = window(store)
    monkeypatch.setattr(w, "show_update_outcome", lambda: None)
    w.show_launch_sheets()
    assert [s.title.text() for s in w.findChildren(Sheet) if s.isVisible()] == [
        f"What's new in Underprint {V}"
    ]


def test_closing_the_window_with_the_update_outcome_open_records_nothing(
    window, make_store, monkeypatch, qapp
):
    from PySide6.QtCore import QEvent

    from selamark_app.widgets import Sheet

    store = make_store()
    w = window(store)
    outcome = Sheet(w, "Underprint is updated", "", [("OK", None)])
    monkeypatch.setattr(w, "show_update_outcome", lambda: outcome)
    w.show_launch_sheets()
    w.close()
    outcome.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert store.last_seen_version() is None, "its notes are still to be seen, at the next start"


def test_a_card_already_open_at_the_start_comes_first(window, make_store, qapp):
    """Files a stopped render left are named in a card as the window opens: What's new waits."""
    from PySide6.QtCore import QEvent

    from selamark_app.widgets import Sheet

    store = make_store()
    w = window(store)
    leftovers = Sheet(w, "Files left from a stopped render", "", [("OK", None)])
    w.show_launch_sheets()
    assert [s.title.text() for s in w.findChildren(Sheet) if s.isVisible()] == [leftovers.title.text()]
    leftovers.buttons["OK"].click()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert [s.title.text() for s in w.findChildren(Sheet) if s.isVisible()] == [
        f"What's new in Underprint {V}"
    ]
