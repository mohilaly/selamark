"""Attack the copies of one job and check the detector names the right people.

  uv run python bench/run_bench.py MANIFEST COPIES WORKDIR [--only NAME ...] [--negative FILE]

Makes every attack afresh in WORKDIR/attacks/ and writes WORKDIR/bench_report.md.
Recipients r001..r004 must exist.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sela_mark.detect import detect  # noqa: E402
from sela_mark.embed import Manifest  # noqa: E402

X264 = ["-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-an"]

# name: (inputs (recipient ids), filter, extra encoder args, expected accused ids, what it shows)
ATTACKS = {
    "clean": (["r001"], None, ["-crf", "18"], ["r001"], "the copy as delivered, re-encoded"),
    "whatsapp": (["r002"], "scale=640:-2", ["-b:v", "350k"], ["r002"], "WhatsApp-like: 640 px, 350 kbps"),
    "tiny_150k": (["r003"], "scale=426:-2", ["-b:v", "150k"], ["r003"], "426 px at 150 kbps"),
    "crop_stretch": (
        ["r004"],
        "crop=iw*0.78:ih*0.8:iw*0.1:ih*0.08,scale=854:480",
        ["-crf", "26"],
        ["r004"],
        "22% crop, stretched back to full frame",
    ),
    "trim_50s": (["r001"], None, ["-ss", "70", "-t", "50", "-crf", "26"], ["r001"], "a 50 s excerpt"),
    "trim_20s": (["r002"], None, ["-ss", "100", "-t", "20", "-crf", "26"], ["r002"], "a 20 s excerpt"),
    "trim_10s": (["r001"], None, ["-ss", "100", "-t", "10", "-crf", "26"], ["r001"], "a 10 s excerpt"),
    "trim_5s": (["r002"], None, ["-ss", "100", "-t", "5", "-crf", "26"], ["r002"], "a 5 s excerpt"),
    "trim_2s": (["r003"], None, ["-ss", "100", "-t", "2", "-crf", "26"], ["r003"], "a 2 s excerpt"),
    "fps30": (["r003"], "fps=30", ["-crf", "26"], ["r003"], "converted to 30 fps"),
    "mirror_rotate": (
        ["r004"],
        "hflip,rotate=2*PI/180:fillcolor=black,scale=720:-2",
        ["-crf", "26"],
        ["r004"],
        "mirrored, rotated 2 degrees, rescaled",
    ),
    "camcord_sim": (
        ["r001"],
        "pad=iw*1.3:ih*1.3:(ow-iw)/2:(oh-ih)/2,"
        "perspective=x0=40:y0=30:x1=W-20:y1=55:x2=25:y2=H-40:x3=W-60:y3=H-15:sense=destination,"
        "gblur=sigma=1.4,eq=gamma=1.25:contrast=0.85:brightness=0.04:saturation=0.8,"
        "vignette=PI/4,noise=alls=7:allf=t,fps=30,scale=1280:720",
        ["-b:v", "900k"],
        ["r001"],
        "simulated phone recording: keystone, blur, gamma, vignette, grain, 30 fps",
    ),
    "camcord_20s": (
        ["r004"],
        None,
        ["-ss", "100", "-t", "20", "-b:v", "900k"],
        ["r004"],
        "20 s of the simulated phone recording",
    ),
    "speed_1.1x": (["r002"], "setpts=PTS/1.1,fps=24", ["-crf", "26"], ["r002"], "played 10% faster"),
    "crop_fps": (
        ["r003"],
        "crop=iw*0.85:ih*0.85:iw*0.05:ih*0.1,scale=640:-2,fps=25",
        ["-b:v", "500k"],
        ["r003"],
        "15% crop, 640 px, 25 fps, 500 kbps together",
    ),
    "hevc": (
        ["r004"],
        "scale=640:-2",
        ["-c:v", "libx265", "-crf", "30"],
        ["r004"],
        "re-compressed with another codec (HEVC/x265), 640 px",
    ),
    "names_blacked": (
        ["r001"],
        "blackout",
        ["-crf", "23"],
        ["r001"],
        "visible names and footer covered with black boxes",
    ),
    "subtitles": (["r002"], "subs", ["-crf", "23"], ["r002"], "burned-in two-line subtitles"),
    "logo_handle": (
        ["r003"],
        "logo",
        ["-crf", "23"],
        ["r003"],
        "a channel logo and social handle stamped on",
    ),
    "collude_avg2": (
        ["r001", "r002"],
        "blend",
        ["-crf", "24"],
        ["r001", "r002"],
        "two recipients average their copies",
    ),
    "collude_swap2": (
        ["r003", "r004"],
        "swap",
        ["-crf", "24"],
        ["r003", "r004"],
        "two recipients alternate 5 s pieces of their copies",
    ),
    "collude_avg3": (
        ["r001", "r002", "r003"],
        "mix3",
        ["-crf", "24"],
        ["r001", "r002", "r003"],
        "three recipients average their copies (at least one should be named)",
    ),
}


def _bold_font(size: int):
    """A bold sans-serif of this machine: Arial Bold where it is installed, else DejaVu Sans Bold."""
    from PIL import ImageFont

    for name in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise SystemExit("the overlay cases need Arial Bold or DejaVu Sans Bold installed")


def _overlay_png(kind: str, w: int, h: int, out: Path) -> None:
    """Burned-in subtitles or a logo plus handle, drawn as a leaker or a re-uploader would."""
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = _bold_font(max(12, h // 18))
    if kind == "subs":
        for i, line in enumerate(("I never said I would come back here,", "not after what they did to us.")):
            d.text(
                (w / 2, h * (0.78 + 0.07 * i)),
                line,
                font=f,
                anchor="mm",
                fill=(255, 255, 255, 255),
                stroke_width=2,
                stroke_fill=(0, 0, 0, 255),
            )
    else:
        d.rounded_rectangle((w * 0.80, h * 0.04, w * 0.97, h * 0.16), radius=h // 40, fill=(220, 30, 40, 230))
        d.text((w * 0.885, h * 0.10), "LEAKS", font=f, anchor="mm", fill=(255, 255, 255, 255))
        d.text(
            (w * 0.03, h * 0.95),
            "@moviez_hub_hd  t.me/moviez",
            font=f,
            anchor="lm",
            fill=(255, 255, 255, 200),
        )
    im.save(out)


def make_attack(name: str, m: Manifest, copies: Path, out: Path) -> None:
    ids, vf, extra, *_ = ATTACKS[name]
    if name == "camcord_20s":
        vf = ATTACKS["camcord_sim"][1]
    files = [str(copies / next(r.file for r in m.recipients if r.id == i)) for i in ids]
    cmd = ["ffmpeg", "-v", "error", "-y"]
    pre = [a for a in extra if a in ("-ss", "-t")]
    if "-ss" in extra:
        k = extra.index("-ss")
        cmd += ["-ss", extra[k + 1]]
    for f in files:
        cmd += ["-i", f]
    if "-t" in extra:
        k = extra.index("-t")
        cmd += ["-t", extra[k + 1]]
    rest = [
        a
        for i, a in enumerate(extra)
        if a not in ("-ss", "-t") and (i == 0 or extra[i - 1] not in ("-ss", "-t"))
    ]
    if vf == "blend":
        cmd += ["-filter_complex", "[0:v][1:v]blend=all_mode=average"]
    elif vf == "swap":
        cmd += ["-filter_complex", "[0:v][1:v]blend=all_expr='if(lt(mod(T\\,10)\\,5)\\,A\\,B)'"]
    elif vf == "mix3":
        cmd += ["-filter_complex", "[0:v][1:v][2:v]mix=inputs=3"]
    elif vf == "blackout":
        cmd += [
            "-vf",
            ",".join(
                f"drawbox=x=iw*{x0}:y=ih*{y0}:w=iw*{x1 - x0}:h=ih*{y1 - y0}:color=black:t=fill"
                for x0, y0, x1, y1 in m.exclude
            ),
        ]
    elif vf in ("subs", "logo"):
        png = out.with_suffix(".png")
        _overlay_png(vf, m.width, m.height, png)
        cmd[cmd.index(files[0]) + 1 : cmd.index(files[0]) + 1] = ["-loop", "1", "-i", str(png)]
        cmd += ["-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1"]
    elif vf:
        cmd += ["-vf", vf]
    del pre
    cmd += X264 + rest + [str(out)]
    subprocess.run(cmd, check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path)
    ap.add_argument("copies", type=Path)
    ap.add_argument("workdir", type=Path)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--negative", type=Path, help="an unmarked file of the same source (negative control)")
    a = ap.parse_args()
    m = Manifest.load(a.manifest)
    copies = a.copies
    att = a.workdir / "attacks"
    att.mkdir(parents=True, exist_ok=True)
    rows = []
    names = a.only or list(ATTACKS)
    cases = [(n, ATTACKS[n][3], ATTACKS[n][4]) for n in names]
    if a.negative:
        cases.append(
            ("negative_unmarked", [], "an unmarked encode of the same source (nobody should be named)")
        )
    for name, expect, what in cases:
        if name == "negative_unmarked":
            out = a.negative
        else:
            out = att / f"{name}.mp4"
            out.unlink(missing_ok=True)  # always made afresh from these copies
            make_attack(name, m, copies, out)
        t0 = time.time()
        res = detect(a.manifest, out, log=lambda *_: None)
        dt = time.time() - t0
        acc = {r["id"] for r in res.rows if r["accused"]}
        exp = set(expect)
        wrong = acc - exp
        if name.startswith("collude_avg3"):
            ok = bool(acc & exp) and not wrong
        else:
            ok = acc == exp
        ok = ok and res.verdict == ("match" if exp else "mark not found")
        top = res.rows[0]
        rows.append(
            dict(
                attack=name,
                what=what,
                ok=ok,
                accused=sorted(acc),
                expected=sorted(exp),
                wrongly_accused=sorted(wrong),
                usable=f"{res.usable_bits}/{res.total_bits}",
                best_z=round(top["z"], 2),
                verdict=res.verdict,
                presence=round(res.presence, 1),
                best_log10_bound=round(top["log10_false_alarm_bound"], 1),
                zs={r["id"]: round(r["z"], 2) for r in res.rows},
                seconds=round(dt),
            )
        )
        print(
            f"{name:16s} {'PASS' if ok else 'FAIL'}  accused={sorted(acc)} expected={sorted(exp)} "
            f"{res.verdict} usable={res.usable_bits}/{res.total_bits} z={rows[-1]['zs']} ({dt:.0f}s)",
            flush=True,
        )
    (a.workdir / "bench_report.json").write_text(json.dumps(rows, indent=2, default=str))
    lines = [
        "| Attack | What | Result | Named | Usable bits | z of each recipient | Verdict | log10 false-alarm bound of the top match |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['attack']} | {r['what']} | {'PASS' if r['ok'] else 'FAIL'} | {', '.join(r['accused']) or 'nobody'} "
            f"| {r['usable']} | {r['zs']} | {r['verdict']} | {r['best_log10_bound']} |"
        )
    passed = sum(r["ok"] for r in rows)
    lines.append(f"\n{passed} of {len(rows)} passed.")
    (a.workdir / "bench_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n{passed} of {len(rows)} passed.")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
