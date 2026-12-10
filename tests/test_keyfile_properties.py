"""Loading a key file, over generated files: any bytes, any JSON, and a good key file with one field
changed to any JSON value or taken out. A key file comes from a keys folder anyone may have written to;
whatever it holds, loading it either gives a job every later step can use or says the key file is
damaged (or of another scheme), so it stays that one job's problem.

tests/app/test_decide.py holds the hand-picked damaged fields and what a search does with them."""

from __future__ import annotations

import contextlib
import itertools
import json
import math
import os
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sela_mark import detect as dt
from sela_mark.embed import Manifest, Recipient
from sela_mark.errors import DamagedKeyFile, OtherScheme
from sela_mark.keys import SCHEME
from sela_mark.video import chain_problem

GOOD = dict(
    version=2,
    job="j",
    key_hex="11" * 32,
    source="C:/films/film.mp4",
    source_sha256="0" * 64,
    width=160,
    height=90,
    fps="24/1",
    n_frames=72,
    seg_frames=24,
    n_bits=12,
    exclude=[[0.1, 0.2, 0.3, 0.4]],
    settings={"tiles_x": 2, "tiles_y": 2, "ramp_frames": 3, "alpha": 1.2, "tardos_cutoff": 0.05},
    recipients=[dict(id="r001", name="Name One", file="j_r001_NameOne.mp4", sha256="0" * 64)],
    scheme=SCHEME,
    chain="fps=24/1",
)

# Text with control characters, fractions with a zero or a sign, and the odd ones out.
ODD_TEXT = st.one_of(
    st.text(max_size=12),
    st.sampled_from(["", "24/0", "0/1", "-24/1", "1e400", "nan", "fps=24/1", "a\x00b.mp4", "x\n", "\x7f"]),
)
SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(2**70), 2**70),
    st.floats(allow_nan=True, allow_infinity=True),
    ODD_TEXT,
)
JSON = st.recursive(
    SCALARS,
    lambda inner: st.one_of(
        st.lists(inner, max_size=4), st.dictionaries(st.text(max_size=6), inner, max_size=4)
    ),
    max_leaves=12,
)


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("keys")


_n = itertools.count()


def write(folder: Path, data: bytes) -> Path:
    path = folder / f"k{next(_n)}.manifest.json"
    path.write_bytes(data)
    return path


def dumps(d) -> bytes:
    return json.dumps(d, ensure_ascii=False).encode("utf-8", "surrogatepass")


def load(path: Path) -> Manifest | None:
    """Manifest.load, allowed to answer only with a job or with the key file's own two errors."""
    try:
        return Manifest.load(path)
    except DamagedKeyFile as e:
        assert e.path == path
        return None
    except OtherScheme:
        return None


def whole(v, lo: int, hi: float = math.inf) -> bool:
    return type(v) is int and lo <= v <= hi


def finite(v) -> bool:
    return type(v) in (int, float) and math.isfinite(v)


def usable(m: Manifest) -> None:
    """What a search and a read rely on, checked here without Manifest.check."""
    for k in ("width", "height", "n_frames", "seg_frames", "n_bits"):
        assert whole(getattr(m, k), 1), k
    assert type(m.fps) is str and Fraction(m.fps) > 0
    assert type(m.version) is int
    assert type(m.job) is str and m.job and type(m.chain) is str and m.scheme == SCHEME
    assert bytes.fromhex(m.key_hex)
    assert len(m.source_sha256) == 64 and int(m.source_sha256, 16) >= 0
    paths = [m.source] + [r.file for r in m.recipients]
    for p in paths:
        assert type(p) is str and not any(ord(c) < 32 or ord(c) == 127 for c in p), repr(p)
        with contextlib.suppress(OSError):  # a NUL here raised ValueError on the window's thread
            os.stat(p)
    assert m.source
    for r in m.recipients:
        assert (
            isinstance(r, Recipient)
            and r.id
            and all(type(v) is str for v in (r.id, r.name, r.file, r.sha256))
        )
    for b in m.exclude:
        assert type(b) is list and len(b) == 4 and all(type(v) in (int, float) for v in b)
    s = m.settings
    assert type(s) is dict
    for k in ("tiles_x", "tiles_y"):
        assert k not in s or whole(s[k], 1, 64), k
    assert "ramp_frames" not in s or whole(s["ramp_frames"], 0, 10_000)
    assert "alpha" not in s or (finite(s["alpha"]) and s["alpha"] > 0)
    assert "tardos_cutoff" not in s or (finite(s["tardos_cutoff"]) and 0 < s["tardos_cutoff"] < 0.5)
    for chain in (m.chain, s.get("pre_filter") or ""):
        assert chain_problem(chain) is None


@settings(max_examples=150, deadline=None)
@given(
    st.one_of(
        st.binary(max_size=200),
        JSON.map(dumps),
        st.text(max_size=60).map(lambda t: t.encode("utf-8", "surrogatepass")),
    )
)
def test_any_file_is_a_job_or_a_damaged_key_file(folder, data):
    """For any bytes written as a key file, loading it gives a job every later step can use, or says
    the key file is damaged (naming it) or of another scheme; no other error escapes. Harm: the app says
    "something went wrong" instead of "put back the backup", or one key file stops a whole search."""
    m = load(write(folder, data))
    if m is not None:
        usable(m)


FIELDS = [k for k in GOOD if k != "scheme"]
RECIPIENT_FIELDS = ["id", "name", "file", "sha256"]
MARK_SETTINGS = ["tiles_x", "tiles_y", "ramp_frames", "alpha", "tardos_cutoff", "pre_filter", "audio"]


@st.composite
def one_field_changed(draw) -> dict:
    d = json.loads(json.dumps(GOOD))
    where = draw(st.sampled_from(["top", "recipient", "settings", "exclude"]))
    value = draw(st.one_of(JSON, st.just("__gone__")))
    if where == "top":
        holder, key = d, draw(st.sampled_from([*FIELDS, "reference", "extra"]))
    elif where == "recipient":
        holder, key = d["recipients"][0], draw(st.sampled_from([*RECIPIENT_FIELDS, "extra"]))
    elif where == "settings":
        holder, key = d["settings"], draw(st.sampled_from(MARK_SETTINGS))
    else:
        holder, key = d["exclude"][0], draw(st.integers(0, 3))
    if value == "__gone__":
        if isinstance(holder, dict):
            holder.pop(key, None)
        else:
            holder.pop(key)
    else:
        holder[key] = value
    return d


@settings(max_examples=400, deadline=None)
@given(one_field_changed())
def test_a_key_file_with_any_one_field_changed_loads_only_if_every_step_can_use_it(folder, d):
    """Any one field of a good key file set to any JSON value (or taken out): the key file loads only
    if every field a search or a read relies on can be used; else it is damaged. Harm: a key file with
    "tiles_x": null or "fps": "24/0" loaded and then broke every trace with a TypeError."""
    m = load(write(folder, dumps(d)))
    if m is not None:
        usable(m)


@settings(max_examples=150, deadline=None)
@given(st.one_of(st.just("__gone__"), st.just(SCHEME), JSON))
def test_only_a_named_other_scheme_is_called_another_scheme(folder, scheme):
    """A key file of this scheme (or of none named, as the first ones) loads; another scheme's name is
    refused as another scheme; any scheme that is no name (null, a list, "", a number) is a damaged key
    file. Harm: a key file is read with the wrong patterns, or the user is sent after a version that
    does not exist."""
    d = dict(GOOD)
    if scheme == "__gone__":
        del d["scheme"]
    else:
        d["scheme"] = scheme
    path = write(folder, dumps(d))
    if scheme in ("__gone__", SCHEME):
        assert Manifest.load(path).scheme == SCHEME
    elif isinstance(scheme, str) and scheme:
        with pytest.raises(OtherScheme):
            Manifest.load(path)
    else:
        with pytest.raises(DamagedKeyFile):
            Manifest.load(path)


SETTING = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-5, 70),
    st.integers(9_990, 10_010),
    st.floats(-1, 2),
    st.sampled_from([0.0, 0.5, 0.4999, 1e-9, math.nan, math.inf, -math.inf, 1e308, 2**64]),
    st.text(max_size=3),
)


@settings(max_examples=300, deadline=None)
@given(st.dictionaries(st.sampled_from(MARK_SETTINGS[:5]), SETTING))
def test_hidden_mark_settings_load_exactly_when_a_trace_can_use_them(folder, s):
    """The pattern's tiles (whole, 1 to 64, not true or false), the ramp (whole, 0 to 10000), the
    strength (finite, above 0) and the Tardos cutoff (finite, between 0 and 1/2): a key file holding
    them loads exactly when each present one is so. Harm: a value detect can't use passed and broke
    every trace."""
    ok = (
        all(whole(s[k], 1, 64) for k in ("tiles_x", "tiles_y") if k in s)
        and ("ramp_frames" not in s or whole(s["ramp_frames"], 0, 10_000))
        and ("alpha" not in s or (finite(s["alpha"]) and s["alpha"] > 0))
        and ("tardos_cutoff" not in s or (finite(s["tardos_cutoff"]) and 0 < s["tardos_cutoff"] < 0.5))
    )
    assert (load(write(folder, dumps(dict(GOOD, settings=s)))) is not None) == ok, s


@settings(max_examples=40, deadline=None)
@given(one_field_changed())
def test_a_key_file_that_names_nobody_is_refused_before_anything_is_read(folder, d):
    """A key file that loads but names nobody (as a render reserves it before its copies exist) is
    refused by a trace as damaged before any film is hashed, probed or read. Harm: a half-made job is
    read and gives a misleading answer, or a confusing error."""
    d["recipients"] = []
    path = write(folder, dumps(d))
    if load(path) is None:
        return

    class Untouched:
        def sha256(self, *a):
            raise AssertionError("a film was hashed")

        def track(self, *a):
            raise AssertionError("a film was read")

    with pytest.raises(DamagedKeyFile, match="names nobody"):
        dt.detect(path, folder / "suspect.mp4", memo=Untouched(), log=lambda *_: None)


CONTROL = st.sampled_from([chr(c) for c in range(32)] + ["\x7f"])
PATH_TEXT = st.one_of(
    st.text(max_size=20),
    st.builds(lambda a, c, b: a + c + b, st.text(max_size=8), CONTROL, st.text(max_size=8)),
)


@settings(max_examples=200, deadline=None)
@given(PATH_TEXT, st.sampled_from(["source", "file"]))
def test_a_path_a_key_file_names_loads_only_without_a_control_character(folder, path, where):
    """The original's path and each copy's file name load only if they hold no control character (and
    the original's is not empty). Harm: a NUL made os.stat raise ValueError, not OSError, on the
    window's thread, and the thumbnail maker stopped for every job."""
    d = json.loads(json.dumps(GOOD))
    if where == "source":
        d["source"] = path
    else:
        d["recipients"][0]["file"] = path
    clean = not any(ord(c) < 32 or ord(c) == 127 for c in path) and (where == "file" or path != "")
    m = load(write(folder, json.dumps(d).encode("ascii")))
    assert (m is not None) == clean, repr(path)
    if m is not None:
        usable(m)


@pytest.mark.xfail(
    strict=True,
    reason="live weakness: a key file can name a path holding a lone surrogate (JSON \\ud800); it loads, "
    "and on macOS and Linux os.stat of it raises UnicodeEncodeError (a ValueError), as a NUL did",
)
@settings(max_examples=200, deadline=None)
@given(
    st.text(alphabet=st.characters(categories=["Cs", "Ll", "Nd"]), min_size=1, max_size=8),
    st.sampled_from(["source", "file"]),
)
def test_every_path_a_loaded_key_file_names_can_be_handed_to_the_file_system(folder, path, where):
    """Every path a key file that loads names can be given to the file system on each system SELAMARK
    runs on: on macOS and Linux a name is encoded as UTF-8 with surrogateescape (os.fsencode). Harm:
    as with a NUL, os.stat raises ValueError where the app expects OSError, and one key file stops the
    thumbnails of every job."""
    d = json.loads(json.dumps(GOOD))
    if where == "source":
        d["source"] = path
    else:
        d["recipients"][0]["file"] = path
    m = load(write(folder, json.dumps(d).encode("ascii")))  # a surrogate is written as its \u escape
    if m is not None:
        for p in [m.source] + [r.file for r in m.recipients]:
            p.encode("utf-8", "surrogateescape")
