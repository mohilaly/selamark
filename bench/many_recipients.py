"""One job with many recipients: are the right people named, and nobody else, at scale?

  uv run python bench/many_recipients.py WORKDIR [--n 100] [--encoder nvenc]

Makes a 60 s synthetic clip, N marked copies (visible names on), then leaks: three single
copies squeezed WhatsApp-style, one two-person average, one unmarked encode. Writes
WORKDIR/many_report.md.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sela_mark.detect import detect  # noqa: E402
from sela_mark.embed import Manifest, Settings, embed  # noqa: E402

WA = ["-vf", "scale=640:-2", "-c:v", "libx264", "-b:v", "350k", "-an"]


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir", type=Path)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--encoder", default="x264")
    a = ap.parse_args()
    wd = a.workdir
    for sub in ("copies", "keys", "leaks"):
        shutil.rmtree(wd / sub, ignore_errors=True)
    wd.mkdir(parents=True, exist_ok=True)
    src = wd / "synthetic_src.mp4"
    ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=1280x720:r=24:d=60",
        "-f",
        "lavfi",
        "-i",
        "cellauto=s=1280x720:r=24:rule=110",
        "-filter_complex",
        "[0][1]blend=all_mode=overlay,noise=alls=4:allf=t,hue=H=2*PI*t/13,"
        "eq=brightness='0.1*sin(t)':eval=frame",
        "-t",
        "60",
        "-c:v",
        "libx264",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
        src,
    )
    names = [f"Person {i:03d}" for i in range(1, a.n + 1)]
    t0 = time.time()
    man = embed(
        src,
        wd / "copies",
        names,
        "many",
        Settings(encoder=a.encoder, header="Private copy for", footer="Private copy for {name}"),
        wd / "keys",
    )
    t_embed = time.time() - t0
    m = Manifest.load(man)
    f = {r.id: wd / "copies" / r.file for r in m.recipients}
    (wd / "leaks").mkdir()
    cases = []
    for rid in ("r007", "r050", f"r{a.n:03d}"):
        out = wd / "leaks" / f"wa_{rid}.mp4"
        ff("-i", f[rid], *WA, out)
        cases.append((out.name, out, {rid}))
    out = wd / "leaks" / "avg_r020_r021.mp4"
    ff(
        "-i",
        f["r020"],
        "-i",
        f["r021"],
        "-filter_complex",
        "[0:v][1:v]blend=all_mode=average,scale=640:-2",
        "-c:v",
        "libx264",
        "-b:v",
        "500k",
        "-an",
        out,
    )
    cases.append((out.name, out, {"r020", "r021"}))
    out = wd / "leaks" / "unmarked.mp4"
    ff("-i", src, *WA, out)
    cases.append((out.name, out, set()))

    rows, ok_all = [], True
    for name, path, exp in cases:
        res = detect(man, path, log=lambda *_: None)
        acc = {r["id"] for r in res.rows if r["accused"]}
        innocent = [r["log10_false_alarm_bound"] for r in res.rows if r["id"] not in exp]
        # A mixed copy: the code promises at least one of the group and never an innocent.
        ok = (bool(acc & exp) and acc <= exp) if len(exp) > 1 else acc == exp
        ok = ok and res.verdict == ("match" if exp else "mark not found")
        ok_all &= ok
        rows.append(
            dict(
                leak=name,
                ok=ok,
                expected=sorted(exp),
                named=sorted(acc),
                verdict=res.verdict,
                usable=f"{res.usable_bits}/{res.total_bits}",
                best_innocent_log10_bound=round(min(innocent), 2),
                guilty_log10_bounds=[
                    round(r["log10_false_alarm_bound"], 1) for r in res.rows if r["id"] in exp
                ],
            )
        )
        print(rows[-1], flush=True)
    lines = [
        f"{a.n} recipients, 60 s 720p synthetic clip, encoder {a.encoder}; embed took {t_embed:.0f} s.",
        "",
        "| Leak | Result | Expected | Named | Verdict | Usable bits | log10 bound, guilty | Lowest log10 bound among innocents |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['leak']} | {'PASS' if r['ok'] else 'FAIL'} | {', '.join(r['expected']) or 'nobody'} | "
            f"{', '.join(r['named']) or 'nobody'} | {r['verdict']} | {r['usable']} | {r['guilty_log10_bounds']} | "
            f"{r['best_innocent_log10_bound']} |"
        )
    lines.append(
        f"\nAccuse only below log10 bound {(-6 - __import__('math').log10(a.n)):.1f} (epsilon 1e-6 over {a.n} people)."
    )
    (wd / "many_report.md").write_text("\n".join(lines), encoding="utf-8")
    (wd / "many_report.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
