"""What a job's key file says about its sound, and how a copy with the sound switch off is made
exactly as before. No film is decoded here."""

import json
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

import pytest

from sela_mark import video
from sela_mark.embed import Manifest, Recipient, Settings, sound_settings
from sela_mark.errors import DamagedKeyFile
from sela_mark.video import Info, Sound


def key_file(tmp_path: Path, **settings) -> Path:
    m = Manifest(
        2,
        "j",
        "11" * 32,
        "src.mp4",
        "0" * 64,
        64,
        36,
        "24/1",
        240,
        24,
        40,
        [],
        settings,
        [Recipient("r001", "Name One", "j_r001_NameOne.mp4")],
    )
    path = tmp_path / "j.manifest.json"
    path.write_text(json.dumps(asdict(m)), encoding="utf-8")
    return path


GOOD = sound_settings(Sound(2, "stereo", 48000, "aac", 0.0, 10.0, 1), 480000)


def test_the_switch_comes_off():
    assert Settings().audio is False


def test_a_key_file_without_a_sound_loads_as_before(tmp_path):
    m = Manifest.load(key_file(tmp_path, alpha=1.2))
    assert m.sound is None and "audio" not in m.settings


def test_a_marked_sound_is_described_in_the_key_file(tmp_path):
    assert (
        dict(
            version=1,
            track=0,
            rate=48000,
            channels=2,
            layout="stereo",
            samples=480000,
            bits=80,
            bits_per_second=8,
            band=[500.0, 4000.0],
            level_db=-25.0,
            frame=2048,
            cutoff=0.05,
            codec="aac",
            bitrate="256k",
        )
        == GOOD
    )
    assert sound_settings(Sound(6, "5.1(side)", 48000, "ac3", 0.0, 10.0, 1), 48000)["bitrate"] == "512k"
    m = Manifest.load(key_file(tmp_path, audio=GOOD))
    assert m.sound == GOOD
    assert Manifest.load(key_file(tmp_path, audio=False)).sound is None


@pytest.mark.parametrize(
    "bad",
    [
        "yes",
        1,
        [],
        {},
        {**GOOD, "version": "1"},
        {**GOOD, "channels": 0},
        {**GOOD, "bits": -1},
        {**GOOD, "rate": 48000.0},
        {**GOOD, "band": [500]},
        {**GOOD, "cutoff": 0.7},
        {**GOOD, "level_db": "loud"},
        {**GOOD, "samples": True},
        {k: v for k, v in GOOD.items() if k != "bits"},
    ],
)
def test_a_damaged_sound_description_is_refused_when_the_key_file_loads(tmp_path, bad):
    with pytest.raises(DamagedKeyFile, match="marked sound"):
        Manifest.load(key_file(tmp_path, audio=bad))


def test_the_encoder_of_a_copy_with_the_switch_off_is_started_as_before(monkeypatch):
    seen = []
    monkeypatch.setattr(video, "_popen", lambda cmd, **kw: seen.append(cmd))
    monkeypatch.setattr(video, "ffmpeg_paths", lambda: ("ffmpeg", "ffprobe"))
    info = Info(640, 360, Fraction(24), 10.0, True, "aac", False, {})
    video.open_encoder(Path("out.mp4"), (640, 360), info, Path("src.mp4"), None)
    video.open_encoder(Path("out.mp4"), (640, 360), info, Path("src.mp4"), None, sound=Path("s.partial"))
    late = Info(640, 360, Fraction(24), 10.0, True, "aac", False, {}, av_delay=-0.5)
    video.open_encoder(Path("out.mp4"), (640, 360), late, Path("src.mp4"), None, sound=Path("s.partial"))
    assert seen[0] == [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        "640x360",
        "-framerate",
        "24/1",
        "-i",
        "-",
        "-i",
        "src.mp4",
        "-map",
        "0:v",
        "-map",
        "1:a:0?",
        "-c:a",
        "copy",
        "-c:v",
        "libx264",
        "-crf",
        "17",
        "-preset",
        "medium",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        "out.mp4",
    ]
    # with the switch on, the copy's own sound in place of the source's, taken as it is
    assert (
        seen[1]
        == seen[0][:14] + ["-i", "s.partial", "-map", "0:v", "-map", "1:a:0", "-c:a", "copy"] + seen[0][22:]
    )
    assert seen[2][14:18] == ["-itsoffset", "0.500000", "-i", "s.partial"]
