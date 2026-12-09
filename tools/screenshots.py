"""Screenshots of every page, offscreen, for visual review.

Builds the window at 1600x1000 with no screen, loads a demo state through the real app flow
(synthetic source, 4 recipients, a render; a trace of each answer: a re-encoded copy, the copy
itself, a 3 s excerpt, an unmarked re-encode, another film, a job whose original is missing; a quit
mid-render; a relaunch that finds a crashed render's files) and saves PNGs to work/screens/. Nothing appears on screen. With PyMuPDF at hand it also renders
each page of the trace reports to PNG:

    uv run --with pymupdf python tools/screenshots.py [--out DIR]

Every path the app shows is under DIR/Demo (the films, and its Copies and Keys folders; default
work/screens), so pick a DIR whose path you are happy to see in the pictures, e.g. a Documents folder.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datetime import UTC

from PySide6.QtCore import QCoreApplication, QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from selamark_app import model, runner, theme  # noqa: E402
from selamark_app.main_window import MainWindow  # noqa: E402
from selamark_app.store import Store  # noqa: E402
from selamark_app.widgets import Sheet  # noqa: E402

OUT = ROOT / "work" / "screens"
if "--out" in sys.argv:
    OUT = Path(sys.argv[sys.argv.index("--out") + 1])
DEMO = OUT / "Demo"
COPIES, KEYS = DEMO / "Copies", DEMO / "Keys"
NAMES = ["Name One", "Name Two", "اسم تجريبي", "Name Four"]


def make_clip(path: Path, seconds: int = 12, size: str = "1280x720") -> None:
    if path.exists():
        return
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={size}:r=24:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def wait(app: QApplication, pred, timeout: float = 300) -> None:
    end = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > end:
            raise TimeoutError("demo step took too long")
        app.processEvents()
        time.sleep(0.02)


def settle(app: QApplication, seconds: float = 0.6) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


def shot(app: QApplication, widget, name: str, wait_s: float = 0.6) -> Path:
    settle(app, wait_s)
    p = OUT / f"{name}.png"
    widget.grab().save(str(p))
    print(p)
    return p


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    state = DEMO / "state"
    shutil.rmtree(state, ignore_errors=True)
    state.mkdir(parents=True)
    src = DEMO / "Demo_Screener.mp4"
    make_clip(src)

    QCoreApplication.setOrganizationName("SELA")
    QCoreApplication.setApplicationName("selamark")
    app = QApplication(sys.argv[:1])
    theme.apply(app)
    store = Store(QSettings(str(state / "settings.ini"), QSettings.Format.IniFormat), state / "data")
    store.save_prefs(
        replace(
            store.default_prefs(),
            copies_dir=COPIES,
            keys_dir=KEYS,
            header="Private screening copy",
            footer="Copy issued to {name}. Do not share.",
        )
    )
    w = MainWindow(store)
    w.resize(1600, 1000)
    w.show()
    settle(app, 1.5)

    shot(app, w, "00-empty-mark")
    m = w.mark
    m.load_source(src)
    shot(app, m.viewer, "00b-viewer-opening", 0)
    m.add_names(NAMES)
    m.table.selectRow(2)
    wait(app, lambda: m.viewer.view.frame is not None, 30)
    m.viewer.seek(130)
    settle(app, 1.0)
    shot(app, w, "01-mark")
    shot(app, m.bar, "01b-preflight-bar")

    disk_usage = shutil.disk_usage
    shutil.disk_usage = lambda path: disk_usage(path)._replace(free=300_000_000)
    m.render()
    shot(app, w, "01d-no-space")
    shutil.disk_usage = disk_usage

    long_job, model.LONG_JOB_S = model.LONG_JOB_S, 0.0
    m.render()
    shot(app, w, "01c-long-render-asks")
    open_sheet(w).buttons["Cancel"].click()
    model.LONG_JOB_S = long_job

    m.render()
    wait(app, lambda: m.driver.run.done > 0.35 or not m.driver.busy, 120)
    shot(app, w, "02-mark-rendering")
    wait(app, lambda: not m.driver.busy, 300)
    wait(
        app,
        lambda: all(
            m.model.data(m.model.index(i, 2), Qt.ItemDataRole.DecorationRole) is not None
            for i in range(len(NAMES))
        ),
        60,
    )
    shot(app, w, "03-mark-done")

    copy = m.outcome.copies[1]
    # Two more jobs, as on a real computer: the same film for a festival, and another film.
    more = [(src, "Demo_Festival", ["Name Five", "Name Six"])]
    other_src = DEMO / "Demo_Other_Film.mp4"
    if not other_src.exists():
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "life=s=320x180:r=24:mold=10:ratio=0.4:life_color=#5aa0ff:death_color=#14182a",
                "-t",
                "12",
                "-vf",
                "scale=1280:720:flags=neighbor",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                str(other_src),
            ],
            check=True,
        )
    main_job = m.outcome.manifest
    more.append((other_src, "Demo_Other_Film", ["Name Seven"]))
    for film, job, names in more:
        m.load_source(film)
        m.table.selectAll()
        m.remove_selected()
        m.job_name.setText(job)
        m.add_names(names)
        m.render()
        wait(app, lambda: not m.driver.busy, 300)
    leak = DEMO / "state" / "found_online.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "1",
            "-i",
            str(copy),
            "-vf",
            "scale=854:-2",
            "-c:v",
            "libx264",
            "-b:v",
            "700k",
            "-an",
            str(leak),
        ],
        check=True,
    )
    w.show_page(1)
    shot(app, w, "04-trace-empty")
    t = w.trace
    t.load_suspect(leak)
    wait(app, lambda: (t.driver.run.stage == "mark" and t.driver.run.done > 0.4) or not t.driver.busy, 120)
    shot(app, w, "05-trace-running")
    wait(app, lambda: not t.driver.busy, 300)
    expect(t, "MATCH")
    shot(app, w, "06-trace-match")
    evidence(app, t)
    shot(app, w, "06a-trace-match-evidence")
    reveal(app, t, True)
    shot(app, w, "06c-trace-match-reveal")
    reveal(app, t, False)
    t.details.setChecked(True)
    shot(app, w, "06d-trace-match-details")
    t.details.setChecked(False)
    pdf_pages(t.export_pdf(OUT / "trace-report.pdf"), "13-report-match")

    traced(app, t, copy, "EXACT COPY")
    shot(app, w, "06e-trace-exact")
    pdf_pages(t.export_pdf(OUT / "trace-report-exact.pdf"), "14-report-exact")

    excerpt = DEMO / "state" / "excerpt_online.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "4",
            "-t",
            "3",
            "-i",
            str(copy),
            "-vf",
            "scale=640:-2",
            "-c:v",
            "libx264",
            "-b:v",
            "300k",
            "-an",
            str(excerpt),
        ],
        check=True,
    )
    traced(app, t, excerpt, "TOO DAMAGED TO TELL")
    shot(app, w, "06g-trace-excerpt")

    unmarked = DEMO / "state" / "unmarked_online.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-vf",
            "scale=854:-2",
            "-c:v",
            "libx264",
            "-b:v",
            "700k",
            "-an",
            str(unmarked),
        ],
        check=True,
    )
    traced(app, t, unmarked, "NO MARK FOUND")
    shot(app, w, "06b-trace-not-ours")
    pdf_pages(t.export_pdf(OUT / "trace-report-not-ours.pdf"), "15-report-not-ours")

    other = DEMO / "state" / "other_film.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "mandelbrot=s=1280x720:r=24",
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(other),
        ],
        check=True,
    )
    traced(app, t, other, "NOT OUR FILM", "NO MARK FOUND")  # motion may line up by chance
    shot(app, w, "06h-trace-not-our-film")
    traced(app, t, other_src, "SOURCE FILE")
    shot(app, w, "06j-trace-source-file")

    entry = next(e for e in w.library.entries if e.manifest == main_job)
    w.set_library(w.library.put(replace(entry, original=DEMO / "state" / "gone.mp4")))
    traced(app, t, leak, "NEEDS THE ORIGINAL")
    shot(app, w, "06i-trace-needs-original")
    w.set_library(w.library.put(replace(entry, original=None)))

    w.show_page(2)
    wait(
        app,
        lambda: w.jobs.model.data(w.jobs.model.index(0, 1), Qt.ItemDataRole.DecorationRole) is not None,
        60,
    )
    shot(app, w, "07-jobs")

    dlg = w.open_prefs()
    dlg.resize(760, 480)
    shot(app, dlg, "08-preferences")
    dlg.nav.setCurrentRow(dlg.nav.count() - 1)
    shot(app, dlg, "08b-preferences-updates")
    dlg.reject()

    # An update on offer, as Help > Check for Updates shows it (a made-up release: nothing is fetched),
    # over the Mark page (the Jobs page shows resolved folder paths).
    w.show_page(0)
    from datetime import datetime, timezone

    from selamark_app.update import Release

    offer = w._offer(
        Release(
            "0.9.0",
            datetime(2027, 1, 15, tzinfo=UTC),
            "## What's new\n\n- Faster traces of long files\n- Clearer answers when a file is "
            "too short to read",
            "https://github.com/mohilaly/selamark/releases/tag/v0.9.0",
        )
    )
    shot(app, w, "12-update-offer")
    offer.dismiss()

    w.show_page(0)
    long_src = DEMO / "Demo_Long.mp4"
    make_clip(long_src, seconds=90)
    m.load_source(long_src)
    m.job_name.setText("quit_demo")
    m.render()
    wait(app, lambda: m.driver.run.stage == "encode" and m.driver.run.done > 0.1, 120)
    w.close()
    shot(app, w, "09-quit-asks")
    open_sheet(w).buttons["Stop and Quit"].click()
    shot(app, w, "10-quit-stopping", 0.1)
    wait(app, lambda: not w.isVisible(), 60)
    print("quit left", sorted(p.name for p in COPIES.glob("quit_demo*")) or "no files")
    w.shutdown()

    # A render killed with its app: its record, from processes that have ended, and its files.
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    crashed = model.MarkJob(long_src, "crashed", ("Name One",), COPIES, KEYS, run_id="0a1b2c3d")
    runner.record_render(store.renders_dir, crashed, [gone.pid], time.time() - 60)
    for f in (
        KEYS / "crashed.lock",
        COPIES / ".crashed.lock",
        COPIES / "crashed_r001_NameOne.mp4.0a1b2c3d.partial",
    ):
        f.write_text(crashed.run_id, encoding="utf-8")
    w2 = MainWindow(store)
    w2.resize(1600, 1000)
    w2.show()
    shot(app, w2, "11-leftovers-after-a-crash", 1.0)
    open_sheet(w2).buttons["Remove Them"].click()
    w2.shutdown()
    return 0


def frames(app: QApplication, t) -> None:
    wait(
        app,
        lambda: (
            (t.pair.left.image is not None and t.pair.right.image is not None) or bool(t.pair.left.notice)
        ),
        60,
    )


def evidence(app: QApplication, t) -> None:
    t.card.evidence_btn.setChecked(True)
    frames(app, t)


def reveal(app: QApplication, t, on: bool) -> None:
    t.pair.reveal_btn.setChecked(on)
    if on:
        wait(app, lambda: t.pair.left.heat is not None or bool(t.pair.left.notice), 60)


def traced(app: QApplication, t, suspect: Path, *badges: str) -> None:
    t.load_suspect(suspect)
    wait(app, lambda: not t.driver.busy, 300)
    expect(t, *badges)


def expect(t, *badges: str) -> None:
    """Each scene shows the answer it is named for: a wrong answer fails the run, never a wrong picture."""
    got = t.card.badge.text() if t.card.isVisible() else t.result_msg.text.text()
    if got not in badges:
        raise AssertionError(f"badge {got!r}, expected {' or '.join(badges)}")


def pdf_pages(pdf: Path | None, name: str) -> None:
    """Each page of a report as a PNG, when PyMuPDF is at hand (uv run --with pymupdf ...)."""
    try:
        import fitz
    except ImportError:
        print("no PyMuPDF: report pages not rendered")
        return
    with fitz.open(str(pdf)) as doc:
        for i, page in enumerate(doc, 1):
            out = OUT / f"{name}-p{i}.png"
            page.get_pixmap(dpi=110).save(str(out))
            print(out)


def open_sheet(w):
    shown = [s for s in w.findChildren(Sheet) if s.isVisible()]
    return shown[-1] if shown else None


if __name__ == "__main__":
    sys.exit(main())
