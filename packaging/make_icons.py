"""Make the Windows .ico and the macOS .iconset (iconutil turns it into .icns) from the app's 1024 px icon."""

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "packaging" / "build-assets"


def main() -> None:
    src = next((ROOT / "selamark_app" / "assets").rglob("*1024*.png"))
    OUT.mkdir(exist_ok=True)
    im = Image.open(src).convert("RGBA")
    im.save(OUT / "selamark.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    if sys.platform == "darwin":
        iconset = OUT / "selamark.iconset"
        iconset.mkdir(exist_ok=True)
        for s in (16, 32, 128, 256, 512):
            im.resize((s, s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
            im.resize((2 * s, 2 * s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")
    print(src)


if __name__ == "__main__":
    main()
