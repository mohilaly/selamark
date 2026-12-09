"""Draw the app icon (SVG) and render it to the 1024 px PNG and the Windows .ico.

uv run python tools/make_app_icon.py
"""

import math
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ICONS = Path(__file__).resolve().parent.parent / "selamark_app" / "assets" / "icons"
AMBER, LIGHT = "#e8a33d", "#ececef"


def arc(cx, cy, r, a0, a1):
    """SVG arc from angle a0 to a1 (degrees, clockwise from 3 o'clock, y down)."""
    p0 = (cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0)))
    p1 = (cx + r * math.cos(math.radians(a1)), cy + r * math.sin(math.radians(a1)))
    large = 1 if (a1 - a0) % 360 > 180 else 0
    return f"M{p0[0]:.1f} {p0[1]:.1f}A{r} {r} 0 {large} 1 {p1[0]:.1f} {p1[1]:.1f}"


def svg() -> str:
    cx, cy = 128, 146
    ridges = [(12, 150, 390), (25, 128, 412), (38, 160, 380), (51, 140, 350), (64, 178, 358), (77, 205, 335)]
    paths = "".join(f'<path d="{arc(cx, cy, r, a0, a1)}"/>' for r, a0, a1 in ridges)
    k, m, L = 14, 46, 30  # stroke, inset, corner length
    corners = (
        f"M{m} {m + L}V{m}H{m + L}M{256 - m - L} {m}H{256 - m}V{m + L}"
        f"M{256 - m} {256 - m - L}V{256 - m}H{256 - m - L}M{m + L} {256 - m}H{m}V{256 - m - L}"
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">
<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2d2d32"/><stop offset="1" stop-color="#151517"/></linearGradient></defs>
<rect x="6" y="6" width="244" height="244" rx="52" fill="url(#bg)"/>
<rect x="6.5" y="6.5" width="243" height="243" rx="51.5" fill="none" stroke="#45454c" stroke-width="1"/>
<path d="{corners}" fill="none" stroke="{LIGHT}" stroke-opacity=".55" stroke-width="{k * 0.6:.1f}" stroke-linecap="round" stroke-linejoin="round"/>
<g fill="none" stroke="{AMBER}" stroke-width="8.5" stroke-linecap="round">{paths}</g>
</svg>
"""


def render(text: str, size: int) -> QImage:
    r = QSvgRenderer(QByteArray(text.encode()))
    im = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(Qt.GlobalColor.transparent)
    p = QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p)
    p.end()
    return im


def main() -> int:
    QGuiApplication(sys.argv)
    text = svg()
    (ICONS / "app.svg").write_text(text, encoding="utf-8", newline="\n")
    png = ICONS / "app-1024.png"
    render(text, 1024).save(str(png))
    Image.open(png).convert("RGBA").save(
        ICONS / "app.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)]
    )
    print(png)
    return 0


if __name__ == "__main__":
    sys.exit(main())
