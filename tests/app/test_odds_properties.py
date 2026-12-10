"""The odds a person reads are never stronger than the bound, never "1 in 1", and the same figure in
the card, the chart and the PDF report (group ODDS).

Bounds are any floats; a match's scores are any rows, any of them named, read over any number of
jobs. The README's bench table rounds its bounds the same way, towards the weaker claim.
"""

from __future__ import annotations

import functools
import importlib.util
import math
import re
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
from test_decide import facts_of, job, shown_chance, write

from selamark_app import report
from selamark_app.answer import copy_files, words, wrong_odds
from selamark_app.engine import entry_from_manifest
from selamark_app.evidence import counted, standings
from selamark_app.model import (
    Answer,
    Film,
    ScoreRow,
    SearchOutcome,
    TraceOutcome,
    Tried,
    Verdict,
    odds_text,
)

DASH = "\N{EN DASH}"  # odds_text's "no odds to give"
HALF = -math.log10(2)  # a bound this weak or weaker would read "1 in 1"
bounds = st.one_of(
    st.floats(-400.0, 5.0, allow_nan=False),
    st.floats(-0.31, -0.29),  # around "1 in 2"
    st.floats(-15.5, -14.5),  # where the words give way to powers of ten
    st.integers(1, 15).flatmap(lambda n: st.floats(-n - 0.5, -n + 0.5)),  # around each power of ten
)


@settings(max_examples=2000, deadline=None)
@given(bounds)
def test_the_odds_shown_are_never_stronger_than_the_bound_and_never_one_in_one(b):
    """Rule: for any log10 bound b, the odds shown are a dash exactly when b is at least log10(1/2),
    else "1 in N" with N at least 2 and 1/N at least 10^b. Harm: a match read as surer than the
    engine computed (1 in 10^16 for 10^-15.6), or a coin's chance read as "1 in 1"."""
    text = odds_text(b)
    if b >= HALF:
        assert text == DASH, (b, text)
        return
    shown = shown_chance(text)
    assert shown <= 0.5, ("never 1 in 1", b, text)
    assert shown >= 10.0**b * (1 - 1e-12), ("never stronger than the bound", b, text)


PEOPLE = ("Name One", "Name Two", "Name Three", "Name Four")
a_row = st.tuples(st.floats(-30.0, 0.0), st.booleans())  # (log10 bound, named)


@settings(max_examples=80, deadline=None)
@given(
    rows=st.lists(a_row, min_size=1, max_size=4).filter(lambda r: any(named for _, named in r)),
    tests=st.integers(1, 5),
)
def test_each_person_named_has_one_figure_in_the_card_the_chart_and_the_report(rows, tests):
    """Rule: the card's odds are the weakest named person's counted figure (over every recipient and
    every job the file could be), so never stronger than any person named; the chart and the PDF
    report show each person that same counted figure. Harm: two people named on the strongest one's
    odds, or the report claiming more than the card."""
    scores = tuple(
        ScoreRow(f"r{i + 1:03d}", PEOPLE[i], 5.0, 0.8, b, named) for i, (b, named) in enumerate(rows)
    )
    accused = tuple(s.name for s in scores if s.accused)
    trace = TraceOutcome(Verdict.MATCH, accused, scores, 9.0, 40, 40, 240, 1.0, 1e-6, tests, {}, 1)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        m = job(d, "jobA", write(d / "Film.mp4", b"source"), {n: n.encode() * 8 for n in PEOPLE[: len(rows)]})
        o = SearchOutcome(
            Answer.MATCH, (Tried(m, "jobA", Film.SAME, verdict=Verdict.MATCH),), tests, 1e-6, m, trace
        )
        entry = entry_from_manifest(m, None)
        w = words(o, entry, copy_files(o))
        html = report.report_html(report.Report(o, entry, facts_of(d / "found.mp4")))
    chart = {s.name: s.text for s in standings(trace, PEOPLE[: len(rows)])}
    figure = {s.name: odds_text(counted(trace, s.log10_bound)) for s in scores}
    assert chart == figure, "the chart shows each person's counted figure"
    weakest = max((s for s in scores if s.accused), key=lambda s: s.log10_bound)
    card = odds_text(wrong_odds(o))
    assert card == chart[weakest.name] and f"at most {card} times" in w.sure, (card, w.sure)
    for s in scores:
        if s.accused and DASH not in (card, chart[s.name]):
            assert shown_chance(card) >= shown_chance(chart[s.name]), "never stronger than anyone named"
    cells = "<td class='n'>[^<]*</td>" * 2  # z, bits agree
    shown = re.findall(rf"<td>\d+</td><td>([^<]*)</td>{cells}<td class='n'>([^<]*)</td>", html)
    assert {name: text for name, text in shown} == chart, "the report shows the chart's figures"


@functools.cache
def bench_table():
    spec = importlib.util.spec_from_file_location(
        "strength_table", Path(__file__).resolve().parents[2] / "bench" / "strength_table.py"
    )
    table = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(table)
    return table


@settings(max_examples=1000, deadline=None)
@given(
    st.one_of(
        st.floats(-60.0, 0.0), st.integers(-60, 0).flatmap(lambda n: st.floats(n - 0.5, min(0.0, n + 0.5)))
    )
)
def test_the_bench_table_never_states_a_bound_tighter_than_measured(b):
    """Rule: the bench table writes a log10 bound b as 10^k with k at least b and less than b + 1.
    Harm: the README claims a bound up to ten times stronger than the bench measured."""
    k = int(bench_table().bound_words(b).removeprefix("10^"))
    assert k - 1 < b <= k, (b, k)  # no b + 1: it rounds
