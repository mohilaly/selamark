# Third-party notices

Underprint's own code is © Mo Hilaly, all rights reserved; the released app may be downloaded, installed and used free of charge (`LICENSE`).

The installers also carry the components below, each under its own licence. Versions are those of the 0.14.1 builds (`uv.lock`, `packaging/fetch_ffmpeg.py`).

"Inside the app" below means the installation's `_internal` folder on Windows (`%LOCALAPPDATA%\Programs\Underprint\_internal`) and `Underprint.app/Contents/Resources` on macOS. The self-test of every release build checks these files are there, and that the GPL and LGPL texts are whole.

## ffmpeg and ffprobe (GPL v3)

Each installer carries its own `ffmpeg` and `ffprobe` programs, run as separate programs (Underprint talks to them through pipes; it does not link to them). They are licensed under the **GNU General Public License, version 3**. The full text is inside the app as `licenses/GPL-3.0.txt` (the FSF's text, word for word; the self-test of every release build checks it whole, by its SHA-256). The notices of the other libraries compiled into them are inside the app as `licenses/ffmpeg-libraries.txt`, each taken from that library's own source.

Both programs are built for Underprint from the sources listed below, each pinned by its commit or SHA-256 in `packaging/fetch_ffmpeg.py`, the script that builds them. Every library compiled into each program is listed: the build checks this against the linker's own map of each program, and checks that the programs load nothing but the system's own libraries. The builds are reproducible, and the SHA-256 of each program is pinned too.

| | Windows (x64) | macOS (Apple silicon) |
|---|---|---|
| Compiled in | FFmpeg 9.1, x264, dav1d, zlib, nv-codec-headers (NVENC), zimg, Expat, FreeType, GNU FriBidi, HarfBuzz, Fontconfig, libass, Little CMS, vid.stab and libvmaf, and the toolchain's own runtime: mingw-w64 and LLVM's compiler-rt, libunwind, libc++ and libc++abi | FFmpeg 9.1, x264, dav1d, zimg, Expat, FreeType, GNU FriBidi, HarfBuzz, Fontconfig, libass, Little CMS, vid.stab and libvmaf |
| From the system | Windows' own libraries (DirectWrite among them, through which libass finds fonts); the NVIDIA driver's encoder, loaded when it is there | VideoToolbox, Core Text (through which libass finds fonts), zlib, libc++, libiconv and the other libraries of macOS 15.0 or later |
| Made with | llvm-mingw 20261202 (LLVM 23.1.7) on Linux, <https://github.com/mstorsjo/llvm-mingw/releases/download/20261202/llvm-mingw-20261202-ucrt-ubuntu-22.04-x86_64.tar.xz> (SHA-256 `a6e2251b0e80035795726afe6b8f5be7c095826ff28434188ce18c4b82f0802b`); NASM 2.16.03, <https://www.nasm.us/pub/nasm/releasebuilds/2.16.03/nasm-2.16.03.tar.xz> (SHA-256 `1412a1c760bbd05db026b6c0d1657affd6631cd0a63cddb6f73cc6d4aa616148`); GNU gperf 3.3, <https://ftp.gnu.org/pub/gnu/gperf/gperf-3.3.tar.gz> (SHA-256 `fd87e0aba7e43ae054837afd6cd4db03a3f2693deb3619085e6ed9d8d9604ad8`); GNU M4 1.4.20, <https://ftp.gnu.org/gnu/m4/m4-1.4.20.tar.xz> (SHA-256 `e236ea3a1ccf5f6c270b1c4bb60726f371fa49459a8eaaebc90b216b328daf2b`); GNU Autoconf 2.72, <https://ftp.gnu.org/gnu/autoconf/autoconf-2.72.tar.xz> (SHA-256 `ba885c1319578d6c94d46e9b0dceb4014caafe2490e437a0dbca3f270a223f5a`); GNU Automake 1.18.1, <https://ftp.gnu.org/gnu/automake/automake-1.18.1.tar.xz> (SHA-256 `168aa363278351b89af56684448f525a5bce5079d0b6842bd910fdd3f1646887`); GNU Libtool 2.5.4, <https://ftp.gnu.org/gnu/libtool/libtool-2.5.4.tar.xz> (SHA-256 `f81f5860666b0bc7d84baddefa60d1cb9fa6fceb2398cc3baca6afaa60266675`); Meson 1.12.1, Ninja 1.13.2 and CMake 4.5.1 | Xcode 16.4 (its clang and macOS SDK), for macOS 15.0; GNU gperf 3.3, <https://ftp.gnu.org/pub/gnu/gperf/gperf-3.3.tar.gz> (SHA-256 `fd87e0aba7e43ae054837afd6cd4db03a3f2693deb3619085e6ed9d8d9604ad8`); GNU M4 1.4.20, <https://ftp.gnu.org/gnu/m4/m4-1.4.20.tar.xz> (SHA-256 `e236ea3a1ccf5f6c270b1c4bb60726f371fa49459a8eaaebc90b216b328daf2b`); GNU Autoconf 2.72, <https://ftp.gnu.org/gnu/autoconf/autoconf-2.72.tar.xz> (SHA-256 `ba885c1319578d6c94d46e9b0dceb4014caafe2490e437a0dbca3f270a223f5a`); GNU Automake 1.18.1, <https://ftp.gnu.org/gnu/automake/automake-1.18.1.tar.xz> (SHA-256 `168aa363278351b89af56684448f525a5bce5079d0b6842bd910fdd3f1646887`); GNU Libtool 2.5.4, <https://ftp.gnu.org/gnu/libtool/libtool-2.5.4.tar.xz> (SHA-256 `f81f5860666b0bc7d84baddefa60d1cb9fa6fceb2398cc3baca6afaa60266675`); Meson 1.12.1, Ninja 1.13.2 and CMake 4.5.1 |

FFmpeg's configuration, as `ffmpeg -buildconf` prints it:

```
Windows: --enable-gpl --enable-version3 --disable-autodetect --disable-debug --disable-doc --disable-ffplay --disable-network --disable-indevs --enable-indev=lavfi --disable-outdevs --pkg-config=pkg-config --pkg-config-flags=--static --arch=x86_64 --target-os=mingw32 --cross-prefix=x86_64-w64-mingw32- --cc=x86_64-w64-mingw32-clang --cxx=x86_64-w64-mingw32-clang++ --extra-ldflags=-static -Wl,--no-insert-timestamp --enable-w32threads --enable-zlib --enable-libx264 --enable-libdav1d --enable-ffnvcodec --enable-nvenc --enable-libzimg --enable-libfreetype --enable-libfribidi --enable-libharfbuzz --enable-libfontconfig --enable-libass --enable-lcms2 --enable-libvidstab --enable-libvmaf
macOS: --enable-gpl --enable-version3 --disable-autodetect --disable-debug --disable-doc --disable-ffplay --disable-network --disable-indevs --enable-indev=lavfi --disable-outdevs --pkg-config=pkg-config --pkg-config-flags=--static --cc=clang --extra-ldflags=-Wl,-reproducible --enable-pthreads --enable-zlib --enable-libx264 --enable-libdav1d --enable-videotoolbox --enable-libzimg --enable-libfreetype --enable-libfribidi --enable-libharfbuzz --enable-libfontconfig --enable-libass --enable-lcms2 --enable-libvidstab --enable-libvmaf
```

**The source, with each release.** Every release of Underprint on GitHub carries, beside its installers, the complete corresponding source of the ffmpeg programs inside them, every library compiled into them included, listed in its `SHA256SUMS.txt`; the release is made only if each file below is there and listed. For 0.9.0:

| File on the release | What it is | Licence |
|---|---|---|
| [`ffmpeg-9.1.tar.bz2`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/ffmpeg-9.1.tar.bz2) | FFmpeg 9.1, the release tarball from ffmpeg.org (Windows and macOS); https://ffmpeg.org/releases/ffmpeg-9.1.tar.bz2, SHA-256 `1ba978f21a9cdf3506a98afb6b410f62c42a7225b08952ff437204156dfe7bef` | GPL v3 (configured with --enable-gpl --enable-version3) |
| [`x264-0480cb05fa18.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/x264-0480cb05fa18.tar.gz) | x264 at commit 0480cb05fa18 (API 165): the H.264 encoder (Windows and macOS); https://code.videolan.org/videolan/x264.git, commit `0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee` | GPL v2 or later |
| [`dav1d-1.5.5.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/dav1d-1.5.5.tar.gz) | dav1d 1.5.5 (tag 1.5.5): the AV1 decoder (Windows and macOS); https://code.videolan.org/videolan/dav1d.git, commit `6c7bee685677fd997a431302be4fea8ea4017606` | BSD 2-Clause |
| [`zlib-1.4.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/zlib-1.4.tar.gz) | zlib 1.4 (tag v1.4) (Windows); https://github.com/madler/zlib.git, commit `99623ef7097352da7993ba614161fd6a311e046e` | zlib licence |
| [`nv-codec-headers-13.1.15.1.2.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/nv-codec-headers-13.1.15.1.2.tar.gz) | nv-codec-headers 13.1.15.1.2 (commit f2053071ea93): NVENC's interface; the NVIDIA driver is loaded at run time (Windows); https://github.com/FFmpeg/nv-codec-headers.git, commit `f2053071ea93137255b6dcf42e9b4c9e0965a44e` | MIT |
| [`zimg-3.0.6.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/zimg-3.0.6.tar.gz) | zimg 3.0.6 (tag release-3.0.6): the scaling and colour library of the zscale filter (Windows and macOS); https://github.com/sekrit-twc/zimg.git, commit `f819b14e8f39d1282400b0d9543e8ef73c1b2bbd` | WTFPL |
| [`libexpat-2.11.0.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/libexpat-2.11.0.tar.gz) | Expat 2.11.0 (tag R_2_11_0): the XML parser Fontconfig reads its configuration with (Windows and macOS); https://github.com/libexpat/libexpat.git, commit `bbdb35e85b68284cb20ad8876c56e9b80175babb` | MIT |
| [`freetype-2.15.0.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/freetype-2.15.0.tar.gz) | FreeType 2.15.0 (tag VER-2-15-0): the font renderer of the drawtext and subtitles filters (Windows and macOS); https://gitlab.freedesktop.org/freetype/freetype.git, commit `37515cf56ba3349656049edbed89ffc6f6466f2d` | FreeType License (FTL) |
| [`fribidi-1.0.18.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/fribidi-1.0.18.tar.gz) | GNU FriBidi 1.0.18 (tag v1.0.18): right-to-left text for drawtext and subtitles (Windows and macOS); https://github.com/fribidi/fribidi.git, commit `15393e4937aa95bcf865d92143735746aeb654fa` | LGPL v2.1 or later |
| [`harfbuzz-15.2.0.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/harfbuzz-15.2.0.tar.gz) | HarfBuzz 15.2.0 (tag 15.2.0): text shaping for drawtext and subtitles (Windows and macOS); https://github.com/harfbuzz/harfbuzz.git, commit `ed51d202cfd0c29372d3ee056eb0dc715688a410` | MIT (HarfBuzz's "Old MIT") |
| [`fontconfig-2.18.4.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/fontconfig-2.18.4.tar.gz) | Fontconfig 2.18.4 (tag 2.18.4): finds a font by its name for drawtext (Windows and macOS); https://gitlab.freedesktop.org/fontconfig/fontconfig.git, commit `fbe1d59967aabb7b05e785c7a86704a1ece8fa6f` | MIT (Fontconfig's COPYING) |
| [`libass-0.17.5.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/libass-0.17.5.tar.gz) | libass 0.17.5 (tag 0.17.5): the subtitles and ass filters (Windows and macOS); https://github.com/libass/libass.git, commit `4a05d8127f525943ebf45fdc6497c9e665947f0d` | ISC |
| [`lcms2-2.20.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/lcms2-2.20.tar.gz) | Little CMS 2.20 (tag lcms2.20): ICC profiles for the iccdetect and iccgen filters (Windows and macOS); https://github.com/mm2/Little-CMS.git, commit `7717fce0d85447ef3b2df0cca2e99207c15eeecd` | MIT |
| [`vid.stab-1.1.2.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/vid.stab-1.1.2.tar.gz) | vid.stab 1.1.2 (tag v1.1.2): the vidstabdetect and vidstabtransform filters (Windows and macOS); https://github.com/georgmartius/vid.stab.git, commit `92bc0b0f369f2a88aaacf25eac3a10f8415308fc` | GPL v2 or later |
| [`vmaf-3.2.1.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/vmaf-3.2.1.tar.gz) | libvmaf 3.2.1 (tag v3.2.1) and its built-in models: the libvmaf filter (Windows and macOS); https://github.com/Netflix/vmaf.git, commit `f85a853692a8c730d0270cd733c8bb30b5b93b7c` | BSD-2-Clause-Patent |
| [`mingw-w64-44440eafbd82.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/mingw-w64-44440eafbd82.tar.gz) | mingw-w64 at commit 44440eafbd82: the C runtime start-up code, its helpers, winpthreads and the Windows import libraries, as llvm-mingw 20261202 built them (Windows); https://github.com/mingw-w64/mingw-w64.git, commit `44440eafbd82db5accf0d0adb7ae07caf405a816` | ZPL 2.1; parts marked so are MIT, BSD, LGPL or public domain (its COPYING files) |
| [`llvm-23.1.7-runtimes.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/llvm-23.1.7-runtimes.tar.gz) | LLVM 23.1.7 (tag llvmorg-23.1.7): the compiler's own runtime in llvm-mingw 20261202 (compiler-rt, libc++, libc++abi, libunwind) and every part of LLVM their build reads (Windows); https://github.com/llvm/llvm-project.git, commit `6532c21545b74e8dbc62183785d397da73e2442e` | Apache 2.0 with LLVM exception |
| [`llvm-mingw-20261202.tar.gz`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/llvm-mingw-20261202.tar.gz) | llvm-mingw 20261202: the scripts that built the Windows toolchain and its runtime from the two sources above (Windows toolchain); https://github.com/mstorsjo/llvm-mingw.git, commit `10242c0ae0aa9b25d29b26065d04165da17d1f90` | ISC |
| [`selamark-ffmpeg-build.py`](https://github.com/mohilaly/selamark/releases/download/v0.14.1/selamark-ffmpeg-build.py) | The script that builds both programs from the sources above, checks what they link and load, and builds them again from these files alone (`packaging/fetch_ffmpeg.py` of this version) | GPL v3 or later |

**Building them again from these files.** Put the release's files above in one folder. On Linux x86-64, `python3 selamark-ffmpeg-build.py --fetch-tools windows` downloads the build tools listed above, each checked by its SHA-256; then `python3 selamark-ffmpeg-build.py --build windows OUT --archives FOLDER` checks every archive in FOLDER by its pinned SHA-256 before it builds anything, uses no network, and stops unless the programs it makes in OUT are the pinned ones (on an Apple silicon Mac with Xcode 16.4, `macos` in place of `windows`). `python3 selamark-ffmpeg-build.py --runtime FOLDER` builds the Windows toolchain's runtime the programs link (compiler-rt, libunwind, libc++) from the LLVM archive with llvm-mingw's own scripts. Every release run does all three in jobs with no network and compares the programs with those in the installers. The build changes one line of one source, and the script makes the change: libvmaf's `libvmaf/src/svm.cpp` uses `std::swap` in place of its own `swap` template, which LLVM 23's libc++ cannot tell apart from `std::swap`.

GNU FriBidi is under the GNU Lesser General Public License, version 2.1 or later; its text is in `licenses/ffmpeg-libraries.txt`. To use your own FriBidi in these programs, build them as above with your FriBidi's archive in place of `fribidi-1.0.18.tar.gz` and its SHA-256 in the script.

A later release attaches the same files for the ffmpeg it carries, under its own tag (`https://github.com/mohilaly/selamark/releases/download/v<version>/...`).

**Written offer.** If you cannot get any part of that source there, Mo Hilaly will send it to you on request, for at least three years after the installer was published, at no more than the cost of sending it: open an issue at <https://github.com/mohilaly/selamark/issues> and name the installer.

## Qt for Python (PySide6, Shiboken6) and Qt 6 (LGPL v3)

**What is inside.** PySide6-Essentials 6.12.1 and Shiboken6 6.12.1, with the Qt 6.12.1 libraries they carry (Qt Core, Gui, Widgets, Network, Svg, and on macOS DBus, with their plugins), are shipped unmodified, as separate shared libraries that the app loads when it starts. They are licensed under the **GNU Lesser General Public License, version 3**: the full text is inside the app as `licenses/LGPL-3.0.txt`, and it builds on the GPL v3, inside the app as `licenses/GPL-3.0.txt`.

**Their source.**

- PySide6 and Shiboken6 6.12.1: <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/> (`pyside-setup-everywhere-src-6.12.1.zip`)
- Qt 6.12.1: <https://download.qt.io/official_releases/qt/6.12/6.12.1/single/> (`qt-everywhere-src-6.12.1.zip`)

The written offer under ffmpeg above covers these too.

**Your right to replace them.** You may modify these libraries and use your own builds of them with Underprint, and reverse engineering of Underprint is allowed as far as it is needed to debug such modifications (LGPL v3, section 4). Underprint loads them by file name from its own folder, so a build of the same Qt and PySide6 version, made for the same system and processor, can take their place:

- **Windows.** Quit Underprint. In the installation folder (`%LOCALAPPDATA%\Programs\Underprint` for an install for you only), the Qt libraries are in `_internal\PySide6` (`Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll`, `Qt6Network.dll`, `Qt6Svg.dll`, the PySide6 modules `QtCore.pyd` and the others, `pyside6.abi3.dll`, and the plugins in `_internal\PySide6\plugins`), and Shiboken6 is in `_internal\shiboken6` (`shiboken6.abi3.dll`, `Shiboken.pyd`). Copy your builds over the files of the same name, keeping a copy of the originals, and start Underprint. Reinstalling Underprint puts the original files back.
- **macOS.** Quit Underprint. Inside the app (Control-click `Underprint.app` in Applications, then Show Package Contents), the Qt frameworks are in `Contents/Frameworks/PySide6/Qt/lib` (`QtCore.framework`, `QtGui.framework`, `QtWidgets.framework`, `QtNetwork.framework`, `QtSvg.framework`, `QtDBus.framework`; the binary of each is `Versions/A/<name>`), the plugins in `Contents/Frameworks/PySide6/Qt/plugins`, PySide6 in `Contents/Frameworks/PySide6` (`libpyside6.abi3.6.12.dylib` and the `Qt*.abi3.so` modules) and Shiboken6 in `Contents/Frameworks/shiboken6` (`libshiboken6.abi3.6.12.dylib`). Copy your builds over the files of the same name, keeping a copy of the originals. Changing the app breaks its signature, so sign it again (ad hoc, as it is shipped) in Terminal: `codesign --force --deep --sign - /Applications/Underprint.app`. Then open it the first time as described in the README (System Settings > Privacy & Security > Open Anyway). Installing Underprint again from its disk image puts the original files back.

## FFmpeg inside OpenCV (LGPL v2.1)

OpenCV (opencv-python 5.1.0.95, below) carries its own FFmpeg libraries, under the **GNU Lesser General Public License, version 2.1**, which Underprint does not call directly (it uses its bundled `ffmpeg` and `ffprobe` programs for all video). The Windows app leaves them out (OpenCV keeps them in its own plugin, `opencv_videoio_ffmpeg510_64.dll`, which Underprint never loads); on macOS they are `libavcodec`, `libavformat`, `libavutil`, `libswscale`, `libswresample`, `libavfilter` and `libavdevice` (63.1.102 and the matching versions) in `selamark.app/Contents/Frameworks/cv2/__dot__dylibs`, with the other libraries OpenCV's licence file names. The LGPL v2.1 text and OpenCV's notices are inside the app in `opencv_python-5.1.0.95.dist-info/LICENSE-3RD-PARTY.txt`. They are built by the opencv-python project's scripts (<https://github.com/opencv/opencv-python/tree/95>, the tag of this version); the written offer under ffmpeg above covers their source too. On macOS they can be replaced in the same way as Qt above (the same folders; sign again afterwards).

## Python and the Python libraries

| Component | Version | Licence |
|---|---|---|
| CPython (the interpreter inside the app) | 3.14 (Windows), 3.13 (macOS) | Python Software Foundation License |
| NumPy (with OpenBLAS and the GCC runtime) | 2.5.5 | BSD 3-Clause, and the bundled libraries' licences in its `LICENSE.txt` (OpenBLAS: BSD 3-Clause; GCC runtime: GPL v3 with the GCC Runtime Library Exception) |
| SciPy (with OpenBLAS and the GCC runtime) | 1.18.1 | BSD 3-Clause, and the bundled libraries' licences in its `LICENSE.txt` |
| OpenCV (opencv-python, with its bundled libraries, among them an FFmpeg build under the LGPL v2.1: see above) | 5.1.0.95 | Apache License 2.0, and the licences listed in its `LICENSE-3RD-PARTY.txt` |
| Pillow (with libjpeg-turbo, libpng, zlib, libtiff, FreeType, libwebp and others) | 13.0.0 | MIT-CMU (HPND), and the licences of its bundled libraries |
| cryptography (encrypts the film's saved reference; with OpenSSL 4.1.1 inside its own library) | 51.0.1 | Apache License 2.0 or BSD 3-Clause (the user's choice), and OpenSSL's Apache License 2.0 |
| cffi (used by cryptography) | 2.1.1 | MIT-0 |
| pycparser (used by cffi) | 3.12 | BSD 3-Clause |
| PyInstaller bootloader (starts the app) | 6.22.3 | GPL v2 with the PyInstaller bootloader exception, which allows it in any program |

Each library's licence files are inside the app, in its `.dist-info` folder.

## Ed25519 signature check (RFC 8032)

`selamark_app/signature.py`, which checks that an update was signed with Underprint's release key, is adapted from the reference code in RFC 8032, "Edwards-Curve Digital Signature Algorithm (EdDSA)" by S. Josefsson and I. Liusvaara, section 6. That code is under the Simplified BSD License:

> Copyright (c) 2017 IETF Trust and the persons identified as the document authors. All rights reserved.
>
> Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:
>
> - Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
> - Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
> - Neither the name of Internet Society, IETF or IETF Trust, nor the names of specific contributors, may be used to endorse or promote products derived from this software without specific prior written permission.
>
> THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

## Fonts (SIL Open Font License 1.1)

| Font | Used for | Licence file |
|---|---|---|
| IBM Plex Sans Arabic (Bold, Medium) | The visible name card drawn on each copy | `sela_mark/fonts/OFL.txt` |
| Inter | The app's text | `selamark_app/assets/fonts/Inter-LICENSE.txt` |
| JetBrains Mono | Timecode and figures | `selamark_app/assets/fonts/JetBrainsMono-LICENSE.txt` |

The SIL Open Font License: <https://openfontlicense.org>.
