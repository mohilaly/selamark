"""End to end on synthetic clips, through the command line as a user runs it."""

import json
from fractions import Fraction
from pathlib import Path
import subprocess

import pytest

import sela_mark.embed as em
from sela_mark.checks import checks_log
from sela_mark.cli import main
from sela_mark.detect import detect
from sela_mark.embed import Settings, embed, output_names
from sela_mark.errors import (
    JobLocked,
    KeysInsideCopies,
    OriginalDiffers,
    TextDoesNotFit,
    Unmarkable,
    WouldOverwrite,
)


# Fixed keys: a trace's verdict is then the same every run (a random key is sometimes too weak
# for a short clip). A second job of the same film gets a key of its own.
KEY, OTHER_KEY = bytes(range(32)), bytes(range(100, 132))


def make_clip(path, size="640x360", seconds=40, extra="", pix="yuv420p"):
    w, h = size.split("x")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={size}:r=24:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"cellauto=s={w}x{h}:r=24:rule=110",
            "-filter_complex",
            "[0][1]blend=all_mode=overlay,noise=alls=4:allf=t,"
            "hue=H=2*PI*t/13,eq=brightness='0.1*sin(t)':eval=frame" + extra,
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-crf",
            "12",
            "-pix_fmt",
            pix,
            str(path),
        ],
        check=True,
    )


def leak(src, out, args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *args, "-an", str(out)], check=True)


@pytest.fixture(scope="module")
def job(tmp_path_factory):
    d = tmp_path_factory.mktemp("rt")
    src = d / "src.mp4"
    make_clip(src)
    mp = pytest.MonkeyPatch()
    mp.setattr(em, "new_key", lambda: KEY)  # the command line draws its key here
    try:
        assert (
            main(
                [
                    "embed",
                    str(src),
                    "--names",
                    "One",
                    "Two",
                    "Three",
                    "--job",
                    "rt",
                    "--out",
                    str(d / "out"),
                    "--keys",
                    str(d / "keys"),
                    "--no-visible",
                ]
            )
            == 0
        )
    finally:
        mp.undo()
    return d, d / "keys" / "rt.manifest.json"


@pytest.mark.slow
def test_named_after_recompression(job, capsys):
    d, man = job
    lk = d / "leak.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "5",
            "-i",
            str(d / "out" / "rt_r002_Two.mp4"),
            "-vf",
            "scale=480:-2",
            "-c:v",
            "libx264",
            "-b:v",
            "300k",
            "-an",
            str(lk),
        ],
        check=True,
    )
    assert main(["detect", str(man), str(lk), "--json", str(d / "r.json")]) == 0
    r = json.loads((d / "r.json").read_text(encoding="utf-8"))
    assert r["verdict"] == "match" and r["accused"] == ["Two"]
    rec = json.loads(checks_log(man).read_text(encoding="utf-8").splitlines()[-1])
    assert set(rec) == {
        "date",
        "suspect",
        "suspect_sha256",
        "manifest_sha256",
        "epsilon",
        "tests",
        "verdict",
        "accused",
        "tool",
        "original",
        "force",
        "frames_per_segment",
    }
    assert (rec["verdict"], rec["accused"], rec["original"], rec["suspect"]) == (
        "match",
        ["Two"],
        "as in manifest",
        str(lk),
    )
    assert {k: r[k] for k in rec} == rec, "--json carries the check record"


@pytest.mark.slow
def test_a_recut_still_reads_its_later_pieces_when_one_maps_past_the_original(job, tmp_path, monkeypatch):
    """A re-cut: the second half first. Reading the original from where the first piece starts
    comes back empty here (as a seek near the end of a file can); the second piece, from the
    original's start, is still read and names the copy."""
    import sela_mark.detect as dt

    d, man = job
    copy, lk = d / "out" / "rt_r002_Two.mp4", tmp_path / "recut.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(copy),
            "-filter_complex",
            "[0:v]trim=20:40,setpts=PTS-STARTPTS[a];[0:v]trim=0:20,setpts=PTS-STARTPTS[b];"
            "[a][b]concat=n=2:v=1[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-b:v",
            "600k",
            str(lk),
        ],
        check=True,
    )
    real = dt.read_luma

    def read_luma(path, chain, size, start=None, threads=None):
        if Path(path) == d / "src.mp4" and start and start > 19:
            return (f for f in ())
        return real(path, chain, size, start=start, threads=threads)

    monkeypatch.setattr(dt, "read_luma", read_luma)
    res = detect(man, lk, log=lambda *_: None)
    assert res.verdict == "match" and res.accused == ["Two"], (res.verdict, res.usable_bits)


@pytest.mark.slow
def test_exact_copy_shortcut(job):
    d, man = job
    res = detect(man, d / "out" / "rt_r003_Three.mp4", log=lambda *_: None)
    assert res.verdict == "exact copy" and res.accused == ["Three"]


@pytest.mark.slow
def test_unmarked_names_nobody(job):
    d, man = job
    plain = d / "plain.mp4"
    leak(d / "src.mp4", plain, ["-vf", "scale=480:-2", "-b:v", "300k"])
    for f in (d / "src.mp4", plain):
        res = detect(man, f, log=lambda *_: None)
        assert res.accused == []
        # The original against itself has no noise at all: either honest answer is fine.
        assert res.verdict == "mark not found" or (
            f.name == "src.mp4" and res.verdict == "not enough evidence"
        )


@pytest.mark.slow
def test_copy_from_another_job_names_nobody(job, tmp_path):
    """Another job on the same source: its copy, checked against this job, clears nobody and names nobody."""
    d, man = job
    embed(
        d / "src.mp4",
        tmp_path / "out",
        ["One"],
        "other",
        Settings(),
        tmp_path / "keys",
        visible=False,
        key=OTHER_KEY,
    )
    lk = tmp_path / "leak.mp4"
    leak(tmp_path / "out" / "other_r001_One.mp4", lk, ["-vf", "scale=480:-2", "-b:v", "300k"])
    res = detect(man, lk, log=lambda *_: None)
    assert res.accused == [] and res.verdict == "mark not found"


@pytest.mark.slow
def test_too_short_is_not_enough_evidence(job):
    d, man = job
    lk = d / "short.mp4"
    leak(d / "out" / "rt_r001_One.mp4", lk, ["-ss", "10", "-t", "3", "-vf", "scale=320:-2", "-b:v", "120k"])
    res = detect(man, lk, log=lambda *_: None)
    assert res.accused == [] and res.verdict == "not enough evidence", (res.verdict, res.accused)


@pytest.mark.slow
def test_wrong_original_is_refused(job):
    d, man = job
    other = d / "other.mp4"
    make_clip(other, seconds=5)
    with pytest.raises(OriginalDiffers):
        detect(man, d / "out" / "rt_r001_One.mp4", original=other, log=lambda *_: None)


@pytest.mark.slow
def test_refuses_overwrite_and_keys_in_out(job):
    d, _ = job
    with pytest.raises(WouldOverwrite):
        embed(d / "src.mp4", d / "out", ["One"], "rt", Settings(), d / "keys", visible=False, key=KEY)
    with pytest.raises(KeysInsideCopies):
        embed(d / "src.mp4", d / "o2", ["One"], "x", Settings(), d / "o2" / "keys", visible=False, key=KEY)


@pytest.mark.slow
def test_short_audio_keeps_every_frame(tmp_path):
    """Audio that ends early must not cut the picture; audio is kept."""
    raw = tmp_path / "raw.mp4"
    make_clip(raw, seconds=6)
    src = tmp_path / "av.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(raw),
            "-f",
            "lavfi",
            "-i",
            "sine=d=5.8",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            str(src),
        ],
        check=True,
    )
    from sela_mark.video import frame_count, probe

    embed(src, tmp_path / "out", ["A"], "av", Settings(), tmp_path / "keys", visible=False, key=KEY)
    out = tmp_path / "out" / "av_r001_A.mp4"
    assert frame_count(out) == frame_count(src) and probe(out).has_audio


def test_names_never_collide():
    files = [f for _, f in output_names("j", ["محمد", "أحمد", "Ali", "ali"])]
    assert len({f.lower() for f in files}) == 4


@pytest.mark.slow
def test_odd_size_rotated_dark_source(tmp_path):
    """A portrait phone clip (rotation flag), odd size, dark: marked and found again."""
    raw = tmp_path / "raw.mp4"
    make_clip(raw, seconds=30, extra=",scale=641:361,eq=brightness=-0.22", pix="yuv444p")
    src = tmp_path / "rot.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-display_rotation", "90", "-i", str(raw), "-c", "copy", str(src)],
        check=True,
    )
    man = embed(
        src, tmp_path / "out", ["A", "B"], "rot", Settings(), tmp_path / "keys", visible=False, key=KEY
    )
    m = json.loads(man.read_text(encoding="utf-8"))
    assert (m["width"], m["height"]) == (360, 640)  # displayed portrait, even size
    lk = tmp_path / "leak.mp4"
    leak(tmp_path / "out" / "rot_r002_B.mp4", lk, ["-vf", "scale=-2:480", "-b:v", "400k"])
    res = detect(man, lk, log=lambda *_: None)
    assert res.accused == ["B"]


# ---- regressions found in review ----


@pytest.mark.slow
def test_identical_copies_are_refused(tmp_path):
    src = tmp_path / "black.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x240:r=24:d=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    with pytest.raises(Unmarkable):
        embed(src, tmp_path / "out", ["A", "B"], "blk", Settings(), tmp_path / "keys", visible=False, key=KEY)
    assert not list((tmp_path / "out").iterdir()) and not (tmp_path / "keys" / "blk.manifest.json").exists()


@pytest.mark.slow
def test_one_run_per_job(tmp_path):
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys" / "j.lock").write_text("")
    with pytest.raises(JobLocked):
        embed(
            tmp_path / "none.mp4", tmp_path / "out", ["A"], "j", Settings(), tmp_path / "keys", visible=False
        )


@pytest.mark.slow
def test_still_picture_is_found(tmp_path):
    """No motion to line up on: a textured still with visible names, re-encoded."""
    still = tmp_path / "still.png"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360,noise=alls=12",
            "-frames:v",
            "1",
            "-update",
            "1",
            str(still),
        ],
        check=True,
    )
    src = tmp_path / "s.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-loop",
            "1",
            "-i",
            str(still),
            "-t",
            "24",
            "-r",
            "24",
            "-c:v",
            "libx264",
            "-crf",
            "12",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    man = embed(src, tmp_path / "out", ["A", "B"], "st", Settings(), tmp_path / "keys", key=KEY)
    lk = tmp_path / "leak.mp4"
    leak(tmp_path / "out" / "st_r002_B.mp4", lk, ["-b:v", "600k"])
    assert detect(man, lk, log=lambda *_: None).accused == ["B"]


@pytest.mark.slow
def test_display_shape_and_sync_kept(tmp_path):
    from sela_mark.video import probe

    raw = tmp_path / "raw.mp4"
    make_clip(raw, size="720x576", seconds=4)
    src = tmp_path / "pal.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-itsoffset",
            "0.5",
            "-i",
            str(raw),
            "-f",
            "lavfi",
            "-i",
            "sine=d=5",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-vf",
            "setsar=64/45",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(src),
        ],
        check=True,
    )
    i_src = probe(src)
    embed(src, tmp_path / "out", ["A"], "pal", Settings(), tmp_path / "keys", visible=False, key=KEY)
    i_out = probe(tmp_path / "out" / "pal_r001_A.mp4")
    assert i_out.sar == i_src.sar == Fraction(64, 45)
    assert abs(i_out.av_delay - i_src.av_delay) < 0.05 and i_src.av_delay > 0.4


@pytest.mark.slow
def test_long_name_fits_on_screen(tmp_path):
    from sela_mark.embed import render_visible
    import numpy as np
    from PIL import Image

    for size in ((1920, 1080), (1080, 1920), (426, 240)):
        boxes = render_visible("Abdulrahman Mohammed Alexample", size, Settings(), tmp_path / "o.png")
        left, right = sorted(boxes, key=lambda b: b[0])[:2]
        assert left[0] >= 0 and right[2] <= 1 and left[2] < right[0]  # inside, and not overlapping
        ink = np.asarray(Image.open(tmp_path / "o.png"))[..., 3] > 0
        assert not ink[:, 0].any() and not ink[:, -1].any()  # nothing touches the edges
    with pytest.raises(TextDoesNotFit):
        render_visible("A" * 200, (426, 240), Settings(), tmp_path / "o.png")


@pytest.mark.slow
def test_names_blacked_out(tmp_path):
    """The leaker covers the visible names with black boxes and re-encodes."""
    src = tmp_path / "src.mp4"
    make_clip(src, seconds=30)
    man = embed(
        src,
        tmp_path / "out",
        ["Alpha Person", "Bravo Person"],
        "bx",
        Settings(header="Private copy", footer="Private copy for {name}"),
        tmp_path / "keys",
        key=KEY,
    )
    m = json.loads(man.read_text(encoding="utf-8"))
    boxes = ",".join(
        f"drawbox=x=iw*{x0}:y=ih*{y0}:w=iw*{x1 - x0}:h=ih*{y1 - y0}:color=black:t=fill"
        for x0, y0, x1, y1 in m["exclude"]
    )
    lk = tmp_path / "leak.mp4"
    leak(tmp_path / "out" / "bx_r001_AlphaPerson.mp4", lk, ["-vf", boxes, "-crf", "23"])
    res = detect(man, lk, log=lambda *_: None)
    assert res.accused == ["Alpha Person"]


# ---- more regressions found in review ----


@pytest.mark.slow
def test_unmarkable_source_is_refused_even_with_names(tmp_path):
    """Black picture with visible names: the copies differ only by name, so no hidden mark.
    Nothing may be published."""
    src = tmp_path / "black.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=640x360:r=24:d=12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    with pytest.raises(Unmarkable, match="no room for the hidden mark"):
        embed(src, tmp_path / "out", ["A", "B"], "blk", Settings(), tmp_path / "keys", key=KEY)
    assert not list((tmp_path / "out").glob("*.mp4")) and not list((tmp_path / "out").glob("*.partial"))
    assert not (tmp_path / "keys" / "blk.manifest.json").exists()


@pytest.mark.slow
def test_audio_after_picture_keeps_sync(tmp_path):
    from sela_mark.video import probe

    raw = tmp_path / "raw.mp4"
    make_clip(raw, seconds=4)
    src = tmp_path / "late.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(raw),
            "-itsoffset",
            "0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=d=3",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            str(src),
        ],
        check=True,
    )
    i_src = probe(src)
    assert i_src.av_delay < -0.4
    embed(src, tmp_path / "out", ["A"], "late", Settings(), tmp_path / "keys", visible=False, key=KEY)
    i_out = probe(tmp_path / "out" / "late_r001_A.mp4")
    assert abs(i_out.av_delay - i_src.av_delay) < 1 / 24


@pytest.mark.slow
def test_same_job_other_keys_folder_is_refused(tmp_path):
    """A second run of the job into the same output folder, with another keys folder, stops."""
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / ".j.lock").write_text("")
    with pytest.raises(JobLocked):
        embed(tmp_path / "none.mp4", tmp_path / "out", ["A"], "j", Settings(), tmp_path / "k2", visible=False)
    assert not (tmp_path / "k2" / "j.lock").exists()  # its own lock is released


@pytest.mark.slow
def test_failed_publish_leaves_nothing(tmp_path, monkeypatch):
    """If publishing a copy fails part way, no copy and no manifest are left behind. (The second
    copy's publish fails: the manifest and the first copy are out by then.)"""
    from sela_mark import embed as em

    src = tmp_path / "src.mp4"
    make_clip(src, seconds=10)
    real = em.publish
    calls = []

    def flaky(a, b, *claim):  # publish(part, final, run id)
        if str(a).endswith(".partial"):
            calls.append(a)
            if len(calls) == 2:
                raise OSError("disk full")
        return real(a, b, *claim)

    monkeypatch.setattr(em, "publish", flaky)
    with pytest.raises(OSError):
        embed(src, tmp_path / "out", ["A", "B"], "pub", Settings(), tmp_path / "keys", visible=False, key=KEY)
    monkeypatch.undo()
    assert not [f for f in (tmp_path / "out").iterdir() if not f.name.startswith(".")]
    assert not (tmp_path / "keys" / "pub.manifest.json").exists()


@pytest.mark.slow
def test_trimmed_still_excerpt_is_found(tmp_path):
    """A 20 s excerpt of a 30 s still, starting 4 s in: placed by its pattern, then named."""
    still = tmp_path / "still.png"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360,noise=alls=12",
            "-frames:v",
            "1",
            "-update",
            "1",
            str(still),
        ],
        check=True,
    )
    src = tmp_path / "s.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-loop",
            "1",
            "-i",
            str(still),
            "-t",
            "30",
            "-r",
            "24",
            "-c:v",
            "libx264",
            "-crf",
            "12",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    man = embed(src, tmp_path / "out", ["A", "B"], "st", Settings(), tmp_path / "keys", key=KEY)
    lk = tmp_path / "leak.mp4"
    leak(tmp_path / "out" / "st_r002_B.mp4", lk, ["-ss", "4", "-t", "20", "-b:v", "600k"])
    res = detect(man, lk, log=lambda *_: None)
    assert res.accused == ["B"] and res.verdict == "match"
    plain = tmp_path / "plain.mp4"  # the same excerpt, never marked
    leak(src, plain, ["-ss", "4", "-t", "20", "-b:v", "600k"])
    res = detect(man, plain, log=lambda *_: None)
    assert res.accused == [] and res.verdict in ("mark not found", "not enough evidence")
