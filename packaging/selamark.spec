# PyInstaller spec for both OS. Build with packaging/build_win.ps1 or packaging/build_mac.sh.
import re
import subprocess
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
MAC = sys.platform == "darwin"
FF = ROOT / "packaging" / "ffmpeg" / ("macos" if MAC else "windows")
EXT = "" if MAC else ".exe"
VERSION = re.search(r'^__version__ = "([^"]+)"', (ROOT / "sela_mark" / "__init__.py").read_text(encoding="utf-8"),
                    re.M).group(1)   # the one version

# The commit this build is made from, for the self-test's report (selftest.build_identity).
_git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True, check=True).stdout.strip()
BUILD = ROOT / "packaging" / "build-assets" / "BUILD"
BUILD.parent.mkdir(parents=True, exist_ok=True)
BUILD.write_text(_git("rev-parse", "HEAD") + (" with uncommitted changes" if _git("status", "--porcelain",
                                                                                    "--untracked-files=no") else ""),
                 encoding="utf-8")

datas = [
    (str(ROOT / "selamark_app" / "assets"), "selamark_app/assets"),
    (str(ROOT / "sela_mark" / "fonts"), "sela_mark/fonts"),
    (str(BUILD), "."),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD-PARTY-NOTICES.md"), "."),
    (str(ROOT / "CHANGELOG.md"), "."),   # Help > What's New (selamark_app/changelog.py)
    (str(ROOT / "packaging" / "licenses"), "licenses"),   # GPL v3 (ffmpeg) and LGPL v3 (Qt), full texts
]
# Each bundled library's licence files travel with it (its metadata folder holds them).
LIBRARIES = ("numpy", "scipy", "opencv-python", "pillow", "pyside6-essentials", "shiboken6", "cryptography", "cffi",
             "pycparser")
datas += [d for dist in LIBRARIES for d in copy_metadata(dist)]
binaries = [(str(FF / f"ffmpeg{EXT}"), "."), (str(FF / f"ffprobe{EXT}"), ".")]
hidden = collect_submodules("selamark_app") + collect_submodules("sela_mark")
icon_ico = ROOT / "packaging" / "build-assets" / "selamark.ico"
icon_icns = ROOT / "packaging" / "build-assets" / "selamark.icns"

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PySide6.QtWebEngineCore", "PySide6.QtQml",
              "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtNetwork"],
    noarchive=False,
)
# Never loaded by the app (no process of the installed self-test loads them): OpenCV's own video plugin on Windows
# (video goes through the bundled ffmpeg), Qt's TLS and network-information plugins (the update check uses
# Python's ssl; with PySide6.QtNetwork left out, OpenSSL is packaged only where Python's ssl links it), and
# Pillow's AVIF and WebP codecs (imported only if present). Qt's network library stays: a Qt plugin links it.
UNUSED = ("opencv_videoio_ffmpeg", "plugins/tls/", "plugins/networkinformation/", "PIL/_avif.", "PIL/_webp.")
a.binaries = [b for b in a.binaries if not any(u in b[0].replace("\\", "/") for u in UNUSED)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="selamark",
    console=False,
    icon=str(icon_icns if MAC else icon_ico) if (icon_icns if MAC else icon_ico).exists() else None,
    version=str(ROOT / "packaging" / "build-assets" / "version_info.txt") if not MAC else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="selamark")
if MAC:
    app = BUNDLE(
        coll,
        name="Underprint.app",       # the name Finder, the Dock and Launchpad show
        icon=str(icon_icns) if icon_icns.exists() else None,
        bundle_identifier="sa.sela.selamark",   # from its first name: the same app to macOS
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": "Underprint",
            "CFBundleName": "Underprint",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "15.0",   # the locked OpenCV wheel is macosx_15_0 (tests/test_release.py)
            "NSHumanReadableCopyright": "Mo Hilaly",
        },
    )
