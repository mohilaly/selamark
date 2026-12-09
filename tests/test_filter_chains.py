"""A picture chain is checked against the ffmpeg in use before any work: the Pre-filter when it is
entered and when a render starts, and a key file's saved chain when a trace starts. A chain with a
filter that ffmpeg lacks stops with that filter's name, not a failed render or read; one with the
filters of the earlier builds (zscale here) works end to end."""

import json
import subprocess

import pytest

from sela_mark import video
from sela_mark.cli import main
from sela_mark.detect import detect
from sela_mark.embed import Settings, embed
from sela_mark.errors import FilterUnavailable

KEY = bytes(range(32))


@pytest.mark.parametrize(
    "chain, names",
    [
        ("delogo=x=1:y=238:w=262:h=40", ["delogo"]),
        (
            "[in]scale=w=1:h=2[a];[a]drawtext=text='x, y':fontsize=2,zscale=t=linear",
            ["scale", "drawtext", "zscale"],
        ),
        ("drawtext=text=a\\,b,eq=gamma=1.1", ["drawtext", "eq"]),
        (" crop=10:10 , hqdn3d ", ["crop", "hqdn3d"]),
        ("movie=logo.png[l];[in][l]overlay=W-w:0[out]", ["movie", "overlay"]),
        ("fps=24/1,zscale@hdr=t=linear", ["fps", "zscale"]),
    ],
)
def test_the_filters_of_a_chain_are_read_by_name(chain, names):
    assert video.chain_filters(chain) == names


def test_a_chain_with_a_filter_ffmpeg_lacks_stops_naming_it(monkeypatch):
    monkeypatch.setattr(video, "available_filters", lambda: frozenset({"fps", "scale", "crop"}))
    with pytest.raises(FilterUnavailable) as e:
        video.check_filters("fps=24/1,zscale=t=linear,nosuchfilter=1,zscale")
    assert e.value.names == ["zscale", "nosuchfilter"]
    video.check_filters("fps=24/1,scale=2:2,crop=1:1")


def test_embed_stops_before_any_work_on_a_filter_ffmpeg_lacks(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "available_filters", lambda: frozenset({"fps", "crop", "bwdif"}))
    monkeypatch.setattr(
        "sela_mark.embed.probe",
        lambda p: video.Info(64, 36, __import__("fractions").Fraction(24), 2.0, False, None, False, {}),
    )
    monkeypatch.setattr("sela_mark.embed.sha256", lambda *a, **k: "0" * 64)
    (tmp_path / "src.mp4").write_bytes(b"not decoded")
    with pytest.raises(FilterUnavailable, match="nosuchfilter"):
        embed(
            tmp_path / "src.mp4",
            tmp_path / "out",
            ["One"],
            "j",
            Settings(pre_filter="nosuchfilter=1"),
            tmp_path / "keys",
            visible=False,
            key=KEY,
        )
    assert not (tmp_path / "keys" / "j.manifest.json").exists() and list((tmp_path / "out").iterdir()) == []


def make_clip(path, seconds=40):
    """The round-trip tests' clip (tests/test_roundtrip.py): 40 s carry the mark clearly after a
    re-encode (a 20 s one sat at the bar for naming and was named in only some runs)."""
    subprocess.run(
        [
            video.ffmpeg_paths()[0],
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s=640x360:r=24:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            "cellauto=s=640x360:r=24:rule=110",
            "-filter_complex",
            "[0][1]blend=all_mode=overlay,noise=alls=4:allf=t,hue=H=2*PI*t/13,"
            "eq=brightness='0.1*sin(t)':eval=frame",
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-crf",
            "12",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


@pytest.mark.slow
def test_a_copy_made_through_zscale_is_traced_after_a_re_encode(tmp_path):
    """The job's chain runs zscale (as a 0.7 Pre-filter could): its copies are made through it, a
    copy is re-encoded smaller, and the trace, running the saved chain again, names its recipient."""
    assert "zscale" in video.available_filters(), "the bundled ffmpeg carries zscale (zimg)"
    src = tmp_path / "src.mp4"
    make_clip(src)
    chain = "zscale=w=iw:h=ih:filter=spline36"
    man = embed(
        src,
        tmp_path / "out",
        ["One", "Two", "Three"],
        "zs",
        Settings(pre_filter=chain),
        tmp_path / "keys",
        visible=False,
        key=KEY,
    )
    m = json.loads(man.read_text(encoding="utf-8"))
    assert chain in m["chain"], "the key file keeps the chain the copies were made with"
    leak = tmp_path / "leak.mp4"
    subprocess.run(
        [
            video.ffmpeg_paths()[0],
            "-v",
            "error",
            "-y",
            "-ss",
            "5",
            "-i",
            str(tmp_path / "out" / "zs_r002_Two.mp4"),
            "-vf",
            "scale=480:-2",
            "-c:v",
            "libx264",
            "-b:v",
            "400k",
            "-an",
            str(leak),
        ],
        check=True,
    )
    r = detect(man, leak)
    assert (r.verdict, r.accused) == ("match", ["Two"]), (r.verdict, r.usable_bits)


@pytest.mark.slow
def test_a_trace_whose_saved_chain_ffmpeg_lacks_stops_naming_the_filter(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    make_clip(src, seconds=8)
    man = embed(
        src, tmp_path / "out", ["One", "Two"], "zs", Settings(), tmp_path / "keys", visible=False, key=KEY
    )
    m = json.loads(man.read_text(encoding="utf-8"))
    m["chain"] += ",zscale=t=linear"
    man.write_text(json.dumps(m), encoding="utf-8")
    leak = tmp_path / "leak.mp4"
    subprocess.run(
        [
            video.ffmpeg_paths()[0],
            "-v",
            "error",
            "-y",
            "-i",
            str(tmp_path / "out" / "zs_r001_One.mp4"),
            "-vf",
            "scale=480:-2",
            "-an",
            str(leak),
        ],
        check=True,
    )
    have = video.available_filters() - {"zscale"}
    monkeypatch.setattr(video, "available_filters", lambda: have)
    with pytest.raises(FilterUnavailable, match="zscale"):
        detect(man, leak)
    with pytest.raises(FilterUnavailable, match="zscale"):
        main(["detect", str(man), str(leak)])
