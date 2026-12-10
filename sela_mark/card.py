"""The visible name card, drawn with Qt so Arabic and Latin names are shaped the same way on
Windows and macOS (Qt's own HarfBuzz) from the bundled IBM Plex Sans Arabic.

Glyph outlines, unhinted and placed with design metrics, are filled by Qt's own raster engine,
so the pixels do not depend on the platform's font rasteriser.
"""

from __future__ import annotations

import os
import struct
from functools import cache, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image
from PySide6.QtCore import QCoreApplication, QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QTextLayout,
    QTextOption,
)

from .errors import TextDoesNotFit

if TYPE_CHECKING:
    from .embed import Settings

FONTS = Path(__file__).resolve().parent / "fonts"
BOLD = FONTS / "IBMPlexSansArabic-Bold.ttf"
REGULAR = FONTS / "IBMPlexSansArabic-Medium.ttf"
MIN_TEXT_PX = 7  # smallest visible text; a line that still does not fit is refused
EDGE_PX = 3  # the name, its header and the footer keep this far from the top and the bottom
_app = None


def _ensure_app() -> None:
    """Fonts need a QGuiApplication. Inside the desktop app there is one; elsewhere (CLI, the
    engine's worker process, tests) make a windowless one."""
    global _app
    if QCoreApplication.instance() is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication  # a QApplication, so a later widget test can share it

        _app = QApplication(["selamark"])


def _weight_class(data: bytes) -> int:
    """usWeightClass from the font's OS/2 table (400 regular, 500 medium, 700 bold)."""
    base = struct.unpack_from(">I", data, 12)[0] if data[:4] == b"ttcf" else 0  # a collection: its first font
    for i in range(struct.unpack_from(">H", data, base + 4)[0]):
        tag, _, offset, _ = struct.unpack_from(">4sIII", data, base + 12 + 16 * i)
        if tag == b"OS/2":
            return struct.unpack_from(">H", data, offset + 4)[0]
    return 400


@cache
def _face(path: str) -> tuple[str, QFont.Weight]:
    """Load a font file once; the family this platform files it under, and its weight.

    Style names are no use here: Windows files IBM Plex Sans Arabic Medium under a family of its
    own with no style name, while macOS and FreeType file it as the family's "Medium".
    """
    _ensure_app()
    fid = QFontDatabase.addApplicationFont(path) if Path(path).is_file() else -1
    if fid < 0:
        raise ValueError(f"cannot load the font {path}")
    weight = _weight_class(Path(path).read_bytes())
    return (
        QFontDatabase.applicationFontFamilies(fid)[0],
        min(QFont.Weight, key=lambda w: abs(w.value - weight)),
    )


def _text(text: str, path: str, px: int) -> QPainterPath:
    """Outline of one line of text, centred on (0, 0). The line runs in the direction of its
    first strong letter (Arabic right to left, Latin left to right), as Qt's auto direction does."""
    family, weight = _face(path)
    font = QFont(family)
    font.setWeight(weight)
    font.setPixelSize(px)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    layout = QTextLayout(text, font)
    opt = QTextOption()
    opt.setTextDirection(Qt.LayoutDirection.LayoutDirectionAuto)
    opt.setUseDesignMetrics(True)
    opt.setWrapMode(QTextOption.WrapMode.NoWrap)
    layout.setTextOption(opt)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(100_000)
    layout.endLayout()
    outline = QPainterPath()
    outline.setFillRule(Qt.FillRule.WindingFill)
    for run in layout.glyphRuns():
        raw = run.rawFont()
        for glyph, pos in zip(run.glyphIndexes(), run.positions()):
            outline.addPath(raw.pathForGlyph(glyph).translated(pos))
    # Centred on the letters themselves: the line's own box is rounded differently per platform.
    return outline.translated(-outline.boundingRect().center().x(), -(line.ascent() + line.descent()) / 2)


def _fit(text: str, path: str, px: float, max_w: float, size: tuple[int, int]) -> QPainterPath:
    """The text at `px` pixels, shrunk until it is no wider than `max_w`."""
    px = max(MIN_TEXT_PX, round(px))
    while True:
        outline = _text(text, path, px)
        width = outline.boundingRect().width() + 2  # with its 1 px outline
        if width <= max_w:
            return outline
        if px <= MIN_TEXT_PX:  # never draw text off the picture
            raise TextDoesNotFit(text.translate({0x2068: None, 0x2069: None}), size)
        px = max(MIN_TEXT_PX, int(px * max_w / width * 0.98))


def draw(name: str, size: tuple[int, int], s: Settings) -> tuple[Image.Image, list[list[float]]]:
    """The RGBA card and the rectangles it covers (normalised x0, y0, x1, y1, with a margin).

    The name sits where the settings put it (as they come: one in each side third, at mid-height),
    the header above it, the footer across the bottom; each text is shrunk until it fits its space.
    Size scales every line, opacity is the name's own (header and footer stay a little stronger).
    """
    from .embed import CARD_MEET, check_card

    check_card(s)
    w, h = size
    bold, regular = s.font_bold or str(BOLD), s.font_regular or str(REGULAR)
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    boxes = []
    scale = s.card_size / 100
    strength = round(s.card_opacity * 255 / 100)  # the name's alpha: 105 as it comes

    def alpha(of_105: int) -> int:
        return min(255, round(strength * of_105 / 105))

    def put(outline: QPainterPath, x: float, y: float, alpha_: int, edge: bool) -> None:
        outline = outline.translated(QPointF(x, y))
        if edge:  # a faint dark edge, outside the letters only
            p.strokePath(outline, QPen(QColor(0, 0, 0, alpha(70)), 2.0))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillPath(outline, QColor(255, 255, 255, alpha_))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        r = outline.boundingRect().adjusted(-1, -1, 1, 1)
        boxes.append((r.left(), r.top(), r.right(), r.bottom()))

    try:
        # Each name keeps a margin from the edge it is nearest (as it comes, it stays inside its
        # third); two names keep clear of each other.
        x = s.card_x
        twice = s.card_both and round(abs(x - 0.5), 6) >= CARD_MEET  # rounded: the same either side
        if s.card_both and not twice:
            x = 0.5  # two names brought together have no room side by side: they are one
        side = round(2 * (min(x, 1 - x) - 0.026), 6) * w
        if twice:
            side = min(side, round(2 * abs(0.5 - x) - 0.02, 6) * w)
        big = _fit(name, bold, h * 0.1125 * scale, side, size)
        small = _fit(s.header, regular, min(h * 0.044, w * 0.044) * scale, side, size) if s.header else None
        # The name and its header stay on the picture: set past the top or the bottom, they are
        # moved in just far enough (as they come, nowhere near either).
        y_name, y_header = s.card_y * h, round(s.card_y - 0.0895 * scale, 6) * h
        top = min(
            [y_name + big.boundingRect().top()] + ([y_header + small.boundingRect().top()] if small else [])
        )
        bottom = y_name + big.boundingRect().bottom()
        if bottom - top > h - 2 * EDGE_PX:
            raise TextDoesNotFit(name, size)
        down = max(0.0, EDGE_PX - top) - max(0.0, bottom - (h - EDGE_PX))
        for cx in (x, round(1 - x, 6)) if twice else (x,):
            if small is not None:
                put(small, cx * w, y_header + down, alpha(120), True)
            put(big, cx * w, y_name + down, alpha(105), True)
        if s.footer:
            # The name is isolated (FSI ... PDI): it keeps its own order, and the footer's own
            # words, not the name, set the line's direction. Only "{name}" is replaced: any other
            # brace (a year in braces, a half-typed field) is drawn as typed.
            text = s.footer.replace("{name}", f"⁨{name}⁩")
            foot = _fit(text, regular, min(h * 0.044, w * 0.044) * scale, 0.94 * w, size)
            # At 90% of the height, or moved up just far enough to stay EDGE_PX off the bottom.
            put(foot, w / 2, min(0.9 * h, h - EDGE_PX - foot.boundingRect().bottom()), alpha(150), False)
    finally:
        p.end()
    rgba = img.convertToFormat(QImage.Format.Format_RGBA8888)
    im = Image.frombuffer("RGBA", (w, h), bytes(rgba.constBits()), "raw", "RGBA", rgba.bytesPerLine(), 1)
    pad = 0.01
    inside = [
        [max(0, x0 / w - pad), max(0, y0 / h - pad), min(1, x1 / w + pad), min(1, y1 / h + pad)]
        for x0, y0, x1, y1 in boxes
    ]
    return im, [
        b for b in inside if b[0] < b[2] and b[1] < b[3]
    ]  # a rectangle off the picture covers nothing
