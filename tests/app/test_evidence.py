"""Reading a trace's evidence, without Qt: what lined up with what, how each second agrees with a
recipient, and how each recipient stands against the bar."""
import math

import numpy as np
import pytest

from sela_mark.detect import Evidence
from PySide6.QtCore import QRectF, Qt

from selamark_app.evidence import (FULL_SCALE, Moment, TimeMap, block_segments, blocks, clips, code_counts, code_data,
                                   code_window, code_words, columns, coverage_words, detail_range, heat_rgba,
                                   naming_bar, running_total, standings)
from selamark_app.evidence_view import HEAD_W, SCREEN, CodeLayout, z_colour
from selamark_app.model import ScoreRow, TraceOutcome, Verdict


def evidence(pairs, n_frames=240, covered=None, read=None, energy=None, agreement=None, exact=False):
    n_segs = math.ceil(n_frames / 24)
    return Evidence("24/1", 24, n_frames, max(s for s, _ in pairs) + 24, [list(p) for p in pairs],
                    covered or [0] * n_segs, read or [0] * n_segs, energy or [0.0] * n_segs, agreement or {},
                    [], exact)


def outcome(verdict, rows, ev=None, epsilon=1e-6, tests=1):
    return TraceOutcome(Verdict(verdict), tuple(r.name for r in rows if r.accused), tuple(rows), 9.0, 800, 960,
                        240, 1.0, epsilon, tests, {}, 1, ev)


def test_the_time_map_follows_a_trimmed_copy_both_ways():
    tm = TimeMap(evidence([(s, s + 24) for s in range(0, 216, 24)]), 1.0)
    assert tm.at_suspect(5) == Moment(5, 29)
    assert tm.at_original(30) == Moment(6, 30)
    assert tm.at_original(10) == Moment(None, 10), "the suspect starts a second in"
    assert tm.at_suspect(-3) == Moment(0, 24) and tm.at_suspect(10_000).suspect == tm.suspect_frames - 1


def test_the_time_map_jumps_at_a_cut_and_leaves_gaps_unknown():
    tm = TimeMap(evidence([(0, 100), (24, 124), (48, 200), (72, 224), (96, -1), (120, -1)], n_frames=400), 1.0)
    assert tm.at_suspect(30) == Moment(30, 130), "nearer the frame before the cut"
    assert tm.at_suspect(44) == Moment(44, 196), "nearer the frame after it"
    assert tm.at_suspect(110) == Moment(110, None), "not lined up"
    assert tm.at_original(210) == Moment(58, 210)
    assert tm.at_original(160) == Moment(None, 160), "cut out of the suspect"


def test_columns_sum_each_seconds_agreement_and_say_what_was_not_read():
    ev = evidence([(0, 48)], covered=[0, 0, 24, 24, 24, 24, 24, 24, 0, 0], read=[0, 0, 6, 6, 0, 6, 6, 6, 0, 0],
                  energy=[0, 0, 4, 4, 0, 4, 4, 4, 0, 0], agreement={"r1": [0, 0, 2, 2, 0, -2, 2, 2, 0, 0]})
    one = columns(ev, ev.agreement["r1"], 0, 10, 10)
    assert [(c.inside, c.read) for c in one[:5]] == [(0, 0), (0, 0), (1, 1), (1, 1), (1, 0)]
    assert [round(c.z, 3) for c in one[2:6]] == [1.0, 1.0, 0.0, -1.0]
    pairs = columns(ev, ev.agreement["r1"], 0, 10, 5)
    assert pairs[1].z == pytest.approx(4 / math.sqrt(8)) and pairs[2].inside == 1 and pairs[2].read == 0.5
    assert len(columns(ev, None, 2, 4, 7)) == 7, "more columns than seconds repeat the seconds"
    total = running_total(ev, ev.agreement["r1"])
    assert total[-1] == pytest.approx(6 / math.sqrt(20)) and len(total) == 10


def test_the_detail_view_closes_in_on_a_short_excerpt():
    n = 24 * 600
    short = evidence([(0, 24 * 300)], n_frames=n, covered=[0] * 300 + [24] * 10 + [0] * 290)
    lo, hi = detail_range(short)
    assert lo < 24 * 300 and hi > 24 * 310 and hi - lo < 24 * 30
    whole = evidence([(0, 0)], n_frames=n, covered=[24] * 600)
    assert detail_range(whole) == (0, n)
    assert detail_range(evidence([(0, -1)], n_frames=n)) == (0, n)


def test_coverage_in_words_says_how_much_was_there_and_read():
    ev = evidence([(0, 0)], n_frames=24 * 600, covered=[0] * 300 + [24] * 10 + [0] * 290,
                  read=[0] * 300 + [6] * 4 + [0] * 296)
    assert coverage_words(ev) == ("The suspect holds 0:00:10 of the film's 0:10:00 (2%); the mark was read in 4 of "
                                  "those 10 seconds.")
    assert coverage_words(evidence([(0, -1)])) == "No part of the suspect file lined up with the film."


def test_clips_are_the_stretches_the_suspect_covers():
    ev = evidence([(0, 0)], n_frames=230, covered=[24, 24, 0, 0, 24, 0, 0, 0, 0, 14])
    assert clips(ev) == [(0, 48), (96, 120), (216, 230)]
    assert clips(evidence([(0, -1)])) == []


def rows():
    return [ScoreRow("r002", "Name Two", 9.1, 0.93, -10.2, True), ScoreRow("r003", "Name Three", 0.4, 0.71, -0.2),
            ScoreRow("r001", "Name One", -0.8, 0.69, 0.0)]


def test_standings_put_each_recipient_against_the_bar():
    o = outcome("match", rows())
    bar = naming_bar(o)
    assert bar == pytest.approx(6 + math.log10(3))
    got = standings(o, ("Name One", "Name Two", "Name Three"))
    assert [s.name for s in got] == ["Name Two", "Name Three", "Name One"]
    assert got[0].named and got[0].strength == pytest.approx(10.2 - math.log10(3)), "counted over the 3 recipients"
    assert got[0].text == "1 in 5 billion", "as the answer card gives it"
    assert not got[1].named and got[2].strength == 0


def test_an_exact_copy_stands_alone():
    o = outcome("exact copy", [ScoreRow("r002", "Name Two", exact=True, accused=True)])
    got = standings(o, ("Name One", "Name Two", "Name Three"))
    assert [(s.name, s.named, s.text) for s in got] == [("Name Two", True, "identical file"),
                                                         ("Name One", False, "different file"),
                                                         ("Name Three", False, "different file")]


def test_the_evidence_lane_sums_a_long_film_in_minutes():
    """A user's 1:27:00 file drew 5,220 one-second columns, a barcode of noise. A block of a minute
    sums 60 seconds: chance stays grey, a leaked copy's agreement shows."""
    feature = evidence([(0, 0)], n_frames=24 * 5220)
    assert block_segments(feature, 5220) == 60 and block_segments(feature, 12) == 1
    assert block_segments(feature, 7200) == 120
    ev = evidence([(0, 0)], covered=[24] * 10, read=[6] * 10, energy=[1.0] * 10,
                  agreement={"r1": [1.0] * 6 + [-1.0] * 4})
    got = blocks(ev, ev.agreement["r1"], 0, 10, 4)
    assert [(a, b) for a, b, _ in got] == [(0, 4), (4, 8), (8, 10)]
    assert got[0][2].z == pytest.approx(4 / 2) and got[2][2].z == pytest.approx(-2 / math.sqrt(2))


def test_chance_is_grey_and_a_clear_block_is_coloured():
    assert z_colour(1.0, SCREEN).name() == z_colour(-1.4, SCREEN).name() == SCREEN["neutral"]
    assert z_colour(4.0, SCREEN).name() == SCREEN["agree"].lower()
    assert z_colour(-4.0, SCREEN).name() == SCREEN["against"].lower()


def test_heat_shows_sign_and_strength_and_leaves_nothing_where_nothing_differs():
    r = np.array([[0.0, FULL_SCALE, -FULL_SCALE, FULL_SCALE / 4]], np.float32)
    rgba = heat_rgba(r)
    assert rgba.shape == (1, 4, 4) and rgba.dtype == np.uint8
    assert rgba[0, 0, 3] == 0
    warm, cool = rgba[0, 1], rgba[0, 2]
    assert warm[0] > warm[2] and cool[2] > cool[0] and warm[3] == cool[3] > 200
    assert 0 < rgba[0, 3, 3] < warm[3]


# ---- the hidden code: what a copy was given, beside what was read ----

GIVEN = np.array([[1, -1, 1, 1], [-1, -1, 1, -1], [1, 1, -1, -1], [1, -1, -1, 1]], np.int8)


def test_the_code_strip_counts_the_bits_read_as_given():
    ev = evidence([(0, 0), (24, 24), (48, 48)], n_frames=96, covered=[24, 24, 24, 0])
    ev.soft = [[0.9, -0.8, 0.7, 0.2], [-0.6, 0.5, 0.0, -0.9], [0.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]]
    d = code_data(ev, GIVEN, "Name One")
    assert d.segments == 4 and d.covered.tolist() == [True, True, True, False] and d.read.shape == (4, 4)
    assert code_counts(d) == (7, 6), "seven bits read, one of them the other way"
    words = code_words(d, [0.57, 0.71])
    assert words.startswith("6 of the 7 bits read from this file are the ones the copy made for Name One carries (86%).")
    assert "57% to 71%" in words and "shares some bits" in words and "does not name" not in words
    assert "The other copy’s code fits 57% of them" in code_words(d, [0.57])
    assert code_words(d, [0.57], named=False).endswith("This does not name Name One: a person is named only past "
                                                       "the bar below.")
    ev.soft = [[0.0] * 4] * 4
    assert "No bit could be read" in code_words(code_data(ev, GIVEN, "Name One"), [])
    ev.soft = []                    # evidence with no bits kept is not an exact copy: never "byte for byte"
    d = code_data(ev, GIVEN, "Name One")
    assert d.read is not None and code_counts(d) == (0, 0) and "byte for byte" not in code_words(d, [])


def test_a_bit_read_faintly_is_still_a_bit():
    """Rounded to three decimals, a bit of 0.0004 became 0, "not read": the strip then counted fewer
    bits than the scores were made from."""
    from sela_mark.detect import _soft_bits
    y = np.array([0.0004, -0.0003, 0.0, 0.5126, -1.0])
    assert _soft_bits(y).tolist() == [0.001, -0.001, 0.0, 0.513, -1.0]


def test_a_mark_made_for_one_recipient_is_not_drawn_under_anothers_name(qapp):
    """With the mark revealed, picking another recipient while the first one's picture was still
    being made drew the first one's mark under the second one's name."""
    from PySide6.QtGui import QImage

    from selamark_app.evidence_view import PairViewer, Shown
    v = PairViewer()
    try:
        img = QImage(8, 8, QImage.Format.Format_RGBA8888)
        v.moment = Moment(3, 3)
        v.reveal_btn.setChecked(True)
        v.who = ("r002", "Name Two")
        v._on_ready(v.moment, Shown(img, img, img, img, "", img, "r001"))
        assert v.right.heat is None and v.right.caption == "", "the first one's picture came late: it is not shown"
        v._on_ready(v.moment, Shown(img, img, img, img, "", img, "r002"))
        assert v.right.heat is img and "Name Two" in v.right.caption
    finally:
        v.shutdown()


def test_pictures_made_for_one_file_are_not_shown_for_another(qapp, tmp_path):
    """Two files traced in turn can sit at the same frame and share a recipient id: a pair that was
    still being made for the first when the second opened showed the first file's frames and mark
    under the second file's name."""
    from fractions import Fraction

    from PySide6.QtGui import QImage

    from selamark_app.evidence_view import PairViewer, Shown, TraceSource

    def source(name):
        return TraceSource(tmp_path / f"{name}.manifest.json", tmp_path / f"{name}.mp4", tmp_path / "film.mp4",
                           Fraction(24), Fraction(24), (64, 36), (64, 36), None)
    v = PairViewer()
    try:
        first, second = source("one"), source("two")
        old, new = QImage(8, 8, QImage.Format.Format_RGBA8888), QImage(8, 8, QImage.Format.Format_RGBA8888)
        v.src = second
        v.moment = Moment(3, 3)
        v.reveal_btn.setChecked(True)
        v.who = ("r001", "Name One")
        v._on_ready(v.moment, Shown(old, old, old, old, "", old, "r001", first))
        late = (v.left.image, v.right.image, v.left.heat, v.right.heat)
        assert late == (None,) * 4, "the first file's pair came late: none of it is shown"
        v._on_ready(v.moment, Shown(new, new, new, new, "", new, "r001", second))
        assert v.left.image is new and v.right.heat is new and "Name One" in v.right.caption
    finally:
        v.shutdown()


def test_a_frame_decoded_for_one_trace_is_not_kept_for_another(qapp, tmp_path, monkeypatch):
    """Two jobs can share an original and differ in their Pre-filter. A decode still going on for the
    trace shown before ended after the switch and left its frame for the next trace to pick up."""
    from fractions import Fraction

    from selamark_app import evidence_view
    from selamark_app.evidence_view import PairLoader, TraceSource

    def source(job, pre_filter):
        return TraceSource(tmp_path / f"{job}.manifest.json", tmp_path / "leak.mp4", tmp_path / "film.mp4",
                           Fraction(24), Fraction(24), (64, 36), (64, 36), pre_filter)

    def grab(path, t, size, pre_filter=None):
        return np.full((size[1], size[0], 3), 200 if pre_filter == "bright" else 20, np.uint8)
    monkeypatch.setattr(evidence_view, "grab_frame", grab)
    first, second = source("one", "bright"), source("two", None)
    loader = PairLoader()
    try:
        loader.set_source(second)                                       # the second trace is the one shown
        late = loader.make(first, Moment(3, 3), ((64, 36), (64, 36)), False)    # the first one's decode ends now
        shown = loader.make(second, Moment(3, 3), ((64, 36), (64, 36)), False)
        assert late.original.pixelColor(0, 0).red() == 200 and late.src is first
        assert shown.original.pixelColor(0, 0).red() == 20, "the second trace has its own original, as its job filters it"
    finally:
        loader.stop()


def test_the_bench_table_never_states_a_bound_tighter_than_measured():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("strength_table", Path(__file__).resolve().parents[2] / "bench" / "strength_table.py")
    table = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(table)
    assert table.bound_words(-25.6) == "10^-25" and table.bound_words(-6.1) == "10^-6"
    # the bench stores the bound to one decimal: -26.0 may have been -25.96, which is not 10^-26
    assert table.bound_words(-26.0) == "10^-25" and table.bound_words(-9.0) == "10^-8"


def test_an_exact_copy_has_only_the_code_it_was_given():
    ev = evidence([(0, 0)], n_frames=96, covered=[24] * 4, exact=True)
    d = code_data(ev, GIVEN, "Name One")
    assert d.read is None and code_counts(d) == (0, 0)
    words = code_words(d, [])
    assert "byte for byte the copy made for Name One" in words and "4 bits every 1 s" in words
    L = CodeLayout(d, QRectF(0, 0, 800, 200), 0)
    assert L.read is None and L.same is None and L.bottom < CodeLayout(code_data(
        evidence([(0, 0)], n_frames=96, covered=[24] * 4), GIVEN, "x"), QRectF(0, 0, 800, 200), 0).bottom + 1


def test_a_long_films_code_is_shown_around_the_moment_in_view():
    assert code_window(12, 5, 100) == (0, 12), "a short film: all of it"
    assert code_window(7200, 0, 100) == (0, 100)
    assert code_window(7200, 3600, 100) == (3550, 3650), "the second in view sits in the middle"
    assert code_window(7200, 7199, 100) == (7100, 7200)
    n = 7200
    ev = evidence([(0, 0)], n_frames=n * 24, covered=[24] * n)
    d = code_data(ev, np.ones((n, 4), np.int8), "Name One")
    L = CodeLayout(d, QRectF(0, 0, 1000, 200), 3600)
    assert L.first <= 3600 < L.stop and L.stop - L.first == int((1000 - HEAD_W - 8) // 9)
    assert L.seg_at(L.x_of(3600) + 1) == 3600 and L.seg_at(HEAD_W - 5) is None
    short = CodeLayout(code_data(evidence([(0, 0)], n_frames=96, covered=[24] * 4), GIVEN, "x"),
                       QRectF(0, 0, 1000, 200), 0)
    assert short.x_of(4) == pytest.approx(1000 - 8), "a short film's code takes the whole width, as its timeline does"


# ---- a fine pattern's code: too many bits a step to draw a row each ----

def fine_code(n=40, tiles=64):
    rng = np.random.default_rng(1)
    given = np.where(rng.random((n, tiles)) < 0.5, 1, -1).astype(np.int8)
    soft = given * 0.8
    soft[3] = -soft[3]              # a step read wholly the other way
    soft[5, :32] = 0                # half of a step not readable
    soft[6] = 0                     # a step with nothing readable
    ev = evidence([(0, 0)], n_frames=n * 24, covered=[24] * 30 + [0] * (n - 30))
    ev.soft = soft.tolist()
    return ev, given


def test_a_fine_code_is_counted_for_each_step():
    from selamark_app.evidence import code_dense, code_shares, parts_across
    ev, given = fine_code()
    d = code_data(ev, given, "Name One")
    assert code_dense(d) and not code_dense(code_data(evidence([(0, 0)], n_frames=96, covered=[24] * 4), GIVEN, "x"))
    read, same = code_shares(d)
    assert read[:8].tolist() == [64, 64, 64, 64, 64, 32, 0, 64] and same[:8].tolist() == [64, 64, 64, 0, 64, 32, 0, 64]
    assert (int(read.sum()), int(same.sum())) == code_counts(d)
    assert (parts_across(64), parts_across(16), parts_across(4), parts_across(12)) == (8, 4, 2, 12),         "as many across as down; a layout that is not square is drawn in one row"
    assert "64 bits every 1 s" in code_words(code_data(evidence([(0, 0)], n_frames=960, covered=[24] * 40, exact=True),
                                                       given, "Name One"), [])


def test_a_fine_code_is_drawn_as_each_steps_share_and_the_parts_of_the_picture_in_view(qapp):
    """Sixty-four rows of bits, three times over, would be 1,350 px of strip. A fine code shows for
    each step how many of its bits were read as given, as the other, or not at all, and the bits
    themselves for the moment in view, laid out as the parts of the picture they sit in."""
    from PySide6.QtGui import QColor, QImage, QPainter

    from selamark_app.evidence_view import paint_code
    ev, given = fine_code()
    d = code_data(ev, given, "Name One")
    L = CodeLayout(d, QRectF(0, 0, 1000, 400), 3)
    assert L.dense and L.bottom <= 150 and CodeLayout.height(d) == L.bottom
    assert L.share is not None and L.read is not None and L.same is not None
    assert L.given.left() == L.x0 and L.read.left() > L.given.right() and L.same.left() > L.read.right()
    first, beside, below, last = (L.part(L.given, t) for t in (0, 1, 8, 63))
    assert first.topLeft() == L.given.topLeft() and beside.left() > first.left() and beside.top() == first.top()
    assert below.top() > first.top() and below.left() == first.left(), "eight across, then the next row down"
    assert last.right() <= L.given.right() + 1e-6 and last.bottom() <= L.given.bottom() + 1e-6
    assert L.part_at(first.center()) == ("given", 0) and L.part_at(L.part(L.same, 63).center()) == ("same", 63)
    assert L.part_at(L.share.center()) is None

    img = QImage(1000, int(L.bottom) + 4, QImage.Format.Format_ARGB32)
    img.fill(QColor(SCREEN["base"]))
    p = QPainter(img)
    paint_code(p, QRectF(0, 0, 1000, L.bottom + 4), d, SCREEN, 3)
    p.end()

    def column(seg):                # the colours down the middle of a step's column, top and bottom
        x = int(L.x_of(seg) + L.cw / 2)
        return img.pixelColor(x, int(L.share.top()) + 2).name(), img.pixelColor(x, int(L.share.bottom()) - 4).name()
    agree, against, lane = (QColor(SCREEN[k]).name() for k in ("agree", "against", "lane"))
    assert column(0) == (agree, agree), "every bit read as given"
    assert column(3) == (against, against), "every bit read as the other"
    assert column(5)[1] == agree and column(5)[0] not in (agree, against, lane), "half not readable, drawn above"
    assert column(35) == (lane, lane), "not in the suspect: nothing drawn"
    for t in (0, 9, 63):            # the moment in view is step 3: given as it is, read the other way, none the same
        one, zero = QColor(SCREEN["one"]).name(), QColor(SCREEN["zero"]).name()
        c = L.part(L.given, t).center().toPoint()
        assert img.pixelColor(c).name() == (one if given[3, t] > 0 else zero)
        c = L.part(L.same, t).center().toPoint()
        assert img.pixelColor(c).name() not in (agree, lane), "shaded by how clearly it was read, and not as agreeing"
    exact = code_data(evidence([(0, 0)], n_frames=960, covered=[24] * 40, exact=True), given, "Name One")
    E = CodeLayout(exact, QRectF(0, 0, 1000, 400), 0)
    assert E.dense and E.share is None and E.read is None and E.same is None and E.bottom < L.bottom


def test_a_fine_codes_strip_is_clicked_and_asked_like_any_other(qapp, qtbot):
    from selamark_app.evidence_view import CodeStrip
    ev, given = fine_code()
    strip = CodeStrip()
    qtbot.addWidget(strip)
    strip.resize(1000, 10)
    strip.set_data(code_data(ev, given, "Name One"))
    strip.set_playhead(3 * 24 + 5)
    assert strip.height() == int(CodeLayout.height(strip.data)) + 2 and strip.at == 3
    with qtbot.waitSignal(strip.seeked) as got:
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip.point_for(7))
    assert got.args == [7 * 24 + 12]
    L = strip.layout_()
    seen = []
    strip.seeked.connect(seen.append)
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=L.part(L.read, 20).center().toPoint())
    assert not seen, "a click on the picture's parts moves nothing: they show the moment in view"
    assert strip.step_tip(0) == "00:00: all 64 bits read, 64 of them as the copy made for Name One was given (100%)"
    assert "32 of 64 bits read" in strip.step_tip(5) and "32 of them as" in strip.step_tip(5)
    assert "nothing could be read" in strip.step_tip(6) and "not in the suspect file" in strip.step_tip(35)
    assert "part 21 of the picture" in strip.tip(3, 20) and "not the same" in strip.tip(3, 20)
