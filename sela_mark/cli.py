"""selamark: make fingerprinted copies, and find whose copy leaked.

selamark embed  SOURCE --names "A" "B" --job NAME --out DIR --keys KEYDIR [--header ...] [--footer ...] [--card-... ...]
selamark detect MANIFEST SUSPECT [--original SOURCE] [--tests N] [--json OUT]
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .checks import record_check
from .detect import detect
from .embed import Manifest, Settings, check_card, embed
from .errors import OriginalDiffers, UnreadableVideo
from .progress import Cancelled, Progress
from .video import ENCODERS

VERDICT = {
    "exact copy": "Exact copy: the file is byte-for-byte the copy issued to {who}.",
    "match": "Matches the copy issued to {who}.",
    "no match": "No match: this job's hidden mark is in the file, but it fits no issued copy "
    "(for example, many copies mixed together).",
    "mark not found": "Mark not found: nobody named and nobody cleared. The file may be unmarked, "
    "from another job, or the mark may have been destroyed.",
    "not enough evidence": "Not enough evidence: too little of the mark survived to name anyone, "
    "and nobody is cleared either.",
}


class ProgressLines:
    """One line per stage and per 5% of the job."""

    def __init__(self):
        self.shown = None

    def __call__(self, p: Progress) -> None:
        key = (p.stage, int(p.done * 20))
        if key != self.shown:
            self.shown = key
            print(f"  [{p.stage}] {p.done:.0%}", flush=True)
        if p.message:
            print(f"  {p.message}", flush=True)


@contextmanager
def ctrl_c_cancels():
    """Ctrl+C (or Ctrl+Break) sets the cancel token, so the job stops at the next frame and
    removes what it made; a second press stops at once."""
    stop = threading.Event()
    sigs = [signal.SIGINT] + ([signal.SIGBREAK] if hasattr(signal, "SIGBREAK") else [])
    before = {sig: signal.getsignal(sig) for sig in sigs}

    def cancel(signum, frame):
        print("\nCancelling... (press again to stop at once)", flush=True)
        stop.set()
        for sig in sigs:
            signal.signal(sig, before[sig])

    for sig in sigs:
        signal.signal(sig, cancel)
    try:
        yield stop
    finally:
        for sig in sigs:
            signal.signal(sig, before[sig])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="selamark")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("embed", help="make one marked copy per recipient")
    e.add_argument("source", type=Path)
    e.add_argument("--names", nargs="+", help="recipient names, in order")
    e.add_argument("--names-file", type=Path, help="text file, one recipient per line")
    e.add_argument("--job", required=True, help="short job name, used in file names")
    e.add_argument("--out", type=Path, required=True, help="folder for the copies")
    e.add_argument(
        "--keys",
        type=Path,
        required=True,
        help="private folder for the manifest (holds the secret key); not the --out folder",
    )
    e.add_argument("--seg-seconds", type=float, default=1.0, help="how often the hidden pattern changes")
    e.add_argument(
        "--tiles",
        type=int,
        default=2,
        choices=range(1, 17),
        metavar="N",
        help="parts of the picture across, and as many down, each carrying a bit of the code: 2 is the "
        "classic pattern; the app's fine pattern is --tiles 8 --seg-seconds 0.5",
    )
    e.add_argument("--alpha", type=float, default=1.2)
    e.add_argument(
        "--pre-filter", help="ffmpeg filter for the source first, e.g. delogo=x=1:y=238:w=262:h=40"
    )
    e.add_argument("--header")
    e.add_argument("--footer", help="bottom-bar line; {name} is replaced")
    e.add_argument("--no-visible", action="store_true", help="hidden mark only")
    e.add_argument(
        "--card-position",
        nargs=2,
        type=float,
        metavar=("X", "Y"),
        default=(17.6, 51.25),
        help="the name's centre, in percent of the width and of the height (17.6 51.25)",
    )
    e.add_argument(
        "--card-one-side", action="store_true", help="one name only, not a second mirrored opposite"
    )
    e.add_argument(
        "--card-size", type=int, default=100, help="percent; at 100 the name is 11%% of the height"
    )
    e.add_argument("--card-opacity", type=int, default=41, help="percent, the name's own")
    e.add_argument(
        "--card-show",
        nargs=2,
        type=float,
        metavar=("SECONDS", "EVERY"),
        help="the card comes and goes: shown this long at the start of every such stretch (default: always)",
    )
    e.add_argument(
        "--card-fade",
        type=float,
        default=0.5,
        help="seconds a card that comes and goes fades in and out over",
    )
    e.add_argument("--encoder", choices=list(ENCODERS), default="x264")
    e.add_argument("--crf", type=int, default=17)
    e.add_argument("--parallel", type=int, default=8, help="encoders fed by one decode")
    e.add_argument(
        "--no-reference",
        action="store_true",
        help="save no small encrypted reference of the film beside the manifest (a trace then needs "
        "the original film)",
    )

    d = sub.add_parser("detect", help="say whose copy a suspect file is")
    d.add_argument("manifest", type=Path)
    d.add_argument("suspect", type=Path)
    d.add_argument("--original", type=Path)
    d.add_argument("--frames-per-segment", type=int, default=6)
    d.add_argument(
        "--epsilon",
        type=float,
        default=1e-6,
        help="allowed chance of naming anyone whose copy was not used, over all tests",
    )
    d.add_argument(
        "--tests",
        type=int,
        default=1,
        help="how many suspect files you will check in total; epsilon is split between them",
    )
    d.add_argument("--force", action="store_true", help="go on even if the original's hash differs")
    d.add_argument("--json", type=Path)

    a = ap.parse_args(argv)
    try:
        with ctrl_c_cancels() as stop:
            return run(ap, a, stop)
    except Cancelled:
        print("Cancelled. Nothing was kept.", flush=True)
        return 130


def run(ap: argparse.ArgumentParser, a: argparse.Namespace, stop: threading.Event) -> int:
    t0 = time.time()
    if a.cmd == "embed":
        names = list(a.names or [])
        if a.names_file:
            names += [
                ln.strip() for ln in a.names_file.read_text(encoding="utf-8").splitlines() if ln.strip()
            ]
        if not names:
            ap.error("give --names or --names-file")
        show, every = a.card_show or (0.0, 0.0)
        s = Settings(
            seg_seconds=a.seg_seconds,
            tiles_x=a.tiles,
            tiles_y=a.tiles,
            alpha=a.alpha,
            pre_filter=a.pre_filter,
            header=a.header,
            footer=a.footer,
            encoder=a.encoder,
            crf=a.crf,
            parallel=a.parallel,
            card_x=round(a.card_position[0] / 100, 6),
            card_y=round(a.card_position[1] / 100, 6),
            card_both=not a.card_one_side,
            card_size=a.card_size,
            card_opacity=a.card_opacity,
            card_show_s=show,
            card_every_s=every,
            card_fade_s=a.card_fade,
            save_reference=not a.no_reference,
        )
        try:
            check_card(s)
        except ValueError as e:
            ap.error(str(e))
        path = embed(
            a.source,
            a.out,
            names,
            a.job,
            s,
            a.keys,
            visible=not a.no_visible,
            progress=ProgressLines(),
            cancel=stop,
        )
        print(f"Done in {time.time() - t0:.0f} s. Manifest (secret: keep it off shared drives): {path}")
        return 0

    def read(reference: Path | None = None):
        return detect(
            a.manifest,
            a.suspect,
            a.original,
            a.frames_per_segment,
            a.epsilon,
            a.tests,
            a.force,
            progress=ProgressLines(),
            cancel=stop,
            reference=reference,
        )

    why_reference = "the original film was not found"
    try:
        res = read()
    except (OriginalDiffers, UnreadableVideo) as e:
        # A file is where the original was, but it is not the job's film or can't be read: the job's
        # saved reference stands in for it, as in the app's search (--force reads a file that differs).
        m = Manifest.load(a.manifest)
        original = Path(a.original or m.source)
        usable = not a.force if isinstance(e, OriginalDiffers) else Path(e.path) == original
        if m.reference is None or not usable:
            raise
        why_reference = f"the file at {original} " + (
            "is not the film the copies were made from" if isinstance(e, OriginalDiffers) else "can't be read"
        )
        print(
            f"The original film could not be used ({why_reference}); reading the job's saved reference instead."
        )
        from .reference import opened

        with opened(a.manifest) as ref:
            res = read(ref)
    if res.verdict != "exact copy":
        print(f"\nUsable bits: {res.usable_bits} of {res.total_bits}")
        print(f"{'recipient':28s} {'z':>7s} {'bits agree':>10s} {'log10 bound':>12s}  verdict")
        for r in res.rows:
            print(
                f"{r['name'][:28]:28s} {r['z']:7.2f} {r['bit_agreement']:10.1%} "
                f"{r['log10_false_alarm_bound']:12.1f}  {'MATCH' if r['accused'] else '-'}"
            )
    if res.used_reference:
        print(f"\nRead against the job's saved reference, because {why_reference}.")
    print("\n" + VERDICT[res.verdict].format(who=", ".join(res.accused)))
    if res.verdict == "match":
        print(
            f"Chance this names anyone whose copy was not used: at most {res.epsilon:g}, for this one "
            f"pre-registered check (budget split over {res.tests} test(s)). Choose the suspect files "
            "and epsilon before running; re-running with other settings uses up more of the budget."
        )
    if res.verdict != "exact copy":
        print(f"Mark presence: {res.presence:.1f} (found above 5)")
    rec, n_checks = record_check(a.manifest, a.suspect, res, a.original, a.force, a.frames_per_segment)
    if n_checks > a.tests:
        print(
            f"WARNING: {n_checks} checks are recorded against this manifest but --tests is {a.tests}; "
            f"the stated error chance holds only with --tests {n_checks} or more."
        )
    print(f"({time.time() - t0:.0f} s)")
    if a.json:
        out = {k: v for k, v in res.__dict__.items() if k != "evidence"}
        a.json.write_text(json.dumps({**out, **rec}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
