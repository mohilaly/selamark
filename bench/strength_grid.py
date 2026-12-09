"""One hidden-mark setting, put through the attack bench and measured for invisibility.

  uv run python bench/strength_grid.py SOURCE WORKDIR --alpha 0.8 --seg 1.0 [--tiles 8] [--pre-filter F]
                                       [--no-quality] [--encoder nvenc] [--crf 30] [--card-size 200] [--lines]
                                       [--copies-only | --reuse | --collect]

Makes four copies of SOURCE at that strength, segment length and number of parts across and down
(`--tiles`: 2 is the classic pattern, 8 the fine one; a fixed key, so every setting of one pattern
marks the same bits), runs `bench/run_bench.py` on them with an unmarked encode as the control,
and compares a copy with no visible name against that unmarked encode (VMAF, PSNR, SSIM; needs
an ffmpeg with libvmaf). Everything lands in WORKDIR/a<alpha>_s<seg>[_t<tiles>]/; `result.json` there is the
summary. WORKDIR/plain.mp4, the unmarked encode, is made once and shared by every setting.
`--encoder` and `--crf` make the copies as the app's encoder and Quality choices do (the folder's
name then says so, and the quality figures compare a copy with the unmarked encode at x264, CRF 17,
so they include what the encoder and the Quality cost). `--card-size` makes the visible name that
many percent of its usual size: the hidden mark is left out under the name, so a large one leaves it
less of the picture; `--lines` adds a header above the name and a footer bar, which take more.
An encoder only another machine has (VideoToolbox, on a Mac): run there with `--copies-only`, which
makes the copies and stops; bring the setting's folder over, and run here with `--reuse`, which
benches the copies that are in it against SOURCE (the same file: its SHA-256 is checked).
`--collect` writes `result.json` for a bench that ran to its end after this script was stopped: it
runs no case again, it reads the bench's own report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sela_mark.embed import Manifest, Settings, embed, sha256  # noqa: E402
from sela_mark.video import ENCODERS  # noqa: E402

NAMES = ["Test Alpha", "Test Bravo", "Test Charlie", "Test Delta"]
KEY = hashlib.sha256(b"selamark bench: strength grid").digest()


def plain_encode(source: Path, chain: str, out: Path) -> None:
    """The source through the same filters and encoder as a copy, with no mark and no name."""
    tmp = out.with_suffix(".part.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-vf",
            chain,
            "-an",
            *ENCODERS["x264"](17),
            "-pix_fmt",
            "yuv420p",
            str(tmp),
        ],
        check=True,
    )
    tmp.replace(out)


def quality(marked: Path, plain: Path, folder: Path) -> dict:
    """VMAF, PSNR (luma) and SSIM of `marked` against `plain`, frame by frame."""
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(marked),
            "-i",
            str(plain),
            "-lavfi",
            "[0:v][1:v]libvmaf=feature=name=psnr|name=float_ssim:log_fmt=json:log_path=vmaf.json:n_threads=8",
            "-f",
            "null",
            "-",
        ],
        check=True,
        cwd=folder,
    )
    frames = json.loads((folder / "vmaf.json").read_text(encoding="utf-8"))["frames"]
    col = lambda k: [f["metrics"][k] for f in frames]  # noqa: E731
    mean = lambda v: sum(v) / len(v)  # noqa: E731
    vmaf, psnr, ssim = col("vmaf"), col("psnr_y"), col("float_ssim")
    return dict(
        frames=len(frames),
        vmaf=round(mean(vmaf), 2),
        vmaf_lowest_frame=round(min(vmaf), 2),
        vmaf_1pct=round(sorted(vmaf)[len(vmaf) // 100], 2),
        psnr=round(mean(psnr), 2),
        psnr_lowest_frame=round(min(psnr), 2),
        ssim=round(mean(ssim), 4),
    )


def made_elsewhere(keys: Path, source: Path) -> Path:
    """The key file of copies made on another machine, now naming SOURCE here as their original."""
    path = next(
        p for p in keys.glob("*.manifest.json") if not p.name.startswith("._")
    )  # not macOS's side files
    m = Manifest.load(path)
    if sha256(source) != m.source_sha256:
        raise SystemExit(f"{source} is not the file these copies were made from")
    m.source = str(source.resolve())
    path.unlink()
    m.save(path)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("workdir", type=Path)
    ap.add_argument("--alpha", type=float, required=True)
    ap.add_argument("--seg", type=float, default=1.0)
    ap.add_argument("--tiles", type=int, default=2, help="parts of the picture across, and as many down")
    ap.add_argument("--pre-filter")
    ap.add_argument("--no-quality", action="store_true")
    ap.add_argument("--encoder", default="x264", choices=sorted(ENCODERS))
    ap.add_argument("--crf", type=int, default=17)
    ap.add_argument("--card-size", type=int, default=100)
    ap.add_argument("--lines", action="store_true", help="a header above the name and a footer bar")
    ap.add_argument("--only", nargs="*", help="bench cases to run (default: all)")
    ap.add_argument("--copies-only", action="store_true", help="make the copies, and stop before the bench")
    ap.add_argument("--reuse", action="store_true", help="bench the copies already in the setting's folder")
    ap.add_argument("--collect", action="store_true", help="write result.json from a bench that already ran")
    a = ap.parse_args()
    tag = (
        f"a{a.alpha:g}_s{a.seg:g}"
        + ("" if a.tiles == 2 else f"_t{a.tiles}")
        + ("" if (a.encoder, a.crf) == ("x264", 17) else f"_{a.encoder}_crf{a.crf}")
        + ("" if a.card_size == 100 else f"_card{a.card_size}")
        + ("_lines" if a.lines else "")
    )
    run = a.workdir / tag
    run.mkdir(parents=True, exist_ok=True)
    s = Settings(
        seg_seconds=a.seg,
        tiles_x=a.tiles,
        tiles_y=a.tiles,
        alpha=a.alpha,
        pre_filter=a.pre_filter,
        encoder=a.encoder,
        crf=a.crf,
        card_size=a.card_size,
        header="Private copy for" if a.lines else None,
        footer="Private copy for {name} · not to be shared" if a.lines else None,
    )
    t0 = time.time()
    if a.reuse or a.collect:
        manifest = made_elsewhere(run / "keys", a.source)
        q = None if a.no_quality else made_elsewhere(run / "quality_keys", a.source)
    else:
        manifest = embed(a.source, run / "copies", NAMES, "grid", s, run / "keys", key=KEY)
        print(f"{tag}: copies made in {time.time() - t0:.0f} s", flush=True)
        q = (
            None
            if a.no_quality
            else embed(
                a.source,
                run / "quality",
                NAMES[:1],
                "quality",
                s,
                run / "quality_keys",
                visible=False,
                key=KEY,
            )
        )
    if a.copies_only:
        return 0
    m = Manifest.load(manifest)
    plain = a.workdir / "plain.mp4"
    if not plain.exists():
        plain_encode(a.source, m.chain, plain)
    out: dict = dict(
        alpha=a.alpha,
        seg_seconds=a.seg,
        tiles=a.tiles,
        encoder=a.encoder,
        crf=a.crf,
        card_size=a.card_size,
        n_bits=m.n_bits,
        excluded=m.exclude,
    )
    if not a.no_quality:
        t1 = time.time()
        marked = run / "quality" / Manifest.load(q).recipients[0].file
        out["quality"] = quality(marked, plain, run)
        print(f"{tag}: quality {out['quality']} ({time.time() - t1:.0f} s)", flush=True)
    cmd = [
        sys.executable,
        str(Path(__file__).with_name("run_bench.py")),
        str(manifest),
        str(run / "copies"),
        str(run),
        "--negative",
        str(plain),
    ]
    if a.only:
        cmd += ["--only", *a.only]
    code = 0 if a.collect else subprocess.run(cmd).returncode
    rows = json.loads((run / "bench_report.json").read_text(encoding="utf-8"))
    out.update(
        passed=sum(r["ok"] for r in rows),
        cases=len(rows),
        failed=[r["attack"] for r in rows if not r["ok"]],
        seconds=None if a.collect else round(time.time() - t0),
    )
    (run / "result.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"{tag}: {out['passed']} of {out['cases']} passed; failed: {out['failed'] or 'none'}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
