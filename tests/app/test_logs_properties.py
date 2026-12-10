"""Engine logs never pile up and never take anything else with them: whatever the log folder holds,
a new engine run keeps only the newest KEEP_LOGS - 1 engine logs before it adds its own, and leaves
every other file there alone (the window's own app-*.log among them).

A log that ran past the cap filled the data folder; one pruned newest first lost the log a message
just named.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from selamark_app import runner


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.integers(0, 10**6), unique=True, min_size=runner.KEEP_LOGS - 3, max_size=runner.KEEP_LOGS + 8
    ),  # around the cap
    st.lists(
        st.sampled_from(["app-20260101-000000.log", "notes.txt", "engine-x.txt", "my.log"]), unique=True
    ),
)
def test_a_new_run_keeps_only_the_newest_logs_and_nothing_else_goes(ages, others):
    """Rule: after `new_log`, the engine logs left are exactly the newest KEEP_LOGS - 1 there were,
    every other file is as it was, and the new log's name is free and in that folder. Harm: logs
    fill the disk, the log a message names is deleted, or the user's own files go."""
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        now = 1.8e9
        logs = {}
        for i, age in enumerate(ages):
            p = folder / f"engine-20260101-000000-1-{i}.log"
            p.write_text("old", encoding="utf-8")
            os.utime(p, (now - age, now - age))
            logs[p.name] = age
        for n in others:
            (folder / n).write_text("keep", encoding="utf-8")
        new = runner.new_log(folder)
        newest = sorted(logs, key=logs.get)[: runner.KEEP_LOGS - 1]
        left = sorted(p.name for p in folder.glob("engine-*.log"))
        assert left == sorted(newest)
        assert all((folder / n).read_text(encoding="utf-8") == "keep" for n in others)
        assert (
            new.parent == folder
            and not new.exists()
            and new.name.startswith("engine-")
            and new.suffix == ".log"
        )
