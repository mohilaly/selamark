"""The engine surface the desktop app drives: ffmpeg lookup, encoders, frames, name cards,
progress and cancel."""

import json
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from sela_mark import pattern as pt
from sela_mark.card import REGULAR
from sela_mark.detect import detect, mark_given, mark_residual, recipient_code
from sela_mark.embed import Manifest, Settings, embed, preview_card, render_visible
from sela_mark.errors import NoFfmpeg, NotAVideo
from sela_mark.progress import Cancelled
from sela_mark.video import (
    ENCODERS,
    available_encoders,
    ffmpeg_paths,
    grab_frame,
    probe,
    read_yuv,
    source_chain,
)

AR, LAT = "سارة المثال", "Sarah Al-Example"
CARD = Settings(
    header="نسخة خاصة لعناية الفنان", footer="نسخة خاصة لعناية الفنان {name} · يمنع النشر أو التداول"
)


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """10 s of moving, textured picture with sound, odd-sized so the source chain crops it."""
    path = tmp_path_factory.mktemp("api") / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=641x361:r=24:d=10",
            "-f",
            "lavfi",
            "-i",
            "sine=d=10",
            "-vf",
            "noise=alls=6:allf=t",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv444p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture
def fresh_lookup():
    ffmpeg_paths.cache_clear()
    yield
    ffmpeg_paths.cache_clear()


def _fake_ffmpeg(folder):
    folder.mkdir(parents=True, exist_ok=True)
    ext = ".exe" if sys.platform == "win32" else ""
    for tool in ("ffmpeg", "ffprobe"):
        (folder / f"{tool}{ext}").write_bytes(b"")
    return str(folder / f"ffmpeg{ext}"), str(folder / f"ffprobe{ext}")


def test_ffmpeg_dir_from_environment_wins(tmp_path, monkeypatch, fresh_lookup):
    want = _fake_ffmpeg(tmp_path / "ff")
    monkeypatch.setenv("SELAMARK_FFMPEG_DIR", str(tmp_path / "ff"))
    assert ffmpeg_paths() == want


def test_ffmpeg_dir_from_environment_must_hold_ffmpeg(tmp_path, monkeypatch, fresh_lookup):
    monkeypatch.setenv("SELAMARK_FFMPEG_DIR", str(tmp_path))
    with pytest.raises(NoFfmpeg, match="SELAMARK_FFMPEG_DIR"):
        ffmpeg_paths()


def test_frozen_app_uses_its_own_ffmpeg(tmp_path, monkeypatch, fresh_lookup):
    want = _fake_ffmpeg(tmp_path / "app" / "_internal")
    monkeypatch.delenv("SELAMARK_FFMPEG_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "app" / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "selamark.exe"))
    assert ffmpeg_paths() == want


@pytest.mark.slow
def test_available_encoders_include_x264():
    found = available_encoders()
    assert "x264" in found and set(found) <= set(ENCODERS)


@pytest.mark.slow
def test_grab_frame_is_the_frame_embed_reads(clip):
    info = probe(clip)
    size = (320, 180)
    rgb = grab_frame(clip, 2.0, size)
    assert rgb.shape == (180, 320, 3) and rgb.dtype == np.uint8
    luma = 16 + (65.481 * rgb[..., 0] + 128.553 * rgb[..., 1] + 24.966 * rgb[..., 2]) / 255
    frames = [y.astype(np.float32) for y, _, _ in read_yuv(clip, source_chain(info), size)]
    err = [float(np.abs(luma - f).mean()) for f in frames]
    assert int(np.argmin(err)) == 48 and err[48] < 3  # 2.0 s at 24 fps


@pytest.mark.slow
def test_grab_frame_given_the_probe_reads_the_same_frame_without_probing(clip, monkeypatch):
    from sela_mark import video

    info = probe(clip)
    want = grab_frame(clip, 2.0, (320, 180))

    def no_probe(*a, **kw):
        raise AssertionError("probed again")

    monkeypatch.setattr(video, "probe", no_probe)
    assert np.array_equal(grab_frame(clip, 2.0, (320, 180), info=info), want)


@pytest.mark.slow
def test_probe_names_a_file_that_is_not_a_video(tmp_path):
    text, sound = tmp_path / "notes.mp4", tmp_path / "sound.m4a"
    text.write_text("not a video", encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", str(sound)], check=True)
    for path in (text, sound):
        with pytest.raises(NotAVideo) as got:
            probe(path)
        assert got.value.path == path


@pytest.mark.slow
def test_grab_frame_past_the_end_is_refused(clip):
    with pytest.raises(ValueError, match="no frame"):
        grab_frame(clip, 60.0, (320, 180))


# ---- name card ----


def _ink(im: Image.Image) -> np.ndarray:
    return np.asarray(im)[..., 3] > 0


def test_arabic_and_latin_names_render():
    for name in (AR, LAT):
        ink = _ink(preview_card(name, (1280, 720), CARD))
        name_band = ink[330:420]
        assert name_band[:, :427].any() and name_band[:, 853:].any()  # the name in each side third
        assert ink[270:330].any() and ink[620:690].any()  # header above it, footer below
        assert not ink[:, 0].any() and not ink[:, -1].any()


def test_arabic_letters_are_joined():
    """Shaped Arabic joins its letters; with joining blocked (zero-width non-joiners) the same
    letters take their fuller stand-alone forms. Unshaped text would draw both the same."""

    def ink(text):
        return _ink(preview_card(text, (1280, 720), Settings())).sum()

    assert ink("محمد") < 0.9 * ink("‌".join("محمد"))


def test_font_settings_choose_the_face(tmp_path):
    bold = np.asarray(preview_card(LAT, (1280, 720), Settings()))[..., 3].sum()
    medium = np.asarray(preview_card(LAT, (1280, 720), Settings(font_bold=str(REGULAR))))[..., 3].sum()
    assert medium < 0.95 * bold
    with pytest.raises(ValueError, match="cannot load the font"):
        preview_card(LAT, (1280, 720), Settings(font_bold=str(tmp_path / "missing.ttf")))


def _footer(footer: str, name: str) -> np.ndarray:
    """The footer's ink, cropped to its letters and softened by a 3 px blur, since each line is
    centred at its own sub-pixel offset."""
    band = np.asarray(preview_card(name, (1280, 720), Settings(footer=footer)))[600:700, :, 3].astype(
        np.float32
    )
    cols = np.flatnonzero(band.max(0) > 0)
    band = np.pad(band[:, cols[0] : cols[-1] + 1], 1)
    return sum(np.roll(band, (dy, dx), (0, 1)) for dy in (-1, 0, 1) for dx in (-1, 0, 1))


def _starts_with(line: np.ndarray, part: np.ndarray, at_right: bool = False) -> float:
    piece = line[:, -part.shape[1] :] if at_right else line[:, : part.shape[1]]
    return float(np.corrcoef(piece.ravel(), part.ravel())[0, 1])


def test_a_latin_line_keeps_its_full_stop_at_the_end():
    assert _starts_with(_footer("{name}", "Name One Jr."), _footer("Name One", "x")) > 0.85


@pytest.mark.parametrize("name", [LAT, AR, "Name One Jr."])
def test_latin_footer_reads_left_to_right(name):
    line = _footer("Copy issued to {name}. Do not share.", name)
    assert _starts_with(line, _footer("Copy issued to", name)) > 0.85
    assert _starts_with(line, _footer("Do not share.", name), at_right=True) > 0.85


@pytest.mark.parametrize("name", [LAT, AR, "Name One Jr."])
def test_arabic_footer_reads_right_to_left_around_any_name(name):
    line = _footer("نسخة خاصة لعناية الفنان {name} · يمنع النشر", name)
    assert _starts_with(line, _footer("نسخة خاصة لعناية الفنان", name), at_right=True) > 0.85
    assert _starts_with(line, _footer("يمنع النشر", name)) > 0.85
    end = _footer("نسخة خاصة لعناية {name}", name)
    assert _starts_with(end, _footer("{name}", name)) > 0.85, "the name keeps its own order at the line's end"


BRACES = ["Copy for {Name}", "© {2026} SELA", "Copy for {name", "{} {0} {{name}}", "Copy for {name} }"]


@pytest.mark.parametrize("footer", BRACES)
def test_a_footer_with_other_braces_still_draws(footer):
    """Only "{name}" is replaced; any other brace, half-typed or not, is drawn as typed."""
    assert _ink(preview_card(LAT, (1280, 720), Settings(footer=footer)))[600:700].any()


def test_only_name_in_braces_is_replaced():
    line, typed = _footer("Copy {name} {2026}", "Name One"), _footer("Copy Name One {2026}", "x")
    assert line.shape == typed.shape and float(np.corrcoef(line.ravel(), typed.ravel())[0, 1]) > 0.97


def test_preview_card_is_the_card_embed_draws(tmp_path):
    png = tmp_path / "card.png"
    render_visible(AR, (854, 480), CARD, png)
    assert np.array_equal(np.asarray(Image.open(png)), np.asarray(preview_card(AR, (854, 480), CARD)))


@pytest.mark.slow
def test_unknown_encoder_is_refused(tmp_path, clip):
    with pytest.raises(ValueError, match="encoder"):
        embed(clip, tmp_path / "out", ["A"], "enc", Settings(encoder="h265"), tmp_path / "keys")
    assert not (tmp_path / "keys").exists()


# ---- a marked job, with progress recorded ----


@pytest.fixture(scope="module")
def marked(clip, tmp_path_factory):
    """Two copies with visible cards, made in two batches, with every progress report and every
    process the engine started recorded."""
    d = tmp_path_factory.mktemp("marked")
    reports, spawned = [], []

    class Spy(subprocess.Popen):
        def __init__(self, *a, **kw):
            spawned.append(kw)
            super().__init__(*a, **kw)

    mp = pytest.MonkeyPatch()
    mp.setattr(subprocess, "Popen", Spy)
    try:
        s = Settings(header=CARD.header, footer=CARD.footer, parallel=1)
        man = embed(
            clip, d / "out", [AR, LAT], "mk", s, d / "keys", progress=reports.append, key=bytes(range(32))
        )  # a fixed key: a 10 s clip with a random one is sometimes too weak to name
    finally:
        mp.undo()
    return dict(out=d / "out", manifest=man, reports=reports, spawned=spawned, settings=s)


@pytest.fixture(scope="module")
def leak(marked):
    """The Arabic-named copy, scaled down and re-compressed."""
    path = marked["out"].parent / "leak.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(next(marked["out"].glob("mk_r001_*.mp4"))),
            "-vf",
            "scale=480:-2",
            "-b:v",
            "500k",
            "-an",
            str(path),
        ],
        check=True,
    )
    return path


def _check_progress(reports, stages):
    done = [r.done for r in reports]
    assert all(0 <= x <= 1 for x in done) and done == sorted(done) and done[-1] == 1.0
    seen = list(dict.fromkeys(r.stage for r in reports))
    assert seen == [st for st in stages if st in seen] and seen[0] == stages[0]


@pytest.mark.slow
def test_embed_progress_is_smooth_and_reaches_the_end(marked):
    reports = marked["reports"]
    _check_progress(
        reports, ["prepare", "encode", "verify", "publish", "reference"]
    )  # the reference: after the copies
    encode = [r for r in reports if r.stage == "encode"]
    assert len({round(r.done, 3) for r in encode}) >= 20  # a smooth bar
    assert len(encode) < 0.6 * 2 * 240  # not one report per frame


@pytest.mark.slow
def test_encode_reports_name_the_batch_being_encoded(marked):
    encode = [r for r in marked["reports"] if r.stage == "encode"]
    assert all(r.batch is not None for r in encode)
    assert list(dict.fromkeys((r.batch.first, r.batch.stop) for r in encode)) == [(0, 1), (1, 2)]
    for first in (0, 1):
        done = [r.batch.done for r in encode if r.batch.first == first]
        assert done == sorted(done) and done[-1] > 0.9 and 0 <= done[0] < 0.1
    assert all(r.batch is None for r in marked["reports"] if r.stage != "encode")


@pytest.mark.slow
def test_every_engine_process_runs_without_a_window(marked):
    assert len(marked["spawned"]) >= 5  # probe, decoders, encoders, frame counts
    for kw in marked["spawned"]:
        if sys.platform == "win32":
            assert kw.get("creationflags", 0) & subprocess.CREATE_NO_WINDOW
        else:
            assert kw.get("process_group") == 0


@pytest.mark.slow
def test_copy_carries_the_previewed_card(marked, clip):
    """What the copy changed against the source is the previewed card laid over it (up to
    compression), and not another recipient's card."""
    size = (640, 360)
    src = grab_frame(clip, 5.0, size).astype(np.float32)
    changed = grab_frame(marked["out"] / "mk_r002_SarahAlExample.mp4", 5.0, size) - src

    def card_change(name):
        card = np.asarray(preview_card(name, size, marked["settings"])).astype(np.float32)
        a = card[..., 3:] / 255
        return a * (card[..., :3] - src), a[..., 0] > 0

    mine, here = card_change(LAT)
    other, there = card_change(AR)
    both = here | there
    fit = [np.corrcoef(changed[both].ravel(), c[both].ravel())[0, 1] for c in (mine, other)]
    assert fit[0] > 0.9 and fit[1] < 0.7, fit


@pytest.mark.slow
def test_detect_progress_and_verdict(marked, leak):
    reports = []
    res = detect(marked["manifest"], leak, log=lambda *_: None, progress=reports.append)
    assert res.accused == [AR] and res.verdict == "match"
    _check_progress(reports, ["hash", "align", "read", "score"])
    reports.clear()
    exact = detect(
        marked["manifest"],
        next(marked["out"].glob("mk_r001_*.mp4")),
        log=lambda *_: None,
        progress=reports.append,
    )
    assert exact.verdict == "exact copy" and reports[-1].done == 1.0


@pytest.mark.slow
def test_detect_returns_the_evidence_a_viewer_draws(marked, leak):
    """What lined up with what, how strongly each second of the suspect agrees with each recipient,
    and a few frames that carried the mark: plain data, so it crosses to the app as it is."""
    res = detect(marked["manifest"], leak, log=lambda *_: None)
    json.dumps(asdict(res))
    m = Manifest.load(marked["manifest"])
    ev = res.evidence
    n_segs = -(-m.n_frames // m.seg_frames)
    assert (ev.fps, ev.seg_frames, ev.n_frames, ev.exact) == (m.fps, m.seg_frames, m.n_frames, False)
    assert len(ev.covered) == len(ev.read) == len(ev.energy) == n_segs
    assert sum(ev.covered) == res.mapped_frames and all(r <= c for r, c in zip(ev.read, ev.covered))

    # the leak is the whole copy scaled down: suspect frame j shows original frame j
    sus, orig = np.array(ev.time_map).T
    assert sus[0] == 0 and np.all(np.diff(sus) == 24) and sus[-1] >= ev.suspect_frames - 24
    assert np.all(np.abs(orig - sus) <= 1)

    # per second, each recipient's share of their score; the named one agrees almost everywhere
    for row in res.rows:
        track = np.array(ev.agreement[row["id"]])
        assert track.sum() == pytest.approx(row["score"], abs=1e-3)
        assert track.sum() / np.sqrt(sum(ev.energy)) == pytest.approx(row["z"], abs=1e-3)
    named = np.array(ev.agreement[res.rows[0]["id"]])
    assert res.rows[0]["accused"] and (named[np.array(ev.read) > 0] > 0).mean() > 0.8

    assert 1 <= len(ev.samples) <= 6
    for s, o in ev.samples:
        assert 0 <= s < ev.suspect_frames and abs(o - s) <= 1 and ev.read[o // ev.seg_frames] > 0


@pytest.mark.slow
def test_an_exact_copy_is_covered_frame_for_frame(marked):
    res = detect(marked["manifest"], next(marked["out"].glob("mk_r002_*.mp4")), log=lambda *_: None)
    json.dumps(asdict(res))
    m = Manifest.load(marked["manifest"])
    ev = res.evidence
    assert ev.exact and ev.suspect_frames == ev.n_frames == m.n_frames and ev.agreement == {}
    assert sum(ev.covered) == m.n_frames and len(ev.covered) == -(-m.n_frames // m.seg_frames)
    assert set(ev.covered[:-1]) == {m.seg_frames}
    assert all(s == o for s, o in ev.time_map) and ev.time_map[0] == [0, 0]
    assert 1 <= len(ev.samples) <= 6 and all(s == o and 0 <= o < m.n_frames for s, o in ev.samples)


@pytest.mark.slow
def test_mark_residual_shows_the_hidden_mark(marked, clip, tmp_path):
    """The difference detect reads at one moment: clear in a marked copy, next to nothing in the
    same picture re-encoded without a mark."""
    plain = tmp_path / "plain.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-c:v", "libx264", "-crf", "17", "-an", str(plain)],
        check=True,
    )
    m = Manifest.load(marked["manifest"])

    def rms(path):
        r = mark_residual(marked["manifest"], path, None, 100, 100)
        assert r.shape == pt.grid_size(m.width, m.height)[::-1]
        return float(np.sqrt(np.mean(r**2)))

    copy = rms(next(marked["out"].glob("mk_r002_*.mp4")))
    assert copy > 3 * rms(plain) and rms(clip) < 1e-3  # the test clip is noisy: its re-encode is too


@pytest.mark.slow
def test_mark_given_is_the_mark_the_copy_holds(marked):
    """What the key gave one recipient's copy at one moment, made from the key and the original
    alone, is what `mark_residual` finds in that copy there, and not what it finds in the other
    recipient's copy where their codes differ."""
    m = Manifest.load(marked["manifest"])
    a, b = (r.id for r in m.recipients)
    codes = {rid: recipient_code(marked["manifest"], rid) for rid in (a, b)}
    n_segs = -(-m.n_frames // m.seg_frames)
    assert codes[a].shape == (n_segs, 4) and set(np.unique(codes[a])) <= {-1, 1}
    seg = next(
        k
        for k in range(1, n_segs - 1)
        if np.all(codes[a][k] == -codes[b][k]) or np.sum(codes[a][k] != codes[b][k]) >= 3
    )  # a second their copies were painted (nearly) opposite
    frame = seg * m.seg_frames + m.seg_frames // 2

    def alike(x, y):
        return float(np.sum(x * y) / (np.linalg.norm(x) * np.linalg.norm(y)))

    given = {rid: mark_given(marked["manifest"], None, frame, rid) for rid in (a, b)}
    found = {
        rid: mark_residual(marked["manifest"], marked["out"] / r.file, None, frame, frame)
        for rid, r in zip((a, b), m.recipients)
    }
    for rid in (a, b):
        assert given[rid].shape == found[rid].shape == pt.grid_size(m.width, m.height)[::-1]
        assert 0.3 < float(np.sqrt(np.mean(given[rid] ** 2))) < 3, "in grey levels, about the strength set"
    assert alike(given[a], found[a]) > 0.5 and alike(given[b], found[b]) > 0.5
    assert alike(given[a], found[b]) < 0 and alike(given[b], found[a]) < 0
    edge = mark_given(marked["manifest"], None, seg * m.seg_frames, a)
    assert np.abs(edge).max() < 0.5 * np.abs(given[a]).max(), (
        "it fades in at the start of each segment, as painted"
    )
    assert mark_given(marked["manifest"], None, frame, "r999") is None
    assert mark_given(marked["manifest"], None, m.n_frames + 5 * m.seg_frames, a) is None
    assert recipient_code(marked["manifest"], "r999") is None


@pytest.mark.slow
def test_the_evidence_keeps_each_bit_as_it_was_read(marked, leak):
    """Per segment and tile, between -1 and 1: held against `recipient_code`, it is the share of
    bits that agree which each row reports. An exact copy is not read, so it has none."""
    res = detect(marked["manifest"], leak, log=lambda *_: None)
    m = Manifest.load(marked["manifest"])
    soft = np.array(res.evidence.soft)
    assert soft.shape == (-(-m.n_frames // m.seg_frames), 4) and np.abs(soft).max() <= 1
    read = soft != 0
    assert read.sum() == res.usable_bits
    for row in res.rows:
        code = recipient_code(marked["manifest"], row["id"])
        assert (np.sign(soft[read]) == code[read]).mean() == pytest.approx(row["bit_agreement"], abs=1e-9)
    assert res.rows[0]["bit_agreement"] > 0.8
    exact = detect(marked["manifest"], next(marked["out"].glob("mk_r002_*.mp4")), log=lambda *_: None)
    assert exact.evidence.soft == []


@pytest.mark.slow
def test_the_command_line_json_is_unchanged(marked, leak, tmp_path):
    from sela_mark.cli import main

    assert main(["detect", str(marked["manifest"]), str(leak), "--json", str(tmp_path / "r.json")]) == 0
    got = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert "evidence" not in got and got["verdict"] == "match"


# ---- the rest of the engine contract: exact_result, activity_track, Memo ----


@pytest.mark.slow
def test_exact_result_is_detects_answer_for_an_issued_file(marked):
    from sela_mark.detect import exact_result

    m = Manifest.load(marked["manifest"])
    r = m.recipients[1]
    res = exact_result(m, r, epsilon=1e-5, tests=3)
    assert (res.verdict, res.accused, res.epsilon, res.tests, res.usable_bits, res.total_bits) == (
        "exact copy",
        [r.name],
        1e-5,
        3,
        0,
        m.n_bits,
    )
    assert res.rows == [dict(id=r.id, name=r.name, exact=True)]
    assert res.evidence.exact and res.evidence.n_frames == res.evidence.suspect_frames == m.n_frames
    json.dumps(asdict(res))
    assert asdict(detect(marked["manifest"], marked["out"] / r.file, log=lambda *_: None)) == asdict(
        exact_result(m, r)
    )


@pytest.mark.slow
def test_activity_track_has_a_column_per_frame_and_reads_any_stretch(clip):
    from sela_mark.detect import activity_track

    info = probe(clip)
    chain = source_chain(info)
    ticks = []
    whole = activity_track(clip, chain, ticks.append)
    assert whole.shape == (2, 240) and len(ticks) == 240 and whole[:, 0].tolist() == [0.0, 0.0]
    assert np.array_equal(activity_track(clip, chain, lambda n: None, frames=48), whole[:, :48])
    later = activity_track(clip, chain, lambda n: None, start=5.0, frames=48)
    assert later.shape == (2, 48) and np.array_equal(later[:, 1:], whole[:, 121:168])  # 5 s is frame 120
    assert np.array_equal(activity_track(clip, chain, lambda n: None, threads=1), whole), "a capped decoder"


@pytest.mark.slow
def test_detect_takes_hashes_and_tracks_from_its_memo(marked, leak):
    from sela_mark.detect import Plain
    from sela_mark.errors import OriginalDiffers

    asked = []

    class Kept(Plain):
        def sha256(self, path, tick):
            asked.append(("sha256", Path(path).name))
            return super().sha256(path, tick)

        def track(self, path, chain, tick):
            asked.append(("track", Path(path).name))
            return super().track(path, chain, tick)

    plain = detect(marked["manifest"], leak, log=lambda *_: None)
    kept = detect(marked["manifest"], leak, log=lambda *_: None, memo=Kept())
    assert asdict(kept) == asdict(plain)
    assert sorted(asked) == [
        ("sha256", "clip.mp4"),
        ("sha256", "leak.mp4"),
        ("track", "clip.mp4"),
        ("track", "leak.mp4"),
    ]

    class Wrong(Plain):
        def sha256(self, path, tick):
            return "0" * 64

    with pytest.raises(OriginalDiffers):
        detect(marked["manifest"], leak, log=lambda *_: None, memo=Wrong())


# ---- cancel ----


class CancelAt:
    """A progress listener and cancel token in one: cancels at the second report of `stage`."""

    def __init__(self, stage):
        self.stage, self.seen = stage, 0

    def __call__(self, p):
        self.seen += p.stage == self.stage

    def is_set(self):
        return self.seen >= 2


@pytest.mark.slow
@pytest.mark.parametrize("stage", ["prepare", "encode", "verify"])
def test_cancelled_embed_leaves_nothing_behind(clip, tmp_path, monkeypatch, stage):
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    stop = CancelAt(stage)
    with pytest.raises(Cancelled):
        embed(
            clip,
            tmp_path / "out",
            ["One", "Two", "Three"],
            "cx",
            Settings(parallel=2),
            tmp_path / "keys",
            progress=stop,
            cancel=stop,
        )
    for folder in ("out", "keys", "temp"):
        assert list((tmp_path / folder).iterdir()) == [], folder
    embed(clip, tmp_path / "out", ["One"], "cx", Settings(), tmp_path / "keys", visible=False)  # no lock left


@pytest.mark.slow
def test_a_source_replaced_while_its_copies_are_made_publishes_nothing(clip, tmp_path):
    """The manifest names the file the copies were made from: replaced before they are
    published, the job stops, says why, and leaves no copy and no key."""
    import os
    import shutil

    from sela_mark.errors import SourceChanged

    src = tmp_path / "src.mp4"
    shutil.copy(clip, src)
    swapped = []

    def hear(p):
        if p.stage == "verify" and not swapped:
            (tmp_path / "other.mp4").write_bytes(b"another film")
            os.replace(tmp_path / "other.mp4", src)
            swapped.append(p)

    with pytest.raises(SourceChanged, match="changed while"):
        embed(
            src,
            tmp_path / "out",
            ["One"],
            "sw",
            Settings(),
            tmp_path / "keys",
            visible=False,
            progress=hear,
            key=bytes(32),
        )
    assert swapped and list((tmp_path / "out").iterdir()) == [] and list((tmp_path / "keys").iterdir()) == []


@pytest.mark.slow
@pytest.mark.parametrize("stage", ["hash", "align", "read"])
def test_cancelled_detect_stops(marked, leak, stage):
    stop = CancelAt(stage)
    with pytest.raises(Cancelled):
        detect(marked["manifest"], leak, log=lambda *_: None, progress=stop, cancel=stop)


@pytest.fixture
def spawned_ffmpeg(monkeypatch):
    """Every ffmpeg the engine starts from here on."""
    from sela_mark import video

    started, real = [], video._popen

    def spy(cmd, **kw):
        p = real(cmd, **kw)
        started.append(p)
        return p

    monkeypatch.setattr(video, "_popen", spy)
    return started


@pytest.mark.slow
@pytest.mark.parametrize("stage", [None, "align", "read"])
def test_no_ffmpeg_is_left_running_when_detect_ends(marked, leak, spawned_ffmpeg, stage):
    """Finished or cancelled, detect stops every decoder it started, even while the caller still
    holds the cancel's traceback (and with it detect's own frame)."""
    if stage is None:
        detect(marked["manifest"], leak, log=lambda *_: None)
    else:
        stop = CancelAt(stage)
        with pytest.raises(Cancelled) as held:
            detect(marked["manifest"], leak, log=lambda *_: None, progress=stop, cancel=stop)
        assert held.tb is not None
    assert spawned_ffmpeg and [p.args for p in spawned_ffmpeg if p.poll() is None] == []


# ---- the contract itself: the app uses the engine names docs/APP-PLAN.md lists, and no others ----

ROOT = Path(__file__).parents[1]


def contract() -> tuple[dict[str, set[str]], set[str]]:
    """The Engine contract as written: the names of its import block by engine module, and the
    error classes its "Failures a user can act on" paragraph names."""
    import re

    text = (ROOT / "docs" / "APP-PLAN.md").read_text(encoding="utf-8")
    section = text[text.index("## Engine contract") : text.index("## App shape")]
    names: dict[str, set[str]] = {}
    for module, listed in re.findall(r"^from (sela_mark\.\w+) import ([^#\n]+)", section, re.M):
        names.setdefault(module, set()).update(n.strip() for n in listed.split(",") if n.strip())
    errors_said = next(p for p in section.split("\n\n") if p.startswith("Failures a user can act on"))
    return names, set(re.findall(r"`([A-Z]\w+)`", errors_said.split("each also")[0]))


def engine_names(source: str) -> set[tuple[str, str]]:
    """Every (engine module, name) a piece of app code imports, or reaches through an engine module
    under any name the code gives it (`import ... as`, `api = film`, `sela_mark.film.look`). An
    engine module the code names at all is a use of its own: (module, "").

    A name counts as every engine module it is bound to anywhere in the file, with no regard to
    scope or order: a name used for two modules, or for a module and something else, can fail
    here though the code is within the contract, and never passes when it is not."""
    import ast

    tree = ast.parse(source)
    used: set[tuple[str, str]] = set()
    modules: dict[str, set[str]] = {}  # a local name, and each engine module (or the package) it is bound to
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "sela_mark":
            for a in node.names:
                if node.module == "sela_mark" and not a.name.startswith("__"):
                    modules.setdefault(a.asname or a.name, set()).add(
                        f"sela_mark.{a.name}"
                    )  # from sela_mark import film
                    used.add((f"sela_mark.{a.name}", ""))
                else:
                    used.add((node.module, a.name))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] == "sela_mark":
                    modules.setdefault(a.asname or "sela_mark", set()).add(
                        a.name if a.asname else "sela_mark"
                    )
                    if a.name != "sela_mark":
                        used.add((a.name, ""))

    def modules_of(node) -> set[str]:
        """The engine modules an expression may be: a bound name, or `sela_mark.<module>`."""
        if isinstance(node, ast.Name):
            return modules.get(node.id, set())
        if (
            isinstance(node, ast.Attribute)
            and "sela_mark" in modules_of(node.value)
            and not node.attr.startswith("__")
        ):
            return {f"sela_mark.{node.attr}"}
        return set()

    while True:  # api = film; again = api
        before = sum(len(m) for m in modules.values())
        for node in ast.walk(tree):
            value = getattr(node, "value", None)
            if (
                isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
                and value is not None
                and modules_of(value)
            ):
                for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(t, ast.Name):
                        modules.setdefault(t.id, set()).update(modules_of(value))
        if sum(len(m) for m in modules.values()) == before:
            break
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            for base in modules_of(node.value):
                if base != "sela_mark":
                    used.add((base, node.attr))
                elif not node.attr.startswith("__"):
                    used.add((f"sela_mark.{node.attr}", ""))
                else:
                    used.add(("sela_mark", node.attr))
    return used


def app_uses() -> set[tuple[str, str, str]]:
    """Every engine name the app's modules use, each with the app file that uses it."""
    return {
        (module, name, path.name)
        for path in sorted((ROOT / "selamark_app").rglob("*.py"))
        for module, name in engine_names(path.read_text(encoding="utf-8"))
    }


def test_the_contract_check_sees_an_engine_module_under_any_name():
    """The check read only `module.name` on the name a module was imported under: a module given
    another name, or reached through the package, was used unseen."""
    cases = {
        "from sela_mark import keys\napi = keys\nagain = api\nagain.uniform(1)": {
            ("sela_mark.keys", ""),
            ("sela_mark.keys", "uniform"),
        },
        "import sela_mark.embed\nsela_mark.embed._secret()": {
            ("sela_mark.embed", ""),
            ("sela_mark.embed", "_secret"),
        },
        "import sela_mark.video as v\nw = v\nw.probe('x')": {
            ("sela_mark.video", ""),
            ("sela_mark.video", "probe"),
        },
        "import sela_mark\nprint(sela_mark.__version__)\nsela_mark.film.look()": {
            ("sela_mark", "__version__"),
            ("sela_mark.film", ""),
            ("sela_mark.film", "look"),
        },
        "from sela_mark.video import probe as p\nfrom sela_mark import __version__": {
            ("sela_mark.video", "probe"),
            ("sela_mark", "__version__"),
        },
        "from sela_mark import detect, video\napi = detect\napi.probe('x')\napi = video":  # either module, whatever the order
        {
            ("sela_mark.detect", ""),
            ("sela_mark.video", ""),
            ("sela_mark.detect", "probe"),
            ("sela_mark.video", "probe"),
        },
        "import json\nfilm = json\nfilm.loads('1')": set(),
    }
    for source, uses in cases.items():
        assert engine_names(source) == uses, source


def test_the_app_uses_only_the_engine_names_the_contract_lists():
    """The app imported a private engine helper and a dozen names the contract never listed, and
    nothing noticed. The contract's import block is now the list: a new engine name the app needs
    is added there first."""
    import importlib

    from sela_mark import errors

    names, errors_said = contract()
    named_errors = {c.__name__ for c in errors.EngineError.__subclasses__()}
    assert errors_said == named_errors, "docs/APP-PLAN.md names every engine error, and only those"
    allowed = {
        **names,
        "sela_mark.errors": names.get("sela_mark.errors", set()) | named_errors,
        "sela_mark": {"__version__", "__file__"},
    }
    outside = sorted(
        (module, name, where)
        for module, name, where in app_uses()
        if (name not in allowed.get(module, set()) if name else module not in allowed)
    )
    assert not outside, (
        f"engine names the app uses but docs/APP-PLAN.md's Engine contract does not list: {outside}"
    )
    private = sorted(
        (m, n) for m, listed in allowed.items() for n in listed if n.startswith("_") and m != "sela_mark"
    )
    assert not private, f"the contract lists private names: {private}"
    for module, listed in names.items():
        mod = importlib.import_module(module)
        missing = sorted(n for n in listed if not hasattr(mod, n))
        assert not missing, f"docs/APP-PLAN.md lists names {module} does not have: {missing}"


# ---- named refusals the engine raises itself (they were only ever built by hand in a test) ----


def test_a_job_name_with_a_space_is_refused_by_name_before_any_work(tmp_path):
    from sela_mark.embed import output_names
    from sela_mark.errors import BadJobName

    with pytest.raises(BadJobName) as e:
        output_names("my job", ["Name One"])
    assert isinstance(e.value, ValueError), "also the built-in type it was before"
    with pytest.raises(BadJobName):  # embed refuses before it reads the source or makes a folder's file
        embed(tmp_path / "none.mp4", tmp_path / "out", ["Name One"], "my job", Settings(), tmp_path / "keys")
    assert not (tmp_path / "out").exists() and not (tmp_path / "keys").exists()


def test_a_key_file_of_another_scheme_is_refused_by_name(tmp_path):
    from sela_mark.errors import OtherScheme

    key = tmp_path / "old.manifest.json"
    key.write_text(json.dumps(dict(scheme="selamark-v1", job="old", recipients=[])), encoding="utf-8")
    with pytest.raises(OtherScheme) as e:
        Manifest.load(key)
    assert e.value.scheme == "selamark-v1" and isinstance(e.value, ValueError)


def test_a_file_with_a_single_frame_is_too_short_to_line_up(monkeypatch):
    import sela_mark.detect as dt
    from sela_mark.detect import activity_track
    from sela_mark.errors import TooShort

    one = np.zeros((dt.TRACK[1], dt.TRACK[0]), np.uint8)
    monkeypatch.setattr(dt, "read_luma", lambda *a, **k: (f for f in [one]))  # a reader, as read_luma is
    with pytest.raises(TooShort) as e:
        activity_track(Path("still.mp4"), "fps=24/1", lambda n: None)
    assert e.value.path == Path("still.mp4") and isinstance(e.value, ValueError)
