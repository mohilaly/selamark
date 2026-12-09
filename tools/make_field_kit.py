"""Make a field-test kit: a short excerpt of a film marked for three test names, in a folder a
person can use with no app open, and the job's key kept apart in a store of its own (never the
app's keys folder, never beside the copies). tools/field_test_trace.py traces what they add.

    uv run python tools/make_field_kit.py SOURCE --start SECONDS [--seconds 180] [--kit DIR] [--store DIR]
        [--encoder x264|videotoolbox|nvenc]

The excerpt is cut from SOURCE without re-encoding (from the keyframe at or before --start) into
STORE/source/, and is the job's source. The copies are made as the Mark page makes them (visible
name, default quality), with a fresh secret key as for any job (it marks real footage): the trace
reads it from the store's key file.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

NAMES = ("Test A", "Test B", "Test C")
JOB = "FieldTest"
DEFAULT_KIT = Path("~/Desktop/selamark field test")

README = """selamark field test

This folder holds three copies of a {minutes}-minute piece of the film, one per test name.
Each copy shows its name on screen and carries a hidden mark:

    {a}: {a_file}
    {b}: {b_file}
    {c}: {c_file}

Please do these three things and leave every new file in this folder. Do not rename, move or
edit the three copies.

1. Phone recording. Play the {b} copy full screen on a laptop or a TV. Hold your phone in your
   hand and record about 60 seconds of the screen, the way someone would film it. Put the
   phone's video in this folder (AirDrop or copy it to this computer, then move it here).

2. WhatsApp. Send the {c} copy to yourself on WhatsApp as a normal video, not as a document.
   Save the video you receive into this folder.

3. Blind look. Show the three copies to two people. Ask each one: "Do you notice anything in
   the picture besides the name?" Write down what each person says (a note in this folder is
   fine).

When you are done, tell the person who gave you this folder. They trace every new file in it
(tools/field_test_trace.py), which says whose copy it was and how sure it is. The key for this
test is kept elsewhere on this computer; there is nothing to do with it.
"""


def default_store() -> Path:
    """Beside the app's own data, never inside its keys folder."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    else:
        base = Path.home() / ".local" / "share"
    return base / "SELA" / "selamark-field-test"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", type=Path)
    ap.add_argument("--start", type=float, required=True)
    ap.add_argument("--seconds", type=float, default=180.0)
    ap.add_argument("--kit", type=Path, default=DEFAULT_KIT)
    ap.add_argument("--store", type=Path, default=default_store())
    ap.add_argument("--encoder", default="x264")
    a = ap.parse_args()

    from sela_mark.embed import embed, output_names
    from sela_mark.video import ffmpeg_paths
    from selamark_app.engine import settings_for
    from selamark_app.model import MarkJob

    kit, store = a.kit.expanduser(), a.store.expanduser()
    if kit.exists() and any(kit.iterdir()):
        raise SystemExit(f"{kit} is not empty: a kit is made once (remove it to make it again)")
    for d in (kit, store / "keys", store / "source", store / "cache"):
        d.mkdir(parents=True, exist_ok=True)
    job = f"{JOB}_{date.today():%Y%m%d}"
    excerpt = store / "source" / f"{job}_source.mp4"
    subprocess.run(
        [
            ffmpeg_paths()[0],
            "-v",
            "error",
            "-y",
            "-ss",
            f"{a.start:.3f}",
            "-i",
            str(a.source),
            "-t",
            f"{a.seconds:.3f}",
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c",
            "copy",
            str(excerpt),
        ],
        check=True,
    )
    mj = MarkJob(excerpt, job, NAMES, kit, store / "keys", encoder=a.encoder)
    t0 = time.monotonic()
    manifest = embed(excerpt, kit, list(NAMES), job, settings_for(mj), store / "keys", visible=True)
    files = dict(zip(NAMES, (f for _, f in output_names(job, list(NAMES)))))
    (kit / "README.txt").write_text(
        README.format(
            minutes=round(a.seconds / 60),
            a=f'"{NAMES[0]}"',
            b=f'"{NAMES[1]}"',
            c=f'"{NAMES[2]}"',
            a_file=files[NAMES[0]],
            b_file=files[NAMES[1]],
            c_file=files[NAMES[2]],
        ),
        encoding="utf-8",
    )
    print(
        f"kit: {kit}\nkey: {manifest}\nsource: {excerpt}\nrender: {time.monotonic() - t0:.1f} s ({a.encoder})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
