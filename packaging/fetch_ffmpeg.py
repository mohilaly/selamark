"""The ffmpeg and ffprobe inside the app, built from exactly pinned sources.

    python packaging/fetch_ffmpeg.py                     the pinned build for this system, in packaging/ffmpeg/<system>
    python packaging/fetch_ffmpeg.py --ensure SYSTEM [DIR]   the same for SYSTEM: kept if each program is the pinned
                                                         one, else built (where it can be) and checked
    python packaging/fetch_ffmpeg.py --build SYSTEM [DIR]    build it from source: windows on Linux x86-64,
                                                         macos on an Apple silicon Mac with Xcode 16.4
    python packaging/fetch_ffmpeg.py --build SYSTEM DIR --archives SRC
                                                         the same, from the source archives a release
                                                         attaches (in SRC), each checked by its pinned
                                                         SHA-256 first, with no network at all: the
                                                         tools come from --fetch-tools, run before
    python packaging/fetch_ffmpeg.py --fetch-tools SYSTEM    download the pinned tools a build uses (into
                                                         the build folder's tool cache), each checked
    python packaging/fetch_ffmpeg.py --runtime SRC       build the Windows toolchain's runtime (compiler-rt,
                                                         libunwind, libc++) from the LLVM archive in SRC,
                                                         with llvm-mingw's own scripts and no network
    python packaging/fetch_ffmpeg.py --check SYSTEM [DIR]    the programs in DIR are the pinned build
    python packaging/fetch_ffmpeg.py --needs SYSTEM DIR  the release gate on a build: every component the app
                                                         runs ffmpeg with, every filter of the earlier build
    python packaging/fetch_ffmpeg.py --compare-macho A B two macOS programs, segment by segment and section
                                                         by section, their code signatures left out
    python packaging/fetch_ffmpeg.py --sources DIR       every source archive the builds are made from, each checked
    python packaging/fetch_ffmpeg.py --assets            the names of those archives on a release
    python packaging/fetch_ffmpeg.py --check-release DIR the release gate: every archive THIRD-PARTY-NOTICES.md lists
                                                         for this version is in DIR and in its SHA256SUMS.txt

A release's own copy of this script (selamark-ffmpeg-build.py) rebuilds both programs from the
release alone: put the release's files in one folder, then on Linux x86-64

    python3 selamark-ffmpeg-build.py --fetch-tools windows
    python3 selamark-ffmpeg-build.py --build windows out --archives .

and on an Apple silicon Mac with Xcode 16.4 the same with macos. The programs it makes are the
ones the installers carry, byte for byte (BINARIES); the release workflow does this for every
release, with no network, and compares them with those in the installers.

ffmpeg is GPL v3: every release carries the complete corresponding source of the ffmpeg it ships,
every library compiled into it included, at the exact revision it was built from. Both builds are
made here from the sources pinned below (SOURCES), each fetched by its commit or checked by its
SHA-256, and each built from the very archive the release attaches:

  Windows x64: cross-compiled on Linux with llvm-mingw 20261202 (LLVM 23.1.7), statically:
      FFmpeg, x264, dav1d, zlib, nv-codec-headers (NVENC; the NVIDIA driver is loaded at run
      time), the filter libraries (FILTER_LIBS: zimg for zscale; FreeType, FriBidi, HarfBuzz,
      Fontconfig with Expat, and libass for drawtext, subtitles and ass; Little CMS, vid.stab,
      libvmaf), and the toolchain's own runtime: mingw-w64 and LLVM's compiler-rt, libc++,
      libc++abi and libunwind.
  macOS arm64: Xcode 16.4's clang, for macOS 15: FFmpeg, x264, dav1d and the same filter
      libraries, statically; VideoToolbox, Core Text, zlib, libc++ and the C library are the
      system's own.

Every filter of FFmpeg's own is built, and every filter of the earlier prebuilt ffmpeg (0.7.x) that
runs on the processor; the ones left out need a graphics card's interface, capture the screen,
load plug-in code, listen on a network socket, are audio filters (a chain is video) or decode
LCEVC (NOT_CARRIED says which and why). The earlier builds' lists are in packaging/ffmpeg-0.7-filters.
One source is changed, here: libvmaf's svm.cpp (SVM_SWAP), one line, for LLVM 23's libc++.

What a build links is not taken on trust. Configure's autodetection is off, so nothing installed
on the build machine is picked up by chance; each program is linked a second time with the linker
giving its own account of every file it put in (lld's --verbose log, ld64's map), and each must
come from a source pinned for that system (LINKED) or from the system; and the programs may load
only the system's own libraries. No capture devices are built (lavfi, the test pictures, is the
one input device). The builds are reproducible
(fixed folders, no dates, no debug information, the toolchains pinned), so BINARIES pins the
SHA-256 of each program: a cached or rebuilt ffmpeg is checked like a download was.

This script is part of the corresponding source of those builds: each release attaches it beside
the sources, and it may be used, copied and changed under the GNU GPL v3 or later.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EXE = {"windows": ".exe", "macos": ""}
BUILDS_ON = {"windows": "Linux x86-64", "macos": "an Apple silicon Mac with Xcode 16.4"}


@dataclass(frozen=True)
class Source:
    """One source a build is made from, attached to each release as `asset`: a git repository at
    one commit (fetched by that commit, packed with git archive; `paths` keeps only the parts that
    are built, of a large repository), or a file checked by its SHA-256. `tar_sha256` pins a git
    source's archive: the SHA-256 of the tar git makes of that commit (and paths), before it is
    compressed, so the pin holds whichever gzip packed it."""

    key: str
    asset: str
    what: str
    licence: str
    url: str
    commit: str | None = None
    sha256: str | None = None
    paths: tuple[str, ...] = ()
    tar_sha256: str | None = None


def _git_source(
    key: str,
    name: str,
    what: str,
    licence: str,
    url: str,
    commit: str,
    tar_sha256: str | None,
    paths: tuple[str, ...] = (),
) -> Source:
    return Source(
        key, f"{name}.tar.gz", what, licence, url, commit=commit, paths=paths, tar_sha256=tar_sha256
    )


SOURCES: dict[str, Source] = {
    s.key: s
    for s in (
        Source(
            "ffmpeg",
            "ffmpeg-9.1.tar.bz2",
            "FFmpeg 9.1, the release tarball from ffmpeg.org",
            "GPL v3 (configured with --enable-gpl --enable-version3)",
            "https://ffmpeg.org/releases/ffmpeg-9.1.tar.bz2",
            sha256="1ba978f21a9cdf3506a98afb6b410f62c42a7225b08952ff437204156dfe7bef",
        ),
        _git_source(
            "x264",
            "x264-0480cb05fa18",
            "x264 at commit 0480cb05fa18 (API 165): the H.264 encoder",
            "GPL v2 or later",
            "https://code.videolan.org/videolan/x264.git",
            "0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee",
            "beb1791698fa339bfa00124ae21c473f56528900216fc44dd5b2855fc4ab2cb5",
        ),
        _git_source(
            "dav1d",
            "dav1d-1.5.5",
            "dav1d 1.5.5 (tag 1.5.5): the AV1 decoder",
            "BSD 2-Clause",
            "https://code.videolan.org/videolan/dav1d.git",
            "6c7bee685677fd997a431302be4fea8ea4017606",
            "28d41bbe9c95aa9c25083e7d425b8892010bb595796ef15dbc7639c159305708",
        ),
        _git_source(
            "zlib",
            "zlib-1.4",
            "zlib 1.4 (tag v1.4)",
            "zlib licence",
            "https://github.com/madler/zlib.git",
            "99623ef7097352da7993ba614161fd6a311e046e",
            "c5f75894300f0b077ea10497d0b3e6f82b4486acdbf1fcf7f876d6ff5f63bd07",
        ),
        _git_source(
            "nv-codec-headers",
            "nv-codec-headers-13.1.15.1.2",
            "nv-codec-headers 13.1.15.1.2 (commit f2053071ea93): NVENC's interface; the NVIDIA driver is loaded "
            "at run time",
            "MIT",
            "https://github.com/FFmpeg/nv-codec-headers.git",
            "f2053071ea93137255b6dcf42e9b4c9e0965a44e",
            "523cb35250db3398561ee51c6c71602143e8b8aaa9580bb2d1cd4cac5bb76c2a",
        ),
        _git_source(
            "zimg",
            "zimg-3.0.6",
            "zimg 3.0.6 (tag release-3.0.6): the scaling and colour library of the zscale filter",
            "WTFPL",
            "https://github.com/sekrit-twc/zimg.git",
            "f819b14e8f39d1282400b0d9543e8ef73c1b2bbd",
            "b8383b633f7469287b14b19059ab09291b122e83a6cb2b21da88c83fcd749dd1",
        ),
        _git_source(
            "expat",
            "libexpat-2.11.0",
            "Expat 2.11.0 (tag R_2_11_0): the XML parser Fontconfig reads its configuration with",
            "MIT",
            "https://github.com/libexpat/libexpat.git",
            "bbdb35e85b68284cb20ad8876c56e9b80175babb",
            "ebc4ba070f8bbf701245ee23887d989189ccaff10e14a874c8c62e811c5b08d3",
            paths=("expat",),
        ),
        _git_source(
            "freetype",
            "freetype-2.15.0",
            "FreeType 2.15.0 (tag VER-2-15-0): the font renderer of the drawtext and subtitles filters",
            "FreeType License (FTL)",
            "https://gitlab.freedesktop.org/freetype/freetype.git",
            "37515cf56ba3349656049edbed89ffc6f6466f2d",
            "b37207adf258f7c2461fe873cc81ee488adfc5c0046230290c828118cb31d3fc",
        ),
        _git_source(
            "fribidi",
            "fribidi-1.0.18",
            "GNU FriBidi 1.0.18 (tag v1.0.18): right-to-left text for drawtext and subtitles",
            "LGPL v2.1 or later",
            "https://github.com/fribidi/fribidi.git",
            "15393e4937aa95bcf865d92143735746aeb654fa",
            "70f45a2ce6f0430344369acad51cedc73238fe69fce70cb698453098933ebc88",
        ),
        _git_source(
            "harfbuzz",
            "harfbuzz-15.2.0",
            "HarfBuzz 15.2.0 (tag 15.2.0): text shaping for drawtext and subtitles",
            'MIT (HarfBuzz\'s "Old MIT")',
            "https://github.com/harfbuzz/harfbuzz.git",
            "ed51d202cfd0c29372d3ee056eb0dc715688a410",
            "ba7a1e3f64962a38db046472e2bfbc4066b6c628153744004dfcfd6a6fe7a7ac",
        ),
        _git_source(
            "fontconfig",
            "fontconfig-2.18.4",
            "Fontconfig 2.18.4 (tag 2.18.4): finds a font by its name for drawtext",
            "MIT (Fontconfig's COPYING)",
            "https://gitlab.freedesktop.org/fontconfig/fontconfig.git",
            "fbe1d59967aabb7b05e785c7a86704a1ece8fa6f",
            "8f0a5c7c973aaaa8e14fe2965b410a4a0d2b250e7c684d1d02dbff5068dada39",
        ),
        _git_source(
            "libass",
            "libass-0.17.5",
            "libass 0.17.5 (tag 0.17.5): the subtitles and ass filters",
            "ISC",
            "https://github.com/libass/libass.git",
            "4a05d8127f525943ebf45fdc6497c9e665947f0d",
            "ca8e257c9f2e8d4afb46d54bbe34aee5b47c1ece3f93272bc4ac84570b12c63a",
        ),
        _git_source(
            "lcms2",
            "lcms2-2.20",
            "Little CMS 2.20 (tag lcms2.20): ICC profiles for the iccdetect and iccgen filters",
            "MIT",
            "https://github.com/mm2/Little-CMS.git",
            "7717fce0d85447ef3b2df0cca2e99207c15eeecd",
            "9452baab91317f86b2b676c85467abbaef3e504233367679fb9cb15b061695c8",
        ),
        _git_source(
            "vidstab",
            "vid.stab-1.1.2",
            "vid.stab 1.1.2 (tag v1.1.2): the vidstabdetect and vidstabtransform filters",
            "GPL v2 or later",
            "https://github.com/georgmartius/vid.stab.git",
            "92bc0b0f369f2a88aaacf25eac3a10f8415308fc",
            "551f430ae273ab342e5b1a69a4729fda5f3faf0c9453fc2e06d5d8785abb11df",
        ),
        _git_source(
            "libvmaf",
            "vmaf-3.2.1",
            "libvmaf 3.2.1 (tag v3.2.1) and its built-in models: the libvmaf filter",
            "BSD-2-Clause-Patent",
            "https://github.com/Netflix/vmaf.git",
            "f85a853692a8c730d0270cd733c8bb30b5b93b7c",
            "888ec2bfaaab70db264eedd80588a7601a7d225d6c040b869f8d3d62104761ec",
            paths=("LICENSE", "libvmaf", "model"),
        ),
        _git_source(
            "mingw-w64",
            "mingw-w64-44440eafbd82",
            "mingw-w64 at commit 44440eafbd82: the C runtime start-up code, its helpers, winpthreads and the "
            "Windows import libraries, as llvm-mingw 20261202 built them",
            "ZPL 2.1; parts marked so are MIT, BSD, LGPL or public domain (its COPYING files)",
            "https://github.com/mingw-w64/mingw-w64.git",
            "44440eafbd82db5accf0d0adb7ae07caf405a816",
            "c0635a126e806a07576e672a0bb89ae1e718b326b704fe8bbb3a31935a54b3c3",
        ),
        _git_source(
            "llvm-runtime",
            "llvm-23.1.7-runtimes",
            "LLVM 23.1.7 (tag llvmorg-23.1.7): the compiler's own runtime in llvm-mingw 20261202 (compiler-rt, "
            "libc++, libc++abi, libunwind) and every part of LLVM their build reads",
            "Apache 2.0 with LLVM exception",
            "https://github.com/llvm/llvm-project.git",
            "6532c21545b74e8dbc62183785d397da73e2442e",
            "2fb439c3258cea34044a4833335903e10e4c820b179477ae1a489fad32689678",
            paths=(
                "LICENSE.TXT",
                "cmake",
                "runtimes",
                "compiler-rt",
                "libunwind",
                "libcxx",
                "libcxxabi",
                "libc",
                "llvm/cmake",
                "llvm/utils/lit",
                "llvm/utils/llvm-lit",
                "third-party",
            ),
        ),
        _git_source(
            "llvm-mingw",
            "llvm-mingw-20261202",
            "llvm-mingw 20261202: the scripts that built the Windows toolchain and its runtime from the two "
            "sources above",
            "ISC",
            "https://github.com/mstorsjo/llvm-mingw.git",
            "10242c0ae0aa9b25d29b26065d04165da17d1f90",
            "6cd31753ac4e4ed5c600c3d9ea0e6414c6da27d0be2ce876573eddb76d1df948",
        ),
    )
}
BUILD_SCRIPT = "selamark-ffmpeg-build.py"  # this file, as each release attaches it

# The filter libraries, in the order they are built (each after what it uses).
FILTER_LIBS = (
    "zimg",
    "expat",
    "freetype",
    "fribidi",
    "harfbuzz",
    "fontconfig",
    "libass",
    "lcms2",
    "vidstab",
    "libvmaf",
)
# The sources whose code is in each build's programs (llvm-mingw is the scripts, not linked).
LINKED: dict[str, tuple[str, ...]] = {
    "windows": (
        "ffmpeg",
        "x264",
        "dav1d",
        "zlib",
        "nv-codec-headers",
        *FILTER_LIBS,
        "mingw-w64",
        "llvm-runtime",
    ),
    "macos": ("ffmpeg", "x264", "dav1d", *FILTER_LIBS),
}
BUILT: dict[str, tuple[str, ...]] = {  # what each build compiles, in order
    "windows": ("zlib", "nv-codec-headers", "x264", "dav1d", *FILTER_LIBS, "ffmpeg"),
    "macos": ("x264", "dav1d", *FILTER_LIBS, "ffmpeg"),
}
LIBRARY_OWNER = {  # the static libraries the builds install, by source
    "libx264.a": "x264",
    "libdav1d.a": "dav1d",
    "libz.a": "zlib",
    "libzimg.a": "zimg",
    "libexpat.a": "expat",
    "libfreetype.a": "freetype",
    "libfribidi.a": "fribidi",
    "libharfbuzz.a": "harfbuzz",
    "libfontconfig.a": "fontconfig",
    "libass.a": "libass",
    "liblcms2.a": "lcms2",
    "libvidstab.a": "vidstab",
    "libvmaf.a": "libvmaf",
}

# The tools that make the builds, pinned too (they are not in the programs).
TOOLS: dict[str, tuple[str, str]] = {
    "llvm-mingw": (
        "https://github.com/mstorsjo/llvm-mingw/releases/download/20261202/"
        "llvm-mingw-20261202-ucrt-ubuntu-22.04-x86_64.tar.xz",
        "a6e2251b0e80035795726afe6b8f5be7c095826ff28434188ce18c4b82f0802b",
    ),
    "nasm": (
        "https://www.nasm.us/pub/nasm/releasebuilds/2.16.03/nasm-2.16.03.tar.xz",
        "1412a1c760bbd05db026b6c0d1657affd6631cd0a63cddb6f73cc6d4aa616148",
    ),
    "gperf": (
        "https://ftp.gnu.org/pub/gnu/gperf/gperf-3.3.tar.gz",
        "fd87e0aba7e43ae054837afd6cd4db03a3f2693deb3619085e6ed9d8d9604ad8",
    ),
    "m4": (
        "https://ftp.gnu.org/gnu/m4/m4-1.4.20.tar.xz",
        "e236ea3a1ccf5f6c270b1c4bb60726f371fa49459a8eaaebc90b216b328daf2b",
    ),
    "autoconf": (
        "https://ftp.gnu.org/gnu/autoconf/autoconf-2.72.tar.xz",
        "ba885c1319578d6c94d46e9b0dceb4014caafe2490e437a0dbca3f270a223f5a",
    ),
    "automake": (
        "https://ftp.gnu.org/gnu/automake/automake-1.18.1.tar.xz",
        "168aa363278351b89af56684448f525a5bce5079d0b6842bd910fdd3f1646887",
    ),
    "libtool": (
        "https://ftp.gnu.org/gnu/libtool/libtool-2.5.4.tar.xz",
        "f81f5860666b0bc7d84baddefa60d1cb9fa6fceb2398cc3baca6afaa60266675",
    ),
}
_AUTOTOOLS = (
    "gperf",
    "m4",
    "autoconf",
    "automake",
    "libtool",
)  # zimg is built with autotools, Fontconfig needs gperf
TOOLS_ON = {"windows": ("llvm-mingw", "nasm", *_AUTOTOOLS), "macos": _AUTOTOOLS}
WHEELS = """\
meson==1.12.1 --hash=sha256:930bc7542cbd9f57009e182fd014eba48cf1a0180a7b9006d2d32d8f168d8b02
ninja==1.13.2 --hash=sha256:65a24341b5ac09fcadcc37082660be40a94174e51a937fabf6e2cae26225fa2c --hash=sha256:fd82e26c0706ad4ab88e5fdd26f3fab0a987a90f810160f6c322e752c6af298b
cmake==4.5.1 --hash=sha256:05f9049726eea26e73392069898c454035e0e27b81a0b17bbaab92250e38fe08 --hash=sha256:0186dbbe478778bf84be5285ae3ed7efdf16cd7956aa10b150b52d3d3846c853
"""
XCODE = "/Applications/Xcode_16.4.app"  # GitHub's macos-15 image carries it
MACOS_MIN = "15.0"  # the app's own minimum (packaging/selamark.spec)

# Configure, as `ffmpeg -buildconf` prints it: no paths, so the build is the same wherever it is made.
_COMMON = (
    "--enable-gpl",
    "--enable-version3",
    "--disable-autodetect",
    "--disable-debug",
    "--disable-doc",
    "--disable-ffplay",
    "--disable-network",
    "--disable-indevs",
    "--enable-indev=lavfi",
    "--disable-outdevs",
    "--pkg-config=pkg-config",
    "--pkg-config-flags=--static",
)
_FILTERS = (
    "--enable-libzimg",
    "--enable-libfreetype",
    "--enable-libfribidi",
    "--enable-libharfbuzz",
    "--enable-libfontconfig",
    "--enable-libass",
    "--enable-lcms2",
    "--enable-libvidstab",
    "--enable-libvmaf",
)
CONFIGURE: dict[str, tuple[str, ...]] = {
    "windows": _COMMON
    + (
        "--arch=x86_64",
        "--target-os=mingw32",
        "--cross-prefix=x86_64-w64-mingw32-",
        "--cc=x86_64-w64-mingw32-clang",
        "--cxx=x86_64-w64-mingw32-clang++",
        "--extra-ldflags=-static -Wl,--no-insert-timestamp",
        "--enable-w32threads",
        "--enable-zlib",
        "--enable-libx264",
        "--enable-libdav1d",
        "--enable-ffnvcodec",
        "--enable-nvenc",
    )
    + _FILTERS,
    # -reproducible: Apple's linker then ignores input properties such as times (its manual); the
    # programs' UUIDs are set from their content after the build (set_content_uuid).
    "macos": _COMMON
    + (
        "--cc=clang",
        "--extra-ldflags=-Wl,-reproducible",
        "--enable-pthreads",
        "--enable-zlib",
        "--enable-libx264",
        "--enable-libdav1d",
        "--enable-videotoolbox",
    )
    + _FILTERS,
}
_FILTER_OWNERS = {
    "libzimg": "zimg",
    "libfreetype": "freetype",
    "libfribidi": "fribidi",
    "libharfbuzz": "harfbuzz",
    "libfontconfig": "fontconfig",
    "libass": "libass",
    "lcms2": "lcms2",
    "libvidstab": "vidstab",
    "libvmaf": "libvmaf",
}
EXTERNAL: dict[str, dict[str, str]] = {  # what each --enable names: a pinned source, or the system's own
    "windows": {
        "libx264": "x264",
        "libdav1d": "dav1d",
        "zlib": "zlib",
        "ffnvcodec": "nv-codec-headers",
        "nvenc": "nv-codec-headers",
        "w32threads": "system",
        **_FILTER_OWNERS,
    },
    "macos": {
        "libx264": "x264",
        "libdav1d": "dav1d",
        "zlib": "system",
        "pthreads": "system",
        "videotoolbox": "system",
        **_FILTER_OWNERS,
    },
}

# What the app runs ffmpeg with (sela_mark/video.py, selamark_app/selftest.py), and the decoders of
# the films it reads: the build must have each.
NEEDS: dict[str, tuple[str, ...]] = {
    "encoders": ("libx264", "aac"),
    "decoders": ("libdav1d", "h264", "hevc", "vp9", "prores", "png", "aac"),
    "filters": (
        "bwdif",
        "fps",
        "crop",
        "scale",
        "format",
        "overlay",
        "select",
        "testsrc2",
        "mandelbrot",
        "color",
        "sine",
        "zscale",
        "drawtext",
        "subtitles",
        "ass",
        "delogo",
        "setpts",
    ),
    "muxers": ("mp4", "rawvideo", "null", "matroska"),  # matroska: the saved reference
    "demuxers": ("mov", "matroska", "rawvideo", "lavfi", "image2"),
}
NEEDS_ON = {"windows": {"encoders": ("h264_nvenc",)}, "macos": {"encoders": ("h264_videotoolbox",)}}

# The filters of the earlier prebuilt ffmpeg (0.7.x; their lists are in packaging/ffmpeg-0.7-filters/)
# that these builds leave out, each for a reason a selamark chain does not need: a chain is one
# video chain run on the processor, from code compiled into ffmpeg, with no device or socket.
NOT_CARRIED_WHY = {
    "gpu": "runs on a graphics card through an interface these builds leave out (CUDA, OpenCL, Vulkan, VA-API, "
    "Quick Sync, AMF, Direct3D 11/12, Metal, Core Image); a chain would also need that device set up",
    "capture": "captures the screen: no capture device is built (lavfi is the one input device)",
    "plug-in": "loads plug-in code named in the chain from the disk",
    "socket": "listens on a network socket for commands",
    "audio": "an audio filter: a selamark chain is a video chain",
    "lcevc": "decodes an LCEVC enhancement layer, which only LCEVC-coded films carry",
}
_GPU = re.compile(
    r".+_(cuda|opencl|vulkan|vaapi|qsv|amf|d3d11|d3d12|videotoolbox|vt)$|"
    r"(libplacebo|openclsrc|program_opencl|coreimage|coreimagesrc|hwupload_cuda|vsrc_amf|libvmaf_cuda)$"
)
NOT_CARRIED: dict[str, str] = {
    "ddagrab": "capture",
    "gfxcapture": "capture",
    "frei0r": "plug-in",
    "frei0r_src": "plug-in",
    "lv2": "plug-in",
    "zmq": "socket",
    "azmq": "socket",
    "rubberband": "audio",
    "lcevc": "lcevc",
}


def not_carried(name: str) -> str | None:
    """Why a filter of the earlier builds is not in these, or None if it must be."""
    return "gpu" if _GPU.fullmatch(name) else NOT_CARRIED.get(name)


OLD_FILTERS = HERE / "ffmpeg-0.7-filters"  # `ffmpeg -filters` of the earlier builds, one file per system


def filter_names(text: str) -> dict[str, str]:
    """Each filter `ffmpeg -filters` lists, with its inputs and outputs ("V->V", "A->A", "|->V")."""
    return {m.group(1): m.group(2) for m in re.finditer(r"^ [T.][S.] (\S+)\s+(\S+)", text, re.M)}


def old_filters(system: str) -> dict[str, str]:
    return filter_names((OLD_FILTERS / f"{system}.txt").read_text(encoding="utf-8"))


def missing_filters(system: str, have) -> list[str]:
    """The filters of the earlier build for `system` that a build with `have` lacks, though it must
    carry them."""
    return sorted(n for n in old_filters(system) if n not in have and not not_carried(n))


BINARIES: dict[str, dict[str, str]] = {  # system: {program: SHA-256}, as the pins above build them
    "windows": {
        "ffmpeg.exe": "9009b5a7de827f0f9f290dd07f71286822d920297cc1c4faf3ebd293c4dcbb57",
        "ffprobe.exe": "f3931a1769f186b9c1702e75ff3a299193a77348bb127e54db29e4f147c7cc10",
    },
    "macos": {
        "ffmpeg": "b6679716ed73f3f915aec9136b5fd5322cfef6b5df4eeff55185007f9df1a204",
        "ffprobe": "6a197601946fa6ee72a7e52ad8950c08fe7baa6224f11ab33a3c2f040459d3f3",
    },
}


# -- fetching, each thing checked before it is used ------------------------------------------------

OFFLINE = False  # a build from a release's archives: nothing may come from the network


def _build_root() -> Path:
    return Path(os.environ.get("SELAMARK_FFMPEG_BUILD", "/tmp/selamark-ffmpeg"))  # one fixed folder


def _get(url: str) -> bytes:
    if OFFLINE:
        raise SystemExit(
            f"{url}: a build from a release's archives uses no network; fetch the tools first "
            "(--fetch-tools SYSTEM)"
        )
    req = urllib.request.Request(url, headers={"User-Agent": "selamark-build"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read()


def _download(url: str, sha256: str, dest: Path) -> Path:
    data = _get(url)
    got = hashlib.sha256(data).hexdigest()
    if got != sha256:
        raise SystemExit(f"{url}: its SHA-256 is {got}, not the pinned {sha256}. Nothing was written.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


def _cached(url: str, sha256: str) -> Path:
    """A pinned download, from the tool cache when it is there with its SHA-256, else fetched into it."""
    path = _build_root() / "downloads" / url.rsplit("/", 1)[1]
    if _file_sha256(path) == sha256:
        return path
    return _download(url, sha256, path)


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def tar_sha256(archive: Path) -> str:
    """The SHA-256 of the tar inside a .tar.gz: what a git source is pinned by."""
    h = hashlib.sha256()
    with gzip.open(archive, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_source(s: Source, out: Path) -> Path:
    """One pinned source into out/<s.asset>: a file only with its SHA-256, a git source only at its
    commit (fetched by that commit, checked again, packed with git archive, the tar checked by its
    pinned SHA-256, then compressed)."""
    out.mkdir(parents=True, exist_ok=True)
    dest = out.resolve() / s.asset  # git archive runs in a scratch repository: never a relative path
    if s.sha256:
        return _download(s.url, s.sha256, dest)
    if OFFLINE:
        raise SystemExit(f"{s.asset}: a build from a release's archives fetches no source")
    with tempfile.TemporaryDirectory(prefix="selamark-src-") as tmp:
        repo = Path(tmp)
        _git("init", "-q", cwd=repo)
        _git("fetch", "-q", "--depth", "1", s.url, s.commit, cwd=repo)
        got = _git("rev-parse", "FETCH_HEAD^{commit}", cwd=repo)
        if got != s.commit:
            raise SystemExit(
                f"{s.url}: fetched {got}, not the pinned commit {s.commit}. Nothing was written."
            )
        prefix = re.sub(r"\.tar\.gz$", "", s.asset) + "/"
        tar = repo / "source.tar"
        # Each file as committed: core.autocrlf, or core.eol on Windows (CRLF for text=auto files), would
        # rewrite line endings on the way out.
        _git(
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.eol=lf",
            "-c",
            "tar.umask=0022",
            "archive",
            "--format=tar",
            f"--prefix={prefix}",
            "-o",
            str(tar),
            s.commit,
            "--",
            *s.paths,
            cwd=repo,
        )
        got = _file_sha256(tar)
        print(f"{s.asset}: tar SHA-256 {got}", flush=True)
        if s.tar_sha256 and got != s.tar_sha256:
            raise SystemExit(
                f"{s.asset}: git archive of {s.commit} made a tar with SHA-256 {got}, not the pinned "
                f"{s.tar_sha256}. Nothing was written."
            )
        with (
            open(tar, "rb") as src,
            open(dest, "wb") as raw,
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz,
        ):
            shutil.copyfileobj(src, gz)
    return dest


def archive_problem(s: Source, folder: Path) -> str | None:
    """What is wrong with the archive of `s` in `folder`, or None: it must be there, and be the pinned
    file (a tarball by its SHA-256, a git source by the SHA-256 of its tar)."""
    path = folder / s.asset
    if not path.is_file():
        return f"{s.asset}: not in {folder}"
    if s.sha256:
        got = _file_sha256(path)
        return None if got == s.sha256 else f"{s.asset}: its SHA-256 is {got}, not the pinned {s.sha256}"
    if not s.tar_sha256:
        return f"{s.asset}: this script pins no SHA-256 to check it by"
    try:
        got = tar_sha256(path)
    except (OSError, EOFError, zlib.error) as e:
        return f"{s.asset}: not a gzip archive ({e})"
    return (
        None
        if got == s.tar_sha256
        else f"{s.asset}: the SHA-256 of its tar is {got}, not the pinned {s.tar_sha256}"
    )


def check_archives(system: str, folder: Path) -> list[Path]:
    """The archives the `system` build is made from, in `folder` (a release's files), every one
    checked before any is used: a missing or different archive stops the build."""
    problems = [p for key in BUILT[system] if (p := archive_problem(SOURCES[key], folder))]
    if problems:
        raise SystemExit("Not built from these archives:\n  " + "\n  ".join(problems))
    return [folder / SOURCES[key].asset for key in BUILT[system]]


def assets() -> list[str]:
    """The source archives each release attaches, in order."""
    return [s.asset for s in SOURCES.values()] + [BUILD_SCRIPT]


def fetch_sources(out: Path) -> list[Path]:
    """Every source of both builds, and this script, for a release."""
    got = [fetch_source(s, out) for s in SOURCES.values()]
    script = out.resolve() / BUILD_SCRIPT
    shutil.copyfile(Path(__file__), script)
    return [*got, script]


# The notices of the libraries compiled into the programs, each from its own source: inside the app as
# licenses/ffmpeg-libraries.txt (FFmpeg and x264 are under the GPL, whose text is licenses/GPL-3.0.txt).
# The source job of every release makes it again from the archives and compares.
LICENCE_FILES: dict[str, tuple[str, ...]] = {
    "dav1d": ("COPYING",),
    "zlib": ("LICENSE",),
    "nv-codec-headers": (
        "include/ffnvcodec/nvEncodeAPI.h",
        "include/ffnvcodec/dynlink_loader.h",
    ),  # the top comment
    "mingw-w64": (
        "COPYING",
        "COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt",
        "mingw-w64-libraries/winpthreads/COPYING",
    ),
    "llvm-runtime": (
        "LICENSE.TXT",
        "compiler-rt/LICENSE.TXT",
        "libunwind/LICENSE.TXT",
        "libcxx/LICENSE.TXT",
        "libcxxabi/LICENSE.TXT",
    ),
    "zimg": ("COPYING",),
    "expat": ("expat/COPYING",),
    "freetype": ("LICENSE.TXT", "docs/FTL.TXT"),
    "fribidi": ("COPYING",),
    "harfbuzz": ("COPYING",),
    "fontconfig": ("COPYING",),
    "libass": ("COPYING",),
    "lcms2": ("LICENSE",),
    "vidstab": ("LICENSE",),
    "libvmaf": ("LICENSE",),
}
LIBRARY_NOTICES = HERE / "licenses" / "ffmpeg-libraries.txt"


def licence_texts(archives: Path) -> str:
    """licenses/ffmpeg-libraries.txt, from the source archives in `archives` (--sources)."""
    import tarfile

    rule = "=" * 76
    parts = [
        "The licences of the libraries compiled into the ffmpeg and ffprobe programs inside selamark, each "
        "taken\nfrom the source its release attaches (THIRD-PARTY-NOTICES.md). FFmpeg, x264 and vid.stab "
        "are under the GNU GPL;\nits text is licenses/GPL-3.0.txt.\n"
    ]
    for key, files in LICENCE_FILES.items():
        src = SOURCES[key]
        with tarfile.open(archives / src.asset) as t:
            members = {m.name.split("/", 1)[-1]: m for m in t.getmembers() if m.isfile()}
            for f in files:
                text = t.extractfile(members[f]).read().decode("utf-8").replace("\r\n", "\n")
                if f.endswith(".h"):
                    text = text[: text.index("*/") + 2]
                parts.append(
                    f"{rule}\n{src.what}\n{src.url}, {src.commit or src.sha256}: {f}\n{rule}\n\n"
                    f"{text.strip()}\n"
                )
    return "\n".join(parts)


# -- what a build links, from the linker's own account ---------------------------------------------


def _linked_files(text: str) -> list[str]:
    """The files a link put into a program, from the linker's own account. lld's --verbose log
    (Windows): each object on the link line it read, by the path it was given, and for each archive
    member it loaded, that archive, by its path on the link line (the log names it by file name
    only; a name read from two paths, or never read, stays a bare name, which no folder claims).
    ld64's map (macOS): every object file, archive members by their archive's path."""
    files = []
    if "# Object files:" in text:  # ld64: "[  3] /path/libx264.a[3](encoder.o)"
        section = text.split("# Object files:", 1)[1].split("\n# ", 1)[0]
        for m in re.finditer(r"^\[\s*\d+\]\s+(.+?)\s*$", section, re.M):
            if m.group(1) != "linker synthesized":
                files.append(re.sub(r"(\[\d+\])?\([^()]*\)$", "", m.group(1)))
        return list(dict.fromkeys(files))
    archives: dict[str, set[str]] = {}
    for read in re.findall(r"^[\w.-]+: Reading (.+?)\s*$", text, re.M):
        if read.endswith(")"):  # a member, named again in its "Loaded" line
            continue
        if read.endswith((".a", ".lib")):
            archives.setdefault(read.replace("\\", "/").rsplit("/", 1)[-1], set()).add(read)
        else:
            files.append(read if "/" in read or "\\" in read else "./" + read)  # an object on the link line
    for name in re.findall(r"^[\w.-]+: Loaded (.+?)\([^()]*\) for ", text, re.M):
        paths = archives.get(name, set())
        files.append(next(iter(paths)) if len(paths) == 1 else name)
    return list(dict.fromkeys(files))


def _under(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def link_owners(text: str, system: str, dirs: dict) -> dict[str, str | None]:
    """Each file a link put into a program, and the pinned source it comes from: "system" for the
    system's own, None for neither. dirs: the FFmpeg source folder ("ffmpeg"), the prefix the
    libraries were installed in ("prefix"), the Windows toolchain ("toolchain"), the system's
    folders ("system")."""
    owners: dict[str, str | None] = {}
    for f in _linked_files(text):
        if "/" not in f and "\\" not in f:  # an archive the log could not place
            owners[f] = None
            continue
        p = Path(f) if Path(f).is_absolute() or f.startswith("/") else dirs["ffmpeg"] / f
        name = p.name
        owner = None
        if _under(p, dirs["ffmpeg"]):
            owner = "ffmpeg"
        elif _under(p, dirs["prefix"]):
            owner = LIBRARY_OWNER.get(name)
        elif system == "windows" and _under(p, dirs["toolchain"]):
            if "clang_rt." in name or name.startswith(("libunwind.", "libc++.", "libc++abi.")):
                owner = "llvm-runtime"
            elif _under(p, dirs["toolchain"] / "x86_64-w64-mingw32" / "lib") and not name.startswith(
                ("libc++", "libomp", "libgomp", "libiomp")
            ):  # OpenMP: not attached
                owner = "mingw-w64"
        elif system == "macos" and any(_under(p, d) for d in dirs["system"]):
            owner = "system"
        owners[f] = owner
    return owners


def unpinned(owners: dict[str, str | None], system: str) -> list[str]:
    return [
        f"{f} (from {o})" if o else f
        for f, o in owners.items()
        if not (o == "system" and system == "macos") and o not in LINKED[system]
    ]


def check_links(logs: dict[str, str], system: str, dirs: dict) -> dict[str, int]:
    """Stop unless every file the linker put into each program comes from a source pinned for this
    build; return how many files each source gave."""
    count: dict[str, int] = {}
    for program, text in logs.items():
        owners = link_owners(text, system, dirs)
        if not owners:
            raise SystemExit(f"{program}: its link log names no file; cannot tell what was linked")
        bad = unpinned(owners, system)
        if bad:
            raise SystemExit(f"{program} links files from no pinned source: " + ", ".join(bad))
        for o in owners.values():
            count[o] = count.get(o, 0) + 1
    return count


# -- what the programs load ------------------------------------------------------------------------

WINDOWS_DLLS = {
    "kernel32.dll",
    "user32.dll",
    "advapi32.dll",
    "bcrypt.dll",
    "ole32.dll",
    "oleaut32.dll",
    "shell32.dll",
    "shlwapi.dll",
    "gdi32.dll",
    "ws2_32.dll",
    "secur32.dll",
    "crypt32.dll",
    "ntdll.dll",
    "psapi.dll",
    "ucrtbase.dll",
}


def foreign_libraries(deps: list[str], system: str) -> list[str]:
    """The libraries a program loads that are not the system's own."""
    if system == "windows":
        return [d for d in deps if not (d.lower() in WINDOWS_DLLS or d.lower().startswith("api-ms-win-"))]
    return [d for d in deps if not d.startswith(("/usr/lib/", "/System/Library/"))]


def pe_imports(data: bytes) -> list[str]:
    """The DLLs a Windows program imports, delay-loaded ones too."""
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        raise ValueError("not a PE file")
    (nsec,) = struct.unpack_from("<H", data, pe + 6)
    (opt_size,) = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    dirs = opt + (112 if struct.unpack_from("<H", data, opt)[0] == 0x20B else 96)
    sections = [struct.unpack_from("<IIII", data, opt + opt_size + 40 * i + 8) for i in range(nsec)]

    def at(rva: int) -> int:
        for vsize, va, rawsize, raw in sections:
            if va <= rva < va + max(vsize, rawsize):
                return raw + rva - va
        raise ValueError(f"RVA {rva:#x} is in no section")

    def name(rva: int) -> str:
        o = at(rva)
        return data[o : data.index(b"\0", o)].decode("ascii")

    names = []
    for index, size, field in ((1, 20, 12), (13, 32, 4)):  # the import table, the delay-load table
        rva, _ = struct.unpack_from("<II", data, dirs + 8 * index)
        if not rva:
            continue
        o = at(rva)
        while any(data[o : o + size]):
            names.append(name(struct.unpack_from("<I", data, o + field)[0]))
            o += size
    return names


def macho_libraries(data: bytes) -> tuple[list[str], str | None]:
    """The libraries a Mac program loads, and the oldest macOS it runs on."""
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IiiIIIII", data, 0)
    if magic != 0xFEEDFACF:
        raise ValueError("not a 64-bit Mach-O file")
    off, libs, minos = 32, [], None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd in (0xC, 0x20, 0x80000018, 0x8000001F, 0x80000023):  # LC_LOAD_DYLIB and its kinds
            at = off + struct.unpack_from("<I", data, off + 8)[0]
            libs.append(data[at : off + size].split(b"\0", 1)[0].decode())
        elif cmd == 0x32:  # LC_BUILD_VERSION
            v = struct.unpack_from("<I", data, off + 12)[0]
            minos = f"{v >> 16}.{(v >> 8) & 0xFF}" + (f".{v & 0xFF}" if v & 0xFF else "")
        off += size
    return libs, minos


def macho_parts(data: bytes) -> dict[str, str]:
    """The SHA-256 of each segment and each section of a 64-bit Mach-O program, its code signature
    left out: the signature's bytes, its size in LC_CODE_SIGNATURE and the size of __LINKEDIT that
    holds it (a signature names the file and the machine that signed it, so two builds of the same
    code can differ there and nowhere else)."""
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IiiIIIII", data, 0)
    if magic != 0xFEEDFACF:
        raise ValueError("not a 64-bit Mach-O file")
    masked, segments, sig, off = bytearray(data), [], None, 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            name = data[off + 8 : off + 24].rstrip(b"\0").decode()
            fileoff, filesize = struct.unpack_from("<QQ", data, off + 40)
            sections = []
            for i in range(struct.unpack_from("<I", data, off + 64)[0]):
                s = off + 72 + 80 * i
                sect = data[s : s + 16].rstrip(b"\0").decode()
                ssize, soff = (
                    struct.unpack_from("<Q", data, s + 40)[0],
                    struct.unpack_from("<I", data, s + 48)[0],
                )
                sections.append((sect, soff, ssize))
            segments.append((name, fileoff, filesize, sections, off))
        elif cmd == 0x1D:  # LC_CODE_SIGNATURE
            sig = struct.unpack_from("<II", data, off + 8)
            struct.pack_into("<I", masked, off + 12, 0)
        off += size
    ends = {}
    for name, fileoff, filesize, sections, at in segments:
        ends[name] = fileoff + filesize
        if name == "__LINKEDIT" and sig is not None:  # masked before any part is hashed:
            struct.pack_into("<Q", masked, at + 32, 0)  # its vmsize (the load commands
            struct.pack_into("<Q", masked, at + 48, 0)  # are in __TEXT), its filesize
            ends[name] = sig[0]
    parts = {}
    for name, fileoff, filesize, sections, at in segments:
        parts[name] = hashlib.sha256(bytes(masked[fileoff : ends[name]])).hexdigest()
    for name, fileoff, filesize, sections, at in segments:
        for sect, soff, ssize in sections:
            if soff:  # zero-fill sections have no bytes
                parts[f"{name},{sect}"] = hashlib.sha256(bytes(masked[soff : soff + ssize])).hexdigest()
    return parts


def set_content_uuid(data: bytes) -> bytes:
    """The program with its LC_UUID set from its own content: the SHA-256 of its segments and
    sections (macho_parts, with the UUID zeroed and the code signature left out), as a name-based
    UUID. Xcode 16.4's linker gave ffprobe a different UUID in builds of the same code (3 UUIDs in
    4 builds, every other byte but the signature the same), so the build sets it this way and
    signs the program again; the same code then makes the same program."""
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IiiIIIII", data, 0)
    if magic != 0xFEEDFACF:
        raise ValueError("not a 64-bit Mach-O file")
    off, at = 32, None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == 0x1B:  # LC_UUID
            at = off + 8
        off += size
    if at is None:
        raise ValueError("no LC_UUID load command")
    zeroed = data[:at] + bytes(16) + data[at + 16 :]
    parts = macho_parts(zeroed)
    digest = bytearray(
        hashlib.sha256("\n".join(f"{k} {v}" for k, v in sorted(parts.items())).encode()).digest()[:16]
    )
    digest[6] = (digest[6] & 0x0F) | 0x50  # version 5 layout
    digest[8] = (digest[8] & 0x3F) | 0x80  # the RFC variant
    return data[:at] + bytes(digest) + data[at + 16 :]


def compare_macho(a: bytes, b: bytes) -> list[str]:
    """The segments and sections in which two Mach-O programs differ, the code signature left out."""
    pa, pb = macho_parts(a), macho_parts(b)
    return sorted(k for k in pa.keys() | pb.keys() if pa.get(k) != pb.get(k))


def missing_components(system: str, d: Path) -> list[str]:
    """What the app runs ffmpeg with that the build in `d` lacks."""
    ffmpeg = str(d / f"ffmpeg{EXE[system]}")
    missing = []
    for kind, names in NEEDS.items():
        out = subprocess.run(
            [ffmpeg, "-hide_banner", f"-{kind}"], capture_output=True, text=True, check=True
        ).stdout
        line = r"^ [D ][E ][d ] (\S+)" if kind.endswith("muxers") else r"^ \S+ (\S+)"  # flags, then the name
        have = {m.group(1) for m in re.finditer(line, out, re.M)}
        have |= {n for h in have for n in h.split(",")}
        missing += [f"{kind[:-1]} {n}" for n in names + NEEDS_ON[system].get(kind, ()) if n not in have]
    return missing


def release_needs(system: str, d: Path) -> list[str]:
    """The release gate on the programs a job packages: what the app runs ffmpeg with (NEEDS) and
    every filter of the earlier build a chain may name (missing_filters)."""
    out = subprocess.run(
        [str(d / f"ffmpeg{EXE[system]}"), "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return missing_components(system, d) + [f"filter {n}" for n in missing_filters(system, filter_names(out))]


# -- the build -------------------------------------------------------------------------------------


def this_system() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "macos"
    raise SystemExit(
        f"no bundled ffmpeg for {sys.platform} {platform.machine()}: use --ensure windows on Linux"
    )


def target_dir(system: str | None = None) -> Path:
    return HERE / "ffmpeg" / (system or this_system())


def can_build(system: str) -> bool:
    if system == "windows":
        return sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _file_sha256(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def wrong(system: str, out: Path) -> list[str]:
    """The pinned programs in `out` that are missing or not the pinned build."""
    return [name for name, sha in BINARIES[system].items() if _file_sha256(out / name) != sha]


def check(system: str, out: Path) -> Path:
    bad = wrong(system, out)
    if bad:
        got = ", ".join(f"{n} {_file_sha256(out / n) or 'missing'}" for n in BINARIES[system])
        raise SystemExit(
            f"{out} is not the pinned {system} build ({got}). A build from the pinned sources makes "
            "the same bytes; if the pins changed, pin the new programs in BINARIES once they are tested."
        )
    return out


def ensure(system: str | None = None, out: Path | None = None) -> Path:
    """The pinned ffmpeg and ffprobe in `out`: kept if both are the pinned ones, else built again
    and checked; a build that is still not the pinned one stops."""
    system = system or this_system()
    out = out or target_dir(system)
    if not wrong(system, out):
        return out
    if not can_build(system):
        raise SystemExit(
            f"{out} does not hold the pinned {system} ffmpeg ({', '.join(wrong(system, out))}), and it "
            f"is built on {BUILDS_ON[system]}. Build it there (python3 packaging/fetch_ffmpeg.py --ensure "
            f"{system}), or take the ffmpeg-{system} artifact of a CI run: gh run download <run id> -n "
            f"ffmpeg-{system} -D {out}"
        )
    return build(system, out)


def _run(cmd: list[str], cwd: Path, env: dict[str, str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def _unpack(archive: Path, into: Path) -> Path:
    into.mkdir(parents=True)
    subprocess.run(["tar", "-xf", str(archive), "-C", str(into), "--strip-components=1"], check=True)
    return into


def _environment(system: str, work: Path) -> dict[str, str]:
    """The environment every step runs in: the pinned tools first on PATH, pkg-config sees only
    this build's own libraries, no dates, one locale."""
    prefix = work / "prefix"
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR", "USER")}
    path = [work / "venv" / "bin", work / "tools" / "bin"]
    if system == "windows":
        path.append(work / "llvm-mingw" / "bin")
    env.update(
        PATH=os.pathsep.join([*map(str, path), env.get("PATH", "/usr/bin:/bin")]),
        LC_ALL="C",
        TZ="UTC",
        SOURCE_DATE_EPOCH="0",
        ZERO_AR_DATE="1",
        PKG_CONFIG_LIBDIR=str(prefix / "lib" / "pkgconfig"),
        PKG_CONFIG_PATH=str(prefix / "lib" / "pkgconfig"),
    )
    if system == "macos":
        if not Path(XCODE).is_dir():
            raise SystemExit(f"the macOS build is made with {XCODE} (Xcode 16.4), not found here")
        env.update(
            DEVELOPER_DIR=f"{XCODE}/Contents/Developer",
            MACOSX_DEPLOYMENT_TARGET=MACOS_MIN,
            CC="clang",
            CXX="clang++",
        )
    return env


# libvmaf's build compiles its models in with `xxd -i`; this is that part of xxd, so the build
# needs no xxd of the machine's own.
XXD = r'''#!{python}
"""xxd [-i] [-n NAME] [INPUT [OUTPUT]]: the bytes of INPUT as a C array (-i); without -i it only
reads its input, so a check of which options it takes passes."""
import re
import sys
args, include, name, files = sys.argv[1:], False, None, []
while args:
    a = args.pop(0)
    if a == "-i":
        include = True
    elif a == "-n":
        name = args.pop(0)
    else:
        files.append(a)
data = open(files[0], "rb").read() if files else sys.stdin.buffer.read()
if not include:
    sys.exit(0)
name = re.sub(r"[^0-9A-Za-z]", "_", name or files[0])     # a C name, given (-n) or made from the file's
name = "__" + name if name[:1].isdigit() else name
rows = [", ".join(f"0x{{b:02x}}" for b in data[i:i + 12]) for i in range(0, len(data), 12)]
out = open(files[1], "w", newline="\n") if len(files) > 1 else sys.stdout
out.write(f"unsigned char {{name}}[] = {{{{\n  " + ",\n  ".join(rows) + "\n}};\n")
out.write(f"unsigned int {{name}}_len = {{len(data)}};\n")
out.close()
'''


def fetch_tools(system: str) -> list[Path]:
    """Download the pinned tools a build of `system` uses into the tool cache, each checked by its
    SHA-256 (the Python wheels by pip's --require-hashes). A build from a release's archives then
    takes them from there, with no network."""
    got = [_cached(*TOOLS[key]) for key in TOOLS_ON[system]]
    cache = _build_root() / "downloads"
    (cache / "wheels.txt").write_text(WHEELS, encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "-q",
            "--no-deps",
            "--require-hashes",
            "--only-binary=:all:",
            "-r",
            str(cache / "wheels.txt"),
            "-d",
            str(cache / "wheels"),
        ],
        check=True,
    )
    return got + sorted((cache / "wheels").iterdir())


def _venv(work: Path, env: dict[str, str]) -> None:
    """meson, ninja and cmake, from the pinned wheels in the tool cache only."""
    cache = _build_root() / "downloads"
    subprocess.run([sys.executable, "-m", "venv", str(work / "venv")], check=True)
    (work / "wheels.txt").write_text(WHEELS, encoding="utf-8")
    _run(
        [
            str(work / "venv" / "bin" / "python"),
            "-m",
            "pip",
            "install",
            "-q",
            "--no-deps",
            "--require-hashes",
            "--only-binary=:all:",
            "--no-index",
            "--find-links",
            str(cache / "wheels"),
            "-r",
            str(work / "wheels.txt"),
        ],
        work,
        env,
    )


def _tools(system: str, work: Path, env: dict[str, str]) -> None:
    """meson, ninja and cmake from pinned wheels; gperf, m4, autoconf, automake and libtool built from
    their pinned GNU releases; for Windows, llvm-mingw and nasm: from the tool cache, fetched into it
    first unless the build may not use the network."""
    if not OFFLINE:
        fetch_tools(system)
    _venv(work, env)
    bin_dir = work / "tools" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "xxd").write_text(XXD.format(python=sys.executable), encoding="utf-8")
    (bin_dir / "xxd").chmod(0o755)
    for key in TOOLS_ON[system]:
        archive = _cached(*TOOLS[key])  # offline: only from the cache
        if key == "llvm-mingw":
            _unpack(archive, work / "llvm-mingw")
        elif key == "nasm":
            nasm = _unpack(archive, work / "nasm")
            _run(["./configure"], nasm, env)
            _run(["make", f"-j{os.cpu_count() or 2}", "nasm"], nasm, env)
            shutil.copy2(nasm / "nasm", bin_dir / "nasm")
        else:  # GNU tools, installed beside the others (libtool as glibtool)
            tool = _unpack(archive, work / key)
            _run(
                [
                    "./configure",
                    f"--prefix={work / 'tools'}",
                    *(["--program-prefix=g"] if key == "libtool" else []),
                ],
                tool,
                env,
            )
            _run(["make", f"-j{os.cpu_count() or 2}", "install"], tool, env)


def _make(cwd: Path, env: dict[str, str], *targets: str) -> None:
    _run(["make", f"-j{os.cpu_count() or 2}", *targets], cwd, env)


CROSS_INI = """\
[binaries]
c = 'x86_64-w64-mingw32-clang'
cpp = 'x86_64-w64-mingw32-clang++'
ar = 'x86_64-w64-mingw32-ar'
strip = 'x86_64-w64-mingw32-strip'
windres = 'x86_64-w64-mingw32-windres'
nasm = 'nasm'
pkg-config = 'pkg-config'

[properties]
pkg_config_libdir = ['{pkgconfig}']

[host_machine]
system = 'windows'
cpu_family = 'x86_64'
cpu = 'x86_64'
endian = 'little'
"""


def _meson(
    src: Path, work: Path, env: dict[str, str], system: str, *options: str, stage: bool = False
) -> None:
    """Build and install a Meson library into the prefix. With `stage`, it is installed into a
    staging folder first and only what it puts under the prefix is kept: the files it would
    place outside it (configuration under /etc, say) are never written."""
    prefix = work / "prefix"
    cross = ["--cross-file", str(work / "cross.ini")] if system == "windows" else []
    _run(
        [
            "meson",
            "setup",
            "build",
            f"--prefix={prefix}",
            "--libdir=lib",
            "--buildtype=release",
            "--default-library=static",
            "--wrap-mode=nodownload",
            f"-Dpkg_config_path={prefix / 'lib' / 'pkgconfig'}",
            *cross,
            *options,
        ],
        src,
        env,
    )
    if not stage:
        _run(["ninja", "-C", "build", "install"], src, env)
        return
    staged = src / "staged"
    _run(["ninja", "-C", "build"], src, env)
    _run(["meson", "install", "-C", "build", "--no-rebuild", f"--destdir={staged}"], src, env)
    shutil.copytree(staged / prefix.relative_to(prefix.anchor), prefix, dirs_exist_ok=True)


def _cmake(src: Path, work: Path, env: dict[str, str], system: str, *options: str) -> None:
    prefix = work / "prefix"
    if system == "windows":
        cross = [
            "-DCMAKE_SYSTEM_NAME=Windows",
            "-DCMAKE_SYSTEM_PROCESSOR=x86_64",
            "-DCMAKE_C_COMPILER=x86_64-w64-mingw32-clang",
            "-DCMAKE_CXX_COMPILER=x86_64-w64-mingw32-clang++",
            "-DCMAKE_RC_COMPILER=x86_64-w64-mingw32-windres",
            f"-DCMAKE_FIND_ROOT_PATH={prefix}",
            "-DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER",
            "-DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY",
            "-DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY",
            "-DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=ONLY",
        ]
    else:
        cross = [f"-DCMAKE_OSX_DEPLOYMENT_TARGET={MACOS_MIN}"]
    _run(
        [
            "cmake",
            "-S",
            ".",
            "-B",
            "build",
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_INSTALL_PREFIX={prefix}",
            "-DCMAKE_INSTALL_LIBDIR=lib",
            "-DBUILD_SHARED_LIBS=OFF",
            *cross,
            *options,
        ],
        src,
        env,
    )
    _run(["cmake", "--build", "build"], src, env)
    _run(["cmake", "--install", "build"], src, env)


# The one change the builds make to a pinned source, here so the attached script carries it: libvmaf's
# svm.cpp defines its own global swap template, which libc++ 23 (llvm-mingw 20261202) also finds by
# argument-dependent lookup inside std::vector, so the call is ambiguous and the file does not
# compile. The file then uses std::swap, which does the same.
SVM_SWAP = (
    "template <class T> static inline void swap(T& x, T& y) { T t=x; x=y; y=t; }\n",
    "using std::swap;   // selamark's build: libc++ 23 found this file's own swap as well\n",
)


def _patch(path: Path, old: str, new: str) -> None:
    """Replace `old`, which must be in `path` exactly once, with `new`."""
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"{path}: the text this build changes is not there once; is it the pinned source?")
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def _private_libs(pc: Path, libs: str) -> None:
    """Add the C++ runtime to a static C++ library's pkg-config file: a C program linking it
    (FFmpeg) needs it too."""
    text = pc.read_text(encoding="utf-8")
    if re.search(r"^Libs\.private:", text, re.M):
        text = re.sub(r"^(Libs\.private:.*)$", lambda m: f"{m.group(1)} {libs}", text, count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\nLibs.private: {libs}\n"
    pc.write_text(text, encoding="utf-8", newline="\n")


def _build_library(key: str, system: str, src: Path, work: Path, env: dict[str, str]) -> None:
    win = system == "windows"
    prefix = work / "prefix"
    cc, cxx = ("x86_64-w64-mingw32-clang", "x86_64-w64-mingw32-clang++") if win else ("clang", "clang++")
    stl = "-lc++ -lunwind" if win else "-lc++"  # the C++ runtime: llvm-mingw's libc++, or the system's
    off = "disabled"
    if key == "zlib":
        _run(
            ["./configure", "--static", f"--prefix={prefix}"],
            src,
            {
                **env,
                "CHOST": "x86_64-w64-mingw32",
                "CC": "x86_64-w64-mingw32-clang",
                "AR": "x86_64-w64-mingw32-ar",
                "RANLIB": "x86_64-w64-mingw32-ranlib",
            },
        )
        _make(src, env, "install")
    elif key == "nv-codec-headers":
        _run(["make", f"PREFIX={prefix}", "install"], src, env)
    elif key == "x264":
        cross = ["--host=x86_64-w64-mingw32", "--cross-prefix=x86_64-w64-mingw32-"] if win else []
        _run(
            [
                "./configure",
                f"--prefix={prefix}",
                "--enable-static",
                "--enable-pic",
                "--disable-cli",
                "--disable-opencl",
                "--disable-lavf",
                "--disable-swscale",
                "--disable-ffms",
                "--disable-gpac",
                "--disable-lsmash",
                *cross,
            ],
            src,
            {**env, "CC": cc},
        )
        _make(src, env)
        _run(["make", "install-lib-static"], src, env)
    elif key == "dav1d":
        _meson(
            src, work, env, system, "-Denable_tools=false", "-Denable_tests=false", "-Denable_examples=false"
        )
    elif key == "zimg":
        _run(
            ["autoreconf", "--install", "--force"], src, {**env, "LIBTOOLIZE": "glibtoolize"}
        )  # zimg's autogen.sh
        host = ["--host=x86_64-w64-mingw32"] if win else []
        _run(
            ["./configure", f"--prefix={prefix}", "--enable-static", "--disable-shared", "--with-pic", *host],
            src,
            {**env, "CC": cc, "CXX": cxx, "STL_LIBS": stl, "CXXFLAGS": "-include exception"},
        )  # its exception_ptr came in by way of other headers
        _make(src, env, "install")
    elif key == "expat":
        _cmake(
            src / "expat",
            work,
            env,
            system,
            "-DEXPAT_BUILD_TOOLS=OFF",
            "-DEXPAT_BUILD_EXAMPLES=OFF",
            "-DEXPAT_BUILD_TESTS=OFF",
            "-DEXPAT_BUILD_DOCS=OFF",
            "-DEXPAT_SHARED_LIBS=OFF",
            "-DEXPAT_BUILD_FUZZERS=OFF",
            "-DEXPAT_BUILD_PKGCONFIG=ON",
        )
    elif key == "freetype":
        _meson(
            src,
            work,
            env,
            system,
            f"-Dbrotli={off}",
            f"-Dbzip2={off}",
            "-Dharfbuzz=disabled",
            f"-Dpng={off}",
            "-Dzlib=internal",
            f"-Dhvf={off}",
            f"-Dtests={off}",
        )
    elif key == "fribidi":
        _meson(src, work, env, system, "-Ddocs=false", "-Dbin=false", "-Dtests=false")
    elif key == "harfbuzz":
        _meson(
            src,
            work,
            env,
            system,
            "-Dfreetype=enabled",
            *(
                f"-D{o}={off}"
                for o in (
                    "glib",
                    "gobject",
                    "cairo",
                    "chafa",
                    "png",
                    "zlib",
                    "icu",
                    "graphite",
                    "graphite2",
                    "fontations",
                    "gdi",
                    "directwrite",
                    "coretext",
                    "harfrust",
                    "kbts",
                    "wasm",
                    "raster",
                    "vector",
                    "gpu",
                    "gpu_demo",
                    "subset",
                    "tests",
                    "introspection",
                    "docs",
                    "utilities",
                    "benchmark",
                )
            ),
        )
    elif key == "fontconfig":
        # On macOS its configuration and system cache are where only an administrator can write
        # (none is there, so the built-in defaults hold); on Windows Fontconfig reads them beside
        # the program and in the user's own local folder.
        where = (
            []
            if win
            else [
                "-Dbaseconfig-dir=/etc/fonts",
                "-Dconfig-dir=/etc/fonts/conf.d",
                "-Dtemplate-dir=/usr/share/fontconfig/conf.avail",
                "-Dxml-dir=/usr/share/xml/fontconfig",
                "-Dcache-dir=/var/cache/fontconfig",
            ]
        )
        _meson(
            src,
            work,
            env,
            system,
            f"-Ddoc={off}",
            f"-Dnls={off}",
            f"-Dtests={off}",
            f"-Dtools={off}",
            f"-Dcache-build={off}",
            f"-Diconv={off}",
            "-Dxml-backend=expat",
            f"-Dfontations={off}",
            *where,
            stage=not win,
        )
    elif key == "libass":
        _meson(
            src,
            work,
            env,
            system,
            f"-Dfontconfig={off}",
            f"-Ddirectwrite={'enabled' if win else off}",
            f"-Dcoretext={off if win else 'enabled'}",
            "-Dasm=enabled",
            f"-Dlibunibreak={off}",
            f"-Dtest={off}",
            f"-Dcompare={off}",
            f"-Dprofile={off}",
            f"-Dfuzz={off}",
            f"-Dcheckasm={off}",
        )
    elif key == "lcms2":
        _meson(
            src,
            work,
            env,
            system,
            f"-Dtests={off}",
            f"-Djpeg={off}",
            f"-Dtiff={off}",
            "-Dutils=false",
            "-Dfastfloat=false",
            "-Dthreaded=false",
        )
    elif key == "vidstab":
        _cmake(src, work, env, system, "-DUSE_OMP=OFF")
    elif key == "libvmaf":
        _patch(src / "libvmaf" / "src" / "svm.cpp", *SVM_SWAP)
        _meson(
            src / "libvmaf",
            work,
            env,
            system,
            "-Denable_tests=false",
            "-Denable_docs=false",
            "-Denable_tools=false",
            "-Dbuilt_in_models=true",
            "-Denable_float=false",
            "-Denable_cuda=false",
            "-Denable_nvtx=false",
        )
        _private_libs(prefix / "lib" / "pkgconfig" / "libvmaf.pc", stl)
    else:
        raise SystemExit(f"no build step for {key}")


def _link_logs(system: str, src: Path, env: dict[str, str]) -> dict[str, str]:
    """Link each program again, to a scratch file, with the linker giving its own account of every
    file that went in: lld's --verbose log on Windows, ld64's map on macOS."""
    logs = {}
    for g in (f"ffmpeg_g{EXE[system]}", f"ffprobe_g{EXE[system]}"):
        (src / g).unlink()
        flag = "-Wl,--verbose" if system == "windows" else "-Wl,-map,$@.map"
        cmd = ["make", g, f"LD_O=-o $@.relinked {flag}"]
        print("+", " ".join(cmd), flush=True)
        run = subprocess.run(cmd, cwd=src, env=env, capture_output=True, text=True, errors="replace")
        if run.returncode:
            print(run.stdout[-4000:], run.stderr[-4000:])
            raise SystemExit(f"linking {g} again failed")
        logs[g] = (
            run.stdout + run.stderr
            if system == "windows"
            else (src / f"{g}.map").read_text(encoding="utf-8", errors="replace")
        )
    return logs


def build(system: str, out: Path, archives: Path | None = None) -> Path:
    """Build ffmpeg and ffprobe for `system` from the pinned sources into `out`, check what they
    link and load, and check they are the pinned build. With `archives` (a folder of a release's
    files), from those archives alone: each checked by its pinned SHA-256 before anything is built,
    the tools from the tool cache (--fetch-tools), and no network at all."""
    global OFFLINE
    if not can_build(system):
        raise SystemExit(f"the {system} build is made on {BUILDS_ON[system]}")
    if archives is not None:
        OFFLINE = True
        archives = Path(archives).resolve()
        check_archives(system, archives)
        print(f"building from the archives in {archives}, every one the pinned file; no network", flush=True)
    work = _build_root() / system
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    prefix = work / "prefix"
    env = _environment(system, work)
    _tools(system, work, env)
    (work / "cross.ini").write_text(
        CROSS_INI.format(pkgconfig=prefix / "lib" / "pkgconfig"), encoding="utf-8"
    )
    for key in BUILT[system]:
        s = SOURCES[key]
        archive = archives / s.asset if archives is not None else fetch_source(s, work / "archives")
        src = _unpack(archive, work / key)
        if key != "ffmpeg":
            _build_library(key, system, src, work, env)
    src = work / "ffmpeg"
    try:
        _run(["./configure", *CONFIGURE[system]], src, env)
    except subprocess.CalledProcessError:
        log = src / "ffbuild" / "config.log"
        if log.is_file():
            print(log.read_text(encoding="utf-8", errors="replace")[-6000:])
        raise
    _make(src, env)
    exe = EXE[system]
    out.mkdir(parents=True, exist_ok=True)
    for tool in ("ffmpeg", "ffprobe"):
        shutil.copyfile(src / f"{tool}{exe}", out / f"{tool}{exe}")
        (out / f"{tool}{exe}").chmod(0o755)
        if system == "macos":  # its UUID from its own content, then signed again (ad hoc, as the linker did)
            path = out / tool
            path.write_bytes(set_content_uuid(path.read_bytes()))
            _run(["codesign", "--force", "--sign", "-", str(path.resolve())], out, env)
    logs = _link_logs(system, src, env)
    (work / "maps").mkdir()
    for g, text in logs.items():
        (work / "maps" / f"{g}.txt").write_text(text, encoding="utf-8")
    dirs = {
        "ffmpeg": src,
        "prefix": prefix,
        "toolchain": work / "llvm-mingw",
        "system": (Path(XCODE), Path("/usr/lib"), Path("/System/Library"), Path("/Library/Developer")),
    }
    count = check_links(logs, system, dirs)
    print("linked, files from each source:", ", ".join(f"{k} {v}" for k, v in sorted(count.items())))
    for tool in BINARIES[system]:
        data = (out / tool).read_bytes()
        deps, minos = (pe_imports(data), None) if system == "windows" else macho_libraries(data)
        foreign = foreign_libraries(deps, system)
        print(f"{tool} loads:", ", ".join(deps), f"(macOS {minos} or later)" if minos else "")
        if foreign:
            raise SystemExit(f"{tool} loads libraries that are not the system's: {', '.join(foreign)}")
        if minos and minos != MACOS_MIN:
            raise SystemExit(f"{tool} needs macOS {minos}, not {MACOS_MIN}")
        print(f"{tool} SHA-256 {_file_sha256(out / tool)}")
    return check(system, out)


RUNTIME_LIBS = {  # what the Windows programs link of the toolchain's runtime: where each is built, installed
    "libclang_rt.builtins-x86_64.a": ("compiler-rt/build-x86_64/lib/windows", "lib/clang/*/lib/windows"),
    "libunwind.a": ("runtimes/build-x86_64/lib", "x86_64-w64-mingw32/lib"),
    "libc++.a": ("runtimes/build-x86_64/lib", "x86_64-w64-mingw32/lib"),
}


def build_runtime(archives: Path) -> dict[str, str]:
    """Build the Windows toolchain's runtime again from a release's archives, as llvm-mingw 20261202
    builds it: its scripts (the llvm-mingw archive) build compiler-rt's builtins, then libunwind,
    libc++abi and libc++, for x86-64, from the LLVM archive, with the pinned toolchain from the tool
    cache (--fetch-tools windows) and no network. A file the archive lacks stops it. Returns each
    library the programs link and whether it is byte for byte the toolchain's own."""
    global OFFLINE
    if not can_build("windows"):
        raise SystemExit(f"the Windows toolchain's runtime is built on {BUILDS_ON['windows']}")
    OFFLINE = True
    archives = Path(archives).resolve()
    problems = [p for key in ("llvm-runtime", "llvm-mingw") if (p := archive_problem(SOURCES[key], archives))]
    if problems:
        raise SystemExit("Not built from these archives:\n  " + "\n  ".join(problems))
    work = _build_root() / "runtime"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    env = _environment("windows", work)
    _venv(work, env)
    toolchain = _unpack(_cached(*TOOLS["llvm-mingw"]), work / "llvm-mingw")
    shipped = {}
    for name, (_, installed) in RUNTIME_LIBS.items():
        [path] = toolchain.glob(f"{installed}/{name}")
        shipped[name] = _file_sha256(path)
    scripts = _unpack(archives / SOURCES["llvm-mingw"].asset, work / "scripts")
    _unpack(archives / SOURCES["llvm-runtime"].asset, scripts / "llvm-project")
    env = {**env, "ARCHS": "x86_64"}
    _run(["./build-compiler-rt.sh", str(toolchain)], scripts, env)
    _run(["./build-libcxx.sh", str(toolchain)], scripts, env)
    result = {}
    for name, (built, _) in RUNTIME_LIBS.items():
        got = _file_sha256(scripts / "llvm-project" / built / name)
        if got is None:
            raise SystemExit(f"{name} was not built")
        result[name] = (
            "the toolchain's own, byte for byte"
            if got == shipped[name]
            else f"built ({got}); the toolchain's is {shipped[name]}"
        )
        print(f"{name}: {result[name]}", flush=True)
    return result


# -- the release gate ------------------------------------------------------------------------------


def release_assets(notices: str, version: str) -> list[str]:
    """The source archives THIRD-PARTY-NOTICES.md lists for `version`."""
    return list(
        dict.fromkeys(re.findall(r"releases/download/v" + re.escape(version) + r"/([^)\s`]+)", notices))
    )


def check_release(
    folder: Path, version: str, notices: str, hashes: Callable[[Path], str | None] = _file_sha256
) -> list[str]:
    """What stops a release: an archive of the notices or of SOURCES not in `folder`, not in its
    SHA256SUMS.txt or not with its hash there; a pinned file that is not the pinned one; an
    installer missing."""
    sums_file = folder / "SHA256SUMS.txt"
    if not sums_file.is_file():
        return ["SHA256SUMS.txt is missing"]
    problems, sums = [], {}
    for line in sums_file.read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
        if m:
            sums[m.group(2)] = m.group(1)
        elif line.strip():
            problems.append(f"SHA256SUMS.txt: not a checksum line: {line!r}")
    listed = release_assets(notices, version)
    pins = {s.asset: s.sha256 for s in SOURCES.values() if s.sha256}
    installers = [f"selamark-{version}-win64-setup.exe", f"selamark-{version}-macos-arm64.dmg"]
    for name in dict.fromkeys([*installers, *assets(), *listed]):
        if name not in installers and name not in listed:
            problems.append(
                f"{name}: a source of the builds that THIRD-PARTY-NOTICES.md does not list for v{version}"
            )
        if name not in sums:
            problems.append(f"{name}: not in SHA256SUMS.txt")
            continue
        got = hashes(folder / name)
        if got is None:
            problems.append(f"{name}: listed in SHA256SUMS.txt but not in the release")
        elif got != sums[name]:
            problems.append(f"{name}: its SHA-256 is {got}, SHA256SUMS.txt says {sums[name]}")
        if got is not None and name in pins and got != pins[name]:
            problems.append(f"{name}: not the pinned file the build was made from ({pins[name]})")
    return problems


def _version() -> str:
    text = (ROOT / "sela_mark" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = p.add_mutually_exclusive_group()
    g.add_argument("--ensure", nargs="+", metavar=("SYSTEM", "DIR"))
    g.add_argument("--build", nargs="+", metavar=("SYSTEM", "DIR"))
    g.add_argument("--check", nargs="+", metavar=("SYSTEM", "DIR"))
    g.add_argument("--sources", metavar="DIR")
    g.add_argument("--assets", action="store_true")
    g.add_argument("--check-release", metavar="DIR")
    g.add_argument("--licence-texts", nargs="+", metavar=("ARCHIVES", "OUT"))
    g.add_argument("--fetch-tools", metavar="SYSTEM", choices=sorted(BINARIES))
    g.add_argument("--compare-macho", nargs=2, metavar=("A", "B"))
    g.add_argument(
        "--needs",
        nargs=2,
        metavar=("SYSTEM", "DIR"),
        help="the release gate: stop unless the ffmpeg in "
        "DIR has every component the app needs and every filter of the earlier build",
    )
    g.add_argument(
        "--runtime",
        metavar="ARCHIVES",
        help="build the Windows toolchain's runtime from a release's archives, offline",
    )
    p.add_argument(
        "--archives", metavar="DIR", help="with --build: build from a release's archives in DIR, offline"
    )
    a = p.parse_args(argv)
    if a.archives and not a.build:
        p.error("--archives goes with --build SYSTEM DIR")
    for opt, run in (("ensure", ensure), ("build", build), ("check", check)):
        args = getattr(a, opt)
        if args:
            if args[0] not in BINARIES or len(args) > 2:
                p.error(f"--{opt} SYSTEM [DIR], SYSTEM one of {', '.join(BINARIES)}")
            out = Path(args[1]) if len(args) > 1 else target_dir(args[0])
            print(build(args[0], out, Path(a.archives)) if a.archives else run(args[0], out))
            return 0
    if a.fetch_tools:
        for f in fetch_tools(a.fetch_tools):
            print(f)
    elif a.needs:
        if a.needs[0] not in BINARIES:
            p.error(f"--needs SYSTEM DIR, SYSTEM one of {', '.join(BINARIES)}")
        missing = release_needs(a.needs[0], Path(a.needs[1]))
        for m in missing:
            print(f"::error::the {a.needs[0]} ffmpeg in {a.needs[1]} has no {m}")
        if missing:
            return 1
        print(
            f"the {a.needs[0]} ffmpeg has every encoder, decoder, filter, muxer and demuxer the app runs it with, "
            "and every filter of the earlier build"
        )
    elif a.runtime:
        build_runtime(Path(a.runtime))
    elif a.compare_macho:
        differ = compare_macho(Path(a.compare_macho[0]).read_bytes(), Path(a.compare_macho[1]).read_bytes())
        if differ:
            print("differ:", ", ".join(differ))
            return 1
        print("every segment and section is the same; only the code signature may differ")
    elif a.sources:
        for f in fetch_sources(Path(a.sources)):
            print(f, f.stat().st_size)
    elif a.licence_texts:
        out = Path(a.licence_texts[1]) if len(a.licence_texts) > 1 else LIBRARY_NOTICES
        out.write_text(licence_texts(Path(a.licence_texts[0])), encoding="utf-8", newline="\n")
        print(out)
    elif a.assets:
        print("\n".join(assets()))
    elif a.check_release:
        version = _version()
        problems = check_release(
            Path(a.check_release), version, (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
        )
        for problem in problems:
            print(f"::error::{problem}")
        if problems:
            return 1
        print(f"v{version}: every source archive the notices list is in the release and in SHA256SUMS.txt")
    else:
        print(ensure())
    return 0


if __name__ == "__main__":
    sys.exit(main())
