"""An encoder that stops is explained by its own words, and a full disk is named as one: which
drive, and how much is free. No film is decoded or encoded here: the decoder and the encoders
are small scripts standing in for ffmpeg."""

import subprocess
import sys
from fractions import Fraction

import pytest

import sela_mark.embed as em
from sela_mark import video
from sela_mark.errors import DiskFull, EncoderFailed
from sela_mark.video import Info

W, H, FRAMES = 320, 180, 100  # 8.6 MB of frames: more than a pipe and its buffer hold

FAKE = r"""
import sys
mode, said = sys.argv[1], sys.argv[2]
if mode == "decode":
    frame = bytes(range(256)) * (320 * 180 * 3 // 2 // 256) + bytes(320 * 180 * 3 // 2 % 256)
    for _ in range(100):
        sys.stdout.buffer.write(frame)
else:
    sys.stdin.buffer.read(1 << 16)      # takes a little, then stops as an encoder on a full disk does
    sys.stderr.write(said + "\n")
    sys.exit(1)
"""


@pytest.fixture
def fake_ffmpeg(tmp_path, monkeypatch):
    """The decoder hands over 100 frames; every encoder fails, saying `said`. Returns a setter."""
    script = tmp_path / "fake_ffmpeg.py"
    script.write_text(FAKE, encoding="utf-8")
    started = []

    def use(said: str, free: int):
        def popen(cmd, **kw):
            mode = "encode" if cmd[cmd.index("-i") + 1] == "-" else "decode"
            p = subprocess.Popen([sys.executable, str(script), mode, said], **video._SPAWN, **kw)
            started.append(p)
            return p

        monkeypatch.setattr(video, "_popen", popen)
        monkeypatch.setattr(
            em, "probe", lambda path: Info(W, H, Fraction(24), FRAMES / 24, False, None, False, {})
        )
        monkeypatch.setattr(em, "free_space", lambda folder: free)

    yield use
    for p in started:
        if p.poll() is None:
            p.kill()


def render(tmp_path):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"stands in for a film")
    return em.embed(
        src,
        tmp_path / "copies",
        ["Name One", "Name Two"],
        "full",
        em.Settings(),
        tmp_path / "keys",
        visible=False,
        key=bytes(32),
    )


def test_an_encoder_that_runs_out_of_disk_names_the_drive_and_what_is_free(fake_ffmpeg, tmp_path):
    fake_ffmpeg("av_interleaved_write_frame(): No space left on device", 12_000_000)
    with pytest.raises(DiskFull) as got:
        render(tmp_path)
    assert got.value.folder == (tmp_path / "copies").resolve() and got.value.free == 12_000_000
    assert "full" in str(got.value) and "12 MB free" in str(got.value)
    assert [p.name for p in (tmp_path / "copies").iterdir()] == [], "nothing left behind"


def test_a_full_drive_is_found_by_its_free_space_when_the_encoder_does_not_say(fake_ffmpeg, tmp_path):
    fake_ffmpeg("Error writing trailer: Invalid argument", 1 << 20)
    with pytest.raises(DiskFull):
        render(tmp_path)


def test_an_encoder_that_stops_for_another_reason_is_quoted(fake_ffmpeg, tmp_path):
    """Not a bare broken pipe: the encoder's own last words."""
    fake_ffmpeg("Unknown encoder 'libx265'", 500 << 30)
    with pytest.raises(EncoderFailed, match="Unknown encoder 'libx265'"):
        render(tmp_path)
