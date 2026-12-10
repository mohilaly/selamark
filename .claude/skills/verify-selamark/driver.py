"""Drive the real SELAMARK window offscreen through every journey of the feature map, with the real
engine processes and real ffmpeg, the way a user does: clicks on buttons found by their words, files
dropped on the drop areas, names typed, file dialogs answered by typing a path.

    uv run --with pypdf python .claude/skills/verify-selamark/driver.py doctor
    uv run --with pypdf python .claude/skills/verify-selamark/driver.py run [--only trace,link] [--keep-scratch]
    uv run python .claude/skills/verify-selamark/driver.py cleanup work/verify/<timestamp>

`run` makes work/verify/<timestamp>/ (or --out DIR): `evidence/` (a PNG of the window and a JSON line
per journey, doctor.json, summary.json, the PDF report) and `scratch/` (the synthetic films, the
private settings, library, copies, keys and temp folder of this run, never the user's). Scratch is
removed at the end unless --keep-scratch; the evidence stays. Exit code 0 only if every journey passed.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

# In the order they run: each later journey uses the copies the Mark journey made.
JOURNEYS = ("mark", "trace", "evidence", "report", "jobs", "reference", "watch", "link")
NAMES = ["Name One", "Name Two", "Name Three"]
OLD_NAMES = ["Name Eight", "Name Nine"]
HIDE = dict(creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ---------- doctor ----------


def doctor() -> dict:
    """Is this checkout worth driving: ffmpeg and ffprobe found, the app's version and commit, the
    encoders this ffmpeg offers, Qt importable offscreen. Reads only."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from sela_mark.errors import EngineError
    from sela_mark.video import available_encoders, ffmpeg_paths
    from selamark_app.selftest import build_identity

    out: dict = dict(build_identity(), python=sys.version.split()[0], system=platform.platform())
    copied = os.environ.get("SELAMARK_VERIFY_COMMIT")  # a copy made by `git archive` has no git to ask
    if copied and out["commit"].startswith("unknown"):
        out["commit"] = f"{copied} (copied tree)"
    try:
        ff, fp = ffmpeg_paths()
        out.update(ffmpeg=ff, ffprobe=fp, ffmpeg_found=Path(ff).is_file() and Path(fp).is_file())
        first = subprocess.run([ff, "-version"], capture_output=True, text=True, **HIDE).stdout
        out["ffmpeg_version"] = first.splitlines()[0] if first else ""
        out["encoders"] = available_encoders()
    except (OSError, EngineError) as e:
        out.update(ffmpeg_found=False, ffmpeg_error=f"{type(e).__name__}: {e}")
    try:
        import PySide6

        out["pyside6"] = PySide6.__version__
    except ImportError as e:
        out["pyside6"] = f"missing: {e}"
    try:
        import pypdf

        out["pypdf"] = pypdf.__version__
    except ImportError:
        out["pypdf"] = "missing: the report journey cannot read the PDF's words (uv run --with pypdf)"
    out["platform"] = os.environ.get("QT_QPA_PLATFORM")
    out["ok"] = bool(out.get("ffmpeg_found")) and not str(out["pyside6"]).startswith("missing")
    return out


# ---------- cleanup ----------


def descendants(pid: int) -> list[int]:
    """The processes `pid` started, and theirs (POSIX: pgrep -P)."""
    found, todo = [], [pid]
    while todo:
        p = todo.pop()
        got = subprocess.run(["pgrep", "-P", str(p)], capture_output=True, text=True).stdout.split()
        kids = [int(k) for k in got if k.isdigit()]
        found += kids
        todo += kids
    return found


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        got = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, **HIDE
        )
        return str(pid) in got.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def cleanup(run_dir: Path) -> dict:
    """End what this run started (its driver, recorded in run.json, and every process under it),
    then remove its scratch. The evidence stays."""
    run_dir = run_dir.resolve()
    said: dict = dict(run=str(run_dir), killed=[])
    try:
        rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
    pid = rec.get("driver_pid")
    if isinstance(pid, int) and pid != os.getpid() and alive(pid):
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, **HIDE)
            said["killed"].append(pid)
        else:
            for p in [*reversed(descendants(pid)), pid]:
                try:
                    os.kill(p, signal.SIGKILL)
                    said["killed"].append(p)
                except OSError:
                    pass
    scratch = run_dir / "scratch"
    if scratch.exists():
        shutil.rmtree(scratch, ignore_errors=True)
    said["scratch_removed"] = not scratch.exists()
    ev = run_dir / "evidence"
    said["evidence_kept"] = sorted(p.name for p in ev.iterdir()) if ev.is_dir() else []
    return said


# ---------- the run ----------


class Failed(Exception):
    """A check of a journey did not hold."""


class Journey:
    def __init__(self, name: str):
        self.name, self.checks, self.shown = name, [], {}

    def check(self, what: str, ok: bool, detail: object = "") -> bool:
        self.checks.append(dict(check=what, ok=bool(ok), detail=str(detail)[:600]))
        return bool(ok)

    def need(self, what: str, ok: bool, detail: object = "") -> None:
        """A check the rest of the journey cannot do without."""
        if not self.check(what, ok, detail):
            raise Failed(what)


def main_run(a: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = (a.out or ROOT / "work" / "verify" / stamp).resolve()
    ev, scratch = run_dir / "evidence", run_dir / "scratch"
    tmp = scratch / "tmp"
    for d in (ev, tmp):
        d.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(
        json.dumps(dict(driver_pid=os.getpid(), started=stamp, scratch=str(scratch))), encoding="utf-8"
    )
    # Before Qt or the engine look: offscreen, and a temp folder of this run's own (the app's reference
    # sweep and every opened reference stay inside it; the engine's child processes inherit it).
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    for k in ("TMPDIR", "TEMP", "TMP"):
        os.environ[k] = str(tmp)
    import tempfile

    tempfile.tempdir = None

    doc = doctor()
    (ev / "doctor.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(json.dumps(dict(doctor=doc)), flush=True)
    if not doc["ok"]:
        print("doctor failed: not driving", file=sys.stderr)
        return 2
    asked = set(a.only.split(",")) if a.only else set(JOURNEYS)
    if asked - set(JOURNEYS):
        print(f"no such journey: {', '.join(sorted(asked - set(JOURNEYS)))}", file=sys.stderr)
        return 2
    want = [j for j in JOURNEYS if j in asked]
    t0 = time.monotonic()
    results = Run(ev, scratch, doc["ffmpeg"]).go(want)
    summary = dict(
        run=str(run_dir),
        version=doc.get("version"),
        commit=doc.get("commit"),
        seconds=round(time.monotonic() - t0, 1),
        journeys={r["journey"]: r["ok"] for r in results},
        passed=sum(r["ok"] for r in results),
        failed=sum(not r["ok"] for r in results),
    )
    (ev / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if not a.keep_scratch:
        shutil.rmtree(scratch, ignore_errors=True)
    print(json.dumps(dict(summary=summary)), flush=True)
    return 0 if results and summary["failed"] == 0 else 1


class Run:
    def __init__(self, ev: Path, scratch: Path, ffmpeg: str):
        self.ev, self.scratch, self.ffmpeg = ev, scratch, ffmpeg
        self.media = scratch / "media"
        self.media.mkdir(parents=True, exist_ok=True)
        self.n = 0
        self.copies: list[Path] = []  # the Mark journey's copies, in NAMES order
        self.job = ""  # its job's name

    # ----- films -----

    def ff(self, *args: str) -> None:
        subprocess.run([self.ffmpeg, "-v", "error", "-y", *args], check=True, **HIDE)

    def film(self, path: Path, seconds: int, video: str) -> Path:
        """A synthetic film with sound, from ffmpeg's own sources."""
        self.ff(
            *("-f", "lavfi", "-i", video.format(d=seconds)),
            *("-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"),
            *("-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)),
        )
        return path

    def reencode(self, src: Path, dst: Path, *args: str) -> Path:
        """As a leak is: cut, shrunk and compressed again."""
        self.ff("-i", str(src), *args, "-c:v", "libx264", "-b:v", "400k", "-an", str(dst))
        return dst

    # ----- the window -----

    def open_window(self) -> None:
        from PySide6.QtCore import QCoreApplication, QSettings
        from PySide6.QtWidgets import QApplication

        from selamark_app import theme
        from selamark_app.main_window import MainWindow
        from selamark_app.store import Store, fixed_key

        QCoreApplication.setOrganizationName("SELA")
        QCoreApplication.setApplicationName("selamark-verify")
        self.app = QApplication.instance() or QApplication(["selamark"])
        theme.apply(self.app)
        state = self.scratch / "state"
        settings = QSettings(str(state / "settings.ini"), QSettings.Format.IniFormat)
        # The seed: copies and keys in this run's scratch, reports into the evidence (as a user who
        # last saved a report there), a fixed key per job so a trace names the same person every run.
        self.store = Store(settings, state / "data", fixed_key)
        self.store.save_prefs(
            replace(
                self.store.default_prefs(), copies_dir=self.scratch / "copies", keys_dir=self.scratch / "keys"
            )
        )
        (self.ev / "reports").mkdir(exist_ok=True)
        settings.setValue("folders/report", str(self.ev / "reports"))
        settings.sync()
        self.w = MainWindow(self.store)
        self.w.resize(1600, 1000)
        self.w.show()
        self.settle(1.0)

    def close_window(self) -> None:
        import multiprocessing

        w = getattr(self, "w", None)
        if w is not None:
            w.shutdown()
            w.close()
            self.settle(0.5)
        for p in multiprocessing.active_children():  # an engine the window left: ours, so ended
            p.terminate()
            p.join(5)

    def settle(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.02)

    def wait(self, cond: Callable[[], object], seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return bool(cond())

    def buttons(self, root, text: str | None = None, tip: str | None = None, prefix: bool = False) -> list:
        """Visible buttons under `root` by their words (or, for an icon button, the start of its tooltip)."""
        from PySide6.QtWidgets import QAbstractButton

        out = []
        for b in root.findChildren(QAbstractButton):
            if not b.isVisible():
                continue
            words = b.text().replace("&", "")
            if (text is not None and (words.startswith(text) if prefix else words == text)) or (
                tip is not None and b.toolTip().startswith(tip)
            ):
                out.append(b)
        return out

    def click(self, root, text: str | None = None, tip: str | None = None, prefix: bool = False):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        found = self.buttons(root, text, tip, prefix)
        if not found:
            raise Failed(f"no visible button {text or tip!r}")
        b = found[0]
        if not b.isEnabled():
            raise Failed(f"button {text or tip!r} is not enabled")
        QTest.mouseClick(b, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        return b

    def page(self, name: str) -> None:
        """The page bar along the bottom: MARK, TRACE, JOBS."""
        self.click(self.w.page_bar, name.upper())
        self.settle(0.3)

    def drop(self, zone, paths: list[Path]) -> None:
        """Files dragged from the file manager and dropped on a drop area."""
        from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        from PySide6.QtWidgets import QApplication

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        c = zone.rect().center()
        enter = QDragEnterEvent(
            QPoint(c.x(), c.y()),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(zone, enter)
        if not enter.isAccepted():
            raise Failed(f"the drop area refused {[p.name for p in paths]}")
        drop = QDropEvent(
            QPointF(c),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(zone, drop)
        self.app.processEvents()

    def type_text(self, edit, text: str, enter: bool = True) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
        edit.selectAll()
        QTest.keyClicks(edit, text)
        if enter:
            QTest.keyClick(edit, Qt.Key.Key_Return)
        self.app.processEvents()

    def answer_dialog(self, path: Path) -> dict:
        """The next file dialog to open is answered as a user would: the path pasted into its name
        field, then its Open (or Choose) button pressed. Call before the click that opens it. A
        dialog that stays open after that is cancelled, so a run never hangs on it."""
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QLineEdit

        said: dict = dict(answered=False, tries=0)

        def poll() -> None:
            said["tries"] += 1
            dlg = next(
                (x for x in QApplication.topLevelWidgets() if isinstance(x, QFileDialog) and x.isVisible()),
                None,
            )
            if dlg is None:
                if said["tries"] < 400:
                    QTimer.singleShot(25, poll)
                return
            # Pasted, not typed key by key: offscreen, the name field's completer pops up and takes the keys.
            dlg.findChild(QLineEdit, "fileNameEdit").setText(str(path))
            box = dlg.findChild(QDialogButtonBox, "buttonBox")
            ok = box.button(QDialogButtonBox.StandardButton.Open) or box.buttons()[0]
            said["title"], said["button"] = dlg.windowTitle(), ok.text().replace("&", "")
            QTest.mouseClick(ok, Qt.MouseButton.LeftButton)
            said["answered"] = not dlg.isVisible()
            if dlg.isVisible():
                dlg.reject()

        QTimer.singleShot(25, poll)
        return said

    def shot(self, j: Journey) -> str:
        self.n += 1
        self.settle(0.4)
        name = f"{self.n:02d}-{j.name}.png"
        self.w.grab().save(str(self.ev / name))
        return name

    def labels(self, root) -> list[str]:
        """Every visible label's words under `root`: what the page shows."""
        from PySide6.QtWidgets import QLabel

        seen = []
        for lb in root.findChildren(QLabel):
            t = lb.text().strip()
            if t and lb.isVisible() and t not in seen and not t.startswith("<"):
                seen.append(t)
        return seen

    def card(self) -> dict:
        c = self.w.trace.card
        return dict(
            badge=c.badge.text(),
            head=c.head.text(),
            line=c.line.text(),
            source=c.source.text(),
            sure=c.sure.text(),
            how=c.how.text(),
        )

    def trace_done(self, seconds: float = 600) -> bool:
        t = self.w.trace
        self.wait(lambda: t.driver.busy, 5)
        return self.wait(lambda: not t.driver.busy, seconds)

    def outcome_said(self):
        o = self.w.trace.outcome
        if o is None:
            return None, ()
        return o.answer.value, tuple(o.trace.accused) if o.trace else ()

    def drop_trace(self, j: Journey, path: Path) -> dict:
        self.page("trace")
        self.drop(self.w.trace.drop, [path])
        j.need(f"{path.name}: the trace finished", self.trace_done())
        return self.card()

    # ----- the journeys -----

    def go(self, want: list[str]) -> list[dict]:
        results = []
        self.open_window()
        try:
            for name in want:
                j = Journey(name)
                t0 = time.monotonic()
                try:
                    if name != "mark" and not self.copies:
                        raise Failed("needs the Mark journey's copies (run mark first)")
                    getattr(self, f"j_{name}")(j)
                except Failed as e:
                    j.check("journey ran to its end", False, f"stopped at: {e}")
                except Exception:
                    logging.getLogger("verify-selamark").exception("journey %s", name)
                    j.check("journey ran to its end", False, traceback.format_exc())
                try:
                    shot = self.shot(j)
                except (OSError, RuntimeError) as e:
                    shot = f"(no screenshot: {e})"
                r = dict(
                    journey=name,
                    ok=bool(j.checks) and all(c["ok"] for c in j.checks),
                    seconds=round(time.monotonic() - t0, 1),
                    screenshot=shot,
                    checks=j.checks,
                    shown=j.shown,
                )
                with open(self.ev / "journeys.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                print(json.dumps(dict(journey=name, ok=r["ok"], seconds=r["seconds"])), flush=True)
                results.append(r)
        finally:
            self.close_window()
        return results

    def j_mark(self, j: Journey) -> None:
        """Render three copies of a synthetic film, with the Fine pattern a job starts with."""
        from selamark_app.model import Phase

        film = self.film(self.media / "Screener Clip.mp4", 12, "testsrc2=s=640x360:r=24:d={d}")
        m = self.w.mark
        self.page("mark")
        self.drop(m.drop, [film])
        j.need("the film is loaded", self.wait(lambda: m.facts is not None, 30), m.drop.full_title)
        for n in NAMES:
            self.type_text(m.add_input, n)
        j.need("three names in the list", [r.name for r in m.rows] == NAMES, [r.name for r in m.rows])
        self.click(m, "Advanced…")
        sheet = m._sheet
        j.need("Advanced… opens", sheet is not None and sheet.isVisible())
        pattern = m.pattern.currentText()
        j.check(
            "Advanced… shows the Fine pattern", pattern.startswith("Fine") and m.pattern.isVisible(), pattern
        )
        j.shown["pattern"] = pattern
        self.click(sheet, "Done")
        self.settle(0.3)
        btn = self.click(m, "Render 3 Copies")
        j.shown["button"] = btn.text()
        j.need("the render starts", self.wait(lambda: m.driver.busy, 10), m.rows_msg.text.text())
        j.need("the render finishes", self.wait(lambda: not m.driver.busy, 600), m.driver.run.phase)
        o = m.outcome
        j.need("the render is done", m.driver.run.phase is Phase.DONE and o is not None, m.driver.run.phase)
        self.copies, self.job = list(o.copies), o.manifest.name.split(".")[0]
        j.check(
            "three copies in the copies folder",
            len(self.copies) == 3
            and all(c.parent == (self.scratch / "copies").resolve() for c in self.copies)
            and all(c.exists() and c.stat().st_size > 0 for c in self.copies),
            [c.name for c in self.copies],
        )
        j.check(
            "the key is in the keys folder, apart",
            o.manifest.parent == (self.scratch / "keys").resolve(),
            o.manifest.name,
        )
        j.check("the job is in the library", [e.manifest for e in self.w.library.entries] == [o.manifest])
        j.shown.update(job=self.job, page=self.labels(m)[:40])

    def the_leak(self) -> Path:
        """The second copy re-encoded smaller, made once, by the first journey that needs it (so
        --only evidence, report or watch has it without the trace journey)."""
        leak = self.media / "leak.mp4"
        if not leak.exists():
            self.reencode(self.copies[1], leak, "-ss", "1", "-vf", "scale=480:-2")
        return leak

    def j_trace(self, j: Journey) -> None:
        """An exact copy, a re-encoded clip, an unmarked file."""
        shown = j.shown
        shown["exact"] = card = self.drop_trace(j, self.copies[2])
        j.check(
            "an exact copy names its person",
            self.outcome_said() == ("exact copy", ("Name Three",)),
            self.outcome_said(),
        )
        j.check("the card says who", "Name Three" in card["head"], card["head"])
        self.leak = self.the_leak()
        shown["reencoded"] = card = self.drop_trace(j, self.leak)
        j.check(
            "a re-encoded clip names the right person",
            self.outcome_said() == ("match", ("Name Two",)),
            self.outcome_said(),
        )
        j.check("the card says who", "Name Two" in card["head"], card["head"])
        plain = self.reencode(
            self.media / "Screener Clip.mp4", self.media / "plain.mp4", "-vf", "scale=480:-2"
        )
        shown["unmarked"] = card = self.drop_trace(j, plain)
        ans, who = self.outcome_said()
        j.check("an unmarked file names nobody", ans == "not ours" and who == (), (ans, who))
        j.check(
            "the card names nobody", not any(n in card["head"] + card["line"] for n in NAMES), card["head"]
        )

    def j_evidence(self, j: Journey) -> None:
        """Show Evidence: the suspect and the original side by side; Reveal Hidden Mark."""
        t = self.w.trace
        self.drop_trace(j, self.the_leak())
        j.need(
            "the leak names Name Two", self.outcome_said() == ("match", ("Name Two",)), self.outcome_said()
        )
        self.click(t.card, "Show Evidence")
        pair = t.pair
        both = self.wait(lambda: pair.left.image is not None and pair.right.image is not None, 60)
        mo = pair.moment
        j.check(
            "both frames are shown at the same moment",
            both and mo.suspect is not None and mo.original is not None,
            repr(mo),
        )
        self.click(pair, "Reveal Hidden Mark", prefix=True)
        j.check(
            "the mark is revealed in both pictures",
            self.wait(lambda: pair.left.heat is not None and pair.right.heat is not None, 60),
            pair.left.notice,
        )
        j.check(
            "the hidden code is shown", self.wait(lambda: t.code_box.isVisible(), 10), t.code_words.text()
        )
        j.shown.update(
            card_brief=t.card.brief.text(),
            left=pair.left_title.text() if hasattr(pair, "left_title") else "",
            right=pair.right_title.text(),
            moment=repr(mo),
            code=t.code_words.text(),
            button=t.card.evidence_btn.text(),
        )

    def j_report(self, j: Journey) -> None:
        """Export PDF Report: a file written, not empty, that says the answer."""
        t = self.w.trace
        if self.outcome_said() != ("match", ("Name Two",)):
            self.drop_trace(j, self.the_leak())
        folder = self.ev / "reports"
        before = set(folder.glob("*.pdf"))
        self.click(t, "Export PDF Report")
        made = self.wait(lambda: set(folder.glob("*.pdf")) - before, 60)
        new = sorted(set(folder.glob("*.pdf")) - before)
        j.need(
            "a PDF is written to the reports folder",
            bool(made and new),
            sorted(p.name for p in folder.iterdir()),
        )
        pdf = new[0]
        data = pdf.read_bytes()
        j.check(
            "it is a PDF, not empty",
            data[:5] == b"%PDF-" and len(data) > 5000,
            f"{pdf.name}, {len(data)} bytes",
        )
        j.check(
            "it carries the pictures", data.count(b"/Subtype /Image") >= 4, data.count(b"/Subtype /Image")
        )
        try:
            from pypdf import PdfReader

            text = " ".join(p.extract_text() or "" for p in PdfReader(str(pdf)).pages)
            words = " ".join(text.split())  # pypdf puts tabs and line ends between the words
            j.check("it says who: Name Two", "Name Two" in words, words[:300])
            j.shown["first_words"] = words[:400]
        except ImportError:
            j.check("its words could be read (run with: uv run --with pypdf)", False, "pypdf missing")
        j.shown.update(pdf=pdf.name, bytes=len(data), page_message=t.result_msg.text.text())
        if t.card.evidence_btn.isChecked():
            self.click(t.card, "Hide Evidence")

    def j_jobs(self, j: Journey) -> None:
        """The job is listed with its people; Trace a File tries it first."""
        jp = self.w.jobs
        self.page("jobs")
        row = self.select_job(jp, self.job)
        j.need("the job is listed", row is not None, [e.job for e in self.w.library.entries])
        people = [jp.names.item(i).text() for i in range(jp.names.count())]
        j.check("its people are listed", all(any(n in p for p in people) for n in NAMES), people)
        leak = self.reencode(self.copies[0], self.media / "jobs leak.mp4", "-ss", "2", "-vf", "scale=512:-2")
        said = self.answer_dialog(leak)
        self.click(jp, "Trace a File")
        j.need("the file dialog was answered", self.wait(lambda: said["answered"], 15), said)
        t = self.w.trace
        j.check(
            "the Trace page says it starts with this job",
            self.job in t.first_label.text(),
            t.first_label.text(),
        )
        j.need("the trace finished", self.trace_done())
        j.check(
            "the file names Name One", self.outcome_said() == ("match", ("Name One",)), self.outcome_said()
        )
        j.shown.update(
            table_row=row, people=people, first=t.first_label.text(), card=self.card(), dialog=said
        )

    def select_job(self, jp, job: str) -> list[str] | None:
        """Click the job's row in the Jobs table."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        model = jp.table.model()
        for r in range(model.rowCount()):
            if model.index(r, 1).data() == job:
                idx = model.index(r, 1)
                jp.table.scrollTo(idx)
                QTest.mouseClick(
                    jp.table.viewport(),
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                    jp.table.visualRect(idx).center(),
                )
                self.settle(0.3)
                return [str(model.index(r, c).data()) for c in range(model.columnCount())]
        return None

    def j_reference(self, j: Journey) -> None:
        """An older job made without a reference gets one from Make Reference; with its film moved
        away a trace reads that reference, and no opened reference is left in the temp folder."""
        from sela_mark.embed import Manifest
        from selamark_app.model import Phase

        m, jp, t = self.w.mark, self.w.jobs, self.w.trace
        film = self.film(
            self.media / "Older Film.mp4",
            12,
            "mandelbrot=s=640x360:r=24",
        )
        self.page("mark")
        self.drop(m.drop, [film])
        j.need(
            "the older film is loaded",
            self.wait(lambda: m.facts is not None and m.facts.path == film, 30),
            m.drop.full_title,
        )
        m.table.setFocus()
        m.table.selectAll()
        self.click(m, tip="Remove the selected names")
        for n in OLD_NAMES:
            self.type_text(m.add_input, n)
        j.need("its two names", [r.name for r in m.rows] == OLD_NAMES, [r.name for r in m.rows])
        self.click(m, "More settings…")
        sheet = m._sheet
        j.need("More settings opens", sheet is not None)
        switch = next(
            (
                s
                for s in sheet.findChildren(type(m.save_reference))
                if s.accessibleName().startswith("Save a small reference")
            ),
            None,
        )
        j.need("the reference switch is there, on", switch is not None and switch.isChecked())
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
        j.need("the switch turns off", not switch.isChecked())
        self.click(sheet, "Done")
        self.settle(0.3)
        self.click(m, "Render 2 Copies")
        j.need(
            "the older job renders",
            self.wait(lambda: m.driver.busy, 10) and self.wait(lambda: not m.driver.busy, 600),
        )
        o = m.outcome
        j.need(
            "the older job is done",
            m.driver.run.phase is Phase.DONE and o is not None,
            m.rows_msg.text.text(),
        )
        old_job, manifest, copies = o.manifest.name.split(".")[0], o.manifest, list(o.copies)
        j.check("it was made with no reference", Manifest.load(manifest).reference is None)

        self.page("jobs")
        row = self.select_job(jp, old_job)
        j.need("the older job is listed", row is not None)
        j.check(
            "the Jobs page says it has no reference", "none" in row[7].lower() or row[7] in ("", "—"), row[7]
        )
        self.click(jp, "Make Reference")
        made = self.wait(lambda: jp.ref_driver.busy, 10) and self.wait(lambda: not jp.ref_driver.busy, 300)
        msg = jp.msg.text.text()
        j.need("Make Reference finishes and says so", made and "saved" in msg, msg)
        ref = Manifest.load(manifest).reference
        j.check(
            "the reference is saved beside the key",
            ref is not None and (manifest.parent / ref["file"]).exists(),
            ref,
        )
        row = self.select_job(jp, old_job)
        j.check(
            "the Jobs page now says it is saved",
            row is not None and "saved" in row[7].lower(),
            row and row[7],
        )
        j.shown.update(jobs_row=row, jobs_message=msg)

        leak = self.reencode(copies[1], self.media / "older leak.mp4", "-ss", "1", "-vf", "scale=480:-2")
        # The control: with the original in place the same leak names Name Nine, so a failure below
        # is the saved reference's, not the leak's.
        j.shown["original_in_place"] = self.drop_trace(j, leak)
        j.check(
            "with the original in place, the leak names Name Nine",
            self.outcome_said() == ("match", ("Name Nine",)),
            self.outcome_said(),
        )
        moved = self.scratch / "moved away"
        moved.mkdir(exist_ok=True)
        film.rename(moved / film.name)  # the user moves the original away
        card = self.drop_trace(j, leak)
        o = t.outcome
        j.check(
            "with the film moved, the trace names Name Nine from the saved reference",
            self.outcome_said() == ("match", ("Name Nine",)) and o is not None and o.trace.used_reference,
            (self.outcome_said(), o and o.trace and o.trace.used_reference),
        )
        j.check("the card says the saved reference was read", "saved reference" in card["how"], card["how"])
        tmp = self.scratch / "tmp"

        def opened() -> list[str]:
            return sorted(p.name for p in tmp.iterdir() if p.name.startswith("selamark-reference-"))

        j.check("no opened reference is left in the temp folder after the trace", not opened(), opened())
        self.click(t.card, "Show Evidence")
        pair = t.pair
        shown = self.wait(lambda: pair.right.image is not None, 60)
        j.check(
            "the evidence shows the saved reference, labelled",
            shown and "SAVED REFERENCE" in pair.right_title.text(),
            pair.right_title.text(),
        )
        j.shown.update(card=card, right=pair.right_title.text())
        self.shot(j)
        self.click(t.card, "Hide Evidence")
        j.check("none is left once the evidence is hidden", self.wait(lambda: not opened(), 10), opened())

    def j_watch(self, j: Journey) -> None:
        """Watch a Folder…: a file that lands there is traced once, by itself."""
        t = self.w.trace
        self.page("trace")
        folder = self.media / "watched"
        folder.mkdir(exist_ok=True)
        said = self.answer_dialog(folder)
        self.click(t, "Watch a Folder…")
        j.need("the folder dialog was answered", self.wait(lambda: said["answered"], 15), said)
        j.need(
            "the page says it is watching",
            self.wait(lambda: t.watch.folder is not None, 5),
            t.watch_label.text(),
        )
        j.shown["watching"] = t.watch_label.text()
        landed = folder / "landed.mp4"
        tmp = self.media / "landing.part"
        shutil.copyfile(self.the_leak(), tmp)
        tmp.rename(landed)  # lands whole, as a finished download does

        def runs() -> list:
            return [f for f in t.files if f.watched and f.facts.path == landed]

        got = self.wait(lambda: runs() and runs()[0].run is not None and not t.driver.busy, 300)
        j.need("the landed file is traced by itself", got, [f.facts.path.name for f in t.files])
        o = runs()[0].run.outcome
        j.check(
            "it names Name Two",
            o is not None and o.answer.value == "match" and tuple(o.trace.accused) == ("Name Two",),
            o and (o.answer, o.trace and o.trace.accused),
        )
        self.settle(8.0)  # longer than the folder's settle time: a second trace would have started
        j.check("it is traced once", len(runs()) == 1 and not t.driver.busy, len(runs()))
        from selamark_app.trace_page import SAID

        listed = [t.files_view.item(i).data(SAID) for i in range(t.files_view.count())]
        j.shown.update(list=listed, card=self.card())
        self.shot(j)
        self.click(t, tip="Stop watching this folder")
        j.check("its close button stops watching", self.wait(lambda: t.watch.folder is None, 5))

    def j_link(self, j: Journey) -> None:
        """A link to a video file, served from 127.0.0.1 inside this run: fetched, then traced."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        t = self.w.trace
        clip = self.reencode(self.copies[0], self.media / "link clip.mp4", "-ss", "1", "-vf", "scale=480:-2")
        body = clip.read_bytes()

        class Serve(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != "/clip.mp4":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Serve)
        threading.Thread(target=server.serve_forever, daemon=True, name="verify-link").start()
        url = f"http://127.0.0.1:{server.server_port}/clip.mp4"
        try:
            self.page("trace")
            self.type_text(t.link_field, url)

            def mine() -> list:
                return [f for f in t.files if f.link == url]

            got = self.wait(lambda: mine() and mine()[0].run is not None and not t.driver.busy, 300)
            j.need("the link is fetched and traced", got, (t.suspect_msg.text.text(), t.fetch_words.text()))
            o = mine()[0].run.outcome
            j.check(
                "it names Name One",
                o is not None and o.answer.value == "match" and tuple(o.trace.accused) == ("Name One",),
                o and (o.answer, o.trace and o.trace.accused),
            )
            card = self.card()
            j.check(
                "the card says which link it came from",
                url in card["source"] or "127.0.0.1" in card["source"],
                card["source"],
            )
            j.shown.update(url=url, card=card)
        finally:
            server.shutdown()
            server.server_close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="is this checkout worth driving (reads only)")
    r = sub.add_parser("run", help="drive the journeys and keep the evidence")
    r.add_argument("--only", help=f"comma-separated, from: {','.join(JOURNEYS)} (mark runs first anyway)")
    r.add_argument("--out", type=Path, help="the run folder (default work/verify/<timestamp>)")
    r.add_argument("--keep-scratch", action="store_true", help="keep the films, copies, keys and state")
    c = sub.add_parser("cleanup", help="end what a run started and remove its scratch; keeps the evidence")
    c.add_argument("run_dir", type=Path)
    a = ap.parse_args()
    if a.cmd == "doctor":
        d = doctor()
        print(json.dumps(d, indent=2))
        return 0 if d["ok"] else 1
    if a.cmd == "cleanup":
        print(json.dumps(cleanup(a.run_dir), indent=2))
        return 0
    if a.only and "mark" not in a.only.split(","):
        a.only = "mark," + a.only
    return main_run(a)


if __name__ == "__main__":
    sys.exit(main())
