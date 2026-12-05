"""Proof that a frozen build carries Qt, OpenCV, NumPy, SciPy, Pillow with RAQM, and the bundled ffmpeg.

Prints one JSON line and writes probe.png beside the executable. Run with QT_QPA_PLATFORM=offscreen.
"""
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    import cv2
    import numpy as np
    import scipy.ndimage
    from PIL import features
    from PySide6.QtWidgets import QApplication, QLabel

    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    ff = next((p for p in (base / exe, base / "ffmpeg" / exe) if p.exists()), None)
    ver = subprocess.run([str(ff), "-version"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.split("\n")[0] if ff else None
    sift = cv2.SIFT_create() is not None
    app = QApplication(sys.argv)
    lab = QLabel("selamark probe")
    lab.resize(320, 80)
    out = Path(sys.executable).parent / "probe.png"
    ok_png = lab.grab().save(str(out))
    print(json.dumps(dict(numpy=np.__version__, cv2=cv2.__version__, sift=sift, raqm=features.check("raqm"),
                          scipy=bool(scipy.ndimage.gaussian_filter(np.ones((4, 4)), 1).sum()),
                          ffmpeg=ver, png=ok_png, platform=os.environ.get("QT_QPA_PLATFORM"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
