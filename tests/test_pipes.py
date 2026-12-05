"""ffmpeg's own messages never stall a run: a decoder or encoder that says a lot on stderr while
it works (a damaged file, a warning per frame) must not fill an unread pipe and freeze a render."""
import subprocess
import sys
import threading
from fractions import Fraction
from pathlib import Path

import pytest

from sela_mark import video
from sela_mark.embed import _Feed
from sela_mark.errors import UnreadableVideo
from sela_mark.video import Info, open_encoder, read_yuv

CHATTY = r'''
import sys
mode = sys.argv[1]
err = sys.stderr.buffer
err.write(b"warning: something odd\n" * 12000)          # about 280 KB, far beyond any pipe buffer
err.flush()
if mode == "decode":
    sys.stdout.buffer.write(bytes(64 * 36 * 3 // 2) * 3)  # three yuv420p frames of 64x36
elif mode == "decode-fails":
    err.write(b"the real reason: moov atom not found\n")
    sys.exit(1)
else:
    while sys.stdin.buffer.read(1 << 16):
        pass
    err.write(b"encoder said: boom\n")
    sys.exit(3)
'''


@pytest.fixture
def chatty(tmp_path, monkeypatch):
    """Every ffmpeg the engine starts is this script in the given mode; returns the processes."""
    script = tmp_path / "chatty.py"
    script.write_text(CHATTY, encoding="utf-8")
    started = []

    def use(mode):
        def popen(cmd, **kw):
            p = subprocess.Popen([sys.executable, str(script), mode], **video._SPAWN, **kw)
            started.append(p)
            return p
        monkeypatch.setattr(video, "_popen", popen)
        return started
    yield use
    for p in started:
        if p.poll() is None:
            p.kill()


def within(seconds, fn):
    """fn()'s result, or a failure if it is still running after `seconds`."""
    out = {}

    def go():
        try:
            out["value"] = fn()
        except BaseException as e:      # noqa: BLE001
            out["error"] = e
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"still running after {seconds} s: blocked on a full stderr pipe"
    if "error" in out:
        raise out["error"]
    return out["value"]


def test_a_chatty_decoder_still_delivers_its_frames(chatty):
    chatty("decode")
    frames = within(20, lambda: list(read_yuv("in.mp4", "", (64, 36))))
    assert len(frames) == 3


def test_a_failing_decoder_names_its_last_words(chatty):
    chatty("decode-fails")
    with pytest.raises(UnreadableVideo, match="moov atom not found") as e:
        within(20, lambda: list(read_yuv("in.mp4", "", (64, 36))))
    assert isinstance(e.value, RuntimeError) and e.value.path == Path("in.mp4"), "named, and the file it is about"


def test_a_chatty_encoder_takes_every_frame_and_its_failure_is_named(chatty, tmp_path):
    procs = chatty("encode")
    info = Info(64, 36, Fraction(24), 10.0, False, None, False, {})
    frame = (bytes(64 * 36), bytes(32 * 18), bytes(32 * 18))

    def encode():
        feed = _Feed(open_encoder(tmp_path / "out.mp4", (64, 36), info, None, None))
        for _ in range(240):            # about 800 KB through stdin
            feed.put(frame)
        feed.close(kill=False)
        return feed.proc.wait(), feed.err.text()
    rc, err = within(20, encode)
    assert rc == 3 and err.endswith("encoder said: boom") and len(err) < 20_000
    assert procs[0].stderr.closed


# ---- probe: the length when the container does not say it ----

def fake_probe(monkeypatch, fmt: dict, stream: dict):
    import json as _json
    out = _json.dumps(dict(format=fmt, streams=[dict(codec_type="video", width=640, height=360,
                                                     avg_frame_rate="24/1", **stream)]))
    monkeypatch.setattr(video, "_run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, out, ""))


@pytest.mark.parametrize("fmt, stream, seconds", [
    ({"duration": "40.0"}, {"duration": "12.5"}, 40.0),                          # the container's, as before
    ({}, {"duration": "12.5"}, 12.5),                                            # only the stream says it
    ({"duration": "N/A"}, {"tags": {"DURATION": "00:01:02.500000000"}}, 62.5),   # Matroska: a tag
    ({}, {}, 0.0),                                                               # nobody says
])
def test_probe_takes_the_length_from_the_stream_when_the_container_has_none(monkeypatch, fmt, stream, seconds):
    fake_probe(monkeypatch, fmt, stream)
    assert video.probe("x.mkv").duration == pytest.approx(seconds)


def test_embed_with_no_names_says_so_and_makes_nothing(tmp_path):
    from sela_mark.embed import Settings, embed
    with pytest.raises(ValueError, match="no recipients"):
        embed(tmp_path / "src.mp4", tmp_path / "out", [], "none", Settings(), tmp_path / "keys")
    assert not (tmp_path / "out").exists() and not (tmp_path / "keys").exists()
