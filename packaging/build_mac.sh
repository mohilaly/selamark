#!/bin/bash
# Build Underprint.app and the .dmg on an Apple Silicon Mac.  Run from the repo root:  bash packaging/build_mac.sh
set -euo pipefail
cd "$(dirname "$0")/.."
VER=$(uv run python -c 'import sela_mark; print(sela_mark.__version__)')   # the one version: sela_mark/__init__.py
uv run python packaging/fetch_ffmpeg.py    # every build: the pinned ffmpeg, checked, or built from the pinned sources
uv run python packaging/make_icons.py
iconutil -c icns packaging/build-assets/selamark.iconset -o packaging/build-assets/selamark.icns
uv run pyinstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build packaging/selamark.spec
codesign --force --deep --sign - dist/Underprint.app
STAGE=$(mktemp -d)
cp -R dist/Underprint.app "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "dist/selamark-$VER-macos-arm64.dmg"
hdiutil create -volname "Underprint $VER" -srcfolder "$STAGE" -ov -format UDZO "dist/selamark-$VER-macos-arm64.dmg" >/dev/null
rm -rf "$STAGE"
ls -lh "dist/selamark-$VER-macos-arm64.dmg"
