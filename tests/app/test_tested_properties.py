"""The Mark page calls a setting TESTED only when the current bench ran it and every case passed
(group TESTED). Settings are any strength, pattern length and parts across, near each benched
setting (within and beyond the page's rounding) or anywhere.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from selamark_app.model import MARK_BENCH, MARK_PATTERNS, mark_bench, mark_tested

NEAR = 0.005  # the page's rounding: a typed 1.2049 is Standard
FINE = MARK_PATTERNS[0][:2]  # the one pattern that passed every case, with each strength

benched = st.sampled_from(sorted(MARK_BENCH)).flatmap(
    lambda k: st.tuples(
        st.floats(k[0] - 2 * NEAR, k[0] + 2 * NEAR),
        st.floats(k[1] - 2 * NEAR, k[1] + 2 * NEAR),
        st.sampled_from([k[2], k[2] + 1, 4]),
    )
)
anything = st.tuples(st.floats(0.1, 3.0), st.sampled_from([0.5, 1.0, 2.0, 4.0]), st.integers(1, 8))


@settings(max_examples=1500, deadline=None)
@given(st.one_of(benched, anything))
def test_tested_means_the_bench_ran_these_settings_and_every_case_passed(s):
    """Rule: `mark_tested` is true exactly for settings within the page's rounding of a bench entry
    that records no failed case, and only the fine pattern has such entries; settings the bench never
    ran are untested, not tested. Harm: the page tells a producer a setting was tested when a short
    clip under it named nobody, or when it never ran on this version's clips."""
    alpha, seg, tiles = s
    entries = [
        said
        for (a, g, n), said in MARK_BENCH.items()
        if abs(a - alpha) < NEAR and abs(g - seg) < NEAR and n == tiles
    ]
    assert mark_tested(alpha, seg, tiles) == (entries == [""]), (s, entries)
    assert mark_bench(alpha, seg, tiles) == (entries[0] if entries else None), s
    if mark_tested(alpha, seg, tiles):
        assert abs(seg - FINE[0]) < NEAR and tiles == FINE[1], ("only the fine pattern passed every case", s)
