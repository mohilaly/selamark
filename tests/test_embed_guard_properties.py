"""What embed refuses, and the names it gives, over generated jobs: any folders for the copies and the
key file (nested, equal, with `..`, in another case), any recipients' names (any script, duplicates, case
variants), any job name, and settings a key file could not hold or this ffmpeg could not run. Each
refusal comes before any folder, lock or file is made, or before any frame is read; past the checks the
film is never decoded here: probing it stops the run (`Reached`).

The example tests are in tests/test_roundtrip.py (one run per job, keys inside copies, names), tests/
test_engine_api.py and tests/test_pipes.py."""

from __future__ import annotations

import itertools
import os
import re
import unicodedata
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import sela_mark.embed as em
from sela_mark import video
from sela_mark.embed import Settings, embed, output_names, slug
from sela_mark.errors import BadJobName, FilterUnavailable, KeysInsideCopies, UnsafeChain, WouldOverwrite

FIXTURES_ACROSS_EXAMPLES = [HealthCheck.function_scoped_fixture]  # each example works in its own folder
KEY = bytes(range(32))


class Reached(Exception):
    """The run got past every check to where it reads the film."""


@pytest.fixture(scope="module")
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("guard")


_n = itertools.count()


def fresh(base: Path) -> Path:
    """An empty folder of its own, three folders down, so `..` stays inside the test's folder."""
    d = base / f"e{next(_n)}" / "x" / "y"
    d.mkdir(parents=True)
    return d


def everything(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


# ---- the keys folder is never the copies folder or inside it (B218) ----

SEGMENT = st.sampled_from(["out", "OUT", "keys", "k", "..", ".", "out2"])


def inside(keys: Path, out: Path) -> bool:
    """Worked out here from the paths' text, as the file system compares names on this system."""
    k, o = (os.path.normcase(os.path.abspath(p)) for p in (keys, out))
    return k == o or k.startswith(o.rstrip(os.sep) + os.sep)


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(st.lists(SEGMENT, min_size=1, max_size=3), st.lists(SEGMENT, min_size=1, max_size=4))
def test_the_key_file_never_goes_into_the_folder_of_copies(base, monkeypatch, out_parts, keys_parts):
    """For any copies folder and keys folder, embed refuses, before it makes any folder, a keys folder
    that is the copies folder or lies anywhere inside it; otherwise the check lets the run on. Harm: the
    key file, which holds the job's secret key, would be sent out with the copies, and a recipient could
    strip their own mark and plant an innocent's."""
    root = fresh(base)
    out, keys = root.joinpath(*out_parts), root.joinpath(*keys_parts)
    monkeypatch.setattr(em, "probe", lambda p: (_ for _ in ()).throw(Reached()))
    before = everything(root.parent.parent)
    if inside(keys, out):
        with pytest.raises(KeysInsideCopies):
            embed(root / "film.mp4", out, ["Name One"], "j", Settings(), keys, visible=False, key=KEY)
        assert everything(root.parent.parent) == before
    else:
        with pytest.raises(Reached):
            embed(root / "film.mp4", out, ["Name One"], "j", Settings(), keys, visible=False, key=KEY)
        assert not list(Path(keys).glob("*.manifest.json")) and not list(Path(out).glob("*.json"))


# ---- copy file names (B217, B280) ----

NAME = st.one_of(
    st.text(max_size=50),
    st.sampled_from(
        [
            "Name One",
            "NAME ONE",
            "name one",
            "Name-One",
            "Name_One",
            "اسم واحد",
            "اسم  واحد",
            "名前",
            "!!!",
            "",
        ]
    ),
)


@st.composite
def name_lists(draw) -> list[str]:
    """Names with duplicates, case variants, other spacing and other Unicode forms of each other."""
    names = draw(st.lists(NAME, min_size=1, max_size=6))
    for _ in range(draw(st.integers(0, 6))):
        n = draw(st.sampled_from(names))
        names.append(
            draw(st.sampled_from([n, n.upper(), n.lower(), n.swapcase(), unicodedata.normalize("NFD", n)]))
        )
    return draw(st.permutations(names))


NOT_IN_A_FILE_NAME = set('<>:"/\\|?*') | {chr(c) for c in range(32)} | {"\x7f"}


@settings(max_examples=300, deadline=None)
@given(name_lists(), st.sampled_from(["j", "Job-1", "film.2026"]))
def test_every_recipient_gets_a_file_name_of_their_own(names, job):
    """For any list of names (duplicates, case variants, any script), every copy's file name differs
    from every other's, also where the file system ignores case, carries its recipient's id in list
    order, and is one file name inside the copies folder. Harm: two recipients' copies are written to
    one file, so one gets the other's copy, and a leak by one names the other."""
    files = output_names(job, names)
    assert [i for i, _ in files] == [f"r{k + 1:03d}" for k in range(len(names))]
    lowered = [f.casefold() for _, f in files]
    assert len(set(lowered)) == len(names)
    for k, (_, f) in enumerate(files):
        assert f.startswith(f"{job}_r{k + 1:03d}_") and f.endswith(".mp4")
        assert not (set(f) & NOT_IN_A_FILE_NAME), f
        assert (Path("copies") / f).parent == Path("copies")


@settings(max_examples=300, deadline=None)
@given(NAME)
def test_a_copys_name_keeps_the_letters_and_digits_of_any_script(name):
    """The name in a copy's file name is the recipient's letters and digits, of any script and in order
    (at most 40), and only a name with none becomes a short hash. Harm: an Arabic name became an 8-digit
    hash and staff could not tell the copies apart."""
    kept = "".join(c for c in unicodedata.normalize("NFC", name) if c.isalnum())[:40]
    got = slug(name)
    if kept:
        assert got == kept
    else:
        assert re.fullmatch(r"[0-9a-f]{8}", got)


@settings(max_examples=300, deadline=None)
@given(
    st.one_of(
        st.text(max_size=12),
        st.sampled_from(["..", ".", "a/b", "a\\b", "C:x", "..\\x", "j ob", "j", "J-1.x"]),
    )
)
def test_a_job_name_is_taken_only_if_every_file_it_names_stays_in_its_folder(job):
    """A job name is taken only if it is letters, digits, _ . and -; then every file named after it (each
    copy, the key file, the two locks) lies directly in its folder. Harm: a job named ..\\x wrote copies
    and the key file outside the folders chosen."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job):
        with pytest.raises(BadJobName):
            output_names(job, ["Name One"])
        return
    names = [f for _, f in output_names(job, ["Name One", "Name Two"])]
    for f in [*names, f"{job}.manifest.json", f"{job}.lock", f".{job}.lock"]:
        assert (Path("folder") / f).parent == Path("folder") and Path(f).name == f, f


# ---- every refusal comes before any work (B150, B258, B235, B219) ----

ENCODER = st.one_of(st.sampled_from(sorted(video.ENCODERS)), st.sampled_from(["x265", "", "X264", "libx264"]))


@settings(max_examples=150, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(
    st.lists(st.sampled_from(["Name One", "Name Two"]), max_size=2),
    ENCODER,
    st.sampled_from(["j", "j-2", "a b", "../x", ""]),
)
def test_a_job_embed_cannot_make_is_refused_before_any_folder_or_file(base, monkeypatch, names, encoder, job):
    """No names, an encoder this build does not have, or a job name that could leave its folder: embed
    refuses before it makes any folder, lock or file; a job with none of these gets past the checks.
    Harm: a mistyped encoder started ffmpeg and left locks and partial files; no names wrote a key file
    that names nobody."""
    root = fresh(base)
    monkeypatch.setattr(em, "probe", lambda p: (_ for _ in ()).throw(Reached()))
    good = (
        bool(names) and encoder in ("x264", "nvenc", "videotoolbox") and re.fullmatch(r"[\w.-]+", job, re.A)
    )

    def run():
        embed(
            root / "film.mp4",
            root / "out",
            names,
            job,
            Settings(encoder=encoder),
            root / "keys",
            visible=False,
            key=KEY,
        )

    if good:
        with pytest.raises(Reached):
            run()
    else:
        with pytest.raises(ValueError):
            run()
        assert everything(root) == set()


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(st.lists(st.booleans(), min_size=1, max_size=4), st.booleans(), st.binary(max_size=20))
def test_a_run_never_writes_over_copies_or_a_key_file_already_made(base, monkeypatch, there, key_there, data):
    """For any of a job's copy names and its key file already in their folders, embed stops before it
    reads the film, names each of them, and leaves every one byte for byte as it was. Harm: running a job
    again replaced copies already sent and their key, so they could no longer be traced."""
    root = fresh(base)
    names = [f"Name {k}" for k in range(len(there))]
    (root / "out").mkdir()
    (root / "keys").mkdir()
    planned = [f for _, f in output_names("j", names)]
    made = [root / "out" / f for f, t in zip(planned, there, strict=True) if t]
    if key_there:
        made.append(root / "keys" / "j.manifest.json")
    for p in made:
        p.write_bytes(data)
    monkeypatch.setattr(em, "probe", lambda p: (_ for _ in ()).throw(Reached()))
    if made:
        with pytest.raises(WouldOverwrite) as e:
            embed(
                root / "film.mp4", root / "out", names, "j", Settings(), root / "keys", visible=False, key=KEY
            )
        assert sorted(e.value.files) == sorted(p.name for p in made)
    else:
        with pytest.raises(Reached):
            embed(
                root / "film.mp4", root / "out", names, "j", Settings(), root / "keys", visible=False, key=KEY
            )
    assert all(p.read_bytes() == data for p in made)
    assert everything(root) == {"out", "keys", *(str(p.relative_to(root)) for p in made)}


# ---- settings a key file could not hold, or this ffmpeg could not run (B333, B066, B007) ----

INFO = video.Info(64, 36, Fraction(24), 2.0, False, None, False, {})
HAVE = frozenset({"fps", "crop", "bwdif", "scale", "format", "delogo", "eq"})
TROUBLE = {
    "fine": ({}, None),
    "a filter this ffmpeg lacks": ({"pre_filter": "zscale=t=linear"}, FilterUnavailable),
    "a filter SELAMARK does not run": (
        {"pre_filter": "delogo=x=1,movie=a.png"},
        (UnsafeChain, FilterUnavailable),
    ),
    "a card off the picture": ({"card_x": 1.5}, ValueError),
    "a card size that is no number": ({"card_size": float("nan")}, ValueError),
    "a card time too large for a float": ({"card_show_s": 3, "card_every_s": 10**400}, ValueError),
    "no tiles": ({"tiles_x": 0}, ValueError),
    "too many tiles": ({"tiles_y": 65}, ValueError),
    "a Tardos cutoff of a half": ({"tardos_cutoff": 0.5}, ValueError),
    "a strength that is no number": ({"alpha": float("inf")}, ValueError),
    "a negative ramp": ({"ramp_frames": -1}, ValueError),
}


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(st.lists(st.sampled_from(sorted(TROUBLE)), min_size=1, max_size=3, unique=True))
def test_settings_that_could_not_make_or_trace_a_copy_stop_the_run_before_any_frame(
    base, monkeypatch, troubles
):
    """Any mix of a Pre-filter this ffmpeg lacks or SELAMARK does not run, a card setting out of range
    or no number, and a hidden-mark setting a key file could not hold: embed stops before any frame is
    read or encoder started, and leaves no copy and no key file. Harm: a render ran for an hour and
    every copy failed at the end, or a key file was written that no trace can use."""
    root = fresh(base)
    (root / "film.mp4").write_bytes(b"never decoded")
    started: list = []
    monkeypatch.setattr(em, "probe", lambda p: INFO)
    monkeypatch.setattr(em, "sha256", lambda *a, **k: "0" * 64)
    monkeypatch.setattr(video, "available_filters", lambda: HAVE)
    monkeypatch.setattr(video, "_popen", lambda *a, **k: started.append(a))
    monkeypatch.setattr(video, "_run", lambda *a, **k: started.append(a))
    monkeypatch.setattr(em, "_encode_batch", lambda *a, **k: (_ for _ in ()).throw(Reached()))
    over: dict = {"save_reference": False}
    for t in troubles:
        over.update(TROUBLE[t][0])
    bad = [TROUBLE[t][1] for t in troubles if TROUBLE[t][1] is not None]

    def run():
        embed(
            root / "film.mp4",
            root / "out",
            ["Name One"],
            "j",
            Settings(**over),
            root / "keys",
            visible=False,
            key=KEY,
        )

    if bad:
        with pytest.raises((FilterUnavailable, UnsafeChain, ValueError)):
            run()
    else:
        with pytest.raises(Reached):
            run()
    assert started == []
    assert everything(root) == {"film.mp4", "out", "keys"}


# ---- a full drive is named as one (B152) ----

LOW_SPACE = 256 << 20  # bytes: below this an encoder that stops most likely ran out of room (embed.LOW_SPACE)
SAYS_FULL = ["No space left on device", "not enough space on the disk", "ENOSPC", "Disk quota exceeded"]


@settings(max_examples=300, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(
    st.one_of(st.none(), st.integers(0, 2 * LOW_SPACE), st.integers(0, 10**13)),
    st.one_of(
        st.text(max_size=40),
        st.builds(
            lambda a, w, b, f: a + f(w) + b,
            st.text(max_size=10),
            st.sampled_from(SAYS_FULL),
            st.text(max_size=10),
            st.sampled_from([str.lower, str.upper, str.title, str]),
        ),
    ),
)
def test_an_encoder_that_stopped_for_want_of_room_is_named_a_full_drive(monkeypatch, free, said):
    """When an encoder stops: the copies' drive is named full, with its free bytes, exactly when its free
    space can be read and is under LOW_SPACE or the encoder said so (in any case); otherwise the
    encoder's own words stand. Harm: a full drive was reported as a bare "broken pipe", or another
    failure was blamed on the drive."""
    monkeypatch.setattr(em, "free_space", lambda folder: free)
    got = em._disk_full(Path("copies"), said)
    full = free is not None and (free < LOW_SPACE or any(w.lower() in said.lower() for w in SAYS_FULL))
    if full:
        assert got is not None and got.folder == Path("copies") and got.free == free
    else:
        assert got is None
