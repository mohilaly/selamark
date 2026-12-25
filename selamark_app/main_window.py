"""The main window: menu bar, the three pages, the page bar, and what ties them together."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import QMainWindow, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget

from sela_mark.reference import sweep
from sela_mark.video import available_encoders

from . import changelog, engine, runner, theme, update
from .jobs_page import JobsPage
from .mark_page import MarkPage
from .model import Finished, Library, LibraryEntry, Preferences, app_title, unproven_words
from .online import Online, OnlineDialog
from .prefs import PrefsDialog
from .runner import interrupted_renders, owned
from .search import known_jobs
from .store import Store
from .theme import C
from .trace_page import TracePage
from .vault import LocalJob
from .widgets import PageBar, Sheet, reveal, shortcut, tool_button

MARK, TRACE, JOBS = range(3)
STOP_UPDATE_S = 40.0  # quitting waits at most this long for a download to stop (it reads with a 30 s timeout)


def _alive(w: QWidget) -> bool:
    """A sheet closes itself (and is deleted) when a button is pressed: a late signal must not touch it."""
    from shiboken6 import isValid

    return isValid(w) and w.isVisible()


class _Encoders(QObject):
    found = Signal(list)

    def start(self) -> None:
        threading.Thread(
            target=lambda: self.found.emit(available_encoders() or ["x264"]),
            daemon=True,
            name="selamark-encoders",
        ).start()


class MainWindow(QMainWindow):
    def __init__(self, store: Store | None = None, detect_encoders: bool = True):
        super().__init__()
        self.store = store or Store.default()
        self._used_before = self.store.used_before()  # before anything here saves a setting
        runner.LOG_DIR = self.store.data_dir / "logs"  # an engine that dies leaves its last words here
        self.prefs: Preferences = self.store.prefs()
        self.library: Library = self.store.library()
        self.encoders: list[str] = [self.prefs.encoder]
        self._stopping: Sheet | None = None
        self.update_url = update.LATEST_URL  # tests point it at a local server
        self._checker: update.Checker | None = None
        self._check_manual = False  # the running check was asked for: show its answer
        self._check_busy: Sheet | None = None
        self._downloader: update.Downloader | None = None
        self._install: tuple[update.Release, update.Ready] | None = None  # handed over as the window closes
        self._being_updated = False  # an update installs: this older copy only closes
        self._stopping_update: Sheet | None = (
            None  # quitting waits, with the window alive, for a download to stop
        )
        self._stop_by = 0.0
        self._running = update.register_running(self.running_folder)  # other copies see this one
        try:  # a film's reference left unencrypted by a run that was killed or crashed: removed now
            sweep()
        except OSError:
            pass
        self.setWindowTitle(app_title())  # which version this is, where it is always in sight
        self.setWindowIcon(theme.app_icon())
        self.setMinimumSize(1100, 700)

        self.mark = MarkPage(self.store, self.prefs)
        self.trace = TracePage(self.store, self.library)
        self.jobs = JobsPage(self.store, self.library)
        self.online = Online(self.store.data_dir, self.store.data_dir / "cache", self._local_jobs, self)
        self.jobs.online = self.online
        self.online.in_use = lambda: (
            self.trace.driver.busy
            or self.trace.opening_reference
            or self.jobs.ref_driver.busy
            or self.jobs.copies_driver.busy
        )
        self.online.changed.connect(self._online_changed)
        self.online.pulled.connect(self._pulled)
        self.online.signing_out.connect(lambda: self.trace.left())  # its pictures may be of such a job
        self.trace.driver.changed.connect(  # the check it recorded goes online too
            lambda run, ev: self.online.sync() if isinstance(ev, Finished) else None
        )
        self.jobs.ref_driver.changed.connect(
            lambda run, ev: self.online.sync() if isinstance(ev, Finished) else None
        )
        self.jobs.online_requested.connect(self.open_online)
        self.mark.job_made.connect(self._job_made)
        self.mark.card_default_saved.connect(self._card_default_saved)
        self.trace.entry_changed.connect(lambda e: self.set_library(self.library.put(e)))
        self.jobs.library_changed.connect(self.set_library)
        self.jobs.trace_requested.connect(self.trace_job)

        self.stack = QStackedWidget()
        for p in (self.mark, self.trace, self.jobs):
            self.stack.addWidget(p)
        gear = tool_button("", "gear", f"Preferences ({shortcut('Ctrl+,')})", "flat", self.open_prefs)
        gear.setIcon(theme.icon("gear", C["dim"], C["text"], px=18))
        self.page_bar = PageBar(
            [("Mark", "page-mark"), ("Trace", "page-trace"), ("Jobs", "page-jobs")], [gear]
        )
        self.page_bar.page_changed.connect(self.show_page)
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.stack, 1)
        lay.addWidget(self.page_bar)
        self.setCentralWidget(central)

        self._menus()
        self.tick = QTimer(self)
        self.tick.setInterval(500)
        self.tick.timeout.connect(lambda: (self.mark.tick(), self.trace.tick()))
        self.tick.start()
        self._restore()
        self.show_page(MARK)
        if detect_encoders:
            self._enc = _Encoders(self)
            self._enc.found.connect(self._encoders_found)
            self._enc.start()
        self._name_leftovers()
        self._online_changed()
        self.online.sync()

    # ---------- menus and shortcuts ----------

    def _act(
        self, menu, text: str, slot, shortcut=None, page: int | tuple[int, ...] | None = None
    ) -> QAction:
        a = QAction(text, self)
        if shortcut is not None:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        a.triggered.connect(slot)
        menu.addAction(a)
        if page is not None:
            self._page_actions[a] = frozenset((page,) if isinstance(page, int) else page)
        return a

    def _menus(self) -> None:
        self._page_actions: dict[QAction, frozenset[int]] = {}
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "Open Source…", self._open_source, QKeySequence.StandardKey.Open)
        self._act(f, "Open Suspect File…", self._open_suspect, "Ctrl+Shift+O")
        self._act(f, "Import Recipients…", lambda: self.mark.import_names(), "Ctrl+I", MARK)
        self._act(f, "Add Job from Manifest…", lambda: (self.show_page(JOBS), self.jobs.add_manifest()))
        self._act(f, "Jobs Online…", self.open_online)
        f.addSeparator()
        self._act(f, "Export Trace Report…", lambda: self.trace.export_pdf(), "Ctrl+E", TRACE)
        f.addSeparator()
        q = self._act(f, "Quit", self.close, QKeySequence.StandardKey.Quit)
        q.setMenuRole(QAction.MenuRole.QuitRole)

        e = mb.addMenu("&Edit")
        self._act(e, "Paste Recipients", self.mark.paste_names, QKeySequence.StandardKey.Paste, MARK)
        self._act(e, "Remove Selected Recipients", self.mark.remove_selected, None, MARK)
        e.addSeparator()
        p = self._act(e, "Preferences…", self.open_prefs, "Ctrl+,")
        p.setMenuRole(QAction.MenuRole.PreferencesRole)

        pb = mb.addMenu("&Playback")
        v = self.mark.viewer
        for text, slot, key in (
            ("Play / Pause", v.toggle, "Space"),
            ("Play Backward", lambda: v.shuttle(-1), "J"),
            ("Stop", lambda: v.shuttle(0), "K"),
            ("Play Forward", lambda: v.shuttle(1), "L"),
        ):
            self._act(pb, text, slot, key, MARK)
        for text, n, key in (("Previous Frame", -1, "Left"), ("Next Frame", 1, "Right")):
            self._act(pb, text, lambda _=False, n=n: self._step(n), key, (MARK, TRACE))
        self._act(pb, "Go to Start", v.go_start, "Home", MARK)
        self._act(pb, "Go to End", v.go_end, "End", MARK)
        pb.addSeparator()
        pair = self.trace.pair
        self._act(pb, "Previous Example of the Mark", lambda: pair.example(-1), "[", TRACE)
        self._act(pb, "Next Example of the Mark", lambda: pair.example(1), "]", TRACE)
        self._act(pb, "Reveal Hidden Mark", pair.reveal_btn.toggle, "R", TRACE)

        r = mb.addMenu("&Render")
        render = self._act(r, "Render Copies", self.mark.render, "Ctrl+R", MARK)
        self.mark.queue_changed.connect(lambda n: render.setText("Render Queue" if n else "Render Copies"))
        render.setText("Render Queue" if self.mark.queue else "Render Copies")
        self._act(r, "Add to Queue", self.mark.add_to_queue, "Ctrl+Shift+R", MARK)
        self._act(r, "Cancel Render", self.mark.cancel, None, MARK)
        r.addSeparator()
        self._act(r, "Trace", self.trace.trace, "Ctrl+T", TRACE)
        self._act(r, "Cancel Trace", self.trace.cancel, None, TRACE)

        w = mb.addMenu("&Workspace")
        for i, name in enumerate(("Mark", "Trace", "Jobs")):
            self._act(w, name, lambda _=False, i=i: self.show_page(i), f"Ctrl+{i + 1}")

        h = mb.addMenu("&Help")
        self._act(h, "What's New in SELAMARK", lambda: self.show_whats_new())  # not `checked` as `since`
        self._act(h, "Check for Updates…", self.check_for_updates)
        a = self._act(h, "About SELAMARK", self._about)
        a.setMenuRole(QAction.MenuRole.AboutRole)

    def _step(self, n: int) -> None:
        if self.stack.currentIndex() == TRACE:
            self.trace.pair.step(n)
        else:
            self.mark.viewer.step(n)

    def show_page(self, i: int) -> None:
        if i != MARK:
            self.mark.viewer.pause()
        if i != TRACE and self.stack.currentIndex() == TRACE:
            self.trace.left()
        self.stack.setCurrentIndex(i)
        self.page_bar.select(i)
        for a, pages in self._page_actions.items():
            a.setEnabled(i in pages)
        if i == TRACE:
            self.trace.refresh()
        if i == JOBS:
            self.jobs.refresh()

    # ---------- library ----------

    def set_library(self, lib: Library) -> None:
        self.library = lib
        self.store.save_library(lib)
        self.trace.set_library(lib)
        self.jobs.set_library(lib)

    def _job_made(self, entry: LibraryEntry) -> None:
        self.set_library(self.library.put(entry))
        self.online.sync()

    # ---------- jobs online (selamark_app/online.py) ----------

    def _local_jobs(self) -> tuple[LocalJob, ...]:
        """Every job this computer holds the key file of, for the sync."""
        made = {e.manifest: e.created for e in self.library.entries}
        out = []
        for j in known_jobs(self.library, self.store.prefs().keys_dir):
            try:
                when = made.get(j.manifest) or datetime.fromtimestamp(
                    j.manifest.stat().st_mtime
                ).astimezone().isoformat(timespec="seconds")
            except OSError:
                continue
            if j.manifest.exists():
                out.append(LocalJob(j.manifest, when))
        return tuple(out)

    def _pulled(self, jobs: tuple[LocalJob, ...]) -> None:
        lib = self.library
        for j in sorted(jobs, key=lambda j: j.created):
            entry = engine.entry_from_manifest(j.manifest, None)
            lib = lib.put(replace(entry, manifest=j.manifest, created=j.created or entry.created))
        newest = sorted(lib.entries, key=lambda e: e.created, reverse=True)
        self.set_library(Library(tuple(newest)))

    def _online_changed(self) -> None:
        self.trace.fetch = self.online.fetch
        if not self.online.signed_in:
            gone = [e for e in self.library.entries if e.manifest.is_relative_to(self.online.folder)]
            if gone:
                self.set_library(Library(tuple(e for e in self.library.entries if e not in gone)))
        if not self.online.driver.busy:
            self.jobs.online_changed()

    def open_online(self) -> OnlineDialog:
        dlg = OnlineDialog(self.online, self)
        dlg.open()
        return dlg

    def trace_job(self, entry: LibraryEntry) -> None:
        """Trace a file, trying this job first."""
        self.show_page(TRACE)
        self.trace.select_job(entry.manifest)
        self.trace.browse_suspect()

    # ---------- actions ----------

    def _open_source(self) -> None:
        self.show_page(MARK)
        self.mark.browse_source()

    def _open_suspect(self) -> None:
        self.show_page(TRACE)
        self.trace.browse_suspect()

    def _encoders_found(self, names: list[str]) -> None:
        self.encoders = names
        self.mark.set_encoders(names, self.prefs.encoder if self.prefs.encoder in names else names[0])

    def open_prefs(self) -> PrefsDialog:
        dlg = PrefsDialog(self.prefs, self.encoders, self)
        dlg.set_defaults(self.store.default_prefs())
        dlg.finished.connect(lambda code: self._prefs_closed(dlg) if code else None)
        dlg.open()
        return dlg

    def _prefs_closed(self, dlg: PrefsDialog) -> None:
        if dlg.result_prefs is None:
            return
        self.apply_prefs(dlg.result_prefs)

    def apply_prefs(self, p: Preferences) -> None:
        self.prefs = p
        self.store.save_prefs(p)
        self.mark.apply_prefs(p)

    def _card_default_saved(self, p: Preferences) -> None:
        """The Mark page's card becomes what new jobs start with. Nothing is applied to the job in
        hand: its encoder, quality and folders stay as they were set."""
        self.prefs = self.mark.prefs = p
        self.store.save_prefs(p)

    def _about(self) -> Sheet:
        return Sheet(
            self,
            f"SELAMARK {engine.ENGINE_VERSION}",
            "SELA Studios' forensic watermark.<br><br>One copy per recipient, each with their name on "
            "screen and a hidden fingerprint; a leaked file is traced back to whose copy it was, with a "
            "stated bound on the chance of naming the wrong person.<br><br>Inter and JetBrains Mono fonts: "
            "SIL Open Font License. ffmpeg: GPL v3, bundled. Every licence is listed in THIRD-PARTY-NOTICES.md, "
            "inside the app.",
            [("OK", None)],
        )

    # ---------- what's new (selamark_app/changelog.py) ----------

    def show_whats_new_on_launch(self) -> Sheet | None:
        """The first start of a newer version: the notes of every version since the last one opened
        here, once. A first install has nothing to compare and shows nothing; an older copy opened
        after a newer one shows nothing and keeps the newer as seen."""
        last, now = self.store.last_seen_version(), engine.ENGINE_VERSION
        try:
            current = changelog.parse_version(now)
        except ValueError:  # not x.y.z: compares with nothing, and never takes a newer one's place
            return None
        try:
            newer = last is None or current > changelog.parse_version(last)
        except ValueError:
            newer = True
        installing = update.install_running(self.update_folder)
        # Another version installing: this is an older copy (on Windows Setup.exe can still be ending
        # as this new version starts, and names this version: that is not an older copy).
        if (installing is not None and installing != now) or not newer:
            return None
        self.store.save_last_seen_version(now)
        if last is None and not self._used_before:
            return None
        return self.show_whats_new(last)

    def show_launch_sheets(self) -> None:
        """At a start: after Update Now whether it worked, then what is new once every card already
        open (that one, files a stopped render left) is closed. One card at a time: they differ in
        size, and one over the other showed both."""
        self.show_update_outcome()
        self._whats_new_when_clear()

    def _whats_new_when_clear(self, _=None) -> None:
        """What's new when no other card is open; else after the top one goes. Never while the window
        closes: then the notes wait for the next start."""
        if not (_alive(self) and self.isVisible()):
            return
        open_ = [s for s in self.findChildren(Sheet) if _alive(s) and s.isVisible()]
        if open_:
            open_[-1].destroyed.connect(self._whats_new_when_clear)
        else:
            self.show_whats_new_on_launch()

    def show_whats_new(self, since: str | None = None) -> Sheet | None:
        """Help > What's New: this version's notes from the change list the app carries; at a first
        start after an update, those of every version since `since` too."""
        text = changelog.read()
        found = changelog.since(since, engine.ENGINE_VERSION, text) if text else []
        if not found:
            return None
        md = "\n\n".join(f"### {heading}\n\n{body}" for heading, body in found)
        view = QTextBrowser()
        view.setObjectName("WhatsNew")
        view.setOpenExternalLinks(False)
        view.setOpenLinks(False)
        view.document().setIndentWidth(6)  # px: Qt's 40 leaves the narrow card's bullets a third of it
        view.setMarkdown(md)
        view.setFixedSize(416, 360)
        return Sheet(self, f"What's new in SELAMARK {engine.ENGINE_VERSION}", "", [("OK", None)], body=view)

    # ---------- updates (selamark_app/update.py) ----------

    def check_updates_on_launch(self) -> bool:
        """Ask GitHub for the latest release, if Preferences allow it and the last time was a day ago
        or more. Silent unless a newer release is found. True when a check was started."""
        now = update.now_utc()
        if (
            self._being_updated
            or not self.prefs.check_updates
            or not update.due(self.store.last_update_check(), now)
        ):
            return False
        self.store.save_last_update_check(now)
        self._check(manual=False)
        return True

    def check_for_updates(self) -> None:
        """Help > Check for Updates: every answer is shown, a failure in plain words."""
        self._check(manual=True)

    def _check(self, manual: bool) -> None:
        """One check at a time. A check asked for while the launch check runs waits for the same answer
        and shows it, whatever it is."""
        if manual and self._check_busy is None:
            self._check_busy = Sheet(
                self, "Checking for updates…", "Asking GitHub for the latest release of SELAMARK."
            )
        self._check_manual = self._check_manual or manual
        if self._checker is not None:
            return
        c = self._checker = update.Checker(self.update_url, self)
        c.found.connect(lambda rel: self._checked(rel, None))
        c.failed.connect(lambda err: self._checked(None, err))
        c.start()

    def _checked(self, rel: update.Release | None, err: update.UpdateError | None) -> None:
        manual, busy = self._check_manual, self._check_busy
        self._check_manual, self._check_busy = False, None
        if self._checker is not None:
            self._checker.deleteLater()
            self._checker = None
        if busy is not None and _alive(busy):
            busy.dismiss()
        if err is not None:
            if manual:
                self._plain_sheet("Could not check for updates", err.message, [("OK", None)])
            return
        if update.is_newer(rel):
            self._offer(rel)
        elif manual:
            self._plain_sheet(
                "SELAMARK is up to date",
                f"You have {engine.ENGINE_VERSION}. The latest release is {rel.version}.",
                [("OK", None)],
            )

    def _plain_sheet(self, title: str, text: str, buttons) -> Sheet:
        """A sheet whose text is shown as written (release notes may hold < and &)."""
        s = Sheet(self, title, "", buttons)
        s.text.setTextFormat(Qt.TextFormat.PlainText)
        s.set_text(text)
        return s

    @property
    def update_folder(self) -> Path:
        """Where Update Now keeps the download and its note for the next start."""
        return self.store.data_dir / "update"

    @property
    def running_folder(self) -> Path:
        """Where each running copy of SELAMARK keeps its mark (update.register_running)."""
        return self.store.data_dir / "running"

    def _offer(self, rel: update.Release) -> Sheet:
        """The new version and its date, what SELAMARK can do with it, then its notes, marked as
        GitHub's (they are not signed). Update Now installs it when this copy can update itself and
        the release has a signed installer for this computer; where this copy cannot update itself,
        Download saves that installer, checked the same way. A release that is not signed is named
        as such, without its notes, and nothing leads to it: anyone holding the repository could
        have published it."""
        if not rel.signed():
            return self._plain_sheet(
                f"SELAMARK {rel.version} is not signed",
                f"GitHub's latest release is SELAMARK {rel.version}, but it is not signed with "
                "SELAMARK's release key, so SELAMARK cannot tell that it is genuine and does not "
                f"offer it. Do not install it by hand. You have {engine.ENGINE_VERSION}.",
                [("OK", None)],
            )
        when = f" Released {rel.published:%d %b %Y}." if rel.published else ""
        head = f"You have {engine.ENGINE_VERSION}.{when}\n\n"
        notes = rel.short_notes()
        notes = f"\n\nFrom the release notes on GitHub:\n\n{notes}" if notes else ""
        title = f"SELAMARK {rel.version} is available"
        page = ("Release Page", lambda: self._get(rel))
        why = update.cannot_install_here()
        if why is None and rel.installable():
            return self._plain_sheet(
                title,
                head + "Update Now downloads it, checks it is signed with SELAMARK's "
                "release key, then closes SELAMARK, installs it and opens it again. Your jobs, "
                "keys and settings stay as they are." + notes,
                [("Later", None), page, ("Update Now", lambda: self.update_now(rel))],
            )
        if rel.installable():
            return self._plain_sheet(
                title,
                head + "Download saves its installer in your Downloads folder once it is "
                "checked against SELAMARK's release key. Then close SELAMARK and install it from "
                "there. Your jobs, keys and settings stay as they are."
                f"\n\n(Update Now is not available: {why})" + notes,
                [("Later", None), page, ("Download", lambda: self.download_update(rel))],
            )
        why = why or "This release has no installer for this computer."
        return self._plain_sheet(
            title, head + f"Update Now is not available: {why}" + notes, [("Later", None), page]
        )

    def _get(self, rel: update.Release) -> None:
        try:
            update.open_page(rel.page)
        except ValueError:  # never a page off the repository's releases
            self._plain_sheet("Could not open the release", f"See {update.RELEASES_PAGE}.", [("OK", None)])

    def _wait_for_work(self) -> Sheet:
        what = "render" if self.mark.driver.busy else "trace"
        return self._plain_sheet(
            f"Update when the {what} has finished",
            f"A {what} is running, and SELAMARK closes to install an update. Choose Update Now "
            "again when it has finished.",
            [("OK", None)],
        )

    def _close_the_others(self) -> Sheet:
        return self._plain_sheet(
            "Close the other SELAMARK first",
            "Another SELAMARK is open on this computer, and the update replaces the app it runs "
            "from. Close it (finish or stop its render or trace first), then choose Update Now "
            "again.",
            [("OK", None)],
        )

    def update_now(self, rel: update.Release) -> Sheet | None:
        """Download and check the release's installer on a thread, with a sheet to follow it."""
        if self.busy():
            return self._wait_for_work()
        if update.others_running(self.running_folder):
            return self._close_the_others()
        installing = update.install_running(self.update_folder)
        if installing is not None:  # one update at a time: never a second note over the first
            return self._plain_sheet(
                "An update is being installed",
                f"SELAMARK {installing} is being installed. Try again when it has finished, in "
                "a minute or two.",
                [("OK", None)],
            )
        return self._download(
            rel,
            self.update_folder,
            False,
            "SELAMARK could not update",
            lambda ready, sheet, stop: self._downloaded(rel, ready, sheet, stop),
        )

    def download_update(self, rel: update.Release) -> Sheet | None:
        """Download: the release's installer, checked as Update Now checks it, saved in the Downloads
        folder for this copy's user to install."""
        return self._download(
            rel,
            update.downloads_folder(),
            True,
            "SELAMARK could not download the update",
            lambda path, sheet, stop: self._saved(rel, path, sheet, stop),
        )

    def _download(self, rel: update.Release, folder: Path, save: bool, failed: str, done) -> Sheet | None:
        if self._downloader is not None:
            return None
        d = self._downloader = update.Downloader(rel, folder, self, save=save)
        sheet = self._plain_sheet(
            f"Downloading SELAMARK {rel.version}…",
            "Reading the release's signed list of files from GitHub.",
            [("Stop", d.stop.set)],
        )
        d.progress.connect(
            lambda got, total: (
                _alive(sheet)
                and sheet.set_text(
                    f"{got / 1e6:.0f} of {total / 1e6:.0f} MB. It is checked against the release's signed list when it is in."
                )
            )
        )
        d.done.connect(lambda got: done(got, sheet, d.stop))
        d.failed.connect(lambda err: self._not_downloaded(rel, err, sheet, failed))
        d.start()
        return sheet

    def _saved(self, rel: update.Release, path: Path, sheet: Sheet, stop) -> Sheet | None:
        self._download_ended(sheet)
        if stop.is_set():  # Stop pressed after it was saved, before this heard of it
            path.unlink(missing_ok=True)
            return None
        return self._plain_sheet(
            f"SELAMARK {rel.version} is downloaded",
            f"It is signed with SELAMARK's release key, and saved as:\n\n{path}\n\nClose SELAMARK, "
            "then open it to install the new version. Your jobs, keys and settings stay as "
            "they are.",
            [("OK", None), ("Show", lambda: reveal(path))],
        )

    def _download_ended(self, sheet: Sheet) -> None:
        if self._downloader is not None:
            self._downloader.deleteLater()
            self._downloader = None
        if _alive(sheet):
            sheet.dismiss()

    def _downloaded(self, rel: update.Release, ready: update.Ready, sheet: Sheet, stop) -> Sheet | None:
        self._download_ended(sheet)
        if stop.is_set():  # Stop pressed after it was ready, before this heard of it
            update.discard(ready.attempt)
            return None
        return self._plain_sheet(
            f"SELAMARK {rel.version} is ready to install",
            "It is signed with SELAMARK's release key. SELAMARK will close, install it and open "
            "again; this takes about a minute. Your jobs, keys and settings stay as they are.",
            [
                ("Not Now", lambda: update.discard(ready.attempt)),
                ("Restart and Install", lambda: self.install_update(rel, ready)),
            ],
        )

    def _not_downloaded(
        self, rel: update.Release, err: update.UpdateError, sheet: Sheet, title: str
    ) -> Sheet | None:
        self._download_ended(sheet)
        if err.problem is update.Problem.CANCELLED:  # the person stopped it
            return None
        return self._could_not_update(rel, err, title)

    def _could_not_update(
        self, rel: update.Release, err: update.UpdateError, title: str = "SELAMARK could not update"
    ) -> Sheet:
        """Why, in plain words. A release that failed its check may be someone else's: nothing then
        leads to its page."""
        return self._plain_sheet(
            title,
            err.message,
            [("OK", None)] if err.doubtful else [("OK", None), ("Release Page", lambda: self._get(rel))],
        )

    def install_update(self, rel: update.Release, ready: update.Ready) -> Sheet | None:
        """Close; as the window closes, the installer (or the macOS helper) is started, and it waits
        for SELAMARK to be gone."""
        if self.busy():
            return self._wait_for_work()
        if update.others_running(self.running_folder):
            return self._close_the_others()
        self._install = (rel, ready)
        self.close()
        return None

    def show_update_outcome(self) -> Sheet | None:
        """At a start after Update Now: whether it worked, once. An older copy opened while the update
        installs only says so and closes: it neither holds the files being replaced nor starts a
        second update."""
        installing = update.install_running(self.update_folder)
        if installing is not None and installing != engine.ENGINE_VERSION:
            self._being_updated = True
            return self._plain_sheet(
                "SELAMARK is being updated",
                f"SELAMARK {installing} is being installed. Quit this copy: the new version opens "
                "by itself when it is ready, or open SELAMARK again in a minute.",
                [("Quit", self.close)],
            )
        noted = (self.update_folder / update.PENDING).exists()
        got = update.outcome(self.update_folder)
        if not noted and not update.others_running(self.running_folder):
            update.clear_leftovers(self.update_folder)  # never at the start that reads a note
        if got is None:
            return None
        ok, text = got
        return self._plain_sheet(
            "SELAMARK is updated" if ok else "The update was not installed", text, [("OK", None)]
        )

    # ---------- files a stopped render could not remove ----------

    def _name_leftovers(self) -> None:
        """Files named at the last quit, and those a render killed with the app left behind: each
        still provably that render's own."""
        found, records, empty = interrupted_renders(self.store.renders_dir)
        left = [(p, run) for p, run in dict.fromkeys(self.store.leftovers() + found) if owned(p, run)]
        self.store.save_leftovers(left)
        for r in records:  # their files are in the leftovers list now
            r.unlink(missing_ok=True)
        paths = [p for p, _ in left]
        if left:
            Sheet(
                self,
                "Files left from a stopped render",
                self._leftovers_text(paths) + unproven_words(empty),
                [
                    ("Not Now", None),
                    ("Show", lambda: (reveal(paths[0]), self._name_leftovers())),
                    ("Remove Them", self._remove_leftovers),
                ],
            )
        elif empty:  # named once, with its record; never removed
            Sheet(
                self,
                "An empty file from a stopped render",
                unproven_words(empty).strip(),
                [("OK", None), ("Show", lambda: reveal(empty[0]))],
            )

    @staticmethod
    def _leftovers_text(left: list[Path]) -> str:
        """Each folder once, its files under it: a full path is too long to read in the sheet."""
        by_folder: dict[Path, list[str]] = {}
        for p in left:
            by_folder.setdefault(p.parent, []).append(p.name)
        listing = "\n".join(
            f"{folder}\n" + "\n".join(f"    {n}" for n in names) for folder, names in by_folder.items()
        )
        return (
            "A render stopped before it could clean up (the system held its files, or SELAMARK or the "
            "computer quit while it ran). Its partial files are still on disk:\n\n"
            + listing
            + "\n\nThey are not finished copies. Remove them now, or delete them yourself later."
        )

    def _remove_leftovers(self) -> None:
        """Remove what was offered, each file proved the render's own again right before: one that
        changed hands since (another run took the job's lock) is no longer offered, and stays."""
        left = []
        for p, run in self.store.leftovers():
            if not owned(p, run):
                continue
            try:
                p.unlink(missing_ok=True)
            except OSError:
                left.append((p, run))
        self.store.save_leftovers(left)
        if left:
            Sheet(
                self,
                "Some files are still in use",
                self._leftovers_text([p for p, _ in left]),
                [("Not Now", None), ("Try Again", self._remove_leftovers)],
            )

    def _record_leftovers(self) -> None:
        """Files the last render's hard stop could not remove, with its run id. (A search writes nothing.)"""
        job = self.mark.job
        left = [
            (p, job.run_id)
            for p in self.mark.driver.run.leftovers
            if job is not None and owned(p, job.run_id)
        ]
        if left:
            self.store.save_leftovers(self.store.leftovers() + left)

    # ---------- window state ----------

    def _restore(self) -> None:
        geo = self.store.layout("window/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1600, 1000)
        for p in (self.mark, self.trace, self.jobs):
            p.restore_layout()

    def save_state(self) -> None:
        self.store.save_layout("window/geometry", self.saveGeometry())
        for p in (self.mark, self.trace, self.jobs):
            p.save_layout()
        self.store.settings.sync()

    def busy(self) -> bool:
        return self.mark.driver.busy or self.trace.driver.busy

    def closeEvent(self, e: QCloseEvent) -> None:
        install, self._install = self._install, None
        if self._stopping is not None or self.busy():
            e.ignore()
            if self._stopping is None:
                what = "A render" if self.mark.driver.busy else "A trace"
                Sheet(
                    self,
                    "Quit SELAMARK?",
                    f"{what} is running. Stop it and quit? A stopped render keeps no copies.",
                    [("Keep Working", None), ("Stop and Quit", self._stop_and_quit, "danger")],
                )
            return
        if self._downloader is not None and self._downloader.running():
            e.ignore()  # the event loop runs on while the download stops and clears its files
            if self._stopping_update is None:
                self._downloader.stop.set()
                self._stopping_update = Sheet(
                    self,
                    "Stopping the update…",
                    "SELAMARK closes when the download has stopped and its files are removed.",
                )
                self._stop_by = time.monotonic() + STOP_UPDATE_S
                QTimer.singleShot(100, self._close_when_update_stopped)
            return
        if install is not None:  # Restart and Install: the installer waits for this process to end
            try:
                update.hand_over(*install, self.update_folder)
            except update.UpdateError as err:
                e.ignore()
                self._could_not_update(install[0], err)
                return
        self.shutdown()
        e.accept()

    def _close_when_update_stopped(self) -> None:
        d = self._downloader
        if d is not None and d.running() and time.monotonic() < self._stop_by:
            QTimer.singleShot(100, self._close_when_update_stopped)
            return
        self._downloader = None  # stopped; or, past STOP_UPDATE_S, left (the next start clears its files)
        if self._stopping_update is not None and _alive(self._stopping_update):
            self._stopping_update.dismiss()
        self._stopping_update = None
        self.close()

    def _stop_and_quit(self) -> None:
        """Cancel, and keep the event loop running while the engine stops and its files go."""
        self._stopping = Sheet(
            self,
            "Stopping…",
            "Stopping the engine and removing its partial files. This can take up to 20 seconds.",
        )
        for d in (self.mark.driver, self.trace.driver):
            d.changed.connect(self._quit_when_stopped)
            d.cancel()
        self._quit_when_stopped()

    def _quit_when_stopped(self, *_) -> None:
        if self._stopping is None or self.busy():
            return
        self._stopping.dismiss()
        self._stopping = None
        QTimer.singleShot(0, self.close)

    def shutdown(self) -> None:
        if self._downloader is not None:  # stopped, and given time to clear its attempt
            self._downloader.stop.set()
            self._downloader.wait(15)
        if self._running is not None:
            self._running.unlock()
            self._running = None
        self.save_state()
        self.mark.stop_queue()  # no queued job starts in a window that is closing
        self.mark.driver.stop_now()
        self.trace.driver.stop_now()
        self.online.stop()
        self.jobs.copies_driver.stop_now()
        self.jobs.ref_driver.stop_now()  # a reference being made: its key file is not changed
        self._record_leftovers()
        self.mark.viewer.shutdown()
        self.trace.shutdown()
        self.mark.thumbs.stop()
        self.jobs.thumbs.stop()
