"""Look and feel: one palette, one QSS sheet, the bundled fonts and tinted SVG icons."""
from __future__ import annotations

import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from string import Template

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

C = dict(
    window="#141416",        # behind everything: page bar, splitter gaps
    panel="#1c1c1f",
    header="#212125",        # panel headers, toolbars
    raised="#2a2a2f",        # inputs, buttons
    hover="#323238",
    pressed="#3a3a41",
    line="#0d0d0f",          # separators between panels
    edge="#38383f",          # input borders
    text="#d4d4d8",
    dim="#a1a1a9",           # secondary text: labels, headers, tool buttons
    faint="#89898f",         # hints, counts, timecodes: the quietest text that still reads at 4.5:1
    disabled="#5c5c64",      # disabled controls only (WCAG asks no contrast of an inactive control)
    accent="#e8a33d",
    accent_hi="#f2b65a",
    accent_lo="#c98a2b",
    on_accent="#17171a",
    select="#3b3226",
    red="#e56f68",
    green="#4cb276",
    blue="#5696dd",
    viewer="#09090a",
)
TONE = {"positive": C["green"], "warning": C["accent"], "neutral": C["dim"], "info": C["blue"]}

# Every text colour and the backgrounds it is drawn on (palette names or #hex). Each pair reads at
# 4.5:1 or more (WCAG AA): tests/app/test_theme.py checks them, and that the sheet below gives
# text no colour outside this table except in disabled states. A selected table row draws its text
# in `text` (the highlight text colour), whatever colour the row's cells have.
TEXT_ON = {
    "text": ["window", "panel", "header", "raised", "hover", "pressed", "select", "viewer"],
    "dim": ["window", "panel", "header", "raised", "#151517", "#202024"],     # #202024: a table's other rows
    "faint": ["window", "panel", "header", "viewer", "#202024"],
    "accent": ["window", "panel", "header", "raised", "select", "#202024"],
    "accent_hi": ["raised", "select"],
    "red": ["window", "panel", "header", "raised", "#3a2321", "#202024"],
    "green": ["window", "panel", "header", "raised", "#202024"],
    "blue": ["window", "panel", "header", "raised"],
    "on_accent": ["accent", "accent_hi", "accent_lo"],
    "#f0a39c": ["#2c1b1a"],          # error message, viewer notice
    "#f2c47c": ["#2b2418"],          # warning message
    "#9cc2f0": ["#1a2230"],          # info message
}

UI_FONT, MONO_FONT, ARABIC_FALLBACK = "Inter", "JetBrains Mono", "IBM Plex Sans Arabic"


def asset(*parts: str) -> Path:
    """A file under selamark_app/assets, frozen (PyInstaller) or not."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "selamark_app" / "assets" / Path(*parts)


def load_fonts() -> None:
    for f in sorted(asset("fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    try:
        import sela_mark
        for f in sorted((Path(sela_mark.__file__).parent / "fonts").glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(f))
    except (ImportError, OSError):
        pass


def ui_font(px: int = 12, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies([UI_FONT, ARABIC_FALLBACK])
    f.setPixelSize(px)
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def mono_font(px: int = 13) -> QFont:
    f = QFont()
    f.setFamilies([MONO_FONT, "Consolas", "Menlo"])
    f.setPixelSize(px)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


QSS = Template(r"""
* { outline: 0; }
QWidget { background: $panel; color: $text; font-family: "Inter", "IBM Plex Sans Arabic"; font-size: 12px; }
QMainWindow, QDialog { background: $window; }
QMainWindow::separator { background: $line; width: 1px; height: 1px; }
QToolTip { background: $raised; color: $text; border: 1px solid $edge; padding: 4px 6px; }

QMenuBar { background: $window; color: $dim; border-bottom: 1px solid $line; padding: 1px 4px; }
QMenuBar::item { background: transparent; padding: 4px 9px; border-radius: 3px; }
QMenuBar::item:selected { background: $raised; color: $text; }
QMenu { background: $header; border: 1px solid $edge; padding: 4px 0; }
QMenu::item { padding: 5px 28px 5px 22px; color: $text; }
QMenu::item:selected { background: $select; color: $accent_hi; }
QMenu::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; background: $edge; margin: 4px 8px; }
QMenu::indicator { width: 12px; height: 12px; left: 6px; }

QSplitter::handle { background: $line; }
QSplitter::handle:horizontal { width: 1px; }
QSplitter::handle:vertical { height: 1px; }

#PanelHeader { background: $header; border-bottom: 1px solid $line; min-height: 28px; max-height: 28px; }
#PanelTitle { background: transparent; color: $dim; font-size: 11px; font-weight: 600; letter-spacing: 0.7px; }
#PanelCount { background: transparent; color: $faint; font-size: 11px; font-weight: 600; }
#SectionHeader { background: $panel; border: none; border-bottom: 1px solid $line; color: $dim;
    font-size: 11px; font-weight: 600; letter-spacing: 0.7px; text-align: left; padding: 0 8px; min-height: 26px; }
#SectionHeader:hover { color: $text; background: $header; }
#SectionBody { background: $panel; }

QLabel { background: transparent; }
QLabel[role="key"] { color: $dim; }
QLabel[role="value"] { color: $text; }
QLabel[role="hint"] { color: $faint; font-size: 11px; }
QLabel[role="mono"] { font-family: "JetBrains Mono", Consolas, Menlo; font-size: 11px; color: $dim; }
QLabel[role="empty"] { color: $faint; font-size: 12px; }
QLabel[role="private"] { color: $accent; font-size: 9px; font-weight: 700; letter-spacing: 0.8px;
    border: 1px solid $accent_lo; border-radius: 3px; padding: 1px 5px; }
#PrefsTitle { font-size: 15px; font-weight: 600; color: $text; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
    background: $raised; border: 1px solid $edge; border-radius: 4px; padding: 0 7px; min-height: 22px;
    selection-background-color: $accent_lo; selection-color: $on_accent; }
QPlainTextEdit { padding: 4px 6px; }
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover { border-color: #4a4a52; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: $accent; }
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled { color: $disabled; background: $panel; border-color: $header; }
QLineEdit[invalid="true"] { border-color: $red; }
QLineEdit[readOnly="true"] { background: $panel; color: $dim; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0; border: none; }
QComboBox { padding-right: 22px; }
QComboBox::drop-down { width: 20px; border: none; }
QComboBox::down-arrow { image: url($chevron); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: $header; border: 1px solid $edge; selection-background-color: $select;
    selection-color: $accent_hi; padding: 2px; }

QPushButton, QToolButton {
    background: $raised; color: $text; border: 1px solid $edge; border-radius: 4px; padding: 0 10px; min-height: 24px; }
QPushButton:hover, QToolButton:hover { background: $hover; border-color: #4a4a52; }
QPushButton:pressed, QToolButton:pressed { background: $pressed; }
QPushButton:disabled, QToolButton:disabled { color: $disabled; background: $panel; border-color: $header; }
QPushButton:focus, QToolButton:focus { border-color: $accent_lo; }
QPushButton[kind="primary"] { background: $accent; color: $on_accent; border: 1px solid $accent; font-weight: 600; padding: 0 16px; }
QPushButton[kind="primary"]:hover { background: $accent_hi; border-color: $accent_hi; }
QPushButton[kind="primary"]:pressed { background: $accent_lo; }
QPushButton[kind="primary"]:disabled { background: #4a3d2a; color: #8d7a5c; border-color: #4a3d2a; }
QPushButton[kind="danger"] { color: $red; border-color: #5a2f2c; background: transparent; }
QPushButton[kind="danger"]:hover { background: #3a2321; border-color: $red; }
QPushButton[kind="danger"]:disabled { color: $disabled; border-color: $header; }
QPushButton[kind="flat"], QToolButton[kind="flat"] { background: transparent; border: 1px solid transparent; padding: 0 6px; }
QPushButton[kind="flat"]:hover, QToolButton[kind="flat"]:hover { background: $raised; border-color: $edge; }
QToolButton[kind="transport"] { background: transparent; border: none; border-radius: 4px; min-width: 28px; min-height: 26px; padding: 0; }
QToolButton[kind="transport"]:hover { background: $raised; }
QToolButton[kind="tool"] { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 0 6px; min-height: 22px; color: $dim; }
QToolButton[kind="tool"]:hover { background: $raised; border-color: $edge; color: $text; }
QToolButton[kind="tool"]:disabled { color: $disabled; }

QCheckBox { background: transparent; spacing: 7px; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid $edge; border-radius: 3px; background: $raised; }
QCheckBox::indicator:hover { border-color: $accent_lo; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; image: url($check); }
QCheckBox:disabled { color: $disabled; }

QProgressBar { background: $raised; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }
QProgressBar::chunk { background: $accent; border-radius: 3px; }
QProgressBar[state="done"]::chunk { background: $green; }
QProgressBar[state="failed"]::chunk { background: $red; }

QTableView, QListView, QTreeView {
    background: $panel; alternate-background-color: #202024; border: none; gridline-color: transparent;
    selection-background-color: $select; selection-color: $text; }
QTableView::item { padding: 0 6px; border: none; }
QListView::item { padding: 0 10px; min-height: 22px; border: none; }
QTableView::item:selected, QListView::item:selected { background: $select; color: $text; }
QHeaderView { background: $header; border: none; }
QHeaderView::section { background: $header; color: $dim; border: none; border-bottom: 1px solid $line;
    border-right: 1px solid $line; padding: 0 8px; min-height: 24px; font-size: 11px; font-weight: 600; }
QTableCornerButton::section { background: $header; border: none; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle { background: #3a3a40; border-radius: 3px; min-height: 24px; min-width: 24px; margin: 2px; }
QScrollBar::handle:hover { background: #4a4a52; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: $panel; }

QTabWidget::pane { border: none; }
QListWidget#PrefsNav { background: $header; border: none; border-right: 1px solid $line; padding-top: 6px; }
QListWidget#PrefsNav::item { min-height: 28px; padding: 0 14px; color: $dim; }
QListWidget#PrefsNav::item:selected { background: $select; color: $accent_hi; border-left: 2px solid $accent; }

#PageBar { background: $window; border-top: 1px solid $line; }
#PageBar QWidget { background: transparent; }
#PageButton { background: transparent; border: none; color: $dim; font-size: 10px; font-weight: 600;
    letter-spacing: 0.8px; padding: 4px 18px 3px 18px; min-width: 64px; border-radius: 0; }
#PageButton:hover { color: $text; background: transparent; }
#PageButton:checked { color: $accent; }
#Wordmark { color: $faint; font-size: 11px; font-weight: 600; letter-spacing: 1.2px; }

#Viewer { background: $viewer; }
#ViewerTitle { background: $header; border-bottom: 1px solid $line; min-height: 28px; max-height: 28px; }
#Transport { background: $header; border-top: 1px solid $line; }
#Timecode { font-family: "JetBrains Mono", Consolas, Menlo; font-size: 14px; color: $text; letter-spacing: 0.5px; }
#TimecodeDim { font-family: "JetBrains Mono", Consolas, Menlo; font-size: 12px; color: $faint; }

#DropZone { background: #19191c; border: 1px dashed #3d3d44; border-radius: 6px; }
#DropZone[hover="true"] { border-color: $accent; background: #201c16; }
#DropTitle { color: $text; font-size: 12px; font-weight: 600; }
#DropHint { color: $faint; font-size: 11px; }

#InlineMessage { border-radius: 4px; padding: 6px 8px; }
#InlineMessage[tone="error"] { background: #2c1b1a; border: 1px solid #5a2f2c; color: #f0a39c; }
#InlineMessage[tone="warning"] { background: #2b2418; border: 1px solid #5c4724; color: #f2c47c; }
#InlineMessage[tone="info"] { background: #1a2230; border: 1px solid #2d4466; color: #9cc2f0; }

#ActionBar { background: $header; border-top: 1px solid $line; }
#StageLabel { color: $text; }
#EtaLabel { color: $dim; font-family: "JetBrains Mono", Consolas, Menlo; font-size: 11px; }
#BarDetail { color: $dim; font-size: 11px; }

#ResultCard { background: #19191c; border: 1px solid #2a2a30; border-radius: 6px; }
#EvidenceBox { background: #19191c; border: 1px solid #26262b; border-radius: 6px; }
#Odds { font-size: 17px; font-weight: 600; }
#RevealButton { background: $raised; border: 1px solid $edge; border-radius: 4px; padding: 0 10px; min-height: 24px; }
#RevealButton:hover { background: $hover; }
#RevealButton:checked { background: $accent; color: $on_accent; border-color: $accent; font-weight: 600; }
#Badge { border-radius: 4px; padding: 3px 10px; font-size: 11px; font-weight: 700; letter-spacing: 0.9px; }
#Headline { font-size: 20px; font-weight: 600; color: $text; }
#AnswerHead { font-size: 30px; font-weight: 600; color: $text; }
#AnswerSure { font-size: 15px; font-weight: 600; color: $text; }
#Explanation { color: $text; font-size: 12px; }
#LogView { background: #151517; border: 1px solid #25252a; border-radius: 4px;
    font-family: "JetBrains Mono", Consolas, Menlo; font-size: 11px; color: $dim; }
#DetailTitle { font-size: 16px; font-weight: 600; }
#Sheet { background: transparent; }
#SheetCard { background: $header; border: 1px solid $edge; border-radius: 8px; }
#SheetTitle { font-size: 15px; font-weight: 600; color: $text; }
#SheetText { color: $text; font-size: 12px; }
#EmptyTitle { font-size: 13px; font-weight: 600; color: $dim; }
""")


def stylesheet() -> str:
    return QSS.substitute(**C, chevron=_icon_file("chevron-down", C["dim"]), check=_icon_file("check", C["on_accent"]))


def _icon_file(name: str, color: str) -> str:
    """A tinted copy of an icon on disk, for QSS url() (which cannot tint)."""
    d = Path(tempfile.gettempdir()) / "selamark-icons"
    d.mkdir(exist_ok=True)
    out = d / f"{name}-{color.lstrip('#')}.svg"
    if not out.exists():
        out.write_text(asset("icons", f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", color),
                       encoding="utf-8")
    return out.as_posix()


@lru_cache(maxsize=None)
def _pixmap(name: str, color: str, px: int, dpr: float) -> QPixmap:
    svg = asset("icons", f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", color)
    r = QSvgRenderer(QByteArray(svg.encode()))
    side = round(px * dpr)
    im = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(Qt.GlobalColor.transparent)
    p = QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p)
    p.end()
    pm = QPixmap.fromImage(im)
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str | None = None, active: str | None = None, px: int = 16) -> QIcon:
    """An icon tinted for its states: normal, hover/checked (`active`), disabled."""
    app = QApplication.instance()
    dpr = max(1.0, app.devicePixelRatio()) if app else 1.0
    ic = QIcon()
    normal = color or C["dim"]
    for mode, col in ((QIcon.Mode.Normal, normal), (QIcon.Mode.Active, active or C["text"]),
                      (QIcon.Mode.Selected, active or C["text"]), (QIcon.Mode.Disabled, C["disabled"])):
        ic.addPixmap(_pixmap(name, col, px, dpr), mode, QIcon.State.Off)
    if active:
        ic.addPixmap(_pixmap(name, active, px, dpr), QIcon.Mode.Normal, QIcon.State.On)
        ic.addPixmap(_pixmap(name, active, px, dpr), QIcon.Mode.Active, QIcon.State.On)
    return ic


def app_icon() -> QIcon:
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        r = QSvgRenderer(str(asset("icons", "app.svg")))
        im = QImage(s, s, QImage.Format.Format_ARGB32_Premultiplied)
        im.fill(Qt.GlobalColor.transparent)
        p = QPainter(im)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r.render(p)
        p.end()
        ic.addPixmap(QPixmap.fromImage(im))
    return ic


def apply(app: QApplication) -> None:
    load_fonts()
    app.setStyle("Fusion")
    pal = QPalette()
    for role, key in ((QPalette.ColorRole.Window, "panel"), (QPalette.ColorRole.Base, "raised"),
                      (QPalette.ColorRole.AlternateBase, "header"), (QPalette.ColorRole.Text, "text"),
                      (QPalette.ColorRole.WindowText, "text"), (QPalette.ColorRole.Button, "raised"),
                      (QPalette.ColorRole.ButtonText, "text"), (QPalette.ColorRole.Highlight, "select"),
                      (QPalette.ColorRole.HighlightedText, "text"), (QPalette.ColorRole.ToolTipBase, "raised"),
                      (QPalette.ColorRole.ToolTipText, "text"), (QPalette.ColorRole.PlaceholderText, "dim"),
                      (QPalette.ColorRole.Link, "accent")):
        pal.setColor(role, QColor(C[key]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(C["disabled"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(C["disabled"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(C["disabled"]))
    app.setPalette(pal)
    app.setFont(ui_font(12))
    app.setStyleSheet(stylesheet())
    app.setWindowIcon(app_icon())

