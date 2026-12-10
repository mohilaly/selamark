"""A Make Reference killed half-way leaves a half-written file the next one removes, and nothing else
goes with it (group REFOPEN, the part reached without the window). The names beside the key file are
any mix of the half-written file's pattern and names near it: 7 or 9 hex digits, capitals, letters
that are not hex, another job's name, another ending.
(`tests/test_reference.py::test_a_killed_make_reference_leaves_nothing_for_the_next_one` shows that
`make` sweeps first.)
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from sela_mark import reference as ref

HEX = "0123456789abcdef"
digits = st.one_of(
    st.text(HEX, min_size=8, max_size=8),  # the half-written file's own
    st.text(HEX, min_size=7, max_size=9),
    st.text(HEX.upper(), min_size=8, max_size=8),
    st.text("0123456789abcdefgxyz-", min_size=8, max_size=8),
)
a_name = st.tuples(
    st.sampled_from(["{ref}", "other.{ref}", "jobB.reference", "{ref}x"]),
    digits,
    st.sampled_from([".tmp", ".tmpx", ".partial", ".tmp.tmp"]),
)


@settings(max_examples=300, deadline=None)
@given(names=st.lists(a_name, min_size=1, max_size=8))
def test_the_sweep_removes_only_a_half_written_reference_of_this_job(names):
    """Rule: before Make Reference writes, every `<job's reference name>.<8 lower-case hex>.tmp` beside
    the key file is removed, and every other file is left as it was. Harm: a half-written film left in
    the keys folder for good, or another job's file removed with it."""
    with tempfile.TemporaryDirectory() as tmp:
        keys = Path(tmp)
        man = keys / "jobA.manifest.json"
        man.write_text("{}", encoding="utf-8")
        own = ref.file_name(man)
        files = {keys / (head.format(ref=own) + f".{h}" + tail) for head, h, tail in names}
        for f in files:
            f.write_bytes(b"x")
        ref._clear_left(man)
        left = {f for f in files if f.exists()}
    half = {f for f in files if f.name.startswith(own + ".") and f.name.endswith(".tmp")}
    half = {f for f in half if len(h := f.name[len(own) + 1 : -4]) == 8 and all(c in HEX for c in h)}
    assert left == files - half, (sorted(f.name for f in half), sorted(f.name for f in left))
