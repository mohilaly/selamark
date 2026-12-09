"""Show Evidence opens the pictures of the answer: the suspect and the original side by side at
the same moment, the hidden mark on demand, the evidence along the film in blocks, and every
recipient against the bar. Frames are decoded off the UI thread; the PDF carries the same pictures."""

import threading

import pytest
from conftest import reencode, wait_idle
from PySide6.QtCore import QPoint, QRect, Qt

from selamark_app import evidence_view
from selamark_app.evidence import code_counts
from selamark_app.model import Phase, Verdict


def render(qtbot, m, job, names):
    m.job_name.setText(job)
    m.add_names(names)
    assert m.render(), m.rows_msg.text.text()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE
    return m.outcome


def traced(qtbot, t, suspect, verdict):
    assert t.load_suspect(suspect)
    wait_idle(qtbot, t)
    assert t.driver.run.phase is Phase.DONE and t.outcome.trace.verdict is verdict, t.outcome
    t.card.evidence_btn.setChecked(True)
    assert t.evidence.isVisible()
    return t.outcome.trace


def frames_shown(qtbot, v):
    qtbot.waitUntil(lambda: v.left.image is not None and v.right.image is not None, timeout=30_000)


def test_a_match_shows_both_frames_the_mark_the_timeline_and_the_bar(
    qtbot, window, media, tmp_path, monkeypatch
):
    on_ui_thread = []
    real = evidence_view.grab_frame

    def spy(*a, **kw):
        on_ui_thread.append(threading.current_thread() is threading.main_thread())
        return real(*a, **kw)

    monkeypatch.setattr(evidence_view, "grab_frame", spy)

    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    job = render(qtbot, m, "vis", ["Name One", "Name Two", "Name Three"])
    w.show_page(1)
    leak = reencode(job.copies[1], tmp_path / "leak.mp4", "-ss", "1", "-vf", "scale=480:-2")
    traced(qtbot, t, leak, Verdict.MATCH)

    v, tl, chart = t.pair, t.timeline, t.chart
    frames_shown(qtbot, v)
    mo = v.moment
    assert mo.suspect is not None and abs(mo.original - (mo.suspect + 24)) <= 1, "the leak starts a second in"
    assert "leak.mp4" in v.left_title.text()
    assert tl.playhead == mo.original

    assert [s.name for s in chart.standings][0] == "Name Two" and chart.standings[0].named
    assert not any(s.named for s in chart.standings[1:])
    assert chart.selected == t.outcome.trace.rows[0].id and tl.data.who == "Name Two"
    assert t.coverage.text().endswith("Each block is 1 s."), "a 12 s clip shows a block per second"

    target = 24 * 6
    qtbot.mouseClick(tl, Qt.MouseButton.LeftButton, pos=tl.point_for(target))
    assert abs(v.moment.original - target) <= 2 and abs(v.moment.suspect - (v.moment.original - 24)) <= 2
    assert tl.playhead == v.moment.original
    frames_shown(qtbot, v)

    # Reveal Hidden Mark: what the suspect holds at the left, what the named copy was given at the
    # right, and under them the code itself, given and read.
    code, rows = t.code, t.outcome.trace.rows
    assert not t.code_box.isVisible() and v.right.heat is None
    v.reveal_btn.setChecked(True)
    qtbot.waitUntil(lambda: v.left.heat is not None and v.right.heat is not None, timeout=30_000)
    assert "amplified" in v.left.caption and "noise" in v.left.caption
    assert "Name Two" in v.right.caption and "key" in v.right.caption, "drawn from the key, and it says so"
    assert t.code_box.isVisible() and code.data.who == "Name Two" and "NAME TWO" in t.code_title.text()
    read, same = code_counts(code.data)
    assert read == t.outcome.trace.usable_bits and same / read == pytest.approx(rows[0].bit_agreement)
    assert (
        f"{same:,} of the {read:,} bits" in t.code_words.text() and "does not name" not in t.code_words.text()
    )
    part = code.data.seg_frames  # the strip counts in the pattern's own steps: half seconds for Fine
    assert part == 12 and code.at == v.moment.original // part, "the strip marks the part of the film in view"
    qtbot.mouseClick(code, Qt.MouseButton.LeftButton, pos=code.point_for(3))
    assert v.moment.original // part == 3 and code.at == 3 and tl.playhead == v.moment.original
    named = t.export_pdf(tmp_path / "named.pdf").read_bytes().count(b"/Subtype /Image")
    assert named >= 7, "both frames, both marks, the code, the timeline and the chart"

    other = rows[1].id
    qtbot.mouseClick(chart, Qt.MouseButton.LeftButton, pos=chart.row_point(1))
    assert chart.selected == other and tl.data.who == rows[1].name, "the timeline follows the pick"
    assert code.data.who == rows[1].name and f"does not name {rows[1].name}" in t.code_words.text()
    qtbot.waitUntil(lambda: rows[1].name in v.right.caption, timeout=30_000)

    v.example(1)
    assert v.moment in v.samples
    assert on_ui_thread and not any(on_ui_thread), "frames are decoded off the UI thread"

    pdf = t.export_pdf(tmp_path / "report.pdf").read_bytes()
    assert pdf.count(b"/Subtype /Image") >= 4, "frames, the mark, the timeline and the chart"
    assert pdf.count(b"/Subtype /Image") == named - 2, (
        "on paper, no mark or code of a copy the trace did not name"
    )
    v.reveal_btn.setChecked(False)
    assert not t.code_box.isVisible() and v.right.heat is None, "and the original is itself again"


def test_an_exact_copy_and_an_unmarked_file_show_why(qtbot, window, media, tmp_path, monkeypatch):
    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    job = render(qtbot, m, "why", ["Name One", "Name Two"])
    w.show_page(1)

    traced(qtbot, t, job.copies[0], Verdict.EXACT)
    assert t.timeline.data.ev.exact
    assert [(s.name, s.text) for s in t.chart.standings] == [
        ("Name One", "identical file"),
        ("Name Two", "different file"),
    ]
    frames_shown(qtbot, t.pair)
    # T10c: an exact copy's report rests on its SHA-256 alone: no hidden mark is computed for it.
    from selamark_app import trace_page

    def no_mark(*a, **kw):
        raise AssertionError("an exact copy's report computes no hidden mark")

    monkeypatch.setattr(evidence_view, "mark_residual", no_mark)
    monkeypatch.setattr(evidence_view, "mark_given", no_mark)
    monkeypatch.setattr(trace_page, "reveal_picture", no_mark)
    assert t.export_pdf(tmp_path / "exact.pdf") is not None, t.result_msg.text.text()
    monkeypatch.undo()
    t.pair.reveal_btn.setChecked(True)
    qtbot.waitUntil(lambda: t.pair.left.heat is not None and t.pair.right.heat is not None, timeout=30_000)
    # the copy it is: that copy's mark at the right, and the code it carries (nothing was read)
    assert "Name One" in t.pair.right.caption
    assert t.code_box.isVisible() and t.code.data.who == "Name One" and t.code.data.read is None
    assert "byte for byte" in t.code_words.text() and "Nothing needed reading" in t.code_words.text()
    assert t.code.layout_().read is None, "one lane: the code given"

    plain = reencode(media["clip"], tmp_path / "plain.mp4", "-vf", "scale=480:-2")
    assert t.load_suspect(plain)
    assert t.pair.src is None and t.evidence.isHidden(), "a new search takes the old pictures with it"
    wait_idle(qtbot, t)
    assert not t.pair.reveal_btn.isChecked(), "each answer starts with the mark hidden"
    t.card.evidence_btn.setChecked(True)
    assert not any(s.named for s in t.chart.standings)


def test_the_hidden_mark_caption_is_never_cut(qtbot):
    """However small the picture, the caption keeps every part, above all that it includes
    compression noise: it wraps, it is never cut short."""
    from PySide6.QtGui import QFontMetrics

    from selamark_app import theme

    m = QFontMetrics(theme.ui_font(10))
    for width in (180, 300, 480, 1200):
        lines = evidence_view.caption_lines(evidence_view.REVEAL_CAPTION, m, width)
        assert "  ·  ".join(lines) == evidence_view.REVEAL_CAPTION
        assert any("includes compression noise" in t for t in lines)
    assert len(evidence_view.caption_lines(evidence_view.REVEAL_CAPTION, m, 1200)) == 1


def test_with_the_evidence_open_the_pictures_and_every_recipient_fit_the_window(
    qtbot, window, media, tmp_path
):
    """With the evidence open, the full answer card pushed the standings of a ten-person job
    below a 1600 x 1000 window. The card shrinks to one line (badge, who, how sure), so the two
    pictures and every recipient fit without scrolling."""
    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    job = render(qtbot, m, "fit", [f"Name {i}" for i in range(1, 11)])
    w.show_page(1)
    leak = reencode(job.copies[1], tmp_path / "leak.mp4", "-vf", "scale=480:-2")
    traced(qtbot, t, leak, Verdict.MATCH)
    frames_shown(qtbot, t.pair)
    assert t.card.brief.isVisible() and not t.card.line.isVisible() and t.card.height() <= 64, t.card.height()
    assert "Name 2" in t.card.brief.text() and "would score this high at most 1 in" in t.card.brief.text()
    view, chart = t.scroll.viewport(), t.chart
    qtbot.waitUntil(
        lambda: (
            t.scroll.verticalScrollBar().maximum() == 0
            and view.rect().contains(QRect(chart.mapTo(view, QPoint(0, 0)), chart.size()))
        ),
        timeout=5_000,
    )
    assert t.pair.height() >= 260, "the pictures keep a useful size"
    t.card.evidence_btn.setChecked(False)
    assert t.card.line.isVisible() and not t.card.brief.isVisible(), (
        "closing the evidence opens the card again"
    )
