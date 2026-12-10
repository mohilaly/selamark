"""Picture chains, generated: a key file's chain goes to ffmpeg as a filter graph, and a key file comes
from outside. A chain is built here from a grammar that mixes the filters SELAMARK runs with filters that
read or write files, options that name a file (in any case, with spaces), signs ffmpeg reads as quotes,
escapes, link labels or a second chain, empty parts and options that can't be read. The generator knows
what it put in, so each chain's answer is known without asking the code under test.

tests/test_chain_safety.py holds the hand-picked cases and the slow proof through a real trace."""

from __future__ import annotations

import itertools
import json
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from sela_mark import video
from sela_mark.embed import Manifest, Settings, embed
from sela_mark.errors import DamagedKeyFile, UnsafeChain
from sela_mark.reference import read_chain
from sela_mark.reference import write as write_reference
from selamark_app.model import pre_filter_problem

# Filters SELAMARK runs (a few of video.SAFE_FILTERS, written out here so a change there is caught).
RUNS = [
    "fps",
    "crop",
    "scale",
    "bwdif",
    "setpts",
    "format",
    "delogo",
    "eq",
    "hqdn3d",
    "zscale",
    "pad",
    "null",
]
# Filters that read or write a file, run code, take a second input, or are simply not on the list.
REFUSED = [
    "movie", "amovie", "metadata", "drawtext", "sendcmd", "zmq", "subtitles", "ass", "curves", "libvmaf",
    "psnr", "vidstabdetect", "frei0r", "overlay", "select", "Movie", "FPS", "ametadata", "lut3d", "haldclut",
]  # fmt: skip
SAFE_KEYS = ["x", "y", "w", "h", "mode", "gamma", "t", "filter", "luma_spatial", "enable", "out_w"]
# Option names that read or write a file, in any case and with the spaces ffmpeg ignores around them.
FILE_KEYS = ["file", "filename", "textfile", "fontfile", "stats_file", "log_path", "psfile", "plot", "model"]
FILE_KEYS += ["commands", "File", "FILE", " file", "TextFile ", "fontsdir", "weights", "result", "input"]
VALUE = st.text(alphabet="abcXYZ0129_ .+-*/()#^", max_size=8)
# Signs ffmpeg reads as quotes, escapes, link labels or a second chain, and others it was never given.
SIGNS = [*list("'\"\\[];\n\t|$%{}<>&!?`~"), "\x00", "é", "\u2028"]


@st.composite
def part(draw, refused: bool) -> str:
    name = draw(st.sampled_from(REFUSED if refused else RUNS))
    if draw(st.booleans()):
        name += "@" + draw(st.text(alphabet="ab01_", min_size=1, max_size=3))
    sp = draw(st.sampled_from(["", " ", "  "]))
    options = draw(
        st.lists(st.one_of(VALUE, st.tuples(st.sampled_from(SAFE_KEYS), VALUE).map("=".join)), max_size=4)
    )
    return sp + name + sp + ("=" + ":".join(options) if options or draw(st.booleans()) else "")


def inject(draw, chain: str, why: str) -> str:
    """Make a chain of filters SELAMARK runs one it must refuse, for one reason."""
    parts = chain.split(",")
    i = draw(st.integers(0, len(parts) - 1))
    if why == "filter":
        parts[i] = draw(part(refused=True))
        return ",".join(parts)
    if why == "sign":
        at = draw(st.integers(0, len(chain)))
        return chain[:at] + draw(st.sampled_from(SIGNS)) + chain[at:]
    if why == "empty part":
        return draw(
            st.sampled_from([chain + ",", "," + chain, chain.replace(",", ",,", 1) + ",", chain + ", "])
        )
    sep = ":" if "=" in parts[i] else "="
    if why == "file option":
        opt = draw(st.sampled_from(FILE_KEYS)) + "=" + draw(VALUE)
    else:  # "unreadable option": a value holding "=", or a name that is no name
        opt = draw(st.sampled_from(["x=1=2", "1x=2", "x y=1", "=1", "x==1"]))
    parts[i] = parts[i] + sep + opt
    return ",".join(parts)


REASONS = ["filter", "sign", "empty part", "file option", "unreadable option"]
safe_chains = st.lists(part(refused=False), min_size=1, max_size=5).map(",".join)


@st.composite
def refused_chains(draw, why: str | None = None) -> str:
    """A chain SELAMARK must refuse: for the one reason given (any if None), sometimes for one more."""
    chain = inject(draw, draw(safe_chains), why or draw(st.sampled_from(REASONS)))
    if draw(st.integers(0, 4)) == 0:
        chain = inject(draw, chain, draw(st.sampled_from(REASONS)))
    return chain


@st.composite
def chains(draw) -> tuple[str, bool]:
    """(a chain, whether SELAMARK must refuse it)."""
    refused = draw(st.booleans())
    return (draw(refused_chains()) if refused else draw(safe_chains)), refused


def key_file_dict(**over) -> dict:
    d = dict(
        version=2,
        job="j",
        key_hex="11" * 32,
        source="film.mp4",
        source_sha256="0" * 64,
        width=160,
        height=90,
        fps="24/1",
        n_frames=72,
        seg_frames=24,
        n_bits=12,
        exclude=[],
        settings={"tiles_x": 2, "tiles_y": 2},
        recipients=[dict(id="r001", name="Name One", file="a.mp4", sha256="0" * 64)],
        chain="fps=24/1",
    )
    d.update(over)
    return d


def with_chain(where: str, chain: str) -> dict:
    if where == "chain":
        return key_file_dict(chain=chain)
    if where == "pre_filter":
        return key_file_dict(settings={"tiles_x": 2, "tiles_y": 2, "pre_filter": chain})
    ref = dict(file="j.ref", sha256="0" * 64, size=1, plain_sha256="0" * 64, chain=chain, width=64, height=36)
    return key_file_dict(reference=ref)


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("chains")


_n = itertools.count()


def write_key_file(folder: Path, d: dict) -> Path:
    path = folder / f"k{next(_n)}.manifest.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    return path


@pytest.mark.parametrize("why", REASONS)
@settings(max_examples=150, deadline=None)
@given(data=st.data())
def test_a_chain_is_refused_exactly_when_it_holds_something_selamark_does_not_run(why, data):
    """chain_problem passes a chain only when every filter is one SELAMARK runs, no option names a file
    and no sign makes ffmpeg read it otherwise. Harm: a key file someone sends could read or empty a
    file on this computer at the next trace (or a safe chain a released version wrote stops loading)."""
    chain = data.draw(safe_chains)
    assert video.chain_problem(chain) is None, chain
    chain = data.draw(refused_chains(why))
    assert video.chain_problem(chain) is not None, chain


@settings(max_examples=150, deadline=None)
@given(chains(), st.sampled_from(["chain", "pre_filter", "reference"]))
def test_a_key_file_loads_only_when_each_of_its_chains_may_run(folder, c, where):
    """Whichever of its three chains holds it (the chain, the Pre-filter, the saved reference's chain),
    a key file loads exactly when that chain may run, and is otherwise one job's damaged key file. Harm:
    a key file that loads hands its chain to ffmpeg at the next trace of any film."""
    chain, refused = c
    path = write_key_file(folder, with_chain(where, chain))
    if refused:
        with pytest.raises(DamagedKeyFile, match="picture filters"):
            Manifest.load(path)
    else:
        Manifest.load(path)


class AnyFilter:
    def __contains__(self, name: object) -> bool:
        return True


@pytest.fixture
def no_ffmpeg(monkeypatch):
    """Nothing may start ffmpeg; every start is recorded (the same patches serve every example)."""
    started: list = []
    monkeypatch.setattr(video, "_popen", lambda *a, **k: started.append(a))
    monkeypatch.setattr(video, "_run", lambda *a, **k: started.append(a))
    monkeypatch.setattr(video, "available_filters", AnyFilter)
    monkeypatch.setattr(video, "ffmpeg_paths", lambda: ("ffmpeg", "ffprobe"))
    return started


INFO = video.Info(64, 36, Fraction(24), 2.0, False, None, False, {})


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(refused_chains())
def test_no_reader_or_writer_starts_ffmpeg_on_a_chain_selamark_does_not_run(
    folder, no_ffmpeg, monkeypatch, chain
):
    """Whatever made the chain (a key file, a Pre-filter typed or passed to embed, a caller's own), the
    frame reader, the frame grabber, the reference writer and embed refuse it before ffmpeg starts, and
    embed writes no key file and no copy. Harm: the second wall behind the key file check is gone."""
    monkeypatch.setattr("sela_mark.embed.probe", lambda p: INFO)
    monkeypatch.setattr("sela_mark.embed.sha256", lambda *a, **k: "0" * 64)
    with pytest.raises(UnsafeChain):
        next(video.read_yuv(folder / "x.mp4", chain, (64, 36)))
    with pytest.raises(UnsafeChain):
        video.grab_frame(folder / "x.mp4", 0.0, (64, 36), pre_filter=chain, info=INFO)
    with pytest.raises(UnsafeChain):
        write_reference(folder / "x.mp4", chain, INFO, folder / "x.ref", bytes(32))
    run = folder / f"run{next(_n)}"
    run.mkdir()
    (run / "src.mp4").write_bytes(b"never decoded")
    with pytest.raises(UnsafeChain):
        embed(
            run / "src.mp4",
            run / "out",
            ["Name One"],
            "j",
            Settings(pre_filter=chain, save_reference=False),
            run / "keys",
            visible=False,
            key=bytes(32),
        )
    assert no_ffmpeg == []
    assert sorted(p.name for p in run.rglob("*")) == ["keys", "out", "src.mp4"]


@st.composite
def infos(draw) -> video.Info:
    fps = Fraction(draw(st.integers(1, 240_000)), draw(st.sampled_from([1, 1001, 100, 1000, 7])))
    return video.Info(
        draw(st.integers(2, 8192)),
        draw(st.integers(2, 8192)),
        fps,
        draw(st.floats(0, 1e6)),
        draw(st.booleans()),
        None,
        draw(st.booleans()),
        {},
    )


@settings(max_examples=200, deadline=None)
@given(infos(), st.one_of(st.none(), st.just(""), safe_chains))
def test_every_chain_selamark_writes_may_run(folder, info, pre):
    """For any film and any Pre-filter the field offers (stripped, as the app passes it), the chain embed
    records and the chain a saved reference is read with may run, and a key file holding them loads.
    Harm: a film or Pre-filter that marks fine today leaves a key file no trace can use."""
    pre = (pre or "").strip() or None
    chain = video.source_chain(info, pre)
    assert video.chain_problem(chain) is None, chain
    assert video.chain_problem(read_chain(info.fps)) is None
    m = Manifest.load(write_key_file(folder, key_file_dict(chain=chain)))
    assert m.chain == chain


@settings(max_examples=150, deadline=None)
@given(refused_chains(), st.sampled_from([None, frozenset(), frozenset(RUNS + REFUSED)]))
def test_the_pre_filter_field_names_every_chain_selamark_does_not_run(chain, have):
    """Whatever filters the bundled ffmpeg is known to have (or when they can't be read), a Pre-filter
    SELAMARK does not run is named when it is entered, so no render or playback starts with it. Harm:
    the user's own typing would run a filter that reads or writes files."""
    assume(video.chain_problem(chain.strip()) is not None)  # the app passes the field stripped
    assert pre_filter_problem(chain, have) is not None, chain


# ---- the names a chain uses (B203) ----

ARG = st.one_of(
    VALUE,
    st.builds(lambda a, b: f"'{a},{b};{a}'", VALUE, VALUE),  # a quoted comma and semicolon
    st.builds(lambda a, b: f"{a}\\,{b}\\;", VALUE, VALUE),  # escaped ones
)


@st.composite
def graphs(draw) -> tuple[str, list[str]]:
    """A filter graph with quotes, escapes and link labels, and the filter names in it, in order."""
    names = draw(st.lists(st.sampled_from(RUNS + REFUSED), min_size=1, max_size=5))
    out = []
    for name in names:
        labels = "".join(
            f"[{draw(st.sampled_from(['in', 'a', 'x,y', 'p;q']))}]" for _ in range(draw(st.integers(0, 2)))
        )
        args = draw(st.lists(ARG, max_size=3))
        tail = f"[{draw(st.sampled_from(['out', 'b']))}]" if draw(st.booleans()) else ""
        out.append(
            labels + " " * draw(st.integers(0, 1)) + name + ("=" + ":".join(args) if args else "") + tail
        )
    seps = [draw(st.sampled_from([",", ";", " , "])) for _ in out[1:]]
    return out[0] + "".join(s + p for s, p in zip(seps, out[1:], strict=True)), names


@settings(max_examples=200, deadline=None)
@given(graphs())
def test_the_filters_of_any_chain_are_read_by_name_in_order(g):
    """A comma or semicolon inside quotes, after a backslash or inside a link label does not split a
    chain: the names read are the chain's filters, in order. Harm: a filter this ffmpeg lacks slips past
    the check before a render, and every copy fails late (or a filter that is there is reported missing)."""
    chain, names = g
    assert video.chain_filters(chain) == names, chain
