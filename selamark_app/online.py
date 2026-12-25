"""Jobs online in the window: signing in and out, and the sync that runs by itself while signed in. What
is sent and how it is locked is vault.py's; the work runs in an engine process (runner.py)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import credentials
from .driver import RunDriver
from .model import Failed, Finished, Phase
from .runner import EngineProcess, run_open_vault, run_sync
from .vault import SHORTEST, Access, LocalJob, Saved, Synced, SyncRequest, fetch_reference, saved_here
from .widgets import InlineMessage, Segmented, Sheet, button, form, label

EVERY_MS = 10 * 60 * 1000  # how often other computers' jobs are looked for while SELAMARK is open


@dataclass(frozen=True)
class Account:
    """What this computer keeps while signed in."""

    access: Access
    code: str = field(repr=False)  # the sign-in code: locked with the passphrase, which is not kept

    def dumps(self) -> str:
        return json.dumps(dict(access=self.access.dumps(), code=self.code))

    @staticmethod
    def loads(text: str) -> Account:
        d = json.loads(text)
        return Account(Access.loads(d["access"]), str(d["code"]))


class Online(QObject):
    """The signed-in account, and one sync at a time. `changed` fires when what is shown may differ;
    `pulled` brings jobs made on other computers."""

    changed = Signal()
    pulled = Signal(object)  # tuple[LocalJob, ...]
    signing_out = Signal()  # before the jobs that came from online are removed

    def __init__(
        self, data_dir: Path, cache_dir: Path, jobs: Callable[[], tuple[LocalJob, ...]], parent=None
    ):
        super().__init__(parent)
        self.place, self.folder, self.cache_dir = data_dir / "online.key", data_dir / "online", cache_dir
        self._jobs = jobs
        self.in_use: Callable[[], bool] = lambda: False  # a trace, or another engine run, reads the jobs
        self.account: Account | None = None
        self.last: datetime | None = None  # when a sync last ended well
        self.trouble = ""  # why the last one did not, or what it could not save
        self.driver = RunDriver(self)
        self.driver.changed.connect(self._ran)
        self._again = False
        self.timer = QTimer(self)
        self.timer.setInterval(EVERY_MS)
        self.timer.timeout.connect(self.sync)
        text = credentials.load(self.place)
        if text:
            try:
                self.account = Account.loads(text)
                self.timer.start()
            except (ValueError, KeyError, TypeError):  # from a version that kept something else
                self.trouble = "SELAMARK could not read its online sign-in. Sign in again."
        self._saved = saved_here(self.folder) if self.account else {}

    @property
    def signed_in(self) -> bool:
        return self.account is not None

    @property
    def fetch(self) -> Callable[..., None] | None:
        """How a search brings a reference that is online (SearchRequest.fetch)."""
        return partial(fetch_reference, self.account.access) if self.account else None

    def saved(self, manifest: Path) -> Saved | None:
        """What of a job is online, as the last sync found it; None when not signed in."""
        return self._saved.get(manifest, Saved.NOT_YET) if self.account else None

    def words(self) -> str:
        """One line on how things stand."""
        if not self.account:
            return self.trouble or "Not signed in"
        if self.driver.busy:
            return f"{self.driver.run.message or 'Looking at what is online'}… {self.driver.run.done:.0%}"
        if self.trouble:
            return self.trouble
        return f"Everything is online. Last looked at {self.last:%H:%M}." if self.last else "Signed in"

    def sign_in(self, account: Account) -> str:
        """Keep the account and sync. Why it is not kept for the next launch, if it is not."""
        try:
            credentials.keep(self.place, account.dumps())
            note = ""
        except (credentials.CannotKeep, OSError) as e:
            note = f"SELAMARK will ask you to sign in again next time: {e}."
        self.account, self.trouble, self.last = account, "", None
        self._saved = saved_here(self.folder)
        self.timer.start()
        self.sync()
        return note

    def sign_out(self) -> bool:
        """Forget the account and remove the jobs that came from online. Nothing online changes, and the
        jobs made on this computer stay. False, with nothing done, while a trace reads them."""
        if self.in_use():
            return False
        self.signing_out.emit()
        self.timer.stop()
        self._again = False
        self.driver.stop_now()
        self.account, self.trouble, self.last, self._saved = None, "", None, {}
        credentials.forget(self.place)
        shutil.rmtree(self.folder, ignore_errors=True)
        if self.folder.exists():
            self.trouble = f"Signed out, but some files are in use and were left. Delete {self.folder}."
        self.changed.emit()
        return True

    def sync(self) -> None:
        """Send what is new and fetch what other computers made; again after the one running, if any."""
        if not self.account:
            return
        if self.driver.busy:
            self._again = True
            return
        self._again = False
        req = SyncRequest(self.account.access, self._jobs(), self.cache_dir, self.folder)
        try:
            self.driver.start(EngineProcess(run_sync, req))
        except OSError as e:
            self.trouble = f"Your jobs could not be saved online: {e}"
            self.changed.emit()

    def _ran(self, run, ev) -> None:
        if isinstance(ev, Finished):
            got: Synced = ev.outcome
            self.last = datetime.now()
            self.trouble = " ".join(got.problems[:3])
            self._saved = saved_here(self.folder) | got.saved
            if got.pulled:
                self.pulled.emit(got.pulled)
                self._again = True  # the next sync sees them in the library, and notes it
        elif isinstance(ev, Failed):
            self.trouble = ev.problem.message
            self._saved = saved_here(self.folder)
        self.changed.emit()
        if run.phase in (Phase.DONE, Phase.FAILED) and self._again:
            QTimer.singleShot(0, self.sync)

    def stop(self) -> None:
        """The app closes: an upload under way goes on, from its start, the next time it opens."""
        self.timer.stop()
        self._again = False
        self.driver.stop_now()


# ---------- the dialog ----------


@dataclass(frozen=True)
class OpenRequest:
    """What the sign-in form holds: the storage's own details, or a sign-in code."""

    passphrase: str = field(repr=False)
    details: tuple[str, str, str, str] | None = field(default=None, repr=False)
    code: str = field(default="", repr=False)


class OnlineDialog(QDialog):
    """Sign in on the first computer (the storage's details) or another one (a sign-in code); once signed
    in, how things stand, the code for the next computer, and Sign Out."""

    def __init__(self, online: Online, parent: QWidget | None = None):
        super().__init__(parent)
        self.online = online
        self.setWindowTitle("Jobs Online")
        self.setModal(True)
        self.resize(560, 520)
        self.driver = RunDriver(self)
        self.driver.changed.connect(self._opened)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.pages = QStackedWidget()
        for page in (self._sign_in_page(), self._recovery_page(), self._account_page()):
            self.pages.addWidget(page)
        root.addWidget(self.pages, 1)
        online.changed.connect(self._say)
        self._show()

    def _page(self, title: str, *parts: QWidget) -> tuple[QWidget, QHBoxLayout]:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        t = label(title, name="PrefsTitle")
        t.setContentsMargins(20, 18, 20, 0)
        lay.addWidget(t)
        for p in parts:
            lay.addWidget(p)
        lay.addStretch(1)
        foot = QWidget()
        foot.setObjectName("ActionBar")
        foot.setFixedHeight(50)
        row = QHBoxLayout(foot)
        row.setContentsMargins(16, 0, 16, 0)
        lay.addWidget(foot)
        return page, row

    @staticmethod
    def _field(secret: bool = False, hint: str = "") -> QLineEdit:
        e = QLineEdit()
        e.setPlaceholderText(hint)
        if secret:
            e.setEchoMode(QLineEdit.EchoMode.Password)
        return e

    # ---------- signing in ----------

    def _sign_in_page(self) -> QWidget:
        self.which = Segmented(["First computer", "Another computer"])
        self.which.currentIndexChanged.connect(lambda i: (self.forms.setCurrentIndex(i), self._ready()))
        self.address = self._field(hint="https://….r2.cloudflarestorage.com")
        self.bucket = self._field(hint="selamark")
        self.key_id = self._field()
        self.secret = self._field(secret=True)
        self.passphrase = self._field(secret=True, hint=f"At least {SHORTEST} characters: a few words, say")
        self.again = self._field(secret=True)
        first = form(
            [
                label(
                    "Your jobs are kept in a Cloudflare R2 bucket of your own: make an empty "
                    "bucket there, and an access key that may read and write that bucket alone.",
                    "hint",
                    wrap=True,
                ),
                ("Address", self.address),
                ("Bucket", self.bucket),
                ("Access key ID", self.key_id),
                ("Secret key", self.secret),
                ("Passphrase", self.passphrase),
                ("Again", self.again),
                label(
                    "Everything is locked with the passphrase before it leaves this computer: nobody else, "
                    "the storage's owner included, can read it. Jobs already there open with theirs, or "
                    "with their recovery key.",
                    "hint",
                    wrap=True,
                ),
            ],
            margins=(20, 6, 20, 6),
            label_w=90,
        )
        self.code = QPlainTextEdit()
        self.code.setPlaceholderText("SELAMARK-online-1:…")
        self.code.setFixedHeight(90)
        self.code_pass = self._field(secret=True)
        other = form(
            [
                label(
                    "On a computer that is signed in, open Jobs Online and choose Copy Sign-in Code.",
                    "hint",
                    wrap=True,
                ),
                ("Sign-in code", self.code),
                ("Passphrase", self.code_pass),
            ],
            margins=(20, 6, 20, 6),
            label_w=90,
        )
        self.forms = QStackedWidget()
        for f in (first, other):
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(f)
            lay.addStretch(1)  # the rows keep together at the top
            self.forms.addWidget(page)
        for e in (
            self.address,
            self.bucket,
            self.key_id,
            self.secret,
            self.passphrase,
            self.again,
            self.code_pass,
        ):
            e.textChanged.connect(self._ready)
        self.code.textChanged.connect(self._ready)
        top = form([self.which], margins=(20, 12, 20, 4))
        self.msg = InlineMessage()
        under = form([self.msg], margins=(20, 0, 20, 8))
        page, row = self._page("Jobs Online", top, self.forms, under)
        row.addStretch(1)
        row.addWidget(button("Cancel", None, None, self.reject))
        self.go = button("Sign In", "primary", None, self.start)
        self.go.setDefault(True)
        row.addWidget(self.go)
        return page

    def request(self) -> OpenRequest | None:
        """The form as filled, or None while something is missing."""
        if self.which.currentIndex() == 1:
            code, said = self.code.toPlainText().strip(), self.code_pass.text()
            return OpenRequest(said, code=code) if code and said else None
        details = tuple(e.text().strip() for e in (self.address, self.bucket, self.key_id, self.secret))
        said = self.passphrase.text()
        details = (details[0].rstrip("/").removesuffix(f"/{details[1]}"), *details[1:])  # as R2 shows it
        return OpenRequest(said, details) if all(details) and said and said == self.again.text() else None

    def _ready(self) -> None:
        self.go.setEnabled(self.request() is not None and not self.driver.busy)

    def start(self) -> None:
        req = self.request()
        if req is None or self.driver.busy:
            return
        self.msg.show_message("Opening your jobs online…", "info")
        try:
            self.driver.start(EngineProcess(run_open_vault, req))
        except OSError as e:
            self.msg.show_message(f"Can't sign in: {e}")
        self._ready()

    def _opened(self, run, ev) -> None:
        if isinstance(ev, Failed):
            self.msg.show_message(ev.problem.message)
        elif isinstance(ev, Finished):
            access, code, recovery = ev.outcome
            for e in (self.secret, self.passphrase, self.again, self.code_pass):
                e.clear()
            self._note = self.online.sign_in(Account(access, code))
            if recovery:
                self.recovery.setText(recovery)
                self.pages.setCurrentIndex(1)
            else:
                self._show()
        self._ready()

    # ---------- the recovery key, shown once ----------

    def _recovery_page(self) -> QWidget:
        self.recovery = label("", name="SheetTitle", wrap=True)
        self.recovery.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.kept = QCheckBox("I have saved the recovery key")
        self.kept.toggled.connect(lambda on: self.done_btn.setEnabled(on))
        body = form(
            [
                label(
                    "This opens your jobs if the passphrase is ever lost. It is shown this once and kept "
                    "nowhere. Without the passphrase and this key, nobody can open them, SELAMARK included.",
                    wrap=True,
                ),
                self.recovery,
                button("Copy", None, None, lambda: QGuiApplication.clipboard().setText(self.recovery.text())),
                label(
                    "Keep it in a password manager or on paper, with the storage's details.",
                    "hint",
                    wrap=True,
                ),
                self.kept,
            ],
            margins=(20, 12, 20, 12),
            gap=12,
        )
        page, row = self._page("Your Recovery Key", body)
        row.addStretch(1)
        self.done_btn = button("Done", "primary", None, self._recovery_kept)
        self.done_btn.setEnabled(False)
        row.addWidget(self.done_btn)
        return page

    def _recovery_kept(self) -> None:
        self.recovery.clear()
        self._show()

    def reject(self) -> None:
        """Esc and the close button: the recovery key is not passed by unread."""
        if self.pages.currentIndex() == 1 and not self.kept.isChecked():
            return
        self.driver.stop_now()
        super().reject()

    # ---------- signed in ----------

    def _account_page(self) -> QWidget:
        self._note = ""
        self.where = label("", wrap=True)
        self.state = label("", wrap=True)
        self.keep_note = label("", "hint", wrap=True)
        self.sync_btn = button("Sync Now", None, "online", self.online.sync)
        self.code_btn = button("Copy Sign-in Code", None, "key", self.copy_code)
        body = form(
            [
                self.where,
                self.state,
                self.sync_btn,
                label(
                    "Each new job goes online by itself, with its key, its names and the small encrypted "
                    "reference of its film. The copies are never sent, and a trace never needs them.",
                    "hint",
                    wrap=True,
                ),
                self.code_btn,
                label(
                    "On your next computer choose Another computer, paste the code and type your passphrase. "
                    "The code opens nothing without it.",
                    "hint",
                    wrap=True,
                ),
                self.keep_note,
            ],
            margins=(20, 12, 20, 12),
            gap=10,
        )
        page, row = self._page("Jobs Online", body)
        row.addWidget(button("Sign Out…", "flat", None, self.ask_sign_out))
        row.addStretch(1)
        row.addWidget(button("Close", "primary", None, self.accept))
        return page

    def _show(self) -> None:
        self.pages.setCurrentIndex(2 if self.online.signed_in else 0)
        self._ready()
        self._say()

    def _say(self) -> None:
        if (a := self.online.account) is not None:
            self.where.setText(f"Signed in to the bucket “{a.access.connection.bucket}”.")
        self.state.setText(self.online.words())
        self.keep_note.setText(self._note)
        self.sync_btn.setEnabled(not self.online.driver.busy)

    def copy_code(self) -> None:
        QGuiApplication.clipboard().setText(self.online.account.code)
        self.code_btn.setText("Copied")
        QTimer.singleShot(2000, self, lambda: self.code_btn.setText("Copy Sign-in Code"))

    def _held(self) -> bool:
        if not self.online.in_use():
            return False
        self.state.setText("A trace, or other work on a job, is running. Sign out when it has ended.")
        return True

    def ask_sign_out(self) -> None:
        if self._held():
            return
        behind = self.online.trouble or self.online.driver.busy
        Sheet(
            self,
            "Sign out on this computer?",
            "Jobs that came from online leave this computer. Those made here stay, and nothing online changes."
            + (" The last sync did not finish: what it had not sent yet stays only here." if behind else ""),
            [("Cancel", None), ("Sign Out", self._sign_out, "danger")],
        )

    def _sign_out(self) -> None:
        if self._held() or not self.online.sign_out():
            return
        self._show()
        if self.online.trouble:
            self.msg.show_message(self.online.trouble)
