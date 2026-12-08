"""The sound marked in each copy, as embed makes it with real ffmpeg (slow), and how a copy made
with the switch off stays as it was."""
import json
import subprocess
import threading

import numpy as np
import pytest
from scipy.io import wavfile

import sela_mark.embed as em
from sela_mark import audio
from sela_mark.embed import Settings, embed
from sela_mark.progress import Cancelled
from sela_mark.video import probe_sound, read_sound, sound_reader
from test_audio import programme
from test_roundtrip import KEY, make_clip

pytestmark = pytest.mark.slow
RATE = 48000


def sound_file(path, x, rate=RATE):
    wavfile.write(path, rate, np.asarray(x, np.float32))
    return path


def film(tmp, name, seconds=12.0, channels=2, rate=RATE, delay=0.0, second_track=False, codec="aac"):
    """A textured clip with synthetic programme sound: `channels` (1, 2 or 6), at `rate`, starting
    `delay` s after the picture; a second sound track if asked."""
    raw = tmp / f"{name}_raw.mp4"
    make_clip(raw, seconds=seconds)
    x = programme(seconds, seed=len(name), channels=1 if channels == 1 else 2)
    if channels == 6:
        rng = np.random.default_rng(1)
        x = np.stack([x[:, 0], x[:, 1], 0.6 * x[:, 0] + 0.4 * x[:, 1], 0.05 * rng.standard_normal(len(x)),
                      0.5 * x[:, 1], 0.5 * x[:, 0]], 1)
    if rate != RATE:
        from scipy.signal import resample_poly
        x = resample_poly(x, rate // 100, RATE // 100, axis=0)
    wav = sound_file(tmp / f"{name}.wav", x, rate)
    out = tmp / f"{name}.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(raw)]
    cmd += (["-itsoffset", str(delay)] if delay else []) + ["-i", str(wav)]
    if second_track:
        cmd += ["-f", "lavfi", "-i", f"sine=f=330:d={seconds}"]
    cmd += ["-map", "0:v", "-map", "1:a"] + (["-map", "2:a"] if second_track else [])
    cmd += ["-c:v", "copy", "-c:a", codec, "-b:a", "384k" if channels == 6 else "192k", str(out)]
    subprocess.run(cmd, check=True)
    return out


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return [s for s in json.loads(out)["streams"] if s["codec_type"] == "audio"]


def decoded(path):
    """The first sound track, decoded at 48 kHz from its first sample."""
    s = probe_sound(path)
    return np.concatenate(list(sound_reader(path, s)))


def packets(path):
    """The first sound track's coded packets, as they are."""
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-c", "copy", "-f", "data", "-"],
                          capture_output=True, check=True).stdout


def make(src, tmp, name, on, names=("One", "Two"), key=KEY):
    man = embed(src, tmp / f"out_{name}", list(names), name, Settings(audio=on), tmp / f"keys_{name}",
                visible=False, key=key)
    m = em.Manifest.load(man)
    return m, [tmp / f"out_{name}" / r.file for r in m.recipients]


def bits_read(copy, src, m, rid):
    """The copy's sound read against the source's, and that recipient's audio codeword."""
    a = m.settings["audio"]
    x = decoded(src)                         # at 48 kHz, whatever the source's rate, as the marker had it
    r = audio.read(decoded(copy)[:len(x)], x, RATE, m.key, a["bits"])
    code = audio.codeword(m.key, rid, audio.biases(m.key, a["bits"]))
    used = r.z != 0
    return r, float(np.mean((r.z[used] > 0) == code[used])), int(used.sum())


@pytest.fixture(scope="module")
def stereo(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sound")
    src = film(tmp, "st")
    off = make(src, tmp, "off", False)
    on = make(src, tmp, "on", True)
    return tmp, src, off, on


def test_a_copy_with_the_switch_off_carries_the_sound_as_it_was(stereo):
    _, src, (m, copies), _ = stereo
    assert "audio" not in m.settings, "the key file says nothing of a sound it did not mark"
    for c in copies:
        assert packets(c) == packets(src), "the sound is copied, not re-encoded"


def test_a_copy_with_the_switch_on_carries_its_recipient_in_the_sound(stereo):
    _, src, _, (m, copies) = stereo
    a = m.settings["audio"]
    assert a["version"] == 1 and a["rate"] == RATE and a["channels"] == 2
    assert a["bits"] == audio.n_bits(a["samples"], RATE) and a["bits"] >= 95
    for c, rid in zip(copies, ("r001", "r002")):
        (s,) = streams(c)
        assert (s["codec_name"], int(s["sample_rate"]), s["channels"]) == ("aac", RATE, 2)
        assert 230_000 <= int(s["bit_rate"]) <= 270_000
        r, agree, used = bits_read(c, src, m, rid)
        assert agree == 1.0 and used >= 0.9 * a["bits"] and r.presence > 10
    assert packets(copies[0]) != packets(copies[1])


def test_the_marked_sound_starts_and_ends_where_the_source_sound_did(stereo):
    _, src, (_, off), (m, on) = stereo
    for o, c in zip(off, on):
        so, sc = streams(o)[0], streams(c)[0]
        assert float(sc["start_time"]) == pytest.approx(float(so["start_time"]), abs=1e-6)
        assert len(decoded(c)) == len(decoded(o)), "the same samples, once the encoder's priming is dropped"
    assert m.settings["audio"]["samples"] == len(decoded(src))
    # and the marked sound lies on the source's: no shift of even a sample
    x, y = decoded(src)[:, 0], decoded(on[0])[:, 0]
    lag = np.argmax(np.correlate(x[RATE - 50:3 * RATE + 50], y[RATE:3 * RATE], "valid")) - 50
    assert lag == 0


@pytest.mark.parametrize("kind", ["mono", "five_one", "rate_44k"])
def test_mono_five_one_and_other_rates_are_marked(tmp_path, kind):
    channels, rate = {"mono": (1, RATE), "five_one": (6, RATE), "rate_44k": (2, 44100)}[kind]
    src = film(tmp_path, kind, seconds=10, channels=channels, rate=rate)
    m, copies = make(src, tmp_path, kind, True, names=("One",))
    (s,) = streams(copies[0])
    assert (int(s["sample_rate"]), s["channels"]) == (RATE, channels)
    if channels == 6:
        assert s["channel_layout"].startswith("5.1") and int(s["bit_rate"]) >= 450_000
    else:
        assert int(s["bit_rate"]) <= 270_000
    r, agree, used = bits_read(copies[0], src, m, "r001")
    assert agree >= 0.98 and used >= 0.8 * m.settings["audio"]["bits"]


def test_a_source_with_two_sound_tracks_keeps_what_it_kept_and_marks_the_first(tmp_path):
    src = film(tmp_path, "two", seconds=10, second_track=True)
    assert probe_sound(src).tracks == 2
    _, off = make(src, tmp_path, "two_off", False, names=("One",))
    m, on = make(src, tmp_path, "two_on", True, names=("One",))
    assert len(streams(on[0])) == len(streams(off[0])), "the same sound tracks as with the switch off"
    _, agree, _ = bits_read(on[0], src, m, "r001")
    assert agree == 1.0


def first_frame(path) -> float:
    """Where the first decoded sound frame sits on the file's time line, s."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_frames", "-read_intervals",
                          "%+#1", "-show_entries", "frame=pts_time", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)["frames"][0]["pts_time"])


def test_sound_that_starts_after_the_picture_keeps_its_place(tmp_path):
    """The marked sound plays at the very time the copied sound plays. A track that starts after
    the picture keeps the AAC encoder's priming frame (1024 samples, decoded as near-silence) in
    front of it, placed before its start: the programme itself is where it was, to the sample."""
    src = film(tmp_path, "late", seconds=8, delay=0.5)
    _, off = make(src, tmp_path, "late_off", False, names=("One",))
    _, on = make(src, tmp_path, "late_on", True, names=("One",))
    x, y = decoded(off[0]), decoded(on[0])
    extra = len(y) - len(x)
    assert extra in (0, 1024)
    # the two files keep time to the millisecond (the container rounds the start to it)
    assert first_frame(on[0]) + extra / RATE == pytest.approx(first_frame(off[0]), abs=1e-3 + 0.5 / RATE)
    assert first_frame(off[0]) > 0.45
    lag = np.argmax(np.correlate(x[RATE - 2000:3 * RATE + 2000, 0], y[RATE:3 * RATE, 0], "valid")) - 2000
    assert lag == -extra, "the programme is where it was"


def test_a_source_without_sound_is_made_as_with_the_switch_off(tmp_path):
    src = tmp_path / "silent.mp4"
    make_clip(src, seconds=8)
    m, copies = make(src, tmp_path, "silent", True, names=("One",))
    assert "audio" not in m.settings and streams(copies[0]) == []
    _, off = make(src, tmp_path, "silent_off", False, names=("One",))
    assert copies[0].read_bytes() == off[0].read_bytes()


def test_cancel_while_the_sound_is_marked_leaves_nothing(tmp_path, monkeypatch):
    src = film(tmp_path, "stop", seconds=8)
    stop = threading.Event()
    real = audio.Marker.push

    def push(self, x):
        stop.set()                          # Cancel, pressed while the sound is being marked
        return real(self, x)
    monkeypatch.setattr(audio.Marker, "push", push)
    with pytest.raises(Cancelled):
        embed(src, tmp_path / "out", ["One", "Two"], "stop", Settings(audio=True), tmp_path / "keys",
              visible=False, key=KEY, cancel=stop)
    assert list((tmp_path / "out").iterdir()) == [] and list((tmp_path / "keys").iterdir()) == []


def test_read_sound_gives_the_samples_the_whole_decode_gives(stereo):
    _, src, _, (_, on) = stereo
    s = probe_sound(on[0])
    whole = decoded(on[0])
    for first in (0, 1000, 3 * RATE + 17, 7 * RATE):
        got = read_sound(on[0], s, first, 2 * RATE)
        assert np.array_equal(got, whole[first:first + 2 * RATE]), first
    assert len(read_sound(on[0], s, len(whole) - 100, 1000)) == 100


# ---------- tracing with the sound ----------

OTHER = bytes(range(100, 132))


def leak_av(src, out, args, sound=("-c:a", "aac", "-b:a", "128k")):
    """A re-encoded copy: x264 picture, AAC 128k sound (or none: sound=("-an",))."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *args, "-c:v", "libx264", "-crf", "23",
                    *sound, str(out)], check=True)
    return out


@pytest.fixture(scope="module")
def traced(tmp_path_factory):
    """A 40 s film with sound, marked with the sound switch on for three people."""
    tmp = tmp_path_factory.mktemp("trace")
    src = film(tmp, "tr", seconds=40)
    man = embed(src, tmp / "out", ["Name One", "Name Two", "Name Three"], "tr", Settings(audio=True), tmp / "keys",
                visible=False, key=KEY)
    return tmp, src, man, [tmp / "out" / r.file for r in em.Manifest.load(man).recipients]


def quiet(*_):
    pass


def test_a_re_encoded_copy_is_named_more_surely_with_its_sound(traced):
    """Invariant (d): the same copy with its sound scores better than with the sound stripped."""
    from sela_mark.detect import detect
    tmp, _, man, copies = traced
    with_sound = detect(man, leak_av(copies[1], tmp / "av.mp4", []), log=quiet)
    without = detect(man, leak_av(copies[1], tmp / "an.mp4", [], sound=("-an",)), log=quiet)
    assert with_sound.accused == without.accused == ["Name Two"]
    assert with_sound.sound == "used" and with_sound.sound_bits >= 250 and with_sound.sound_presence > 10
    assert with_sound.sound_bits_total >= with_sound.sound_bits
    assert without.sound == "no sound" and without.sound_bits == 0
    top = {r["id"]: r for r in with_sound.rows}["r002"]
    assert top["log10_false_alarm_bound"] < {r["id"]: r for r in without.rows}["r002"]["log10_false_alarm_bound"] - 10
    assert top["sound_agreement"] > 0.95 and top["sound_score"] > 0

def test_a_job_with_marked_sound_is_traced_against_its_saved_reference_by_its_picture(traced):
    """With the original film moved away a trace reads the job's saved reference. The reference's
    sound begins with the encoder's lead-in and is not sought to the sample, and the sound's mark is
    counted from the original's first sample: read against it, the mark was not found (presence 1.6
    where the original gives over 10). So the sound is left unread, and the trace says so; the
    picture names the copy as before."""
    import shutil

    from sela_mark.detect import detect
    tmp, src, man, copies = traced
    lk = leak_av(copies[2], tmp / "ref.mp4", [])
    said = []
    with_original = detect(man, lk, log=quiet)
    away = tmp / "away.mp4"
    shutil.move(src, away)
    try:
        res = detect(man, lk, log=said.append)
    finally:
        shutil.move(away, src)
    assert not with_original.used_reference and with_original.sound == "used"
    assert res.used_reference and res.accused == ["Name Three"]
    assert res.sound == "needs original" and res.sound_bits == 0 and res.sound_bits_total == 0
    assert any("original film only" in s for s in said), said
    assert all("sound_score" not in r for r in res.rows)


def test_an_excerpt_of_20_seconds_is_named_with_its_sound(traced):
    from sela_mark.detect import detect
    tmp, _, man, copies = traced
    res = detect(man, leak_av(copies[0], tmp / "x20.mp4", ["-ss", "11", "-t", "20"]), log=quiet)
    assert res.accused == ["Name One"] and res.sound == "used"
    assert 130 <= res.sound_bits <= 165


def test_an_unmarked_film_traced_against_a_job_with_sound_names_nobody(traced):
    """Invariant (a)."""
    from sela_mark.detect import detect
    tmp, src, man, _ = traced
    res = detect(man, leak_av(src, tmp / "plain.mp4", []), log=quiet)
    assert res.accused == [] and res.verdict == "mark not found"
    assert res.sound in ("not found", "used") and res.sound_presence < 5


def test_a_copy_of_another_job_of_the_film_names_nobody(traced):
    """Invariant (b): another key's copy, its sound marked too."""
    from sela_mark.detect import detect
    tmp, src, man, _ = traced
    other = embed(src, tmp / "other", ["Name Four"], "tr2", Settings(audio=True), tmp / "keys2", visible=False,
                  key=OTHER)
    res = detect(man, leak_av(tmp / "other" / em.Manifest.load(other).recipients[0].file, tmp / "o.mp4", []),
                 log=quiet)
    assert res.accused == [] and res.sound_presence < 5 and res.sound_bits == 0


def test_sound_that_cannot_be_decoded_leaves_the_picture_its_answer(traced, monkeypatch):
    """The sound is a second witness. A file whose sound track is broken was refused whole, and the
    picture's evidence with it: now the trace says the sound could not be read and names the copy
    by its picture, with the bound the picture alone gives."""
    import sela_mark.detect as dt
    from sela_mark.errors import UnreadableVideo
    tmp, _, man, copies = traced
    leak = leak_av(copies[0], tmp / "broken.mp4", [])
    said = []

    def broken(*a, **k):
        raise UnreadableVideo("ffmpeg could not decode the sound: invalid data found")
    monkeypatch.setattr(dt, "read_sound_mark", broken)
    res = dt.detect(man, leak, log=said.append)
    assert res.accused == ["Name One"]
    assert res.sound == "unreadable" and res.sound_bits == 0 and res.sound_presence == 0.0
    assert any("sound could not be read" in line for line in said)
    monkeypatch.undo()
    silent = dt.detect(man, leak_av(copies[0], tmp / "broken_an.mp4", [], sound=("-an",)), log=quiet)
    top, alone = ({r["id"]: r for r in x.rows}["r001"] for x in (res, silent))
    same = pytest.approx(alone["log10_false_alarm_bound"], abs=1.0)
    assert top["log10_false_alarm_bound"] == same, "nothing of the sound is in the bound"


def test_cancel_while_the_sound_is_read_stops_the_trace(traced, monkeypatch):
    from sela_mark.detect import detect
    tmp, _, man, copies = traced
    stop = threading.Event()
    real = audio.read_sums

    def read_sums(*a, **k):
        stop.set()                          # Cancel, pressed while the sound is read
        return real(*a, **k)
    monkeypatch.setattr(audio, "read_sums", read_sums)
    leak = leak_av(copies[2], tmp / "stop.mp4", ["-t", "35"])
    before = set(tmp.rglob("*"))
    with pytest.raises(Cancelled):
        detect(man, leak, log=quiet, cancel=stop)
    assert set(tmp.rglob("*")) == before, "a trace leaves no file behind"
