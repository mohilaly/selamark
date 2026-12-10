"""The hand-over note (pending.json) and the helper's last word are files anyone with the user's
rights can change between two starts: whatever bytes they hold, the next start never raises, reads
or shows no file outside the attempt's own folder, and an installer still at work is left alone.

Bugs these guard: a note that named any path to show, was read whole whatever its size, or whose
helper's word was not text; a start during Setup that dropped the note or cleared files Setup still
used; a recycled process id that blocked updates for ever.
"""

from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path

from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from selamark_app import update

FIXTURE_OK = [HealthCheck.function_scoped_fixture]  # monkeypatch: each example sets what it needs

versions = st.sampled_from(["99.0.0", "1.0.0", "0.14.1", "v2.0.0", "99.0", "next", ""]) | st.from_regex(
    r"\d{1,3}\.\d{1,3}\.\d{1,3}", fullmatch=True
)
attempts = st.sampled_from(
    [
        "selamark-99.0.0-abc123",
        "selamark-99.0.0-" + "a" * 40,
        "selamark-99.0.0-" + "a" * 41,
        "../elsewhere",
        "selamark-99.0.0-abc/../../elsewhere",
        "selamark-99.0.0-abc\\..\\..\\elsewhere",
        "..",
        ".",
        "",
    ]
) | st.text(max_size=20)
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=6),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=4), inner, max_size=3),
    max_leaves=6,
)
helpers = st.integers(-(2**40), 2**40) | st.sampled_from([0, 1, 2**32 - 1, 2**32, -1, True]) | json_values
ats = st.floats() | st.integers(-(10**30), 10**30) | st.text(max_size=5) | st.none()


@st.composite
def notes(draw) -> dict:
    """A note as the app writes it, with any field changed, taken out or added."""
    n = {
        "from": "1.0.0",
        "to": draw(versions),
        "attempt": draw(attempts),
        "helper": draw(helpers),
        "at": draw(ats),
    }
    for k in draw(st.lists(st.sampled_from(list(n)), max_size=2)):
        n.pop(k, None)
    if draw(st.booleans()):
        n["said"] = draw(st.booleans() | json_values)
    if draw(st.booleans()):
        n["log"] = draw(st.sampled_from(["../elsewhere/install.log", "C:/elsewhere/install.log"]))
    return n


def note_bytes():
    return (
        notes().map(lambda n: json.dumps(n).encode())
        | st.binary(max_size=600)
        | notes().map(lambda n: json.dumps(n).encode() + b" " * (update.MAX_NOTE + 1))
        | st.integers(1, 2000).map(lambda d: b'{"to": "99.0.0", "x": ' + b"[" * d + b"]" * d + b"}")
    )


def one_component(name: str) -> bool:
    return (
        name not in ("", ".", "..")
        and "/" not in name
        and "\\" not in name
        and ":" not in name
        and Path(name).name == name
    )


@settings(max_examples=400, deadline=None)
@given(note_bytes())
def test_any_note_is_read_without_raising_as_checked_fields_only(raw):
    """Rule: for any bytes in pending.json, `_note` gives {} (not a note) or the five checked fields:
    a version, an attempt that is one folder name of the update's own kind (or none), a helper
    process id in (0, 2**32) (or none), a finite time (or none), and said only when it is true.
    A note over MAX_NOTE bytes is never trusted. Harm: a crafted note crashes every start, or makes
    the start read and show files outside the update folder."""
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        (folder / update.PENDING).write_bytes(raw)
        got = update._note(folder)
    assert isinstance(got, dict)
    if len(raw) > update.MAX_NOTE:
        assert got == {}
    if not got:
        return
    assert set(got) == {"to", "attempt", "helper", "at", "said"}
    update.parse_version(got["to"])
    a = got["attempt"]
    assert a is None or (one_component(a) and a.startswith("selamark-") and len(a) <= 80), a
    h = got["helper"]
    assert h is None or (type(h) is int and 0 < h < 2**32), h
    assert got["at"] is None or (type(got["at"]) is float and math.isfinite(got["at"]))
    assert got["said"] is (json.loads(raw).get("said") is True)


@settings(max_examples=200, deadline=None)
@given(
    st.from_regex(r"\d{1,3}\.\d{1,3}\.\d{1,3}", fullmatch=True),
    st.from_regex(r"[A-Za-z0-9_]{1,40}", fullmatch=True),
    st.integers(1, 2**32 - 1),
    st.floats(0, 4e9),
)
def test_a_note_the_app_wrote_is_read_back_as_it_was(to, suffix, helper, at):
    """Rule: the note hand_over writes is read back field for field. Harm: a real hand-over is taken
    for a damaged note, its installer's outcome never said and its files cleared under it."""
    attempt = f"selamark-{to}-{suffix}"
    with tempfile.TemporaryDirectory() as d:
        update._write_note(
            Path(d), {"from": "1.0.0", "to": to, "attempt": attempt, "helper": helper, "at": at}
        )
        got = update._note(Path(d))
    assert got == {"to": to, "attempt": attempt, "helper": helper, "at": at, "said": False}


# ---------- the start that reads the note ----------


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURE_OK)
@given(
    note=notes(),
    result=st.none() | st.binary(max_size=300),
    log=st.booleans(),
    current=st.sampled_from(["1.0.0", "99.0.0"]),
    alive=st.booleans(),
)
def test_the_next_start_never_raises_nor_reads_or_shows_a_file_outside_its_attempt(
    monkeypatch, note, result, log, current, alive
):
    """Rule: whatever the note and the helper's last word hold, `outcome` never raises, and what it
    says comes only from the attempt folder the note names inside the update folder (words planted
    elsewhere never show). Harm: a crafted note shows any file, or the app cannot start."""
    monkeypatch.setattr(update, "_running", lambda pid: alive)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        folder, elsewhere = root / "update", root / "elsewhere"
        folder.mkdir()
        elsewhere.mkdir()
        (elsewhere / update.MAC_RESULT).write_text("planted words", encoding="utf-8")
        (elsewhere / update.INSTALL_LOG).write_text("planted log", encoding="utf-8")
        own = folder / "selamark-99.0.0-abc123"
        own.mkdir()
        if result is not None:
            (own / update.MAC_RESULT).write_bytes(result)
        if log:
            (own / update.INSTALL_LOG).write_text("log", encoding="utf-8")
        (folder / update.PENDING).write_text(json.dumps(note), encoding="utf-8")
        said = update.outcome(folder, current=current)
        assert said is None or (isinstance(said[0], bool) and isinstance(said[1], str))
        text = said[1] if said else ""
        assert "planted" not in text and "elsewhere" not in text, text
        assert (elsewhere / update.MAC_RESULT).exists() and (elsewhere / update.INSTALL_LOG).exists()


@settings(max_examples=200, deadline=None, suppress_health_check=FIXTURE_OK)
@given(
    helper=st.none() | st.integers(1, 2**32 - 1),
    age=st.none() | st.floats(-3 * 3600, 3 * 3600),
    result=st.booleans(),
    alive=st.booleans(),
    named=st.booleans(),
    said=st.booleans(),
    current=st.sampled_from(["1.0.0", "99.0.0"]),
)
def test_an_installer_at_work_is_left_alone_and_one_that_ended_is_not_waited_for(
    monkeypatch, helper, age, result, alive, named, said, current
):
    """Rule: the note's installer counts as at work exactly when its process runs, it has had no
    last word, and the hand-over was at most a minute ahead and less than WORKING_FOR ago. While it
    works, a start leaves the note and every file of the attempt as they are, and an older version
    says nothing; Update Now refuses. Harm: Setup's files cleared under it, an outcome never said,
    two installers at once, or updates blocked for ever by a process id that came back."""
    if age is not None:  # clear of the edges, where the start's own clock moves on
        assume(abs(age + 60) > 2 and abs(age - update.WORKING_FOR) > 2)
    monkeypatch.setattr(update, "_running", lambda pid: alive)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        attempt = folder / "selamark-99.0.0-abc123"
        (attempt / "SELAMARK.app").mkdir(parents=True)
        (attempt / update.INSTALL_LOG).write_text("log", encoding="utf-8")
        if result:
            (attempt / update.MAC_RESULT).write_text("installed\n", encoding="utf-8")
        note = {"from": "1.0.0", "to": "99.0.0", "helper": helper, "said": said}
        note["at"] = None if age is None else time.time() - age
        if named:
            note["attempt"] = attempt.name
        (folder / update.PENDING).write_text(json.dumps(note), encoding="utf-8")

        working = (
            helper is not None
            and age is not None
            and -60 <= age < update.WORKING_FOR
            and not (named and result)
            and alive
        )
        assert update.install_running(folder) == ("99.0.0" if working else None)

        before = sorted(p.relative_to(folder) for p in attempt.rglob("*"))
        said_now = update.outcome(folder, current=current)
        if working:
            assert sorted(p.relative_to(folder) for p in attempt.rglob("*")) == before
            assert (folder / update.PENDING).exists()
            if current != "99.0.0":
                assert said_now is None
            assert update.install_running(folder) == "99.0.0", "still refused while it works"
        else:
            assert not (folder / update.PENDING).exists(), "an installer that ended is not waited for"
