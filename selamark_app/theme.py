"""Look and feel: one palette, one QSS sheet, the bundled fonts and tinted SVG icons."""

from __future__ import annotations

import colorsys
import re
import sys
import tempfile
from functools import cache, lru_cache
from pathlib import Path
from string import Template

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

C = dict(
    window="#141416",  # behind everything: page bar, splitter gaps
    panel="#1c1c1f",
    header="#212125",  # panel headers, toolbars
    raised="#2a2a2f",  # inputs, buttons
    hover="#323238",
    pressed="#3a3a41",
    line="#0d0d0f",  # separators between panels
    edge="#38383f",  # input borders
    text="#d4d4d8",
    dim="#a1a1a9",  # secondary text: labels, headers, tool buttons
    faint="#89898f",  # hints, counts, timecodes: the quietest text that still reads at 4.5:1
    disabled="#5c5c64",  # disabled controls only (WCAG asks no contrast of an inactive control)
    accent="#e8a33d",
    accent_hi="#f2b65a",
    accent_lo="#c98a2b",
    on_accent="#17171a",
    select="#3b3226",
    red="#e56f68",
    green="#4cb276",
    blue="#5696dd",
    viewer="#09090a",
    edge_hi="#4a4a52",  # an input's or a button's border under the pointer
    alt="#202024",  # a table's other rows
    well="#19191c",  # sunk boxes: the drop zone, result cards
    log="#151517",
    handle="#3a3a40",  # a scroll bar's handle
    accent_off="#4a3d2a",  # the main button while it cannot be pressed
    accent_off_text="#8d7a5c",
    accent_wash="#201c16",  # the drop zone with a file held over it
)
TONE = {"positive": C["green"], "warning": C["accent"], "neutral": C["dim"], "info": C["blue"]}

# Every text colour and the backgrounds it is drawn on (palette names or #hex). Each pair reads at
# 4.5:1 or more (WCAG AA): tests/app/test_theme.py checks them, and that the sheet below gives
# text no colour outside this table except in disabled states. A selected table row draws its text
# in `text` (the highlight text colour), whatever colour the row's cells have.
TEXT_ON = {
    "text": ["window", "panel", "header", "raised", "hover", "pressed", "select", "viewer"],
    "dim": ["window", "panel", "header", "raised", "hover", "log", "alt"],
    "faint": ["window", "panel", "header", "viewer", "alt"],
    "accent": ["window", "panel", "header", "raised", "select", "alt"],
    "accent_hi": ["raised", "select", "hover"],
    "red": ["window", "panel", "header", "raised", "#3a2321", "alt"],
    "green": ["window", "panel", "header", "raised", "alt"],
    "blue": ["window", "panel", "header", "raised"],
    "on_accent": ["accent", "accent_hi", "accent_lo"],
    "#f0a39c": ["#2c1b1a"],  # error message, viewer notice
    "#f2c47c": ["#2b2418"],  # warning message
    "#9cc2f0": ["#1a2230"],  # info message
}

UI_FONT, MONO_FONT, ARABIC_FALLBACK = "Inter", "JetBrains Mono", "IBM Plex Sans Arabic"

# ---------- a palette of one's own (Preferences > Appearance) ----------

DEFAULTS = dict(C)  # the palette Underprint comes with
MAIN_KEYS = (
    "window",
    "panel",
    "header",
    "raised",
    "hover",
    "pressed",
    "line",
    "edge",
    "viewer",
    "edge_hi",
    "alt",
    "well",
    "log",
    "handle",
)  # the surfaces: they take the main colour's tint and depth
TEXT_KEYS = ("text", "dim", "faint", "disabled")
MAIN_LIGHT, MAIN_DEEP = (
    (0.045, 0.17),
    0.45,
)  # Underprint stays a dark app: how light and how strong a main colour may be
# What Preferences offers with one click (the first of each is the one Underprint comes with).
MAINS = (
    ("Graphite", C["panel"]),
    ("Black", "#0e0e10"),
    ("Slate", "#1a2029"),
    ("Navy", "#131a2c"),
    ("Plum", "#231a28"),
    ("Forest", "#16211c"),
    ("Umber", "#241f1a"),
)
ACCENTS = (
    ("Amber", C["accent"]),
    ("Blue", "#4a9eff"),
    ("Teal", "#2fb8ac"),
    ("Green", "#4cb276"),
    ("Rose", "#f0708c"),
    ("Violet", "#a78bfa"),
    ("Silver", "#c8c8d0"),
)


def is_colour(v: object) -> bool:
    return isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) is not None


def _hls(hex_colour: str) -> tuple[float, float, float]:
    h = hex_colour.lstrip("#")
    return colorsys.rgb_to_hls(*(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)))


def _hex(h: float, lightness: float, s: float) -> str:
    rgb = colorsys.hls_to_rgb(h % 1.0, min(1.0, max(0.0, lightness)), min(1.0, max(0.0, s)))
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)


def _lighter(hex_colour: str, by: float) -> str:
    h, lightness, s = _hls(hex_colour)
    return _hex(h, lightness + by, s)


def _mix(a: str, b: str, share: float) -> str:
    """`share` of `a` over `b`."""
    x, y = (tuple(int(c.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4)) for c in (a, b))
    return "#" + "".join(f"{round(p * share + q * (1 - share)):02x}" for p, q in zip(x, y))


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    lin = [
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        for c in (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    ]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def palette(main: str = "", accent: str = "") -> dict[str, str]:
    """The whole palette for a main colour (the panels) and an accent (the buttons, what is
    selected), each "" for the one Underprint comes with. A main colour gives the surfaces its tint
    and its depth, kept dark; an accent is lightened until text in it, and the dark text on it,
    read at 4.5:1. With neither, this is `DEFAULTS` to the letter."""
    c = dict(DEFAULTS)
    main = main.lower() if is_colour(main) and main.lower() != DEFAULTS["panel"] else ""
    accent = accent.lower() if is_colour(accent) and accent.lower() != DEFAULTS["accent"] else ""
    if main:
        h, lightness, s = _hls(main)
        lightness = min(MAIN_LIGHT[1], max(MAIN_LIGHT[0], lightness))
        s = min(MAIN_DEEP, s)
        shift = lightness - _hls(DEFAULTS["panel"])[1]
        for k in MAIN_KEYS:
            c[k] = _hex(h, max(0.02, _hls(DEFAULTS[k])[1] + shift), s)
        for k in TEXT_KEYS:
            c[k] = _hex(h, _hls(DEFAULTS[k])[1], min(s, 0.06))
    if accent:
        c["accent"] = accent
    if main or accent:

        def trio() -> None:
            c["accent_hi"], c["accent_lo"] = _lighter(c["accent"], 0.07), _lighter(c["accent"], -0.09)

        if accent:
            trio()
        for _ in range(80):  # the dark text on the accent, and the accent as text on the panels
            if all(
                contrast(c["on_accent"], c[k]) >= 4.5 for k in ("accent", "accent_hi", "accent_lo")
            ) and all(
                contrast(c["accent"], c[k]) >= 4.5 for k in ("window", "panel", "header", "raised", "alt")
            ):
                break
            c["accent"] = _lighter(c["accent"], 0.01)
            trio()
        c["select"] = _mix(c["accent"], c["panel"], 0.16)
        c["accent_wash"] = _mix(c["accent"], c["well"], 0.04)
        c["accent_off"] = _mix(c["accent"], c["panel"], 0.22)
        c["accent_off_text"] = _mix(c["accent"], c["panel"], 0.55)
        for fg, grounds in TEXT_ON.items():  # every other text colour on each ground it is drawn on
            if fg in c and fg != "on_accent":
                for _ in range(80):
                    if all(contrast(c[fg], c.get(g, g)) >= 4.5 for g in grounds):
                        break
                    c[fg] = _lighter(c[fg], 0.01)
    return c


def set_colours(main: str = "", accent: str = "") -> None:
    """Make the palette for these colours the one in use. Call it before the pages are made (the
    app does, at its start): some of them take their colours as they are first read."""
    C.update(palette(main, accent))
    TONE.update(positive=C["green"], warning=C["accent"], neutral=C["dim"], info=C["blue"])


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
#PanelStep { background: $accent; color: $on_accent; border-radius: 8px; font-size: 10px; font-weight: 700; }
#SectionBar { background: $panel; border-bottom: 1px solid $line; }
#SectionHeader { background: transparent; border: none; color: $dim;
    font-size: 11px; font-weight: 600; letter-spacing: 0.7px; text-align: left; padding: 0 8px; min-height: 26px; }
#SectionHeader:hover { color: $text; }
#SectionBody { background: $panel; }

QLabel { background: transparent; }
QLabel[role="key"] { color: $dim; }
QLabel[role="value"] { color: $text; }
QLabel[role="hint"] { color: $faint; font-size: 11px; }
QLabel[role="mono"] { font-family: "JetBrains Mono", Consolas, Menlo; font-size: 11px; color: $dim; }
QLabel[role="empty"] { color: $faint; font-size: 12px; }
QLabel[role="private"] { color: $accent; font-size: 9px; font-weight: 700; letter-spacing: 0.8px;
    border: 1px solid $accent_lo; border-radius: 3px; padding: 1px 5px; }
QLabel[role="tag"] { color: $accent; font-size: 9px; font-weight: 700; letter-spacing: 0.8px;
    border: 1px solid $accent_lo; border-radius: 3px; padding: 1px 5px; }
QLabel[role="tag"][state="off"] { color: #f2c47c; border-color: #5c4724; }
#PrefsTitle { font-size: 15px; font-weight: 600; color: $text; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
    background: $raised; border: 1px solid $edge; border-radius: 4px; padding: 0 7px; min-height: 22px;
    selection-background-color: $accent_lo; selection-color: $on_accent; }
QPlainTextEdit { padding: 4px 6px; }
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover { border-color: $edge_hi; }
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
QPushButton:hover, QToolButton:hover { background: $hover; border-color: $edge_hi; }
QPushButton:pressed, QToolButton:pressed { background: $pressed; }
QPushButton:disabled, QToolButton:disabled { color: $disabled; background: $panel; border-color: $header; }
QPushButton:focus, QToolButton:focus { border-color: $accent_lo; }
QPushButton[kind="primary"] { background: $accent; color: $on_accent; border: 1px solid $accent; font-weight: 600; padding: 0 16px; }
QPushButton[kind="primary"]:hover { background: $accent_hi; border-color: $accent_hi; }
QPushButton[kind="primary"]:pressed { background: $accent_lo; }
QPushButton[kind="primary"]:disabled { background: $accent_off; color: $accent_off_text; border-color: $accent_off; }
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

QPushButton[kind="bar"], QPushButton[kind="bar-accent"], QPushButton[kind="bar-danger"] {
    min-height: 26px; padding: 0 12px 0 9px; font-weight: 500; }
QPushButton[kind="bar-accent"] { color: $accent; border-color: $accent_lo; background: $select; font-weight: 600; }
QPushButton[kind="bar-accent"]:hover { color: $accent_hi; border-color: $accent; }
QPushButton[kind="bar-danger"] { color: $red; }
QPushButton[kind="bar-danger"]:hover { background: #3a2321; border-color: $red; }
QPushButton[kind="bar"]:disabled, QPushButton[kind="bar-accent"]:disabled, QPushButton[kind="bar-danger"]:disabled {
    color: $disabled; background: $panel; border-color: $header; }
QPushButton[kind="link"] { background: transparent; border: none; color: $accent; padding: 0; min-height: 18px;
    text-align: left; }
QPushButton[kind="link"]:hover, QPushButton[kind="link"]:focus { color: $accent_hi; text-decoration: underline; }
QPushButton[kind="link"]:disabled { color: $disabled; background: transparent; }
#ToolRow { background: $panel; border-bottom: 1px solid $line; }
#AddName { min-height: 26px; padding-left: 4px; }

#Segment { background: $raised; color: $dim; border: 1px solid $edge; border-radius: 0; padding: 0 8px; min-height: 22px; }
#Segment[at="first"] { border-top-left-radius: 4px; border-bottom-left-radius: 4px; }
#Segment[at="last"] { border-top-right-radius: 4px; border-bottom-right-radius: 4px; border-left: none; }
#Segment[at="mid"] { border-left: none; }
#Segment:hover { color: $text; background: $hover; }
#Segment:checked { background: $select; color: $accent_hi; border-color: $accent_lo; font-weight: 600; }
#Segment[at="mid"]:checked, #Segment[at="last"]:checked { border-left: 1px solid $accent_lo; }
#Segment[before_on="true"] { border-right: none; }
#Segment:disabled { color: $disabled; background: $panel; border-color: $header; }
#Segment[at="mid"]:checked:disabled, #Segment[at="last"]:checked:disabled { border-left-color: $header; }

QSlider { background: transparent; min-height: 22px; }
QSlider::groove:horizontal { height: 4px; background: $raised; border: 1px solid $edge; border-radius: 3px; }
QSlider::sub-page:horizontal { background: $accent_lo; border: 1px solid $accent_lo; border-radius: 3px; }
QSlider::handle:horizontal { width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; background: $text;
    border: 1px solid $line; }
QSlider::handle:horizontal:hover { background: $accent_hi; }
QSlider::handle:horizontal:disabled { background: $disabled; }
QSlider::sub-page:horizontal:disabled { background: $edge; border-color: $edge; }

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
    background: $panel; alternate-background-color: $alt; border: none; gridline-color: transparent;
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
QScrollBar::handle { background: $handle; border-radius: 3px; min-height: 24px; min-width: 24px; margin: 2px; }
QScrollBar::handle:hover { background: $edge_hi; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: $panel; }

QTabWidget::pane { border: none; }
QListWidget#SuspectList { background: $panel; border: 1px solid $line; border-radius: 4px; outline: none; }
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

#DropZone { background: $well; border: 1px dashed #3d3d44; border-radius: 6px; }
#DropZone[hover="true"] { border-color: $accent; background: $accent_wash; }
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

#ResultCard { background: $well; border: 1px solid #2a2a30; border-radius: 6px; }
#EvidenceBox { background: $well; border: 1px solid #26262b; border-radius: 6px; }
#Odds { font-size: 17px; font-weight: 600; }
#RevealButton { background: $raised; border: 1px solid $edge; border-radius: 4px; padding: 0 10px; min-height: 24px; }
#RevealButton:hover { background: $hover; }
#RevealButton:checked { background: $accent; color: $on_accent; border-color: $accent; font-weight: 600; }
#Badge { border-radius: 4px; padding: 3px 10px; font-size: 11px; font-weight: 700; letter-spacing: 0.9px; }
#Headline { font-size: 20px; font-weight: 600; color: $text; }
#AnswerHead { font-size: 30px; font-weight: 600; color: $text; }
#AnswerSure { font-size: 15px; font-weight: 600; color: $text; }
#Explanation { color: $text; font-size: 12px; }
#LogView { background: $log; border: 1px solid #25252a; border-radius: 4px;
    font-family: "JetBrains Mono", Consolas, Menlo; font-size: 11px; color: $dim; }
#DetailTitle { font-size: 16px; font-weight: 600; }
#Sheet { background: transparent; }
#SheetCard { background: $header; border: 1px solid $edge; border-radius: 8px; }
#SheetTitle { font-size: 15px; font-weight: 600; color: $text; }
#SheetText { color: $text; font-size: 12px; }
#WhatsNew { background: $panel; color: $text; border: 1px solid $edge; border-radius: 4px; padding: 4px 8px;
    font-size: 12px; selection-background-color: $accent_lo; selection-color: $on_accent; }
#EmptyTitle { font-size: 13px; font-weight: 600; color: $dim; }
""")


def stylesheet() -> str:
    return QSS.substitute(
        **C, chevron=_icon_file("chevron-down", C["dim"]), check=_icon_file("check", C["on_accent"])
    )


def _icon_file(name: str, color: str) -> str:
    """A tinted copy of an icon on disk, for QSS url() (which cannot tint)."""
    d = Path(tempfile.gettempdir()) / "selamark-icons"
    d.mkdir(exist_ok=True)
    out = d / f"{name}-{color.lstrip('#')}.svg"
    if not out.exists():
        out.write_text(
            asset("icons", f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", color),
            encoding="utf-8",
        )
    return out.as_posix()


@cache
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
    for mode, col in (
        (QIcon.Mode.Normal, normal),
        (QIcon.Mode.Active, active or C["text"]),
        (QIcon.Mode.Selected, active or C["text"]),
        (QIcon.Mode.Disabled, C["disabled"]),
    ):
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
    for role, key in (
        (QPalette.ColorRole.Window, "panel"),
        (QPalette.ColorRole.Base, "raised"),
        (QPalette.ColorRole.AlternateBase, "header"),
        (QPalette.ColorRole.Text, "text"),
        (QPalette.ColorRole.WindowText, "text"),
        (QPalette.ColorRole.Button, "raised"),
        (QPalette.ColorRole.ButtonText, "text"),
        (QPalette.ColorRole.Highlight, "select"),
        (QPalette.ColorRole.HighlightedText, "text"),
        (QPalette.ColorRole.ToolTipBase, "raised"),
        (QPalette.ColorRole.ToolTipText, "text"),
        (QPalette.ColorRole.PlaceholderText, "dim"),
        (QPalette.ColorRole.Link, "accent"),
    ):
        pal.setColor(role, QColor(C[key]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(C["disabled"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(C["disabled"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(C["disabled"]))
    app.setPalette(pal)
    app.setFont(ui_font(12))
    app.setStyleSheet(stylesheet())
    app.setWindowIcon(app_icon())
