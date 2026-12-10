"""'Not our film' only when the motion does not line up anywhere, and 'same film' only when a picture
really matched (group OTHERFILM).

The real film step (`search._films`) runs over jobs whose line-up with the file is anything at all:
how much lines up, its longest steady run, whether it fits at more than one moment; whether what was
seen tells a film from another; whether a picture check confirms it, finds nothing or fails; and
whether the job's original is there or only its kept track. The reads of video stand in.
"""

from __future__ import annotations

import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import test_decide
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_decide import job, write

from sela_mark import film
from sela_mark.embed import Manifest
from selamark_app import search as S
from selamark_app.model import Film

no_video = test_decide.no_video  # the fixture: every file a 10 s clip, nothing decoded

a_job = st.fixed_dictionaries(
    {
        # of the 10 s seen, how much lines up (2.5 s is enough here), and its longest steady run:
        # each near its threshold, or anything
        "seconds": st.one_of(st.sampled_from([0.0, 1.0, 2.4, 2.5, 10.0]), st.floats(0.0, 12.0)),
        "run": st.one_of(
            st.sampled_from([0.0, 5.8, film.PARTIAL_S, film.SHORTEST_S, 7.0]), st.floats(0.0, 12.0)
        ),
        "ambiguous": st.booleans(),
        "picture": st.sampled_from(["matches", "no match", "fails"]),
        "original": st.booleans(),  # there; else only its track, kept by an earlier search
    }
)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    jobs=st.lists(a_job, min_size=1, max_size=4),
    tells=st.sampled_from([True, True, False]),  # what was seen tells films apart
    seen=st.sampled_from([True, True, True, False]),  # anything was seen at all
)
def test_not_our_film_only_when_nothing_lines_up_and_same_film_only_when_a_picture_matched(
    jobs, tells, seen, no_video, monkeypatch
):
    """Rule: a job whose motion lines up enough, or in one steady run of a stretch of our film
    (at least SHORTEST_S), or at more than one moment, is never "another film", whatever the picture
    check says; "another film" also needs what was seen to tell films apart. "Same film" only when a
    picture check ran on the job's film and matched. Harm: a leak with a black stretch, a clip in a
    compilation or an excerpt of a repeating film ruled "not our film" and its mark never read; or
    "the picture matches" said when no picture was looked at."""
    pictures, asked = {}, []

    def track(path, chain, tick, **kw):
        return np.full((2, 240), float(Path(path).stem.removeprefix("Film")))  # which job's film

    def lined_up(source, look):
        j = jobs[int(source[0, 0])]
        return film.Lineup(j["seconds"], ((1.0, 24),), j["run"], j["ambiguous"])

    def same_picture(suspect, original, chain, fps, lineup):
        asked.append(Path(original).name)
        said = pictures[Path(original).name]
        if said == "fails":
            raise RuntimeError("ffmpeg stopped")
        return said == "matches"

    t = np.ones((2, 240))
    monkeypatch.setattr(S, "activity_track", track)
    monkeypatch.setattr(film, "look", lambda path, fps, d, tick: film.Look(fps, (0.0,) * seen, (t,) * seen))
    monkeypatch.setattr(film, "lined_up", lined_up)
    monkeypatch.setattr(film, "telling", lambda look: tells)
    monkeypatch.setattr(film, "same_picture", same_picture)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        manifests = []
        for i, j in enumerate(jobs):
            src = write(d / f"Film{i}.mp4", f"film {i}".encode() * 64)
            manifests.append(job(d, f"job{i}", src, {f"Person {i}": f"{i}".encode() * 64}))
            pictures[src.name] = j["picture"]
            if not j["original"]:
                m = Manifest.load(manifests[-1])
                S.DiskMemo(d / "cache").put_track(m.source_sha256, m.chain, track(src, m.chain, None))
                src.unlink()
        loaded = [S._Loaded(S.Job(m), Manifest.load(m), Path(Manifest.load(m).source)) for m in manifests]
        memo = S.DiskMemo(d / "cache")
        with S.contextlib.ExitStack() as stack:
            out = S._films(
                loaded, d / "found.mp4", 10.0, memo, S._Steps(None, None), S._References(stack, memo)
            )
    looked = film.Look(Fraction(24), (0.0,), (t,))  # what film.look gave: 10 s at the job's 24 fps
    for i, (j, x) in enumerate(zip(jobs, loaded, strict=True)):
        got = out[id(x)].film
        lineup = film.Lineup(j["seconds"], ((1.0, 24),), j["run"], j["ambiguous"])
        if not seen:
            assert got is Film.UNKNOWN, ("nothing seen says nothing", got)
            continue
        if film.enough(lineup, looked) or j["run"] >= film.SHORTEST_S or j["ambiguous"]:
            assert got is not Film.OTHER, (j, got)
        if got is Film.OTHER:
            assert tells, ("another film only when what was seen tells films apart", j)
        if got is Film.SAME:
            assert j["original"] and j["picture"] == "matches" and f"Film{i}.mp4" in asked, (j, got)
