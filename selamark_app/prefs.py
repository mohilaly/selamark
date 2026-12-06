"""Preferences: default folders, output, watermark lines, UI scale and updates, in an NLE-style dialog."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLineEdit, QListWidget, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from .model import ENCODER_LABEL, UI_SCALES, Preferences, card_text, folder_problem
from .widgets import InlineMessage, PathField, button, form, label, set_prop


class PrefsDialog(QDialog):
    def __init__(self, prefs: Preferences, encoders: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.setModal(True)
        self.resize(760, 480)
        self.result_prefs: Preferences | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("PrefsNav")
        self.nav.setFixedWidth(170)
        self.pages = QStackedWidget()

        self.copies = PathField("Default copies folder")
        self.keys = PathField("Default keys folder")
        self.folder_msg = InlineMessage()
        for f in (self.copies, self.keys):
            f.changed.connect(lambda _: self._validate())
            f.edit.textChanged.connect(lambda _: self._validate())
        folders = form([("Copies", self.copies),
                        label("New jobs put their copies here. Share this folder's files, one per recipient.",
                              "hint", wrap=True),
                        ("Keys", self.keys),
                        label("Private. Each job's key (its manifest) is kept here: anyone with it can trace "
                              "copies, so never share it or put it beside the copies.", "hint", wrap=True),
                        self.folder_msg], margins=(20, 18, 20, 18), label_w=70)

        self.encoder = QComboBox()
        for n in encoders:
            self.encoder.addItem(ENCODER_LABEL.get(n, n), n)
        self.crf = QSpinBox()
        self.crf.setRange(10, 30)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 16)
        output = form([("Encoder", self.encoder),
                       label("Only encoders that work on this computer are listed.", "hint", wrap=True),
                       ("Quality", self.crf),
                       label("Lower is higher quality and bigger files. 17 looks the same as the source.",
                             "hint", wrap=True),
                       ("Parallel", self.parallel),
                       label("How many copies are encoded together from one read of the source.", "hint",
                             wrap=True)], margins=(20, 18, 20, 18), label_w=70)

        self.visible = QCheckBox("Show the recipient's name on the picture")
        self.header = QLineEdit()
        self.footer = QLineEdit()
        self.footer.setPlaceholderText("{name} becomes each recipient's name")
        self.card_note = label("", "hint", wrap=True)
        watermark = form([self.visible, ("Header", self.header), ("Footer", self.footer),
                          label("Defaults for new jobs. Each job can change them in the Inspector.", "hint",
                                wrap=True), self.card_note], margins=(20, 18, 20, 18), label_w=70)

        self.scale = QComboBox()
        for s in UI_SCALES:
            self.scale.addItem(f"{s}%", s)
        appearance = form([("UI scale", self.scale),
                           label("Takes effect the next time SELAMARK opens.", "hint", wrap=True)],
                          margins=(20, 18, 20, 18), label_w=70)

        self.check_updates = QCheckBox("Check for updates when SELAMARK opens")
        updates = form([self.check_updates,
                        label("At most once a day, SELAMARK asks GitHub for its latest release and offers it if "
                              "it is newer. Nothing is sent but that request: no account, no files, no usage "
                              "data. Help > Check for Updates checks now.", "hint", wrap=True)],
                       margins=(20, 18, 20, 18), label_w=70)

        for title, page in (("Folders", folders), ("Output", output), ("Watermark", watermark),
                            ("Appearance", appearance), ("Updates", updates)):
            self.nav.addItem(title)
            wrap = QWidget()
            wl = QVBoxLayout(wrap)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setSpacing(0)
            t = label(title, name="PrefsTitle")
            t.setContentsMargins(20, 18, 20, 0)
            wl.addWidget(t)
            wl.addWidget(page)
            wl.addStretch(1)
            self.pages.addWidget(wrap)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)

        foot = QWidget()
        foot.setObjectName("ActionBar")
        foot.setFixedHeight(50)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(16, 0, 16, 0)
        fl.addWidget(button("Restore Defaults", "flat", None, self._defaults))
        fl.addStretch(1)
        fl.addWidget(button("Cancel", None, None, self.reject))
        self.save_btn = button("Save", "primary", None, self.accept)
        self.save_btn.setDefault(True)
        fl.addWidget(self.save_btn)
        root.addWidget(foot)
        self._defaults_prefs = prefs
        self.load(prefs)

    def set_defaults(self, prefs: Preferences) -> None:
        self._defaults_prefs = prefs

    def _defaults(self) -> None:
        self.load(self._defaults_prefs)

    def load(self, p: Preferences) -> None:
        self.copies.set_path(p.copies_dir)
        self.keys.set_path(p.keys_dir)
        i = self.encoder.findData(p.encoder)
        self.encoder.setCurrentIndex(max(0, i))
        self.crf.setValue(p.crf)
        self.parallel.setValue(p.parallel)
        self.visible.setChecked(p.visible)
        self.header.setText(p.header)
        self.footer.setText(p.footer)
        self._card = p.card                 # set in the Inspector (Save as Default); kept as it is here
        self.card_note.setText(f"Position, size, opacity and timing for new jobs: {card_text(p.card)}. Change them "
                               "in the Inspector's Visible watermark section, then choose Save as Default there.")
        self.scale.setCurrentIndex(max(0, self.scale.findData(p.ui_scale)))
        self.check_updates.setChecked(p.check_updates)
        self._validate()

    def prefs(self) -> Preferences | None:
        c, k = self.copies.path(), self.keys.path()
        if not c or not k or folder_problem(c, k):
            return None
        return Preferences(copies_dir=c, keys_dir=k, encoder=self.encoder.currentData() or "x264",
                           visible=self.visible.isChecked(), header=self.header.text().strip(),
                           footer=self.footer.text().strip(), crf=self.crf.value(), parallel=self.parallel.value(),
                           ui_scale=int(self.scale.currentData()), check_updates=self.check_updates.isChecked(),
                           card=self._card)

    def _validate(self) -> None:
        c, k = self.copies.path(), self.keys.path()
        why = None
        if not c or not k:
            why = "Both folders are needed."
        else:
            why = folder_problem(c, k)
        set_prop(self.keys.edit, "invalid", bool(why))
        if why:
            self.folder_msg.show_message(why)
        else:
            self.folder_msg.clear()
        self.save_btn.setEnabled(why is None)

    def accept(self) -> None:
        p = self.prefs()
        if p is None:
            self.nav.setCurrentRow(0)
            return
        self.result_prefs = p
        super().accept()
