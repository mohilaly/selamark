"""The film's clock and shape, over generated films: what ffprobe says of a file (any rotation, field
order, colour tags, frame rates and lengths, as ffprobe writes them), the chain a film is read through
when it is marked and when it is traced, and the encoder command each copy is made with. No ffmpeg runs:
ffprobe's answer is generated, and the encoder's command is caught before it would start.

The slow round trips in tests/test_roundtrip.py show the same on real files (rotated, odd-sized,
non-square pixels, sound after the picture)."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from sela_mark import detect as dt
from sela_mark import video
from sela_mark.embed import Manifest
from sela_mark.video import Info

# The sound codecs an MP4 holds as they are (written out here, so a change to video.MP4_AUDIO is seen).
MP4_SOUND = {"aac", "mp3", "ac3", "eac3", "alac", "opus"}
CODECS = [*sorted(MP4_SOUND), "pcm_s16le", "pcm_s24le", "flac", "mp2", "vorbis", "truehd", "dts", "pcm_f32le"]
COLOUR = {
    "color_primaries": "-color_primaries",
    "color_transfer": "-color_trc",
    "color_space": "-colorspace",
    "color_range": "-color_range",
}
FPS = st.builds(Fraction, st.integers(1, 240_000), st.sampled_from([1, 1001, 100, 1000, 7]))
SAFE_PRE = st.sampled_from([None, "delogo=x=1:y=2:w=30:h=10", "eq=gamma=1.1", "hqdn3d", "zscale=t=linear"])
FIXTURES_ACROSS_EXAMPLES = [HealthCheck.function_scoped_fixture]  # each patch serves every example alike


@st.composite
def infos(draw, even: bool = False) -> Info:
    w, h = draw(st.integers(1, 4096)), draw(st.integers(1, 4096))
    if even:
        w, h = w // 2 * 2 + 2, h // 2 * 2 + 2
    return Info(
        w,
        h,
        draw(FPS),
        draw(st.floats(0, 1e5)),
        draw(st.booleans()),
        draw(st.sampled_from(CODECS)),
        draw(st.booleans()),
        draw(
            st.dictionaries(
                st.sampled_from(sorted(COLOUR)), st.sampled_from(["bt709", "pc", "tv", "smpte2084"])
            )
        ),
        draw(st.one_of(st.just(Fraction(1)), st.builds(Fraction, st.integers(1, 255), st.integers(1, 255)))),
        draw(st.one_of(st.just(0.0), st.floats(-3, 3).filter(lambda d: abs(d) >= 0.001))),
    )


@settings(max_examples=300, deadline=None)
@given(infos(), SAFE_PRE)
def test_a_film_is_read_at_one_steady_rate_whole_frames_and_even_size(info, pre):
    """For any film, the chain it is marked through (and later traced through) deinterlaces it when
    its fields are interlaced, then fixes its frame rate to the film's own, then runs the Pre-filter,
    then crops it to the even size the frames are read at, and nothing else. Harm: frame n of a
    variable-rate film is not frame n at the trace, so the mark is read against the wrong segments and
    nobody is named (or interlaced copies are combed, or an odd-sized film is misread)."""
    parts = video.source_chain(info, pre).split(",")
    ew, eh = video.even_size(info)
    assert (ew, eh) == (info.width - info.width % 2, info.height - info.height % 2)
    expected = (
        (["bwdif=mode=send_frame"] if info.interlaced else [])
        + [f"fps={info.fps.numerator}/{info.fps.denominator}"]
        + ([pre] if pre else [])
        + ([f"crop={ew}:{eh}:0:0"] if (ew, eh) != (info.width, info.height) else [])
    )
    assert parts == expected


@pytest.fixture
def folder(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("clock")


@settings(max_examples=100, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(infos(), infos(), SAFE_PRE)
def test_a_trace_reads_the_original_through_the_chain_its_copies_were_made_with(
    folder, monkeypatch, made, now, pre
):
    """A key file keeps the chain its copies were made through, and a trace reads the original through
    that chain, whatever the original is probed as today (another ffprobe may read another rate). Harm:
    the trace counts frames on another clock than the copies were marked on."""
    monkeypatch.setattr(dt, "probe", lambda p: now)
    chain = video.source_chain(made, pre)
    m = Manifest(
        2, "j", "11" * 32, str(folder / "film.mp4"), "0" * 64, 2, 2, "24/1", 1, 1, 1, [], {}, chain=chain
    )
    assert dt.film_to_read(m, None, None) == (folder / "film.mp4", chain, False)


@pytest.fixture
def caught(monkeypatch):
    """The encoder's command, caught instead of started."""
    cmds: list[list[str]] = []
    monkeypatch.setattr(video, "_popen", lambda cmd, **kw: cmds.append(cmd))
    monkeypatch.setattr(video, "ffmpeg_paths", lambda: ("ffmpeg", "ffprobe"))
    return cmds


def inputs(cmd: list[str]) -> dict[str, float]:
    """Each input of an ffmpeg command, and the offset (-itsoffset) put on it."""
    out, offset = {}, 0.0
    for i, a in enumerate(cmd):
        if a == "-itsoffset":
            offset = float(cmd[i + 1])
        elif a == "-i":
            out[cmd[i + 1]] = offset
            offset = 0.0
    return out


def flag(cmd: list[str], name: str) -> list[str]:
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == name]


@settings(max_examples=300, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(infos(even=True), st.booleans(), st.booleans(), st.booleans())
def test_each_copy_keeps_the_films_sound_colour_shape_and_sync(caught, info, has_sound, marked_sound, card):
    """For any film, a copy's encoder command copies the sound only in a codec an MP4 holds (else makes
    it AAC; a marked sound is already AAC), carries each colour tag ffprobe found and no other, keeps the
    display shape of non-square pixels, and offsets at most one input: the picture when the sound starts
    first, a marked sound when the picture does; the film's own sound keeps its own timestamps. Harm:
    copies of PCM masters fail, colours shift, a 16:9 PAL film comes out 5:4, lip sync is off twice over."""
    caught.clear()
    audio_from = Path("film.mov") if has_sound else None
    sound = Path("sound.m4a") if has_sound and marked_sound else None
    size = (info.width, info.height)
    video.open_encoder(
        Path("out.mp4"), size, info, audio_from, Path("card.png") if card else None, sound=sound
    )
    (cmd,) = caught

    if sound:
        assert flag(cmd, "-c:a") == ["copy"]
    elif audio_from:
        assert flag(cmd, "-c:a") == (["copy"] if info.audio_codec in MP4_SOUND else ["aac"])
    else:
        assert flag(cmd, "-c:a") == []

    for tag, name in COLOUR.items():
        assert flag(cmd, name) == ([info.color[tag]] if tag in info.color else []), tag

    if info.sar == 1:
        assert flag(cmd, "-aspect") == []
    else:
        (dar,) = flag(cmd, "-aspect")
        assert Fraction(dar.replace(":", "/")) == Fraction(info.width) * info.sar / info.height

    offsets = inputs(cmd)
    assert sum(1 for v in offsets.values() if v) <= 1
    assert offsets["-"] == (round(info.av_delay, 6) if audio_from and info.av_delay > 0 else 0.0)
    if sound:
        assert offsets[str(sound)] == (round(-info.av_delay, 6) if info.av_delay < 0 else 0.0)
    if audio_from and not sound:
        assert offsets[str(audio_from)] == 0.0
    assert flag(cmd, "-framerate") == [f"{info.fps.numerator}/{info.fps.denominator}"]
    assert flag(cmd, "-s") == [f"{info.width}x{info.height}"]


# ---- what ffprobe says (probe) ----

LENGTH = st.one_of(
    st.none(),
    st.sampled_from(["N/A", "", "0", "0.000000"]),
    st.floats(0.001, 1e5).map(lambda s: f"{s:.6f}"),
    st.tuples(st.integers(0, 99), st.integers(0, 59), st.floats(0, 59.99)).map(
        lambda t: f"{t[0]:02d}:{t[1]:02d}:{t[2]:012.9f}"
    ),
)


def length_of(text) -> float:
    """What a length ffprobe gives says, worked out here."""
    if text in (None, "", "N/A"):
        return 0.0
    if ":" in text:
        h, m, s = text.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    return float(text)


@st.composite
def ffprobe_answers(draw) -> dict:
    v: dict = {
        "codec_type": "video",
        "width": draw(st.integers(1, 4096)),
        "height": draw(st.integers(1, 4096)),
        "avg_frame_rate": draw(st.sampled_from(["0/0", "24/1", "30000/1001", "25/1", None])),
        "r_frame_rate": draw(st.sampled_from(["24/1", "60/1", "24000/1001"])),
        "start_time": f"{draw(st.floats(0, 5)):.6f}",
    }
    if v["avg_frame_rate"] is None:
        del v["avg_frame_rate"]
    if (sar := draw(st.sampled_from([None, "1:1", "0:1", "N/A", "16:15", "64:45", "8:9"]))) is not None:
        v["sample_aspect_ratio"] = sar
    if (order := draw(st.sampled_from([None, "progressive", "unknown", "tt", "bb", "tb", "bt"]))) is not None:
        v["field_order"] = order
    for k in COLOUR:
        if (c := draw(st.sampled_from([None, "unknown", "bt709", "pc"]))) is not None:
            v[k] = c
    rot = draw(st.sampled_from([0, 90, 180, 270])) + 360 * draw(st.integers(-2, 1))
    how = draw(st.sampled_from(["side data", "tag", "none"]))
    if how == "side data":
        v["side_data_list"] = [{"side_data_type": "Display Matrix", "rotation": float(rot)}]
    elif how == "tag":
        v["tags"] = {"rotate": str(rot)}
    else:
        rot = 0
    lengths = draw(st.tuples(LENGTH, LENGTH, LENGTH))
    if lengths[1] is not None:
        v["duration"] = lengths[1]
    if lengths[2] is not None:
        v.setdefault("tags", {})[draw(st.sampled_from(["DURATION", "duration"]))] = lengths[2]
    streams = [v]
    for _ in range(draw(st.integers(0, 2))):
        streams.append(
            {
                "codec_type": "audio",
                "codec_name": draw(st.sampled_from(CODECS)),
                "start_time": f"{draw(st.floats(0, 5)):.6f}",
            }
        )
    d = {"streams": draw(st.permutations(streams)), "format": {}}
    if lengths[0] is not None:
        d["format"]["duration"] = lengths[0]
    return {"answer": d, "rotation": rot, "lengths": lengths}


@settings(max_examples=300, deadline=None, suppress_health_check=FIXTURES_ACROSS_EXAMPLES)
@given(ffprobe_answers())
def test_a_film_is_probed_as_it_is_displayed(monkeypatch, a):
    """For any rotation (side data or the old tag, any sign, any turn), field order, colour tags, frame
    rates and lengths ffprobe gives: the film's shape is its displayed shape (width and height, and the
    pixel shape, swapped exactly for a quarter or three-quarter turn), it is interlaced exactly when its
    field order says so, it keeps each colour tag that is known, its rate is the first usable one, and
    its length is the first of the container's, the stream's and the tag's that says one. Harm: a
    portrait phone master's copies are garbled, interlaced footage is combed, a Matroska file reads as
    0 seconds long."""
    d = a["answer"]
    monkeypatch.setattr(video, "ffmpeg_paths", lambda: ("ffmpeg", "ffprobe"))
    monkeypatch.setattr(video, "_run", lambda *x, **k: subprocess.CompletedProcess([], 0, json.dumps(d), ""))
    info = video.probe("film.mkv")
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    sar = v.get("sample_aspect_ratio", "1:1")
    sar = Fraction(1) if sar in ("1:1", "0:1", "N/A") else Fraction(sar.replace(":", "/"))
    if a["rotation"] % 180 == 90:
        assert (info.width, info.height, info.sar) == (v["height"], v["width"], 1 / sar)
    else:
        assert (info.width, info.height, info.sar) == (v["width"], v["height"], sar)
    assert info.interlaced == (v.get("field_order") in ("tt", "bb", "tb", "bt"))
    assert info.color == {k: v[k] for k in COLOUR if v.get(k) not in (None, "unknown")}
    rate = v.get("avg_frame_rate")
    assert info.fps == Fraction(rate if rate not in (None, "0/0") else v["r_frame_rate"]).limit_denominator(
        1001
    )
    container, stream, tag = (length_of(t) for t in a["lengths"])
    assert info.duration == pytest.approx(container or stream or tag)
    audio = [s for s in d["streams"] if s["codec_type"] == "audio"]
    assert info.sound_tracks == len(audio) and info.has_audio == bool(audio)
    assert info.audio_codec == (audio[0]["codec_name"] if audio else None)


@settings(max_examples=300, deadline=None)
@given(
    st.one_of(
        LENGTH.map(lambda t: (t, True)),
        st.one_of(st.none(), st.text(max_size=20), st.floats(allow_nan=True), st.integers()).map(
            lambda t: (t, False)
        ),
    )
)
def test_a_length_as_ffprobe_writes_it_is_read_and_anything_else_is_no_error(value):
    """Any value where ffprobe gives a length reads as a length of 0 or more seconds, never an error;
    seconds as written, and H:MM:SS.frac (Matroska's tag) as its seconds. Harm: one odd length tag
    stops the probe of a film that plays fine, or a Matroska film reads as 0 seconds long."""
    value, written_by_ffprobe = value
    got = video._seconds(value)
    assert isinstance(got, float) and not got < 0
    if written_by_ffprobe:
        assert got == pytest.approx(length_of(value))
