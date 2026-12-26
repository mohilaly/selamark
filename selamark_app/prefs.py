"""Preferences: default folders, output, watermark lines, UI scale and updates, in an NLE-style dialog."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .model import ENCODER_LABEL, UI_SCALES, Preferences, card_text, folder_problem, quality_words
from .theme import C
from .widgets import InlineMessage, PathField, QualityBox, button, form, label, set_prop


class Swatches(QWidget):
    """Colours to choose from with one click, and one of your own. `value()` is "" for the first,
    the one Underprint comes with."""

    changed = Signal()

    def __init__(self, choices: tuple[tuple[str, str], ...], what: str):
        super().__init__()
        self.choices, self.what = choices, what
        self._own = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QToolButton] = []
        for i, (name, colour) in enumerate((*choices, ("Your own", ""))):
            b = QToolButton()
            b.setCheckable(True)
            b.setFixedSize(26, 26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(name if colour else f"Choose your own {what}")
            self.group.addButton(b, i)
            self.buttons.append(b)
            lay.addWidget(b)
            self._paint(b, colour)
        self.own_btn = self.buttons[-1]
        self.own_btn.setText("+")
        lay.addStretch(1)
        self.buttons[0].setChecked(True)
        self.group.idClicked.connect(self._clicked)

    @staticmethod
    def _paint(b: QToolButton, colour: str) -> None:
        b.setStyleSheet(
            f"QToolButton {{ background: {colour or C['raised']}; border: 2px solid {C['edge']}; border-radius: 13px;"
            f" padding: 0; min-height: 0; color: {C['dim']}; font-weight: 600; }}"
            f"QToolButton:hover {{ border-color: {C['dim']}; }}"
            f"QToolButton:checked {{ border-color: {C['text']}; }}"
        )

    def _clicked(self, i: int) -> None:
        if i == len(self.choices):  # your own: ask for it; no answer leaves things as they were
            got = self.ask(QColor(self.value() or self.choices[0][1]))
            if got is None:
                self.set(self._was)
                return
            self.set(got)
        self._was = self.value()
        self.changed.emit()

    def ask(self, start: QColor) -> str | None:
        """A colour of the user's own, or None if they chose none (tests replace this)."""
        got = QColorDialog.getColor(start, self, f"Choose your own {self.what}")
        return got.name() if got.isValid() else None

    def value(self) -> str:
        i = self.group.checkedId()
        return self._own if i == len(self.choices) else "" if i == 0 else self.choices[i][1]

    def set(self, colour: str) -> None:
        colour = colour.lower() if theme.is_colour(colour) else ""
        known = [c.lower() for _, c in self.choices]
        if colour in ("", known[0]):
            i = 0
        elif colour in known:
            i = known.index(colour)
        else:
            i, self._own = len(self.choices), colour
            self._paint(self.own_btn, colour)
            self.own_btn.setText("")
        self.buttons[i].setChecked(True)
        self._was = self.value()


class LookPreview(QWidget):
    """A corner of the app drawn in a palette: panel, header, a line of each text colour, an
    input, the main button and a selected row."""

    def __init__(self):
        super().__init__()
        self.colours = dict(theme.DEFAULTS)
        self.setFixedHeight(132)
        self.setMinimumWidth(300)

    def show_palette(self, colours: dict[str, str]) -> None:
        self.colours = colours
        self.update()

    def paintEvent(self, e) -> None:
        c, p = self.colours, QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QColor(c["edge"]))
        p.setBrush(QColor(c["window"]))
        p.drawRoundedRect(r, 6, 6)
        panel = r.adjusted(8, 8, -8, -8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["panel"]))
        p.drawRect(panel)
        p.setBrush(QColor(c["header"]))
        p.drawRect(QRectF(panel.left(), panel.top(), panel.width(), 24))
        p.setFont(theme.ui_font(11, theme.QFont.Weight.DemiBold))
        p.setPen(QColor(c["dim"]))
        p.drawText(
            QRectF(panel.left() + 10, panel.top(), 200, 24), Qt.AlignmentFlag.AlignVCenter, "INSPECTOR"
        )
        p.setFont(theme.ui_font(12))
        y = panel.top() + 32
        p.setPen(QColor(c["text"]))
        p.drawText(QRectF(panel.left() + 10, y, 90, 22), Qt.AlignmentFlag.AlignVCenter, "Text")
        p.setPen(QColor(c["faint"]))
        p.drawText(QRectF(panel.left() + 50, y, 120, 22), Qt.AlignmentFlag.AlignVCenter, "and a hint")
        p.setPen(QColor(c["edge"]))
        p.setBrush(QColor(c["raised"]))
        p.drawRoundedRect(QRectF(panel.left() + 130, y, panel.width() - 250, 22), 4, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["accent"]))
        button_r = QRectF(panel.right() - 110, y - 1, 100, 24)
        p.drawRoundedRect(button_r, 4, 4)
        p.setPen(QColor(c["on_accent"]))
        p.setFont(theme.ui_font(12, theme.QFont.Weight.DemiBold))
        p.drawText(button_r, Qt.AlignmentFlag.AlignCenter, "Render Copies")
        p.setFont(theme.ui_font(12))
        for i, (ground, colour, text) in enumerate(
            (("select", "text", "001   Name One"), ("alt", "dim", "002   Name Two"))
        ):
            row = QRectF(panel.left(), y + 32 + i * 24, panel.width(), 24)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c[ground]))
            p.drawRect(row)
            p.setPen(QColor(c[colour]))
            p.drawText(row.adjusted(10, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
            if i == 0:
                p.setPen(QColor(c["accent"]))
                p.drawText(
                    row.adjusted(0, 0, -10, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                    "Encoding",
                )


class PrefsDialog(QDialog):
    def __init__(self, prefs: Preferences, encoders: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.setModal(True)
        self.resize(760, 520)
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
        folders = form(
            [
                ("Copies", self.copies),
                label(
                    "New jobs put their copies here. Share this folder's files, one per recipient.",
                    "hint",
                    wrap=True,
                ),
                ("Keys", self.keys),
                label(
                    "Private. Each job's key (its manifest) is kept here: anyone with it can trace "
                    "copies, so never share it or put it beside the copies.",
                    "hint",
                    wrap=True,
                ),
                self.folder_msg,
            ],
            margins=(20, 18, 20, 18),
            label_w=70,
        )

        self.encoder = QComboBox()
        for n in encoders:
            self.encoder.addItem(ENCODER_LABEL.get(n, n), n)
        self.crf = QualityBox()
        self.quality_note = label("", "hint", wrap=True)
        self.crf.valueChanged.connect(lambda crf: self.quality_note.setText(quality_words(crf)))
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 16)
        self.parallel.valueChanged.connect(
            lambda n: self.parallel.setSuffix(" copy" if n == 1 else " copies")
        )
        output = form(
            [
                ("Encoder", self.encoder),
                label("Only encoders that work on this computer are listed.", "hint", wrap=True),
                ("Quality", self.crf),
                self.quality_note,
                ("At once", self.parallel),
                label(
                    "How many copies are made at the same time, from one read of the source.",
                    "hint",
                    wrap=True,
                ),
            ],
            margins=(20, 18, 20, 18),
            label_w=70,
        )

        self.visible = QCheckBox("Show the recipient's name on the picture")
        self.header = QLineEdit()
        self.footer = QLineEdit()
        self.footer.setPlaceholderText("{name} becomes each recipient's name")
        self.card_note = label("", "hint", wrap=True)
        watermark = form(
            [
                self.visible,
                ("Header", self.header),
                ("Footer", self.footer),
                label("Defaults for new jobs. Each job can change them in the Inspector.", "hint", wrap=True),
                self.card_note,
            ],
            margins=(20, 18, 20, 18),
            label_w=70,
        )

        self.scale = QComboBox()
        for s in UI_SCALES:
            self.scale.addItem(f"{s}%", s)
        self.main_colour = Swatches(theme.MAINS, "main colour")
        self.accent_colour = Swatches(theme.ACCENTS, "accent colour")
        self.look = LookPreview()
        for sw in (self.main_colour, self.accent_colour):
            sw.changed.connect(self._show_look)
        appearance = form(
            [
                ("Main colour", self.main_colour),
                label(
                    "The panels. Underprint stays a dark app: a light colour of your own is darkened.",
                    "hint",
                    wrap=True,
                ),
                ("Accent", self.accent_colour),
                label(
                    "The main button, what is selected, and progress. A colour too dark to read "
                    "is lightened.",
                    "hint",
                    wrap=True,
                ),
                self.look,
                ("UI scale", self.scale),
                label("Colours and scale take effect the next time Underprint opens.", "hint", wrap=True),
            ],
            margins=(20, 18, 20, 18),
            label_w=80,
        )

        self.check_updates = QCheckBox("Check for updates when Underprint opens")
        updates = form(
            [
                self.check_updates,
                label(
                    "At most once a day, Underprint asks GitHub for its latest release and offers it if "
                    "it is newer. Nothing is sent but that request: no account, no files, no usage "
                    "data. Help > Check for Updates checks now.",
                    "hint",
                    wrap=True,
                ),
            ],
            margins=(20, 18, 20, 18),
            label_w=70,
        )

        for title, page in (
            ("Folders", folders),
            ("Output", output),
            ("Watermark", watermark),
            ("Appearance", appearance),
            ("Updates", updates),
        ):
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
        self.quality_note.setText(quality_words(self.crf.value()))
        self.parallel.setValue(p.parallel)
        self.parallel.setSuffix(" copy" if p.parallel == 1 else " copies")
        self.main_colour.set(p.main_colour)
        self.accent_colour.set(p.accent_colour)
        self._show_look()
        self.visible.setChecked(p.visible)
        self.header.setText(p.header)
        self.footer.setText(p.footer)
        self._card = p.card  # set in the Inspector (Save as Default); kept as it is here
        self.card_note.setText(
            f"Position, size, opacity and timing for new jobs: {card_text(p.card)}. Change them "
            "in the Inspector's Visible watermark section, then choose Save as Default there."
        )
        self.scale.setCurrentIndex(max(0, self.scale.findData(p.ui_scale)))
        self.check_updates.setChecked(p.check_updates)
        self._validate()

    def prefs(self) -> Preferences | None:
        c, k = self.copies.path(), self.keys.path()
        if not c or not k or folder_problem(c, k):
            return None
        return Preferences(
            copies_dir=c,
            keys_dir=k,
            encoder=self.encoder.currentData() or "x264",
            visible=self.visible.isChecked(),
            header=self.header.text().strip(),
            footer=self.footer.text().strip(),
            crf=self.crf.value(),
            parallel=self.parallel.value(),
            ui_scale=int(self.scale.currentData()),
            check_updates=self.check_updates.isChecked(),
            card=self._card,
            main_colour=self.main_colour.value(),
            accent_colour=self.accent_colour.value(),
        )

    def _show_look(self) -> None:
        self.look.show_palette(theme.palette(self.main_colour.value(), self.accent_colour.value()))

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
