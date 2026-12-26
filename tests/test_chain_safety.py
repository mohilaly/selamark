"""A picture chain goes to ffmpeg as a filter graph, and a key file's chain comes from outside: a key
file someone sends could have ffmpeg write over a file (`metadata=mode=print:file=...`) or read one
(`movie=`) on the next trace of any file. Every chain is checked against the filters Underprint allows
before it reaches ffmpeg; a key file with any other is refused when it is loaded (that job's problem
only), and the filters every released version wrote still load."""

import json
import subprocess
from fractions import Fraction

import pytest

from sela_mark import video
from sela_mark.embed import Manifest, Settings, embed, sha256
from sela_mark.errors import DamagedKeyFile, UnsafeChain

KEY = bytes(range(32))


def key_file(path, **over):
    d = dict(
        version=1,
        job="j",
        key_hex="11" * 32,
        source=str(path.parent / "film.mp4"),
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
    path.write_text(json.dumps(d), encoding="utf-8")
    return path


# Every chain shape 0.8.0 to 0.14.0 wrote (video.source_chain, unchanged since 0.8.0; reference.read_chain
# since 0.14.0), with the Pre-filters the bench, the docs and the tests use.
RELEASED = [
    "",
    "fps=24/1",
    "fps=24000/1001",
    "fps=30000/1001,crop=1918:1080:0:0",
    "bwdif=mode=send_frame,fps=25/1",
    "bwdif=mode=send_frame,fps=25/1,delogo=x=1:y=238:w=262:h=40,crop=640:360:0:0",
    "fps=24/1,delogo=x=1:y=238:w=262:h=40",
    "fps=24/1,zscale=w=iw:h=ih:filter=spline36",
    "fps=24/1,zscale=t=linear",
    "fps=24/1,crop=10:10 , hqdn3d ",
    "fps=24/1,eq=gamma=1.1",
    "fps=24/1,scale=w=1:h=2",
    "fps=24/1,zscale@hdr=t=linear",
]


@pytest.mark.parametrize("chain", RELEASED)
def test_every_chain_a_released_version_wrote_still_loads(tmp_path, chain):
    assert video.chain_problem(chain) is None
    m = Manifest.load(key_file(tmp_path / "j.manifest.json", chain=chain))
    assert m.chain == chain


def test_a_saved_reference_chain_still_loads(tmp_path):
    from sela_mark.reference import read_chain

    assert read_chain(Fraction(24000, 1001)) == "setpts=PTS-STARTPTS,fps=24000/1001"
    assert video.chain_problem(read_chain(Fraction(24000, 1001))) is None


UNSAFE = [
    "fps=24/1,metadata=mode=print:file=C\\\\:/victim.txt",
    "fps=24/1,metadata=mode=print:file=victim.txt",
    "movie=secret.png",
    "fps=24/1,movie=secret.png",
    "amovie=secret.wav",
    "movie=secret.png[l];[in][l]overlay[out]",
    "sendcmd=f=cmds.txt",
    "zmq",
    "fps=24/1,drawtext=textfile=secret.txt",
    "fps=24/1,subtitles=secret.srt",
    "fps=24/1,curves=psfile=a.acv",
    "fps=24/1,curves=plot=out.plt",
    "fps=24/1,libvmaf=log_path=out.txt",
    "fps=24/1,psnr=stats_file=out.txt",
    "fps=24/1,vidstabdetect=result=out.trf",
    "fps=24/1,frei0r=filter_name=x",
    "fps=24/1,delogo=/x=secret.txt",  # an option's value read from a file (FFmpeg 7)
    "fps=24/1,delogo=x='1,movie=a.png'",  # quotes: what is inside them is ffmpeg's to read
    "fps=24/1,delogo=x=1\\,movie=a.png",
    "fps=24/1;movie=a.png",
    "[in]fps=24/1[out]",
    "fps=24/1,\nmovie=a.png",
    "fps=24/1,",
    "fps=24/1,delogo=x=1=2",
]


@pytest.mark.parametrize("chain", UNSAFE)
def test_a_key_file_whose_chain_could_touch_files_is_refused_as_it_loads(tmp_path, chain):
    assert video.chain_problem(chain)
    with pytest.raises(DamagedKeyFile, match="picture filters"):
        Manifest.load(key_file(tmp_path / "j.manifest.json", chain=chain))


@pytest.mark.parametrize("chain", ["movie=a.png", "fps=24/1,metadata=mode=print:file=v.txt"])
def test_its_pre_filter_and_its_reference_chain_are_checked_too(tmp_path, chain):
    with pytest.raises(DamagedKeyFile, match="picture filters"):
        Manifest.load(key_file(tmp_path / "a.manifest.json", settings={"pre_filter": chain}))
    good = Manifest.load(key_file(tmp_path / "b.manifest.json"))
    ref = {
        "file": "b.ref",
        "sha256": "0" * 64,
        "size": 1,
        "plain_sha256": "0" * 64,
        "chain": chain,
        "width": 64,
        "height": 36,
    }
    good.reference = ref
    with pytest.raises(DamagedKeyFile, match="picture filters"):
        good.check()


def test_the_named_filter_is_said(tmp_path):
    with pytest.raises(DamagedKeyFile) as e:
        Manifest.load(key_file(tmp_path / "j.manifest.json", chain="fps=24/1,metadata=mode=print:file=v.txt"))
    assert "“metadata”" in str(e.value)


def test_no_chain_reaches_ffmpeg_unchecked(monkeypatch, tmp_path):
    """Belt and braces: whatever made the chain, the readers refuse it before starting ffmpeg."""
    started = []
    monkeypatch.setattr(video, "_popen", lambda *a, **k: started.append(a) or None)
    monkeypatch.setattr(video, "_run", lambda *a, **k: started.append(a) or None)
    with pytest.raises(UnsafeChain):
        next(video.read_yuv(tmp_path / "x.mp4", "movie=a.png", (64, 36)))
    info = video.Info(64, 36, Fraction(24), 2.0, False, None, False, {})
    with pytest.raises(UnsafeChain):
        video.grab_frame(tmp_path / "x.mp4", 0.0, (64, 36), pre_filter="movie=a.png", info=info)
    assert started == []


def test_embed_stops_before_any_work_on_a_pre_filter_that_could_touch_files(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "sela_mark.embed.probe", lambda p: video.Info(64, 36, Fraction(24), 2.0, False, None, False, {})
    )
    monkeypatch.setattr("sela_mark.embed.sha256", lambda *a, **k: "0" * 64)
    (tmp_path / "src.mp4").write_bytes(b"not decoded")
    with pytest.raises(UnsafeChain, match="movie"):
        embed(
            tmp_path / "src.mp4",
            tmp_path / "out",
            ["One"],
            "j",
            Settings(pre_filter="movie=a.png"),
            tmp_path / "keys",
            visible=False,
            key=KEY,
        )
    assert not (tmp_path / "keys" / "j.manifest.json").exists()


@pytest.mark.slow
def test_a_key_file_someone_sends_cannot_empty_a_file_through_a_trace(tmp_path):
    """The audit's proof: a key file whose chain held metadata=mode=print:file=<a file> emptied that
    file when any video was traced. The key file is now that job's problem, and the file keeps its text."""
    from selamark_app.model import SearchRequest
    from selamark_app.search import Job, search

    ff = video.ffmpeg_paths()[0]
    clip, other = tmp_path / "clip.mp4", tmp_path / "other.mp4"
    for p, src in ((clip, "testsrc2"), (other, "mandelbrot")):
        subprocess.run(
            [
                ff,
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"{src}=s=160x90:r=24",
                "-t",
                "3",
                "-c:v",
                "libx264",
                str(p),
            ],
            check=True,
        )
    victim = tmp_path / "victim.txt"
    victim.write_text("IMPORTANT USER DATA\n", encoding="utf-8")
    at = str(victim).replace("\\", "/").replace(":", "\\\\:")
    evil = key_file(
        tmp_path / "evil.manifest.json",
        source=str(clip),
        source_sha256=sha256(clip),
        chain=f"fps=24/1,metadata=mode=print:file={at}",
    )
    out = search(SearchRequest(other, (Job(evil),), tmp_path / "cache"))
    assert victim.read_text(encoding="utf-8") == "IMPORTANT USER DATA\n"
    (row,) = out.tried
    assert row.problem is not None and "damaged" in row.problem.message, row


@pytest.mark.parametrize("source", ["C:/films/a\0b.mp4", "C:/films/a\nb.mp4", "C:/films/a\x7fb.mp4"])
def test_a_key_file_whose_original_names_a_control_character_is_refused(tmp_path, source):
    """A NUL in the original's path passed the check, then raised ValueError (not OSError) on the
    window's thread and in the thumbnail maker, which then stopped for every job."""
    with pytest.raises(DamagedKeyFile):
        Manifest.load(key_file(tmp_path / "j.manifest.json", source=source))
