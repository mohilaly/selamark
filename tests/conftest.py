"""Hypothesis profiles. `mutants` (tools/mutants.py) neither reads nor writes saved examples and draws
the same cases every run, so a mutant is caught by the property itself, never by a replayed failure."""

from hypothesis import settings

settings.register_profile("mutants", database=None, derandomize=True)
