"""Small widgets show what tells their contents apart."""

import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QWidget

from selamark_app import theme, widgets
from selamark_app.widgets import PathField

DEEP = Path("D:/Studio Share/Productions/Projects/A Long Film Title/Deliveries/2026")


def test_a_long_path_shows_its_end_so_two_folders_look_different(qtbot, qapp):
    theme.apply(qapp)  # the app's fonts: offscreen Qt has none of its own to draw with
    fields = []
    for leaf in ("Copies", "Keys"):
        f = PathField(leaf)
        qtbot.addWidget(f)
        f.resize(220, 26)
        f.show()
        f.set_path(DEEP / leaf)
        fields.append(f)
    qtbot.waitExposed(fields[1])
    copies, keys = fields
    assert copies.edit.cursorPosition() == len(copies.edit.text()), "the end of the path is in view"
    assert copies.edit.grab().toImage() != keys.edit.grab().toImage(), "Copies and Keys look the same"
    assert copies.edit.toolTip() == str(DEEP / "Copies"), "the whole path on hover"


def shown_texts(*roots) -> list[str]:
    """Every tooltip, label, button text and placeholder under these widgets."""
    out = []
    for root in roots:
        for w in [root, *root.findChildren(QWidget)]:
            out.append(w.toolTip())
            for attr in ("text", "placeholderText"):
                got = getattr(w, attr, None)
                if callable(got):
                    out.append(got())
    return out


def test_every_shortcut_the_mark_page_shows_is_written_the_computers_way(window, monkeypatch):
    """On a Mac, Qt writes Ctrl+O as ⌘O. Here the helper writes it that way on any computer: then
    no hint or tooltip on the Mark page, its viewer or the page bar may still say "Ctrl+"."""
    monkeypatch.setattr(
        widgets,
        "_native",
        lambda seq: (
            QKeySequence(seq).toString(QKeySequence.SequenceFormat.PortableText).replace("Ctrl+", "⌘")
        ),
    )
    w = window()
    v = w.mark.viewer
    texts = shown_texts(w.mark, w.page_bar) + [v.view.empty_text, v.view.empty_hint]
    assert [t for t in texts if "Ctrl+" in t] == []
    assert any("⌘O" in t for t in texts) and any("⌘R" in t for t in texts)


def test_the_helper_writes_what_qt_writes_here(qapp):
    want = QKeySequence("Ctrl+O").toString(QKeySequence.SequenceFormat.NativeText)
    assert widgets.shortcut("Ctrl+O") == want
    if sys.platform == "darwin":
        assert "Ctrl" not in widgets.shortcut("Ctrl+O") and "⌘" in widgets.shortcut("Ctrl+O")
    else:
        assert widgets.shortcut("Ctrl+O") == "Ctrl+O"


def test_backspace_removes_the_selected_recipient_as_delete_does(qtbot, window):
    """The Mac keyboard's delete key is Backspace."""
    w = window()
    m = w.mark
    m.add_names(["Name One", "Name Two", "Name Three"])
    w.activateWindow()
    qtbot.waitUntil(lambda: w.isActiveWindow())
    for key, left in (
        (Qt.Key.Key_Backspace, ["Name One", "Name Three"]),
        (Qt.Key.Key_Delete, ["Name Three"]),
    ):
        m.table.selectRow(1 if key == Qt.Key.Key_Backspace else 0)
        m.table.setFocus()
        qtbot.keyClick(m.table, key)
        assert [r.name for r in m.rows] == left, key


def test_the_card_wraps_a_path_at_its_separators(window, tmp_path):
    """A long path in the answer card was one word to Qt: it ran past the card's edge and was
    cut mid-name. It now breaks after a separator."""
    from pathlib import Path

    from selamark_app.answer import words
    from selamark_app.model import Answer, Film, Problem, ProblemKind, SearchOutcome, Tried

    gone = Path("F:/Footage/Festival_Screeners_2026/Very_Long_Folder_Name_For_Masters/Film_Final_v3.mp4")
    m = tmp_path / "jobA.manifest.json"
    o = SearchOutcome(
        Answer.NEEDS_ORIGINAL,
        (
            Tried(
                m,
                "jobA",
                Film.NO_ORIGINAL,
                problem=Problem(
                    ProblemKind.MISSING_ORIGINAL,
                    f"The original video is not at {gone}. Relink it to trace against this job.",
                ),
            ),
        ),
        0,
        1e-6,
        m,
    )
    t = window().trace
    w = words(o, None)
    t.card.show_answer(o, w, "jobA")
    shown = t.card.line.text()
    assert shown.replace("\u200b", "") == w.line
    for sep in ("\\", "/"):
        assert shown.count(sep) == shown.count(sep + "\u200b"), "a break after every separator"
    assert "\\" in shown or "/" in shown


def test_the_jobs_checks_list_keeps_both_ends_of_a_line_and_its_whole_in_a_tooltip(window, tmp_path):
    """A check's line (date, file, verdict) was cut at its end in the Jobs page's list."""
    import json

    from PySide6.QtCore import Qt
    from test_decide import job, write

    from selamark_app.engine import entry_from_manifest
    from selamark_app.model import Library

    m = job(tmp_path, "jobA", write(tmp_path / "Film.mp4", b"source"), {"Name One": b"1" * 64})
    rec = dict(
        date="2026-12-04T10:20:00+04:00",
        suspect="F:/Leaks/" + "a_very_long_leaked_file_name_" * 4 + ".mp4",
        verdict="match",
        accused=["Name One"],
    )
    m.with_name("jobA.checks.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    w = window()
    w.set_library(Library((entry_from_manifest(m, None),)))
    w.show_page(2)
    w.jobs.table.selectRow(0)
    h = w.jobs.history
    assert h.textElideMode() == Qt.TextElideMode.ElideMiddle
    item = h.item(0)
    assert item.toolTip() == item.text() and item.text().endswith("match: Name One")


def test_one_pure_rule_writes_ctrl_shortcuts(monkeypatch):
    """The Mark page's 'Open a source video first' wrote the Mac's shortcut inline; one pure
    function (no Qt) now holds that rule, and the window's helper agrees with it."""
    from selamark_app import model

    assert (
        model.native_shortcut("Ctrl+O", "darwin") == "⌘O"
        and model.native_shortcut("Ctrl+O", "win32") == "Ctrl+O"
    )
    assert widgets.shortcut("Ctrl+O") == model.native_shortcut("Ctrl+O")
    monkeypatch.setattr(model.sys, "platform", "darwin")
    said = model.job_problems(False, "job", (), None, None)[0]
    assert "⌘O" in said and "Ctrl" not in said


# ---------- a choice of two or three, side by side ----------


def _near(c, hex_colour: str, tol: int = 10) -> bool:
    from PySide6.QtGui import QColor

    want = QColor(hex_colour)
    return all(
        abs(a - b) <= tol
        for a, b in ((c.red(), want.red()), (c.green(), want.green()), (c.blue(), want.blue()))
    )


@pytest.mark.parametrize("choices", [["All the time", "Now and then"], ["Lighter", "Standard", "Stronger"]])
def test_the_choice_that_is_on_is_outlined_on_all_four_sides(qtbot, qapp, choices):
    """Neighbouring segments share one line between them. The one that is on is outlined in the
    accent on every side, whichever it is (the middle and the last had no left line, so they looked
    cut open), and no second line stands beside its outline."""
    theme.apply(qapp)
    s = widgets.Segmented(choices)
    qtbot.addWidget(s)
    s.resize(120 * len(choices), 28)
    s.show()
    qtbot.waitExposed(s)
    lines = (theme.C["edge"], theme.C["accent_lo"])
    for on in [*range(len(choices)), -1]:
        s.setCurrentIndex(on)
        img = s.grab().toImage()
        for i, b in enumerate(s.buttons):
            g = b.geometry()
            y, x = g.center().y(), g.center().x()
            if i == on:
                sides = {
                    "left": (g.left(), y),
                    "right": (g.right(), y),
                    "top": (x, g.top()),
                    "bottom": (x, g.bottom()),
                }
                cut = [
                    side
                    for side, (px, py) in sides.items()
                    if not _near(img.pixelColor(px, py), theme.C["accent_lo"])
                ]
                assert not cut, f"{choices[i]} is on and its outline is open on the {', '.join(cut)}"
            if i:  # the line between this segment and the one before: one, never two
                seen = [
                    px
                    for px in range(g.left() - 2, g.left() + 2)
                    if any(_near(img.pixelColor(px, y), c) for c in lines)
                ]
                assert len(seen) == 1, (
                    f"{len(seen)} lines between {choices[i - 1]} and {choices[i]} with {on} on"
                )


def test_a_click_never_hands_the_buttons_checked_state_to_its_slot(qtbot, qapp):
    """Export PDF Report did nothing: the button called `export_pdf(False)`, and False was taken
    for the file to write."""
    got = []

    class Page:
        def export(self, path=None):
            got.append(path)

    page = Page()
    for b in (
        widgets.button("Export", None, None, page.export),
        widgets.tool_button("Export", slot=page.export),
    ):
        qtbot.addWidget(b)
        b.click()
    assert got == [None, None]
