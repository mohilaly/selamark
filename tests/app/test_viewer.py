"""The viewer: scrub, step, and play at the clip's own rate."""

import os
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from conftest import FFMPEG, reencode
from PySide6.QtGui import QImage

from sela_mark import video
from sela_mark.embed import Settings
from selamark_app import engine, viewer
from selamark_app.model import timecode
from selamark_app.viewer import card_for_view, card_qimage


def shown_frames(qtbot, viewer, seconds: float) -> int:
    seen, end = set(), time.monotonic() + seconds
    while time.monotonic() < end:
        qtbot.wait(3)
        if viewer.view.frame is not None:
            seen.add(viewer.view.frame.cacheKey())
    return len(seen)


def test_scrub_step_and_shuttle(qtbot, window, media):
    w = window()
    v = w.mark.viewer
    assert w.mark.load_source(media["clip"])
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)
    v.seek(100)
    assert v.tc.text() == timecode(100, v.facts.fps) == "00:00:04:04"
    v.step(1)
    assert v.pos == 101
    v.go_end()
    assert v.pos == v.facts.frames - 1
    v.shuttle(1)
    assert v.rate == 1 and v.pos == 0, "play from the end starts over"
    v.shuttle(1)
    assert v.rate == 2
    v.shuttle(0)
    assert v.rate == 0
    v.seek(48)
    v.shuttle(-1)
    qtbot.waitUntil(lambda: v.pos < 40, timeout=10_000)
    v.shuttle(0)


def counted_probes(monkeypatch) -> list[str]:
    """The name of each file probed from now on."""
    real, probed = video.probe, []

    def counted(path, *a, **kw):
        probed.append(Path(path).name)
        return real(path, *a, **kw)

    monkeypatch.setattr(video, "probe", counted)
    monkeypatch.setattr(engine, "probe", counted)
    return probed


def test_a_film_is_probed_once_however_many_frames_it_shows(qtbot, window, media, monkeypatch):
    """Opening a film reads its facts once; each paused frame after that is read with them."""
    probed = counted_probes(monkeypatch)
    w = window()
    v = w.mark.viewer
    assert w.mark.load_source(media["clip"])
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)
    with qtbot.waitSignal(
        v.grabber.ready, timeout=20_000, check_params_cb=lambda src, frame, img: frame == 100
    ):
        v.seek(100)
    assert probed == [media["clip"].name]


def test_a_film_changed_on_disk_after_it_was_opened_is_probed_again(
    qtbot, window, media, tmp_path, monkeypatch
):
    """A paused frame is read with the facts of the file as it is: a new modified time alone, or a new length
    alone, and it is probed again."""
    film = tmp_path / "Film.mp4"
    film.write_bytes(media["clip"].read_bytes())
    probed = counted_probes(monkeypatch)
    w = window()
    v = w.mark.viewer
    assert w.mark.load_source(film)
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)
    assert probed == ["Film.mp4"]
    opened = film.stat()

    def probes_to_show(frame: int) -> int:
        with qtbot.waitSignal(
            v.grabber.ready, timeout=20_000, check_params_cb=lambda src, f, img: f == frame
        ):
            v.seek(frame)
        return len(probed)

    film.write_bytes(film.read_bytes())  # the same length, a new modified time
    os.utime(film, ns=(opened.st_atime_ns, opened.st_mtime_ns + 5_000_000_000))
    assert film.stat().st_size == opened.st_size
    retimed = probes_to_show(50)
    assert retimed > 1, "a new modified time alone probes the file again"

    film.write_bytes(reencode(media["clip"], tmp_path / "smaller.mp4", "-vf", "scale=320:180").read_bytes())
    os.utime(film, ns=(opened.st_atime_ns, opened.st_mtime_ns))  # a new length, the opening's time
    assert film.stat().st_size != opened.st_size and film.stat().st_mtime_ns == opened.st_mtime_ns
    assert probes_to_show(100) > retimed, "a new length alone probes the file again"
    assert set(probed) == {"Film.mp4"}, "each frame probes the file as it is now, as before"


def test_a_film_changed_while_it_is_probed_is_probed_again(qtbot, window, media, tmp_path, monkeypatch):
    """The film's stamp is taken before it is probed: a file replaced during the probe is probed again."""
    film = tmp_path / "Film.mp4"
    film.write_bytes(media["clip"].read_bytes())
    smaller = reencode(media["clip"], tmp_path / "smaller.mp4", "-vf", "scale=320:180").read_bytes()
    real, probed = video.probe, []

    def probe_then_replace(path, *a, **kw):
        info = real(path, *a, **kw)
        if not probed:
            film.write_bytes(smaller)  # replaced just after it was read
        probed.append(Path(path).name)
        return info

    monkeypatch.setattr(video, "probe", probe_then_replace)
    monkeypatch.setattr(engine, "probe", probe_then_replace)
    w = window()
    v = w.mark.viewer
    assert w.mark.load_source(film)
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)
    assert len(probed) > 1, "the first frame probed the file as it is now"


@pytest.mark.slow
def test_plays_720p_at_24fps(qtbot, window, tmp_path):
    src = tmp_path / "hd.mp4"
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=1280x720:r=24:d=8",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    w = window()
    v = w.mark.viewer
    assert w.mark.load_source(src)
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)
    v.play()
    qtbot.wait(400)
    n = shown_frames(qtbot, v, 3.0)
    v.pause()
    assert n >= 0.85 * 72, f"{n} distinct frames shown in 3 s at 24 fps"


@pytest.mark.slow
def test_non_square_pixels_show_at_display_aspect(qtbot, window, tmp_path):
    """720 x 576 with 64:45 pixels is a 16:9 picture: the viewer draws it 16:9, not 5:4."""
    src = tmp_path / "pal.mp4"
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=720x576:r=25:d=2",
            "-vf",
            "setsar=64/45",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    w = window()
    v = w.mark.viewer
    assert w.mark.load_source(src)
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)
    img = v.view.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    px = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[
        :, : img.width() * 3
    ]
    picture = np.abs(px.reshape(img.height(), img.width(), 3).astype(int) - [9, 9, 10]).sum(2) > 30
    rows, cols = np.flatnonzero(picture.any(1)), np.flatnonzero(picture.any(0))
    shown = (cols[-1] - cols[0] + 1) / (rows[-1] - rows[0] + 1)
    assert abs(shown - 16 / 9) < 0.03, f"drawn {shown:.3f}:1"


@pytest.mark.slow
def test_typing_the_footer_on_a_4k_source_stays_light_and_shows_the_exact_card(qtbot, window, tmp_path):
    src = tmp_path / "uhd.mp4"
    subprocess.run(
        FFMPEG
        + [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=3840x2160:r=24:d=2",
            "-c:v",
            "libx264",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    w = window()
    m = w.mark
    v = m.viewer
    assert m.load_source(src)
    long_name = ("Name One " * 12).strip()
    m.add_names(["Name One", long_name])
    qtbot.waitUntil(lambda: v.view.frame is not None and v.view.card is not None, timeout=20_000)

    text = "Copy for {name}"
    t0 = time.perf_counter()
    for i in range(1, len(text) + 1):
        m.footer.setText(text[:i])
    typed = time.perf_counter() - t0
    assert typed < 0.2, f"{len(text)} keystrokes held the UI thread {typed:.2f} s"

    size = (v.view.frame.width(), v.view.frame.height())
    assert size[0] < 3840, "the viewer decodes at screen size"
    want = card_qimage("Name One", size, m.preview_settings())
    qtbot.waitUntil(lambda: v.view.card is not None and v.view.card == want, timeout=5_000)
    assert f"preview at {size[0]}×{size[1]}" in v.clip.text(), v.clip.text()

    v.show_recipient(long_name)
    qtbot.waitUntil(
        lambda: (
            v.card_spec.name == long_name and v.view.card is not None and v.view.card.size() == want.size()
        ),
        timeout=5_000,
    )
    assert v.view.notice == "", "a name that fits the 3840x2160 copy is not refused by a smaller preview"


def notice_drawn(view) -> bool:
    """The red notice box's text colour (#f0a39c) is somewhere on the view."""
    img = view.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    px = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[
        :, : img.width() * 3
    ]
    rgb = px.reshape(img.height(), img.width(), 3).astype(int)
    return bool((np.abs(rgb - [240, 163, 156]).sum(2) < 40).any())


def test_a_source_says_opening_until_its_first_frame_and_a_failed_frame_says_why(
    qtbot, window, media, monkeypatch
):
    gate = threading.Event()
    grab = viewer.grab_frame

    def slow_grab(*args, **kwargs):
        gate.wait(20)
        return grab(*args, **kwargs)

    monkeypatch.setattr(viewer, "grab_frame", slow_grab)
    w = window()
    m = w.mark
    v = m.viewer
    assert v.view.empty_text == "No film yet"
    assert m.load_source(media["clip"])
    assert v.view.frame is None and v.view.empty_text == "Opening…"
    gate.set()
    qtbot.waitUntil(lambda: v.view.frame is not None, timeout=20_000)

    m.pre_filter.setText("nosuchfilter=1")
    assert m.load_source(media["clip"])
    qtbot.waitUntil(lambda: v.view.notice.startswith("Can't show"), timeout=20_000)
    assert v.view.frame is None and v.view.empty_text not in ("Opening…", "No film yet"), v.view.empty_text
    assert notice_drawn(v.view), "the reason shows before any frame has come"


def test_a_footer_with_any_braces_still_shows_its_card(qapp):
    for footer in ("Copy for {Name}", "© {2026}", "Copy for {name", "{name} {0}"):
        got = card_for_view("Name One", (640, 360), (640, 360), Settings(footer=footer))
        assert isinstance(got, QImage) and not got.isNull(), (footer, got)


# ---- the timeline of a long film, and the stream at the end ----


@pytest.mark.parametrize("hours", [0.01, 1, 3, 20, 21, 200])
def test_the_timeline_has_ticks_for_any_length(hours):
    secs = hours * 3600
    step = viewer.tick_step(secs)
    assert step >= 1 and secs / step <= 40


def test_timeline_labels_show_hours_once_a_film_has_them():
    assert viewer.tick_label(65, secs=600) == "01:05"
    assert [viewer.tick_label(i, secs=7200) for i in (0, 300, 3600, 3725)] == [
        "0:00:00",
        "0:05:00",
        "1:00:00",
        "1:02:05",
    ]


def test_a_film_longer_than_twenty_hours_draws_its_timeline(qtbot):
    from fractions import Fraction

    s = viewer.Scrubber()
    qtbot.addWidget(s)
    s.resize(900, 30)
    s.set_clip(21 * 3600 * 24, Fraction(24))
    s.grab()  # paints; pytest-qt fails the test on an error inside paintEvent


class EndingStream:
    """A FrameStream with two frames and then the end; it notes when it is closed."""

    made: list = []

    def __init__(self, facts, start, size, pre_filter):
        import queue

        self.frames = queue.Queue()
        img = QImage(size[0], size[1], QImage.Format.Format_RGB888)
        for item in ((start, img), (start + 1, img), viewer.END):
            self.frames.put(item)
        self.closed = False
        EndingStream.made.append(self)

    def close(self) -> None:
        self.closed = True


def test_playing_to_the_end_closes_the_stream(qtbot, window, fake_source, monkeypatch):
    EndingStream.made = []
    monkeypatch.setattr(viewer, "FrameStream", EndingStream)
    m = window().mark
    assert m.load_source(fake_source())
    m.viewer.play(1)
    qtbot.waitUntil(lambda: m.viewer.rate == 0, timeout=5000)
    assert [s.closed for s in EndingStream.made] == [True], "its ffmpeg is ended and waited for, not dropped"


def test_playback_runs_a_pre_filter_where_the_render_does(monkeypatch, tmp_path):
    """Playback put the Pre-filter after the crop to an even size; the engine (a render, a paused
    frame) puts it before. On an odd-sized source a filter that depends on the picture's size then
    showed one thing playing and another paused."""
    from fractions import Fraction

    from sela_mark.video import Info, source_chain
    from selamark_app.model import ClipFacts

    odd = Info(641, 361, Fraction(24), 10.0, False, None, False, {})

    def no_probe(path):
        raise AssertionError(
            "the file is not probed again as playback starts: it may be gone, and this is the window's thread"
        )

    monkeypatch.setattr(viewer, "probe", no_probe, raising=False)
    monkeypatch.setattr("sela_mark.video.probe", no_probe)
    facts = ClipFacts(
        tmp_path / "odd.mp4",
        640,
        360,
        Fraction(24),
        10.0,
        240,
        False,
        None,
        False,
        1,
        source_chain(odd),
        info=odd,
    )
    pre = "crop=iw-1:ih-1:1:1"
    vf = viewer.stream_filters(facts, (320, 180), pre)
    assert vf.startswith(source_chain(odd, pre) + ",scale=320:180"), vf
    assert vf.index(pre) < vf.index("crop=640:360:0:0"), "before the crop to an even size, as the engine does"
    assert viewer.stream_filters(facts, (320, 180), None).startswith(facts.chain + ",scale=320:180")


def test_playback_never_runs_a_pre_filter_selamark_does_not_run(tmp_path):
    """The Pre-filter field can hold a filter that reads or writes files while it says so: playback
    leaves it out, as a render and a paused frame refuse it."""
    from fractions import Fraction

    from sela_mark.video import Info, source_chain
    from selamark_app.model import ClipFacts

    info = Info(640, 360, Fraction(24), 10.0, False, None, False, {})
    facts = ClipFacts(
        tmp_path / "a.mp4",
        640,
        360,
        Fraction(24),
        10.0,
        240,
        False,
        None,
        False,
        1,
        source_chain(info),
        info=info,
    )
    vf = viewer.stream_filters(facts, (320, 180), "metadata=mode=print:file=victim.txt")
    assert "metadata" not in vf and vf.startswith(facts.chain + ",scale=320:180"), vf
