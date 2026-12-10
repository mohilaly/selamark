"""Progress never goes back and stays within 0 to 1, whatever order the engine reports its stages in.

`progress.Meter` is what embed, detect, the search and Make Reference report through; the window
shows its `done`. Hypothesis drives one meter with any sequence of stage reports, counters with any
totals and ticks (also negative or past their total), notes and a finish.
"""

from __future__ import annotations

import itertools

from hypothesis import given, settings
from hypothesis import strategies as st

from sela_mark.progress import Meter

STAGES = {"prepare": 2.0, "encode": 85.0, "verify": 6.0, "publish": 1.0, "reference": 6.0}
names = st.sampled_from(list(STAGES))
fracs = st.floats(-1, 2, allow_nan=False)

calls = st.lists(
    st.one_of(
        st.tuples(st.just("at"), names, fracs),
        st.tuples(st.just("note"), names, st.just(0.0)),
        st.tuples(st.just("tick"), names, st.floats(-5, 50, allow_nan=False)),
        st.tuples(st.just("counter"), names, st.floats(0, 100, allow_nan=False)),
    ),
    max_size=60,
)


@settings(max_examples=300, deadline=None)
@given(calls, st.booleans())
def test_progress_never_goes_back_and_ends_at_one(steps, finish):
    seen: list[float] = []
    m = Meter(STAGES, lambda p: seen.append(p.done), None)
    m.STEP = m.EVERY = 0.0  # every change reported, so every value is checked
    ticks = {}
    for what, stage, x in steps:
        if what == "at":
            m.at(stage, x)
        elif what == "note":
            m.note(stage, "said")
        elif what == "counter":
            ticks[stage] = m.counter(stage, x, 0.25, 0.75)
        elif stage in ticks:
            ticks[stage](x)
    if finish:
        m.finish()
    assert all(0.0 <= d <= 1.0 for d in seen), seen
    assert all(b >= a for a, b in itertools.pairwise(seen)), seen
    if finish:
        assert seen[-1] == 1.0
