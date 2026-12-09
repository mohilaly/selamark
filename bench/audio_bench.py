"""Prove or disprove the audio mark on real sound (engine only; not wired into the app).

  uv run python bench/audio_bench.py fetch [WORKDIR]     # download the openly licensed sources
  uv run python bench/audio_bench.py run [WORKDIR] [--kinds music speech ...] [--opus-ffmpeg PATH]

WORKDIR defaults to work/audio-bench (gitignored). Each kind is a 60 s excerpt of a public-domain
or openly licensed recording, made 48 kHz stereo. It is marked for r001..r004 with a fixed key;
r002's copy goes through each chain, is read against the original and scored with the engine's
own Tardos score and bound (epsilon 1e-6, 4 recipients). Writes WORKDIR/results.json and
WORKDIR/results.md, and 10 s marked/unmarked pairs for a blind listen in WORKDIR/listen/ (which
is which: WORKDIR/listen_key.txt, kept apart).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, resample_poly, sosfilt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sela_mark import audio  # noqa: E402
from sela_mark.keys import log10_false_alarm_bound, score  # noqa: E402
from sela_mark.video import ffmpeg_paths  # noqa: E402

RATE = 48000
SECONDS = 60
KEY = hashlib.sha256(b"selamark audio bench key").digest()
OTHER_KEY = hashlib.sha256(b"selamark audio bench, another job").digest()
RECIPIENTS = ["r001", "r002", "r003", "r004"]
TRACED = "r002"
EPSILON = 1e-6
BAR = math.log10(EPSILON) - math.log10(len(RECIPIENTS))
ROOM_LATE = 0.37  # s: the phone starts recording this late
UA = {"User-Agent": "selamark-bench/0.1 (audio watermark test)"}

# kind: (Commons file, excerpt start s, gain dB applied, why)
SOURCES = {
    "music": (
        "File:Brahms - Symphony No. 3 in F major, Op. 90 - III. Poco allegretto (Musopen Symphony).flac",
        90,
        0.0,
        "orchestral music",
    ),
    "speech": (
        "File:LibriVox - Winnie-the-Pooh (1926) 01.mp3",
        60,
        0.0,
        "one reader's speech (22 kHz MP3 source)",
    ),
    "effects": (
        "File:Summer thunderstorm in the woods.ogg",
        200,
        0.0,
        "ambience and effects: rain, wind, thunder",
    ),
    "quiet": (
        "File:Gymnopedie No. 1..ogg",
        0,
        -20.0,
        "soft solo piano, placed 20 dB lower as a film's quiet passage",
    ),
}
ROOM_IR = (
    "https://zenodo.org/api/records/5031335/files/Omni_ir_earthworksM30_Classroom_LSC_P1.wav/content",
    "https://zenodo.org/records/5031335",
    "CC BY 4.0",
    "A High-Resolution Spatial Room Impulse Response Database (Zenodo 5031335): classroom, omni microphone, "
    "loudspeaker C, position 1",
)


# ---------- sources ----------


def fetch(work: Path) -> None:
    src = work / "src"
    meta = {}
    for kind, (title, *_rest) in SOURCES.items():
        q = urllib.parse.urlencode(
            {
                "action": "query",
                "titles": title,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "format": "json",
            }
        )
        d = json.load(
            urllib.request.urlopen(
                urllib.request.Request("https://commons.wikimedia.org/w/api.php?" + q, headers=UA)
            )
        )
        ii = list(d["query"]["pages"].values())[0]["imageinfo"][0]
        m = ii["extmetadata"]
        url = ii["url"].split("?")[0]
        (src / kind).mkdir(parents=True, exist_ok=True)
        f = src / kind / ("source." + url.rsplit(".", 1)[1])
        if not f.exists():
            f.write_bytes(urllib.request.urlopen(urllib.request.Request(url, headers=UA)).read())
        meta[kind] = dict(
            title=title,
            page=ii["descriptionurl"],
            file_url=url,
            licence=m.get("LicenseShortName", {}).get("value"),
            licence_url=m.get("LicenseUrl", {}).get("value"),
            file=f"{kind}/{f.name}",
        )
        time.sleep(1)
    (src / "room").mkdir(parents=True, exist_ok=True)
    ir = src / "room" / "source.wav"
    if not ir.exists():
        ir.write_bytes(urllib.request.urlopen(urllib.request.Request(ROOM_IR[0], headers=UA)).read())
    meta["room"] = dict(
        title=ROOM_IR[3], page=ROOM_IR[1], file_url=ROOM_IR[0], licence=ROOM_IR[2], file="room/source.wav"
    )
    (src / "sources.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))


# ---------- ffmpeg ----------

FF = ""
OPUS_FF = ""


def ff(*args: str, data: bytes | None = None) -> bytes:
    r = subprocess.run([FF, "-v", "error", "-nostdin", *args], input=data, capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace"))
    return r.stdout


def decode(
    path: Path,
    channels: int | None = None,
    rate: int = RATE,
    start: float | None = None,
    dur: float | None = None,
    exe: str | None = None,
) -> np.ndarray:
    a = []
    if start is not None:
        a += ["-ss", str(start)]
    if dur is not None:
        a += ["-t", str(dur)]
    out = subprocess.run(
        [
            exe or FF,
            "-v",
            "error",
            "-nostdin",
            *a,
            "-i",
            str(path),
            "-vn",
            *(["-ac", str(channels)] if channels else []),
            "-ar",
            str(rate),
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    x = np.frombuffer(out, "<f4").astype(np.float64)
    ch = channels or 2
    return x.reshape(-1, ch) if ch > 1 else x


def write_wav(path: Path, x: np.ndarray, rate: int = RATE, codec: str = "pcm_f32le") -> None:
    ch = 1 if x.ndim == 1 else x.shape[1]
    ff(
        "-y",
        "-f",
        "f32le",
        "-ar",
        str(rate),
        "-ac",
        str(ch),
        "-i",
        "-",
        "-c:a",
        codec,
        str(path),
        data=np.ascontiguousarray(x, "<f4").tobytes(),
    )


def loudness(path: Path) -> dict:
    r = subprocess.run(
        [
            FF,
            "-hide_banner",
            "-nostats",
            "-nostdin",
            "-i",
            str(path),
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    summary = r.stderr[r.stderr.rfind("Summary:") :]
    i = float(re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", summary).group(1))
    tp = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary).group(1)
    return dict(lufs=i, true_peak_dbtp=float(tp))


# ---------- chains ----------


def enc(src: Path, dst: Path, *args: str, exe: str | None = None) -> Path:
    subprocess.run(
        [exe or FF, "-v", "error", "-nostdin", "-y", "-i", str(src), *args, str(dst)],
        check=True,
        capture_output=True,
    )
    return dst


def room_chain(marked: np.ndarray, ir: np.ndarray, snr_db: float, seed: int, d: Path, tag: str) -> Path:
    """A TV in a room, recorded by a phone: measured room response, room noise snr_db under the
    programme, 150 Hz to 7 kHz, soft clipping, the phone's gain control (acompressor) and noise
    suppression (afftdn), AAC 64k. The phone's clock runs 30 ppm fast and it starts 0.37 s late."""
    rng = np.random.default_rng(seed)
    m = marked.mean(1)
    wet = fftconvolve(m, ir)[: len(m)]
    wet = resample_poly(wet, 100003, 100000)[: len(m)]  # 30 ppm clock difference
    n = len(wet)
    w = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / RATE)
    w[1:] /= np.sqrt(np.maximum(f[1:], 50))  # pinkish room noise
    w[0] = 0
    noise = np.fft.irfft(w, n)
    noise *= np.sqrt(np.mean(wet**2) / np.mean(noise**2)) * 10 ** (-snr_db / 20)
    a = wet + noise
    a = sosfilt(butter(4, [150, 7000], "bandpass", fs=RATE, output="sos"), a)
    a = a / np.abs(a).max() * 1.4
    a = np.tanh(a) / np.tanh(1.4) * 0.9  # soft clipping of the loudest peaks
    a = a[int(ROOM_LATE * RATE) :]
    raw = d / f"{tag}_air.wav"
    write_wav(raw, a)
    return enc(
        raw,
        d / f"{tag}.m4a",
        "-af",
        "acompressor=threshold=-24dB:ratio=4:attack=5:release=200:makeup=6dB,afftdn=nr=12:nf=-40",
        "-ac",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
    )


# ---------- scoring ----------


def name(reading: audio.AudioReading) -> dict:
    z = reading.z
    used = reading.used
    nb = len(z)
    y = audio.soft(z)
    p = audio.biases(KEY, nb)
    rows = []
    for rid in RECIPIENTS:
        x = audio.codeword(KEY, rid, p)
        sc = score(y, x, p)
        lb = log10_false_alarm_bound(sc, y, p)
        rows.append(dict(id=rid, score=round(sc, 2), log10_bound=round(lb, 2), named=bool(lb <= BAR)))
    x2 = audio.codeword(KEY, TRACED, p)
    ber = float(np.mean((z[used] > 0) != x2[used])) if used.any() else None
    best = y > 0
    could = log10_false_alarm_bound(score(y, best, p), y, p) <= BAR
    return dict(
        named=[r["id"] for r in rows if r["named"]],
        rows=rows,
        bits_read=int(used.sum()),
        ber_vs_r002=None if ber is None else round(ber, 4),
        presence=round(reading.presence, 2),
        speed=round(reading.speed, 5),
        offset_s=round(reading.offset, 4),
        mode=reading.mode,
        fit=round(reading.fit, 4),
        enough_evidence=bool(could),
    )


def window(x: np.ndarray, rate: int, start: float, dur: float) -> np.ndarray:
    return x[int(start * rate) : int((start + dur) * rate)]


# ---------- one kind ----------


def run_kind(kind: str, work: Path, results: dict) -> None:
    title, start, gain, why = SOURCES[kind]
    d = work / kind
    d.mkdir(parents=True, exist_ok=True)
    srcs = json.loads((work / "src" / "sources.json").read_text())
    x = decode(work / "src" / srcs[kind]["file"], 2, RATE, start, SECONDS) * 10 ** (gain / 20)
    x = x[: SECONDS * RATE]
    orig_wav = d / "original.wav"
    write_wav(orig_wav, x)
    nb = audio.n_bits(len(x), RATE)
    p = audio.biases(KEY, nb)
    marked = {}
    t_mark = None
    for rid in RECIPIENTS:
        t0 = time.perf_counter()
        marked[rid] = audio.mark(x, RATE, KEY, audio.codeword(KEY, rid, p))
        if rid == TRACED:
            t_mark = time.perf_counter() - t0
        write_wav(d / f"marked_{rid}.wav", marked[rid])
    other = audio.mark(x, RATE, OTHER_KEY, audio.codeword(OTHER_KEY, TRACED, audio.biases(OTHER_KEY, nb)))
    write_wav(d / "marked_other_key.wav", other)
    mix = 0.5 * (marked["r002"] + marked["r003"])
    write_wav(d / "mix_r002_r003.wav", mix)

    # quality: every recipient's copy against the original
    q = {"source": srcs[kind], "excerpt": f"{start} s to {start + SECONDS} s", "gain_db": gain, "what": why}
    lo = loudness(orig_wav)
    q["original"] = lo
    worst = []
    for rid in RECIPIENTS:
        dlt = marked[rid] - x
        ws = []
        for s in range(SECONDS):
            e_x = np.sum(x[s * RATE : (s + 1) * RATE] ** 2)
            e_d = np.sum(dlt[s * RATE : (s + 1) * RATE] ** 2)
            if e_d > 0:
                ws.append((10 * math.log10(e_d / e_x), s))
        w = max(ws) if ws else (-math.inf, None)
        lm = loudness(d / f"marked_{rid}.wav")
        worst.append(
            dict(
                id=rid,
                worst_window_db=round(w[0], 2),
                worst_window_at_s=w[1],
                whole_db=round(10 * math.log10(np.sum(dlt**2) / np.sum(x**2)), 2),
                lufs=lm["lufs"],
                true_peak_dbtp=lm["true_peak_dbtp"],
                lufs_change=round(lm["lufs"] - lo["lufs"], 2),
                true_peak_ok=bool(lm["true_peak_dbtp"] <= max(-1.0, lo["true_peak_dbtp"]) + 0.05),
            )
        )
    q["copies"] = worst
    q["time_to_mark_60s_stereo_s"] = round(t_mark, 2)

    # chains
    m2 = d / "marked_r002.wav"
    ch = {}
    ch["aac128"] = (enc(m2, d / "aac128.m4a", "-c:a", "aac", "-b:a", "128k"), None)
    ch["aac64"] = (enc(m2, d / "aac64.m4a", "-c:a", "aac", "-b:a", "64k"), None)
    if OPUS_FF:
        ch["opus32"] = (enc(m2, d / "opus32.ogg", "-c:a", "libopus", "-b:a", "32k", exe=OPUS_FF), None)
    ch["resample44k_aac128"] = (enc(m2, d / "rs44.m4a", "-ar", "44100", "-c:a", "aac", "-b:a", "128k"), 44100)
    ch["mono16k_aac32"] = (
        enc(m2, d / "rs16.m4a", "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "32k"),
        16000,
    )
    ch["speed+4%_aac128"] = (
        enc(
            m2,
            d / "sp_up.m4a",
            "-af",
            f"asetrate={RATE * 1.04:.0f},aresample={RATE}",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
        ),
        None,
    )
    ch["speed-4%_aac128"] = (
        enc(
            m2,
            d / "sp_dn.m4a",
            "-af",
            f"asetrate={RATE / 1.04:.0f},aresample={RATE}",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
        ),
        None,
    )
    ch["tempo+4%_pitch_kept_aac128"] = (
        enc(m2, d / "tp_up.m4a", "-af", "atempo=1.04", "-c:a", "aac", "-b:a", "128k"),
        None,
    )
    ch["tempo-4%_pitch_kept_aac128"] = (
        enc(m2, d / "tp_dn.m4a", "-af", f"atempo={1 / 1.04:.6f}", "-c:a", "aac", "-b:a", "128k"),
        None,
    )
    ch["excerpt20s_aac128"] = (
        enc(m2, d / "ex20.m4a", "-ss", "25", "-t", "20", "-c:a", "aac", "-b:a", "128k"),
        None,
    )
    ch["excerpt10s_aac128"] = (
        enc(m2, d / "ex10.m4a", "-ss", "30", "-t", "10", "-c:a", "aac", "-b:a", "128k"),
        None,
    )
    ir = decode(work / "src" / "room" / "source.wav", 1, RATE)
    ir = ir / np.abs(ir).max()
    for snr in (30, 20, 10):
        ch[f"room_noise{snr}dB_aac64"] = (room_chain(marked["r002"], ir, snr, snr, d, f"room{snr}"), None)
    write_wav(d / "unmarked_tmp.wav", x)
    ch["control_unmarked_aac128"] = (
        enc(d / "unmarked_tmp.wav", d / "unmarked128.m4a", "-c:a", "aac", "-b:a", "128k"),
        None,
    )
    ch["control_other_key_aac128"] = (
        enc(d / "marked_other_key.wav", d / "other128.m4a", "-c:a", "aac", "-b:a", "128k"),
        None,
    )
    ch["mix_r002_r003_aac128"] = (
        enc(d / "mix_r002_r003.wav", d / "mix128.m4a", "-c:a", "aac", "-b:a", "128k"),
        None,
    )

    out = {}
    t_read = None
    for cname, (path, rate) in ch.items():
        r = rate or RATE
        susp = decode(path, 1 if rate == 16000 or cname.startswith("room") else 2, r)
        reads = {}
        t0 = time.perf_counter()
        rd = audio.read(susp, x, RATE, KEY, suspect_rate=r)
        if cname == "aac128":
            t_read = time.perf_counter() - t0
        reads["whole"] = name(rd)
        if cname.startswith("room"):
            reads["30s"] = name(audio.read(window(susp, r, 15, 30), x, RATE, KEY, suspect_rate=r))
            # as the trace will read it: the picture's time map gives the offset (searched +-2 s)
            reads["whole, offset from picture"] = name(
                audio.read(susp, x, RATE, KEY, offset=ROOM_LATE, suspect_rate=r)
            )
            reads["30s, offset from picture"] = name(
                audio.read(window(susp, r, 15, 30), x, RATE, KEY, offset=15 + ROOM_LATE, suspect_rate=r)
            )
        elif not cname.startswith("excerpt"):
            reads["20s"] = name(audio.read(window(susp, r, 20, 20), x, RATE, KEY, suspect_rate=r))
            reads["10s"] = name(audio.read(window(susp, r, 25, 10), x, RATE, KEY, suspect_rate=r))
        out[cname] = dict(seconds=round(len(susp) / r, 2), **reads)
        print(
            kind,
            cname,
            {
                k: (v["named"], v["ber_vs_r002"], v["presence"])
                for k, v in reads.items()
                if isinstance(v, dict)
            },
            flush=True,
        )
    q["time_to_read_60s_s"] = round(t_read, 2)
    results[kind] = dict(quality=q, chains=out)

    # a blind pair: 10 s of the original and of r001's copy, in a random order
    lis = work / "listen"
    lis.mkdir(exist_ok=True)
    a_is_marked = random.Random(kind + "listen").random() < 0.5
    seg = slice(20 * RATE, 30 * RATE)
    first, second = (marked["r001"], x) if a_is_marked else (x, marked["r001"])
    write_wav(lis / f"{kind}_A.wav", first[seg], codec="pcm_s24le")
    write_wav(lis / f"{kind}_B.wav", second[seg], codec="pcm_s24le")
    keyf = work / "listen_key.txt"  # kept outside listen/, for a blind listen
    lines = [
        ln for ln in (keyf.read_text().splitlines() if keyf.exists() else []) if not ln.startswith(kind + ":")
    ]
    lines.append(f"{kind}: the marked file is {kind}_{'A' if a_is_marked else 'B'}.wav")
    keyf.write_text("\n".join(sorted(lines)) + "\n", encoding="utf-8")


# ---------- report ----------


def verdicts(results: dict) -> list[tuple[str, bool | None, str]]:
    """Each pass condition as written, with its number."""
    out = []
    digital = [
        "aac128",
        "aac64",
        "opus32",
        "resample44k_aac128",
        "mono16k_aac32",
        "speed+4%_aac128",
        "speed-4%_aac128",
        "tempo+4%_pitch_kept_aac128",
        "tempo-4%_pitch_kept_aac128",
        "excerpt20s_aac128",
    ]
    for kind, r in results.items():
        c = r["chains"]
        bad = []
        for cn in digital:
            if cn not in c:
                continue
            rd = c[cn]["whole"] if cn == "excerpt20s_aac128" else c[cn]["20s"]
            if rd["named"] != [TRACED]:
                bad.append(f"{cn}: named {rd['named'] or 'nobody'}")
        label = f"20 s of every digital chain names r002 alone ({kind}{', reported separately' if kind == 'quiet' else ''})"
        n = sum(cn in c for cn in digital)
        out.append((label, not bad, f"{n - len(bad)} of {n}" + (": " + "; ".join(bad) if bad else "")))
    for kind in ("music", "speech", "effects", "quiet"):
        if kind not in results:
            continue
        c = results[kind]["chains"].get("room_noise10dB_aac64")
        if c:
            for rk in ("30s, offset from picture", "30s"):
                v = c.get(rk)
                if v is None:
                    continue
                ber = v["ber_vs_r002"]
                ok = ber is not None and ber < 0.2 and v["named"] == [TRACED]
                how = "with the picture's offset" if "offset" in rk else "sound alone"
                out.append(
                    (
                        f"room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, {how} ({kind})",
                        ok,
                        f"bit errors {'-' if ber is None else round(100 * ber, 1)} % of {v['bits_read']} bits read, "
                        f"named {v['named'] or 'nobody'}",
                    )
                )
    for kind, r in results.items():
        c = r["chains"]
        for cn in ("control_unmarked_aac128", "control_other_key_aac128"):
            named = sorted({n for k, v in c[cn].items() if isinstance(v, dict) for n in v["named"]})
            pres = max(v["presence"] for k, v in c[cn].items() if isinstance(v, dict))
            out.append(
                (
                    f"{cn} names nobody, presence under 5 ({kind})",
                    not named and pres < 5,
                    f"named {named or 'nobody'}, highest presence {pres}",
                )
            )
        mx = c["mix_r002_r003_aac128"]["whole"]["named"]
        out.append(
            (
                f"two copies averaged: r002 and/or r003 named, nobody else ({kind})",
                bool(mx) and set(mx) <= {"r002", "r003"},
                f"named {mx or 'nobody'}",
            )
        )
        q = r["quality"]
        ww = max(cp["worst_window_db"] for cp in q["copies"])
        out.append(
            (
                f"mark at least 24 dB under the programme in every 1 s window ({kind})",
                ww <= -24,
                f"worst window {ww} dB",
            )
        )
        tp_ok = all(cp["true_peak_ok"] for cp in q["copies"])
        out.append(
            (
                f"true peak not raised above max(-1 dBTP, original) ({kind})",
                tp_ok,
                f"original {q['original']['true_peak_dbtp']} dBTP, marked up to "
                f"{max(cp['true_peak_dbtp'] for cp in q['copies'])} dBTP",
            )
        )
        dl = max(abs(cp["lufs_change"]) for cp in q["copies"])
        out.append(
            (f"integrated loudness changes by under 0.1 LU ({kind})", dl < 0.1, f"largest change {dl} LU")
        )
    return out


def report(work: Path, results: dict, env: dict) -> None:
    (work / "results.json").write_text(
        json.dumps(dict(env=env, results=results, verdicts=verdicts(results)), indent=1)
    )
    L = [
        "# Audio mark bench",
        "",
        f"60 s of real sound per kind, 48 kHz stereo; marked for r001..r004 (fixed key); r002's copy traced; "
        f"engine's Tardos score and bound, epsilon 1e-6 over 4 recipients (named when log10 bound <= {BAR:.2f}). "
        f"Each cell: who is named / bit errors against r002's codeword, of the bits read / presence t. A bit is read when the suspect covers it and the reader expects it to carry signal. ffmpeg: {env['ffmpeg']}; "
        f"opus: {env['opus']}.",
        "",
        "## Sources",
        "",
    ]
    srcs = json.loads((work / "src" / "sources.json").read_text())
    for k, s in srcs.items():
        extra = ""
        if k in SOURCES:
            extra = f", {SOURCES[k][1]} s to {SOURCES[k][1] + SECONDS} s" + (
                f", {SOURCES[k][2]:+.0f} dB" if SOURCES[k][2] else ""
            )
        L.append(f"- {k}: [{s['title']}]({s['page']}), {s['licence']}{extra}")
    L += ["", "## Pass conditions", "", "| Condition | Result | Number |", "|---|---|---|"]
    for lab, ok, num in verdicts(results):
        L.append(f"| {lab} | {'PASS' if ok else 'FAIL'} | {num} |")
    L += ["", "## Chains", ""]
    kinds = list(results)
    chains = list(next(iter(results.values()))["chains"])
    L.append("| Chain | read | " + " | ".join(kinds) + " |")
    L.append("|---|---|" + "---|" * len(kinds))

    def cell(v):
        nm = ",".join(v["named"]) or "nobody"
        ber = "-" if v["ber_vs_r002"] is None else f"{100 * v['ber_vs_r002']:.0f}%"
        return f"{nm} / {ber} of {v['bits_read']} / {v['presence']:.1f}"

    for cn in chains:
        for rk in ("whole", "whole, offset from picture", "30s", "30s, offset from picture", "20s", "10s"):
            if all(rk in results[k]["chains"].get(cn, {}) for k in kinds):
                L.append(
                    f"| {cn} | {rk} | " + " | ".join(cell(results[k]["chains"][cn][rk]) for k in kinds) + " |"
                )
    L += [
        "",
        "## Quality and time",
        "",
        "| Kind | worst 1 s window | whole | true peak orig -> marked | "
        "loudness change | mark 60 s | read 60 s |",
        "|---|---|---|---|---|---|---|",
    ]
    for k in kinds:
        q = results[k]["quality"]
        cps = q["copies"]
        L.append(
            f"| {k} | {max(c['worst_window_db'] for c in cps)} dB | {max(c['whole_db'] for c in cps)} dB | "
            f"{q['original']['true_peak_dbtp']} -> {max(c['true_peak_dbtp'] for c in cps)} dBTP | "
            f"{max(abs(c['lufs_change']) for c in cps)} LU | {q['time_to_mark_60s_stereo_s']} s | "
            f"{q['time_to_read_60s_s']} s |"
        )
    (work / "results.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


def main() -> None:
    global FF, OPUS_FF
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["fetch", "run", "report"])
    ap.add_argument("work", nargs="?", default="work/audio-bench")
    ap.add_argument("--kinds", nargs="*", default=list(SOURCES))
    ap.add_argument("--opus-ffmpeg", default=shutil.which("ffmpeg"))
    a = ap.parse_args()
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    if a.what == "fetch":
        fetch(work)
        return
    FF = ffmpeg_paths()[0]
    ver = subprocess.run([FF, "-version"], capture_output=True, text=True).stdout.split("\n")[0]
    if a.opus_ffmpeg:
        encs = subprocess.run(
            [a.opus_ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True
        ).stdout
        if "libopus" in encs:
            OPUS_FF = a.opus_ffmpeg
    opus = (
        subprocess.run([OPUS_FF, "-version"], capture_output=True, text=True).stdout.split("\n")[0]
        + " (libopus)"
        if OPUS_FF
        else "no libopus at hand: not run"
    )
    env = dict(ffmpeg=ver.split(" Copyright")[0], opus=opus.split(" Copyright")[0])
    res_path = work / "results.json"
    results = json.loads(res_path.read_text())["results"] if res_path.exists() else {}
    if a.what == "run":
        for kind in a.kinds:
            run_kind(kind, work, results)
            report(work, results, env)
    report(work, results, env)


if __name__ == "__main__":
    main()
