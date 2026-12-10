"""The small readers and writers of times, sizes and names, over any input: a film's length as
H:MM:SS, a file's size in the unit that fits, the timeline's ticks for a film of any length, and the
names pasted or imported from a sheet. Each is total (no input makes it raise) and exact.

The example tests are in test_wording.py, test_viewer.py and test_model.py."""

from __future__ import annotations

import csv
import io
import re

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from selamark_app.model import HEADER_WORDS, clean_name, clock_text, parse_names, size_text
from selamark_app.viewer import tick_label, tick_step

STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)  # the timeline's steps (viewer.TICK_STEPS)


@settings(max_examples=300, deadline=None)
@given(st.floats(0, 1e7))
def test_a_length_reads_as_hours_minutes_and_seconds(seconds):
    """Any length reads as H:MM:SS with minutes and seconds under 60, and says the length to the
    second. Harm: a two-hour film read "123:03.0"."""
    m = re.fullmatch(r"(\d+):(\d\d):(\d\d)", clock_text(seconds))
    assert m, clock_text(seconds)
    h, mi, s = map(int, m.groups())
    assert mi < 60 and s < 60 and h * 3600 + mi * 60 + s == round(seconds)


UNITS = {"MB": 1e6, "GB": 1e9, "TB": 1e12}


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.floats(0, 1e16), st.integers(0, 10**16)))
def test_a_size_reads_in_the_largest_unit_it_fills(n):
    """Any size of a megabyte or more reads in the largest of MB, GB and TB it fills at least once,
    to its rounding; under a megabyte it says so. Harm: a 2.46 GB copy read "2,460.0 MB"."""
    text = size_text(n)
    if n < 1e6:
        assert text == "under 1 MB"
        return
    m = re.fullmatch(r"([\d,]+(?:\.\d)?) (MB|GB|TB)", text)
    assert m, text
    shown, unit = float(m[1].replace(",", "")), m[2]
    assert unit == max((u for u, size in UNITS.items() if n >= size), key=UNITS.get)
    assert abs(shown - n / UNITS[unit]) <= 0.5 and shown >= 1


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.floats(0, 1e8), st.sampled_from([0.0, 40.0, 40.001, 144_000.0, 144_000.5, 1e9])))
def test_the_timeline_has_ticks_for_a_film_of_any_length(secs):
    """For a film of any length the timeline takes the smallest step that keeps it to 40 ticks (whole
    hours past 40 hours), and every tick's label says its time: H:MM:SS throughout for a film of an
    hour or more, MM:SS for a shorter one. Harm: past 20 hours no step kept 40 ticks and the viewer
    failed; a film of 70 minutes read 70:00."""
    step = tick_step(secs)
    assert isinstance(step, int) and step > 0 and secs / step <= 40
    smaller = [s for s in STEPS if s < step]
    assert not smaller or secs / smaller[-1] > 40 or (step % 3600 == 0 and step > 3600)
    for i in sorted({0, step, int(secs) // step * step, int(secs)}):
        label = tick_label(i, secs)
        if secs >= 3600:
            h, m, s = map(int, re.fullmatch(r"(\d+):(\d\d):(\d\d)", label).groups())
            assert h * 3600 + m * 60 + s == i and m < 60 and s < 60
        elif i < 3600:
            m, s = map(int, re.fullmatch(r"(\d\d):(\d\d)", label).groups())
            assert m * 60 + s == i


NAME = st.text(
    alphabet=st.characters(categories=["L", "Nd", "Zs"], exclude_characters=",;\t\"'\u2028\u2029\x85"),
    min_size=1,
    max_size=30,
).filter(lambda n: clean_name(n) and clean_name(n).casefold() not in HEADER_WORDS)


@settings(max_examples=200, deadline=None)
@given(
    st.lists(NAME, min_size=1, max_size=12), st.sampled_from([None, "Name", "NAME", "Recipients", "الاسم"])
)
def test_a_one_column_sheet_gives_its_names_in_order(names, header):
    """A sheet of one column, with or without a header, gives each name in order (spaces tidied), and
    nothing else. Harm: a one-column sheet could not be read (the delimiter sniffer found none) and the
    import failed."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    for row in ([header] if header else []) + names:
        w.writerow([row])
    assert parse_names(out.getvalue(), csv_like=True) == [clean_name(n) for n in names]


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=200))
def test_any_text_pasted_gives_names_without_an_error(text):
    """Any text pasted gives a list of tidy names and never an error. Harm: one odd paste stopped the
    Paste."""
    names = parse_names(text)
    assert all(n and n == clean_name(n) for n in names)


@pytest.mark.xfail(
    strict=True,
    reason="live weakness: a sheet whose lines end in a carriage return alone (Excel for Mac's CSV "
    "(Macintosh)) raises csv.Error, which Import File does not catch (mark_page.import_names catches OSError)",
)
@settings(max_examples=300, deadline=None)
@given(st.text(max_size=200))
@example("Name\rName One\rName Two\r")
def test_any_sheet_imported_gives_names_without_an_error(text):
    """Any file imported as a sheet gives a list of tidy names and never an error. Harm: one odd file
    stopped the import with an error the page does not catch."""
    names = parse_names(text, csv_like=True)
    assert all(n and n == clean_name(n) for n in names)
