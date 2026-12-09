"""Times a search on a large file in the real window, offscreen: how long each step takes, the
first time and again (hash and tracks kept), and how long the window's event loop ever waits
while the engine works (a frozen window would show as a long wait).

    uv run python tools/search_timing.py WORKDIR [--gb 2]

Makes a 1080p source, a job of two copies (NVENC if present, else x264), a re-encode of one copy at
a bitrate that makes it about --gb gigabytes, and another film of the same size. Writes
WORKDIR/search-timing.json.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QElapsedTimer, QSettings, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sela_mark.video import available_encoders  # noqa: E402
from selamark_app import theme  # noqa: E402
from selamark_app.main_window import MainWindow  # noqa: E402
from selamark_app.store import Store  # noqa: E402

SECONDS = 180


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("--gb", type=float, default=2.0)
    a = ap.parse_args()
    d = a.work.resolve()
    d.mkdir(parents=True, exist_ok=True)
    src = d / "Feature.mp4"
    if not src.exists():
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s=1920x1080:r=24:d={SECONDS}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={SECONDS}",
            "-vf",
            "noise=alls=4:allf=t",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(src),
        )
    rate = f"{round(a.gb * 8e3 / SECONDS)}M"

    QCoreApplication.setOrganizationName("SELA")
    QCoreApplication.setApplicationName("selamark-timing")
    app = QApplication.instance() or QApplication(["selamark"])
    theme.apply(app)
    state = d / "state"
    store = Store(QSettings(str(state / "settings.ini"), QSettings.Format.IniFormat), state / "data")
    store.save_prefs(replace(store.default_prefs(), copies_dir=d / "copies", keys_dir=d / "keys"))
    w = MainWindow(store, detect_encoders=False)
    w.resize(1600, 1000)
    w.show()

    def wait(cond, seconds: float = 7200) -> None:
        end = time.monotonic() + seconds
        while not cond():
            if time.monotonic() > end:
                raise TimeoutError
            app.processEvents()
            time.sleep(0.005)

    m = w.mark
    report: dict = dict(source_seconds=SECONDS)
    if not w.library.entries:
        m.load_source(src)
        m.add_names(["Name One", "Name Two"])
        m.encoder.setCurrentIndex(
            max(0, m.encoder.findData("nvenc" if "nvenc" in available_encoders() else "x264"))
        )
        t0 = time.monotonic()
        m.render()
        wait(lambda: not m.driver.busy)
        report["render_s"] = round(time.monotonic() - t0, 1)
        copy = m.outcome.copies[1]
    else:
        copy = sorted((d / "copies").glob("*_r002_*.mp4"))[0]
    leak, other = d / "leak_big.mp4", d / "other_big.mp4"
    if not leak.exists():
        ffmpeg(
            "-i",
            str(copy),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-b:v",
            rate,
            "-maxrate",
            rate,
            "-bufsize",
            rate,
            "-an",
            str(leak),
        )
    if not other.exists():
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "mandelbrot=s=1920x1080:r=24",
            "-t",
            str(SECONDS),
            "-vf",
            "noise=alls=8:allf=t",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-b:v",
            rate,
            "-maxrate",
            rate,
            "-bufsize",
            rate,
            str(other),
        )
    w.show_page(1)
    t = w.trace

    def timed(path: Path) -> dict:
        steps: dict[str, float] = {}
        t0 = time.monotonic()
        gaps = [0.0]
        clock = QElapsedTimer()
        clock.start()

        def beat() -> None:
            gaps.append(clock.restart() / 1000)

        timer = QTimer()
        timer.setInterval(20)
        timer.timeout.connect(beat)
        timer.start()
        seen = {}
        t.driver.changed.connect(
            lambda run, ev: seen.setdefault(run.stage, time.monotonic()) if run.stage else None
        )
        t.load_suspect(path)
        wait(lambda: not t.driver.busy)
        timer.stop()
        end = time.monotonic()
        order = [s for s in ("exact", "film", "mark") if s in seen]
        for i, s in enumerate(order):
            steps[s] = round((seen[order[i + 1]] if i + 1 < len(order) else end) - seen[s], 1)
        o = t.outcome
        return dict(
            file=path.name,
            gb=round(path.stat().st_size / 1e9, 2),
            total_s=round(end - t0, 1),
            steps_s=steps,
            answer=o.answer.value if o else None,
            accused=list(o.trace.accused) if o and o.trace else [],
            longest_ui_wait_ms=round(max(gaps) * 1000),
        )

    for name, path in (("leak", leak), ("other", other)):
        report[f"{name}_first"] = timed(path)
        print(report[f"{name}_first"], flush=True)
        report[f"{name}_again"] = timed(path)
        print(report[f"{name}_again"], flush=True)
    (d / "search-timing.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    w.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
