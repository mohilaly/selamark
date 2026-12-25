"""`selamark --selftest OUTDIR`: the producer's whole journey, run offscreen inside the installed app.

Proves a packaged build on the machine it is installed on: bundled ffmpeg, fonts, the engine's
child process, render, trace (two jobs from one film), cancel and restart. Uses its own settings
and library under OUTDIR, never the user's, and a fixed key per job, so a trace names the same
person every run. Writes OUTDIR/selftest.json (the version and commit, one entry per check) and a
PNG of each page.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path


def run(out: Path) -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    checks: list[dict] = []
    report = dict(
        **build_identity(),
        platform=f"{platform.system()} {platform.release()} {platform.machine()}",
        frozen=bool(getattr(sys, "frozen", False)),
        executable=sys.executable,
        checks=checks,
    )

    def record(name: str, ok: bool, detail: str = "") -> bool:
        checks.append(dict(check=name, ok=bool(ok), detail=detail))
        return ok

    try:
        _journey(out, record, report)
    except Exception:
        record("no crash", False, traceback.format_exc())
    try:
        _updates(out, record)
    except Exception:
        record("update: no crash", False, traceback.format_exc())
    try:
        _online(out, record)
    except Exception:
        record("jobs online: no crash", False, traceback.format_exc())
    if getattr(sys, "frozen", False):
        record(*licence_files())
    report["passed"] = sum(c["ok"] for c in checks)
    report["failed"] = sum(not c["ok"] for c in checks)
    (out / "selftest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if checks and report["failed"] == 0 else 1


def _online(out: Path, record) -> None:
    """Jobs online (selamark_app/online.py) in this build. Always: a sign-in runs in its engine process,
    and a storage that does not answer is said as that. With SELAMARK_SELFTEST_BUCKET (address, bucket,
    access key ID and secret, one a line; an empty bucket, which is left with one vault) also the promise,
    through that storage: the first job goes online, a second computer with none of its files signs in
    with the code, and names whose copy leaked. Its sign-in is not kept on this computer."""
    from sela_mark.embed import Manifest

    from . import credentials
    from .engine import entry_from_manifest
    from .main_window import MainWindow
    from .model import Answer
    from .online import OpenRequest
    from .runner import EngineProcess, run_open_vault

    def ended(done, seconds: float) -> bool:
        from PySide6.QtWidgets import QApplication

        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.05)
        return bool(done())

    words = "a passphrase for the self-test"
    p = EngineProcess(run_open_vault, OpenRequest(words, ("https://127.0.0.1:9", "bucket", "id", "secret")))
    events: list = []
    p.start()
    ended(lambda: events.extend(p.poll()) or p.done, 90)
    said = " ".join(e.problem.message for e in events if hasattr(e, "problem"))
    record("jobs online: a storage out of reach is said", "could not reach your online storage" in said, said)

    details = os.environ.get("SELAMARK_SELFTEST_BUCKET", "").split()
    if len(details) != 4:
        return
    kept: dict[Path, str] = {}
    credentials.keep, credentials.load = kept.__setitem__, kept.get
    credentials.forget = lambda place: kept.pop(place, None)

    def computer(name: str) -> MainWindow:
        w = MainWindow(store(out / name, out / name), detect_encoders=False)
        w.show()
        return w

    first = computer("online-first")
    for f in sorted((out / "keys").glob("*.manifest.json")):
        first.jobs.library_changed.emit(first.library.put(entry_from_manifest(f, out / "copies")))
    dlg = first.open_online()
    for field, text in zip((dlg.address, dlg.bucket, dlg.key_id, dlg.secret), details, strict=True):
        field.setText(text)
    dlg.passphrase.setText(words)
    dlg.again.setText(words)
    dlg.start()
    ended(lambda: first.online.last, 180)
    record(
        "jobs online: signed in and saved",
        not first.online.trouble and bool(first.online.last),
        first.online.words(),
    )
    code = first.online.account.code
    first.close()

    second = computer("online-second")
    dlg = second.open_online()
    dlg.which.setCurrentIndex(1)
    dlg.code.setPlainText(code)
    dlg.code_pass.setText(words)
    dlg.start()
    ended(lambda: second.library.entries, 180)
    jobs = {Manifest.load(e.manifest).job for e in second.library.entries}
    record(
        "jobs online: another computer lists them",
        len(jobs) == len(first.library.entries) > 0,
        str(sorted(jobs)),
    )
    dlg.accept()
    film = out / "media" / "Screener Clip.mp4"
    film.unlink(missing_ok=True)  # its original film is not on this computer (_journey moved it, too)
    second.trace.load_suspect(out / "media" / "leak.mp4")
    ended(lambda: second.trace.outcome is not None and not second.trace.driver.busy, 300)
    o = second.trace.outcome
    record(
        "jobs online: the leak is named there, from what is online alone",
        o is not None
        and o.answer is Answer.MATCH
        and o.trace.used_reference
        and o.trace.accused == ("Name Two",),
        str(o and (o.answer, o.trace and o.trace.accused)),
    )
    second.close()


HIDE = dict(creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _updates(out: Path, record) -> None:
    """The update check (selamark_app/update.py) against a local server that answers as GitHub's API
    would: a newer release is found and its page is on github.com under the repository's releases; a
    release whose page is anywhere else is refused, and so is a redirect off the API; the build has
    trusted roots for HTTPS. Update Now's download, from the same server: the release key is built
    in; an installer whose list a key signed is downloaded and kept (a throwaway key stands in for
    the release key, put back afterwards); one signed by another key is never asked for; one that
    is not the signed file is deleted. An installed copy can update itself where it is. Nothing is
    installed. With SELAMARK_SELFTEST_ONLINE=1 the real GitHub is asked too (a private repository
    answers 404, which still proves HTTPS works from this build)."""
    import hashlib
    import ssl
    import tempfile
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from . import signature, update

    page = f"{update.RELEASES_PAGE}/tag/v99.0.0"
    routes: dict[str, tuple[int, dict, bytes]] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code, headers, body = routes.get(self.path, (404, {}, b""))
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True, name="selftest-github").start()
    base = f"http://127.0.0.1:{server.server_port}"

    def release(html_url: str) -> bytes:
        return json.dumps(
            dict(
                tag_name="v99.0.0",
                draft=False,
                prerelease=False,
                body="Self-test release",
                published_at="2026-12-20T09:30:00Z",
                html_url=html_url,
            )
        ).encode()

    routes["/latest"] = (200, {}, release(page))
    routes["/elsewhere"] = (200, {}, release("https://example.com/selamark/releases/tag/v99.0.0"))
    routes["/moved"] = (302, {"Location": "https://example.com/latest"}, b"")
    try:
        rel = update.fetch_latest(f"{base}/latest", timeout=10)
        record("update: a newer release is found", update.is_newer(rel), rel.version)
        record(
            "update: its page is under the repository's releases on github.com",
            update.checked_page(rel.page) == page,
            rel.page,
        )
        for path, name in (
            ("/elsewhere", "update: a release whose page is elsewhere is refused"),
            ("/moved", "update: a redirect off the GitHub API is refused"),
        ):
            try:
                got = update.fetch_latest(f"{base}{path}", timeout=10)
                record(name, False, f"accepted: {got.page}")
            except update.UpdateError as e:
                record(name, e.problem in (update.Problem.BAD_RELEASE, update.Problem.SERVER), str(e))
        keys = update.RELEASE_KEYS
        record(
            "update: the release key is built in",
            bool(keys) and all(signature._decompress(bytes.fromhex(k)) is not None for k in keys),
            ", ".join(k[:16] + "…" for k in keys),
        )
        name = update.installer_name("99.0.0")
        if name is not None:
            _signed_downloads(update, signature, hashlib, tempfile, routes, base, name, record)
    finally:
        server.shutdown()
        server.server_close()
    if getattr(sys, "frozen", False):
        why = update.cannot_install_here()
        record("update: this copy can update itself", why is None, why or sys.executable)
    roots = update.tls().get_ca_certs()
    capath = ssl.get_default_verify_paths().capath
    record(
        "update: trusted roots for HTTPS",
        bool(roots) or bool(capath and Path(capath).is_dir()),
        f"{len(roots)} roots loaded; capath {capath}",
    )
    if os.environ.get("SELAMARK_SELFTEST_ONLINE") == "1":
        try:
            ok, detail = True, f"latest release {update.fetch_latest(timeout=20).version}"
        except update.UpdateError as e:
            ok = e.problem in (update.Problem.NOT_FOUND, update.Problem.RATE_LIMITED)
            detail = f"{e.problem.value}: {e.detail}"
        record("update: GitHub answers over HTTPS", ok, detail)


def _signed_downloads(update, signature, hashlib, tempfile, routes, base, name, record) -> None:
    """Update Now's download from the local server, with a throwaway key as the release key."""
    secret, other = signature.new_secret(), signature.new_secret()
    installer = b"self-test installer " * 50000

    def publish(path: str, key: bytes, served: bytes) -> None:
        sums = f"{hashlib.sha256(installer).hexdigest()}  {name}\n".encode()
        files = {name: served, update.SUMS: sums, update.SUMS_SIG: signature.sign(key, sums).hex().encode()}
        for n, body in files.items():
            routes[f"/{path}/v99.0.0/{n}"] = (200, {}, body)
        routes[f"/{path}"] = (
            200,
            {},
            json.dumps(
                dict(
                    tag_name="v99.0.0",
                    draft=False,
                    prerelease=False,
                    body="",
                    published_at="2026-12-20T09:30:00Z",
                    html_url=f"{update.RELEASES_PAGE}/tag/v99.0.0",
                    assets=[
                        dict(name=n, size=len(b), browser_download_url=f"{base}/{path}/v99.0.0/{n}")
                        for n, b in files.items()
                    ],
                )
            ).encode(),
        )

    publish("signed", secret, installer)
    publish("other-key", other, installer)
    publish("changed", secret, installer[:-1] + b"!")
    saved, update.RELEASE_KEYS = update.RELEASE_KEYS, (signature.public_key(secret).hex(),)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for path, label, want in (
                ("signed", "update: a signed installer is downloaded and kept", None),
                (
                    "other-key",
                    "update: an installer another key signed is never downloaded",
                    update.Problem.NOT_SIGNED,
                ),
                (
                    "changed",
                    "update: a download that is not the signed file is deleted",
                    update.Problem.DAMAGED,
                ),
            ):
                folder = Path(tmp) / path
                folder.mkdir()
                try:
                    got, _ = update.download_installer(
                        update.fetch_latest(f"{base}/{path}", timeout=10), folder
                    )
                    ok, detail = want is None and got.read_bytes() == installer, f"kept {got.name}"
                except update.UpdateError as e:
                    left = [p.name for p in folder.iterdir()] if folder.exists() else []
                    ok, detail = e.problem is want and not left, f"{e}; left: {left}"
                record(label, ok, detail)
    finally:
        update.RELEASE_KEYS = saved


def build_identity() -> dict:
    """The app's version and the git commit it was made from: a frozen app carries it in its BUILD
    file (written by the spec); from source, git is asked."""
    from sela_mark import __version__

    if getattr(sys, "frozen", False):
        try:
            commit = (
                (Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "BUILD")
                .read_text(encoding="utf-8")
                .strip()
            )
        except OSError:
            commit = "unknown (no BUILD file in the app)"
        return dict(version=__version__, commit=commit)
    root = Path(__file__).resolve().parents[1]
    try:
        commit = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True, **HIDE
        ).stdout.strip()
        changed = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
            **HIDE,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return dict(version=__version__, commit="unknown (not a git checkout)")
    return dict(version=__version__, commit=commit + (" with uncommitted changes" if changed else ""))


# The full licence texts the app carries (packaging/licenses), as the FSF publishes them: GPL v3 for
# the bundled ffmpeg and ffprobe, LGPL v3 for Qt, PySide6 and Shiboken6. Checked whole, by SHA-256.
LICENCE_TEXTS = {
    "licenses/GPL-3.0.txt": "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986",
    "licenses/LGPL-3.0.txt": "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
}


# The Python libraries packaged with the app, by their metadata folders' names (packaging/selamark.spec
# copies each one's metadata, which holds its licence files).
LIBRARIES = (
    "numpy",
    "scipy",
    "opencv_python",
    "pillow",
    "pyside6_essentials",
    "shiboken6",
    "cryptography",
    "cffi",
    "pycparser",
)


def licence_files(base: Path | None = None) -> tuple[str, bool, str]:
    """A packaged app carries its own licence, every third-party notice (THIRD-PARTY-NOTICES.md, and
    the notices of the libraries compiled into ffmpeg), and the full GPL and LGPL texts, each exactly
    the published text."""
    import hashlib

    base = base or Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    missing = [
        w
        for w in ("LICENSE", "THIRD-PARTY-NOTICES.md", "licenses/ffmpeg-libraries.txt")
        if not (base / w).is_file()
    ]
    for name, sha in LICENCE_TEXTS.items():
        try:
            got = hashlib.sha256((base / name).read_bytes()).hexdigest()
        except OSError:
            missing.append(name)
            continue
        if got != sha:
            missing.append(
                f"{name} (not the full text: SHA-256 {got[:12]}…, size {(base / name).stat().st_size})"
            )
    libs = sorted(p.name for p in base.glob("*.dist-info"))
    for lib in LIBRARIES:
        if not any(n.lower().startswith(lib + "-") for n in libs):
            missing.append(f"{lib} licence (its .dist-info folder)")
    return (
        "licence notices in the app",
        not missing,
        f"missing or wrong: {missing}" if missing else f"in {base}, GPL v3 and LGPL v3 texts whole",
    )


def bundled_ffmpeg() -> tuple[bool, str]:
    """Whether the ffmpeg and ffprobe in use are the app's own. A frozen app must use the ones beside
    it: one found elsewhere (PATH, SELAMARK_FFMPEG_DIR) proves nothing about the build. From source,
    any ffmpeg that is found will do."""
    from sela_mark.video import bundle_dirs, ffmpeg_paths

    ff, fp = ffmpeg_paths()
    if not getattr(sys, "frozen", False):
        return Path(ff).is_file() and Path(fp).is_file(), f"from source: {ff}, {fp}"
    homes = {d.resolve() for d in bundle_dirs()}
    ok = all(Path(p).resolve().parent in homes for p in (ff, fp))
    return ok, f"{ff}, {fp}" + ("" if ok else f": not the app's own, which are in {sorted(map(str, homes))}")


def store(state: Path, out: Path):
    """The self-test's own settings and library, with a fixed key per job."""
    from PySide6.QtCore import QSettings

    from .store import Store, fixed_key

    s = Store(QSettings(str(state / "settings.ini"), QSettings.Format.IniFormat), state / "data", fixed_key)
    if not (state / "settings.ini").exists():
        s.save_prefs(replace(s.default_prefs(), copies_dir=out / "copies", keys_dir=out / "keys"))
    return s


def card_on_copy(copy: Path, source: Path, t: float, name: str, s) -> float:
    """How much of the previewed card the copy shows `t` seconds in: 1 all of it, 0 none."""
    import numpy as np

    from sela_mark.embed import preview_card
    from sela_mark.video import grab_frame, probe

    info = probe(source)
    size = (info.width // 2 * 2, info.height // 2 * 2)
    src = grab_frame(source, t, size).astype(np.float32)
    changed = grab_frame(copy, t, size) - src
    card = np.asarray(preview_card(name, size, s)).astype(np.float32)
    a = card[..., 3:] / 255
    want, here = a * (card[..., :3] - src), a[..., 0] > 0.2
    return float((changed[here] * want[here]).sum() / max(1e-6, (want[here] ** 2).sum()))


def _journey(out: Path, record, report: dict) -> None:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication, QWidget

    from sela_mark.embed import Manifest
    from sela_mark.video import available_encoders, ffmpeg_paths

    from . import theme
    from .evidence import code_counts
    from .main_window import MainWindow
    from .model import Answer, CardLook, Phase, app_title
    from .trace_page import SAID

    ffmpeg, _ = ffmpeg_paths()
    report["ffmpeg"] = ffmpeg
    report["encoders"] = available_encoders()
    record("bundled ffmpeg found" if getattr(sys, "frozen", False) else "ffmpeg found", *bundled_ffmpeg())
    hide = HIDE
    media = out / "media"
    media.mkdir(exist_ok=True)

    def make_clip(path: Path, seconds: int, source: str = "testsrc2") -> Path:
        video = (
            f"testsrc2=s=640x360:r=24:d={seconds}"
            if source == "testsrc2"
            else f"color=c=black:s=640x360:r=24:d={seconds}"
        )
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                video,
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={seconds}",
                "-c:v",
                "libx264",
                "-crf",
                "14",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(path),
            ],
            check=True,
            **hide,
        )
        return path

    def reencode(src: Path, dst: Path, *args: str) -> Path:
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                *args,
                "-c:v",
                "libx264",
                "-b:v",
                "400k",
                "-an",
                str(dst),
            ],
            check=True,
            **hide,
        )
        return dst

    clip = make_clip(media / "Screener Clip.mp4", 12)
    long = make_clip(media / "long.mp4", 40)
    black = make_clip(media / "black.mp4", 10, "black")

    QCoreApplication.setOrganizationName("SELA")
    QCoreApplication.setApplicationName("selamark-selftest")
    app = QApplication.instance() or QApplication(["selamark"])
    theme.apply(app)
    state = out / "state"

    def wait(cond, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def shot(w, name: str) -> None:
        app.processEvents()
        w.grab().save(str(out / f"{name}.png"))

    w = MainWindow(store(state, out))
    w.resize(1600, 1000)
    w.show()
    m = w.mark
    record(
        "the window says its name in capitals and its version",
        w.windowTitle() == app_title() and app_title().startswith("SELAMARK "),
        w.windowTitle(),
    )
    record("load source", m.load_source(clip))
    m.add_names(["Name One", "Name Two", "اسم تجريبي"])
    record("three recipients", [r.name for r in m.rows] == ["Name One", "Name Two", "اسم تجريبي"])
    record("viewer shows the first frame", wait(lambda: m.viewer.view.frame is not None, 60))
    wait(lambda: m.viewer.view.card is not None, 5)
    shot(w, "01-mark")
    t0 = time.monotonic()
    record("render starts", m.render(), m.rows_msg.text.text())
    record("render progresses", wait(lambda: m.driver.run.done > 0, 120))
    wait(lambda: not m.driver.busy, 600)
    ok = m.driver.run.phase is Phase.DONE
    record("render done", ok, f"{time.monotonic() - t0:.1f} s; {m.rows_msg.text.text()}")
    if not ok:
        return
    copies, manifest = m.outcome.copies, m.outcome.manifest
    record("copies on disk", len(copies) == 3 and all(c.exists() for c in copies), str(out / "copies"))
    record("key kept apart", manifest.exists() and manifest.parent == (out / "keys").resolve(), str(manifest))
    record("library entry", [e.manifest for e in w.library.entries] == [manifest])
    shot(w, "02-mark-done")

    # A second job from the same film, as a user made two (their first trace read the other job's key).
    m.table.selectAll()
    m.remove_selected()
    m.add_names(["Name Four", "Name Five"])
    m.job_name.setText("Second_Job")
    # Its card is placed, sized and set to come and go: 3 s of every 6 s, fading over 1 s.
    m.set_look(CardLook(0.5, 0.3, False, 150, 80, True, 3.0, 6.0, 1.0))
    # It waits in the queue first, and is made from there, as a job set up for later is.
    queued = m.add_to_queue()
    record(
        "a job added to the queue waits there, and on disk",
        queued
        and not m.driver.busy
        and [j.job for j in m.queue] == ["Second_Job"] == [j.job for j in w.store.queue()],
        m.rows_msg.text.text(),
    )
    m.render()  # Render Queue: the main button, while a job waits
    wait(lambda: not m.driver.busy and m._queue_run is None, 600)
    ok = m.driver.run.phase is Phase.DONE and not m.queue and not w.store.queue()
    record("second job from the same film rendered", ok, m.rows_msg.text.text())
    if not ok:
        return
    second = m.outcome
    shown = {
        t: card_on_copy(second.copies[1], clip, t, "Name Five", m.preview_settings()) for t in (1.5, 4.5, 7.5)
    }
    record(
        "a card set to come and go is on the copy when it shows and off when it does not",
        all(0.7 < shown[t] < 1.3 for t in (1.5, 7.5)) and abs(shown[4.5]) < 0.15,
        ", ".join(f"{t} s: {v:.2f}" for t, v in shown.items()),
    )
    m.set_look(CardLook())
    record("library holds both jobs", {e.manifest for e in w.library.entries} == {manifest, second.manifest})

    def trace(suspect: Path):
        """Drop the file: the search starts by itself, over every job."""
        t = w.trace
        if not t.load_suspect(suspect) or not t.driver.busy:
            return None
        wait(lambda: not t.driver.busy, 600)
        return t.outcome if t.driver.run.phase is Phase.DONE else None

    def said(o) -> str:
        return repr(
            o and (o.answer, o.trace and o.trace.accused, [(x.job, x.film, x.verdict) for x in o.tried])
        )

    w.show_page(1)
    o = trace(copies[2])
    record(
        "trace exact copy, nothing chosen",
        o is not None and o.answer is Answer.EXACT and o.trace.accused == ("اسم تجريبي",),
        said(o),
    )
    o = trace(second.copies[1])
    record(
        "trace the second job's copy, nothing chosen",
        o is not None
        and o.answer is Answer.EXACT
        and o.trace.accused == ("Name Five",)
        and o.manifest == second.manifest,
        said(o),
    )
    leak = reencode(copies[1], media / "leak.mp4", "-ss", "1", "-vf", "scale=480:-2")
    o = trace(leak)
    record(
        "trace re-encoded leak names the right person",
        o is not None and o.answer is Answer.MATCH and o.trace.accused == ("Name Two",),
        said(o),
    )
    one_by_one = o
    os.environ.update(SELAMARK_POOL_MIN_FRAMES="0", SELAMARK_READ_WORKERS="2")  # as a feature is read
    try:
        o = trace(leak)
    finally:
        del os.environ["SELAMARK_POOL_MIN_FRAMES"], os.environ["SELAMARK_READ_WORKERS"]
    record(
        "the same leak read on worker processes: the same answer and scores",
        o is not None
        and one_by_one is not None
        and o.answer is Answer.MATCH
        and o.trace.rows == one_by_one.trace.rows
        and o.trace.presence == one_by_one.trace.presence,
        said(o),
    )
    w.trace.card.evidence_btn.setChecked(True)
    pair = w.trace.pair
    shown = wait(lambda: pair.left.image is not None and pair.right.image is not None, 60)
    mo = pair.moment
    record(
        "trace shows the suspect and the original at the same moment",
        shown
        and mo.suspect is not None
        and mo.original is not None
        and abs(mo.original - mo.suspect - 24) <= 1,
        repr(mo),
    )
    pair.reveal_btn.setChecked(True)
    record("reveal shows the hidden mark", wait(lambda: pair.left.heat is not None, 60), pair.left.notice)
    code = w.trace.code.data
    read, same = code_counts(code) if code is not None else (0, 0)
    # The named copy's code fits what was read clearly better than anyone else's (two codes share
    # more than half their bits by design; with the fine pattern each bit is read less surely than
    # with four parts, and there are thirty-two times as many).
    others = [r.bit_agreement for r in o.trace.rows if r.name != "Name Two" and not r.exact] if o else []
    record(
        "reveal shows the mark painted into the named copy, and the hidden code given and read",
        wait(lambda: pair.right.heat is not None, 60)
        and w.trace.code_box.isVisible()
        and code is not None
        and code.who == "Name Two"
        and read > 0
        and same / read > 0.7
        and same / read > max(others, default=0.0) + 0.1,
        w.trace.code_words.text(),
    )
    shot(w, "03-trace-match")
    pdf = w.trace.export_pdf(out / "report-match.pdf")
    record(
        "PDF report carries the pictures",
        pdf is not None and pdf.read_bytes().count(b"/Subtype /Image") >= 7,
        str(pdf),
    )
    pair.reveal_btn.setChecked(False)
    plain = reencode(clip, media / "plain.mp4", "-vf", "scale=480:-2")
    o = trace(plain)
    record(
        "trace unmarked re-encode: our film, not our copy",
        o is not None and o.answer is Answer.NOT_OURS,
        said(o),
    )
    shot(w, "03b-trace-not-ours")
    pdf = w.trace.export_pdf(out / "report.pdf")
    record("PDF report", pdf is not None and pdf.read_bytes()[:5] == b"%PDF-", str(pdf))
    other = media / "other.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "mandelbrot=s=640x360:r=24",
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            str(other),
        ],
        check=True,
        **hide,
    )
    o = trace(other)
    record("trace another film: not our film", o is not None and o.answer is Answer.OTHER_FILM, said(o))
    t = w.trace
    t.load_suspects([leak, plain, copies[2]])
    wait(lambda: not t.driver.busy, 600)
    listed = [t.files_view.item(i).data(SAID) for i in range(t.files_view.count())]
    t.files_view.setCurrentRow(0)
    record(
        "three files traced in turn: the list says who each names, and each opens its own answer",
        listed == ["Match · Name Two", "No mark found", "Exact copy · اسم تجريبي"]
        and t.outcome is not None
        and t.outcome.answer is Answer.MATCH
        and t.suspect.path == leak
        and t.card.head.text() == "Name Two",
        repr(listed),
    )
    shot(w, "03c-trace-several")

    # The watched folder: a file dropped into it is traced by itself, once it has stopped growing.
    watched = media / "watched"
    watched.mkdir(exist_ok=True)
    t.watch_folder(watched)
    landed = watched / "landed.mp4"
    landed.write_bytes(leak.read_bytes())
    ok = wait(lambda: any(f.watched and f.run is not None for f in t.files), 600)
    f = next((f for f in t.files if f.watched), None)
    o = f.run.outcome if f is not None and f.run is not None else None
    record(
        "a file dropped into the watched folder is traced",
        ok
        and o is not None
        and o.answer is Answer.MATCH
        and o.trace.accused == ("Name Two",)
        and f.facts.path == landed,
        said(o),
    )
    wait(lambda: not t.driver.busy, 600)

    moved = media / "moved" / clip.name
    moved.parent.mkdir(exist_ok=True)
    clip.rename(moved)
    saved = [
        mf.parent / Manifest.load(mf).reference["file"]
        for mf in (manifest, second.manifest)
        if Manifest.load(mf).reference is not None
    ]
    record(
        "each job saved its encrypted reference beside its key",
        len(saved) == 2 and all(s.exists() for s in saved),
        ", ".join(s.name for s in saved),
    )
    o = trace(leak)
    record(
        "moved original: traced against the job's saved reference, and the answer says so",
        o is not None
        and o.answer is Answer.MATCH
        and o.trace.accused == ("Name Two",)
        and o.trace.used_reference
        and "saved reference" in w.trace.card.how.text(),
        said(o),
    )
    w.trace.card.evidence_btn.setChecked(True)
    record(
        "the evidence shows the saved reference, labelled as such",
        wait(lambda: pair.right.image is not None, 60) and "SAVED REFERENCE" in pair.right_title.text(),
        pair.right_title.text(),
    )
    w.trace.card.evidence_btn.setChecked(False)
    aside = [s.rename(media / s.name) for s in saved]
    o = trace(leak)
    asked = o is not None and o.answer is Answer.NEEDS_ORIGINAL and w.trace.card.relink_btn.isVisible()
    w.trace.relink(moved)
    wait(lambda: not w.trace.driver.busy, 600)
    o = w.trace.outcome
    record(
        "moved original and no reference: asked for, relinked, traced",
        asked
        and o is not None
        and o.answer is Answer.MATCH
        and o.trace.accused == ("Name Two",)
        and not o.trace.used_reference,
        f"asked: {asked}; {said(o)}",
    )
    for s, a in zip(saved, aside):
        a.rename(s)
    clip = moved
    w.show_page(2)
    shot(w, "04-jobs")

    changed = replace(w.prefs, check_updates=not w.prefs.check_updates)
    w.apply_prefs(changed)  # as Preferences > Save does
    w.shutdown()

    # Reopened: a new window over what the first one saved (its settings file and its library).
    w2 = MainWindow(store(state, out))
    w2.resize(1600, 1000)
    w2.show()
    record(
        "restart keeps the library", {e.manifest for e in w2.library.entries} == {manifest, second.manifest}
    )
    record("restart keeps the watched folder", w2.trace.watch.folder == watched, str(w2.trace.watch.folder))
    w2.trace.stop_watching()
    record(
        "restart keeps the settings",
        w2.prefs == changed and changed != store(state, out).default_prefs(),
        f"update check {'on' if w2.prefs.check_updates else 'off'}, copies in {w2.prefs.copies_dir}",
    )
    m2 = w2.mark
    m2.load_source(long)
    m2.add_names(["Cancel One", "Cancel Two"])
    before = sorted(p.name for p in (out / "copies").iterdir())
    m2.render()
    wait(lambda: m2.driver.run.stage == "encode" and m2.driver.run.done > 0.05, 120)
    m2.cancel()
    wait(lambda: not m2.driver.busy, 120)
    after = sorted(p.name for p in (out / "copies").iterdir())
    record(
        "cancel leaves no files",
        m2.driver.run.phase is Phase.CANCELLED and after == before,
        f"{m2.driver.run.phase}; new files: {sorted(set(after) - set(before))}",
    )

    m2.load_source(black)
    m2.add_names(["Black Source"])
    m2.render()
    wait(lambda: not m2.driver.busy, 300)
    msg = m2.rows_msg.text.text()
    record("black source refused with a message", m2.driver.run.phase is Phase.FAILED and bool(msg), msg)
    shot(w2, "05-error")

    def sheet(win=None):
        shown = [s for s in (win or w2).findChildren(QWidget, "Sheet") if s.isVisible()]
        return shown[-1] if shown else None

    m2.load_source(long)
    before = sorted(p.name for d in (out / "copies", out / "keys") for p in d.iterdir())
    m2.render()
    wait(lambda: m2.driver.run.stage == "encode" and m2.driver.run.done > 0.05, 120)
    w2.close()
    asked = sheet()
    if asked is not None and "Stop and Quit" in asked.buttons:
        asked.buttons["Stop and Quit"].click()
    closed = wait(lambda: not w2.isVisible(), 90)
    after = sorted(p.name for d in (out / "copies", out / "keys") for p in d.iterdir())
    record(
        "quit mid-render asks, stops and leaves no files",
        asked is not None and closed and after == before,
        f"asked: {asked is not None}; closed: {closed}; new files: {sorted(set(after) - set(before))}; gone: {sorted(set(before) - set(after))}",
    )
    w2.shutdown()

    # Opened again after that quit: the jobs and the settings are there, and nothing is left to clean up.
    w3 = MainWindow(store(state, out))
    w3.resize(1600, 1000)
    w3.show()
    wait(lambda: False, 0.5)
    left = sheet(w3)
    jobs = {e.manifest for e in w3.library.entries}
    record(
        "reopened after that quit: the jobs, the settings, nothing half made",
        jobs == {manifest, second.manifest} and w3.prefs == changed and left is None,
        f"jobs: {len(jobs)}; settings kept: {w3.prefs == changed}; "
        + (f"a sheet came up: {left.title.text()}" if left is not None else "no leftovers named"),
    )
    _sound_job(w3, media, ffmpeg, hide, record, wait)
    w3.shutdown()


# Programme-like sound for the sound check: pink noise under a loudness that wanders (a sine has
# nothing in the 0.5 to 4 kHz the mark lives in, and a steady level cannot be lined up).
SOUND_SRC = (
    "anoisesrc=color=pink:sample_rate=48000:amplitude=0.3:duration={d},"
    "volume='0.55+0.25*sin(2*PI*0.37*t)+0.15*sin(2*PI*1.13*t+1)+0.05*sin(2*PI*2.9*t)':eval=frame"
)


def _sound_job(w, media: Path, ffmpeg: str, hide: dict, record, wait) -> None:
    """A job made with the sound marked too: a copy of it, re-encoded with AAC sound, traces to
    the right person, and the answer says the sound took part."""
    from .answer import words
    from .model import Answer, Phase

    film = media / "with sound.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360:r=24:d=24",
            "-f",
            "lavfi",
            "-i",
            SOUND_SRC.format(d=24),
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(film),
        ],
        check=True,
        **hide,
    )
    m = w.mark
    w.show_page(0)
    m.load_source(film)
    m.table.selectAll()
    m.remove_selected()
    m.add_names(["Name Six", "Name Seven"])
    m.job_name.setText("Sound_Job")
    m.audio.setChecked(True)
    m.render()
    wait(lambda: not m.driver.busy, 600)
    ok = m.driver.run.phase is Phase.DONE
    record("a job with its sound marked too is rendered", ok, m.rows_msg.text.text())
    if not ok:
        return
    leak = media / "sound leak.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-i",
            str(m.outcome.copies[1]),
            "-c:v",
            "libx264",
            "-b:v",
            "400k",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(leak),
        ],
        check=True,
        **hide,
    )
    w.show_page(1)
    t = w.trace
    o = None
    if t.load_suspect(leak) and t.driver.busy:
        wait(lambda: not t.driver.busy, 600)
        o = t.outcome if t.driver.run.phase is Phase.DONE else None
    how = words(o, None).how if o is not None else ""
    record(
        "its copy, re-encoded with AAC sound, names the right person and says the sound took part",
        o is not None
        and o.answer is Answer.MATCH
        and o.trace.accused == ("Name Seven",)
        and o.trace.sound == "used"
        and "Read from the picture and the sound" in how,
        repr(o and (o.answer, o.trace and o.trace.accused, o.trace and o.trace.sound)) + f"; {how}",
    )
