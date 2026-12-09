"""The ffmpeg built into the app is made from exactly pinned sources: every library a build links is
a source pinned by its commit or SHA-256 (or the system's own), and is attached to each release;
the programs it makes are pinned by their SHA-256, so a cached or rebuilt ffmpeg that differs stops
the build instead of shipping."""

import hashlib
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("fetch_ffmpeg", ROOT / "packaging" / "fetch_ffmpeg.py")
fetch_ffmpeg = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fetch_ffmpeg  # its dataclass looks itself up there
spec.loader.exec_module(fetch_ffmpeg)

PINNED = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")


def is_pinned(s) -> bool:
    return s.url.startswith("https://") and bool(
        (s.commit and COMMIT.fullmatch(s.commit)) or (s.sha256 and PINNED.fullmatch(s.sha256))
    )


# -- every library a build links is a pinned source ------------------------------------------------


def test_every_library_each_build_links_is_a_source_pinned_by_commit_or_sha256():
    assert set(fetch_ffmpeg.LINKED) == {"windows", "macos"}
    for system, keys in fetch_ffmpeg.LINKED.items():
        assert "ffmpeg" in keys
        for key in keys:
            assert key in fetch_ffmpeg.SOURCES, f"{system}: {key} has no pinned source"
            assert is_pinned(fetch_ffmpeg.SOURCES[key]), fetch_ffmpeg.SOURCES[key]


def enabled(system: str) -> list[str]:
    """The libraries a configuration turns on (--enable-indev=lavfi picks one of FFmpeg's own parts)."""
    return [
        a.removeprefix("--enable-")
        for a in fetch_ffmpeg.CONFIGURE[system]
        if a.startswith("--enable-") and "=" not in a and a not in ("--enable-gpl", "--enable-version3")
    ]


@pytest.mark.parametrize("system", ["windows", "macos"])
def test_every_library_the_configuration_enables_is_a_pinned_source_or_the_systems(system):
    """FFmpeg's configure picks up whatever it finds unless told not to: autodetection is off, and
    each library turned on is named here, as a source linked into that build or the system's own."""
    args = fetch_ffmpeg.CONFIGURE[system]
    assert "--disable-autodetect" in args
    assert enabled(system), "x264 at least"
    for lib in enabled(system):
        owner = fetch_ffmpeg.EXTERNAL[system].get(lib)
        assert owner, f"{system}: --enable-{lib} names no source"
        assert owner == "system" or (
            owner in fetch_ffmpeg.LINKED[system] and is_pinned(fetch_ffmpeg.SOURCES[owner])
        ), f"{system}: --enable-{lib} is {owner}, not a pinned source of this build"
    for lib in ("libx264", "libdav1d"):
        assert lib in enabled(system)
    assert ("nvenc" if system == "windows" else "videotoolbox") in enabled(system)


@pytest.mark.parametrize("system", ["windows", "macos"])
def test_the_configuration_ffmpeg_carries_names_no_path(system):
    """ffmpeg prints its configure line (-buildconf): a path in it would make the build differ by
    the folder it was made in, and tell every user that folder."""
    for a in fetch_ffmpeg.CONFIGURE[system]:
        assert "/" not in a and "\\" not in a and "~" not in a, a


def test_the_toolchains_are_pinned():
    for url, sha in fetch_ffmpeg.TOOLS.values():
        assert url.startswith("https://") and PINNED.fullmatch(sha), url
    assert "llvm-mingw-20261202-ucrt-ubuntu-22.04-x86_64.tar.xz" in fetch_ffmpeg.TOOLS["llvm-mingw"][0]
    for line in fetch_ffmpeg.WHEELS.strip().splitlines():
        assert re.fullmatch(r"[a-z]+==[0-9.]+( --hash=sha256:[0-9a-f]{64})+", line), line
    assert fetch_ffmpeg.XCODE == "/Applications/Xcode_16.4.app"
    assert fetch_ffmpeg.MACOS_MIN == "15.0"
    spec_text = (ROOT / "packaging" / "selamark.spec").read_text(encoding="utf-8")
    assert f'"LSMinimumSystemVersion": "{fetch_ffmpeg.MACOS_MIN}"' in spec_text, (
        "ffmpeg runs wherever the app does"
    )


def test_the_programs_each_build_makes_are_pinned():
    for system, tools in (("windows", ("ffmpeg.exe", "ffprobe.exe")), ("macos", ("ffmpeg", "ffprobe"))):
        assert set(fetch_ffmpeg.BINARIES[system]) == set(tools)
        assert all(PINNED.fullmatch(h) for h in fetch_ffmpeg.BINARIES[system].values()), system


# -- the linker's own account of what went in ------------------------------------------------------

DIRS = {
    "ffmpeg": Path("/b/ffmpeg"),
    "prefix": Path("/b/prefix"),
    "toolchain": Path("/b/llvm-mingw"),
    "system": (Path("/Applications/Xcode_16.4.app"), Path("/usr/lib"), Path("/System/Library")),
}

MINGW_LIB = "/b/llvm-mingw/x86_64-w64-mingw32/lib/"
# lld's --verbose log, as llvm-mingw's linker writes it: every file on the link line it reads, by
# the path it was given, and every archive member it loads, by the archive's file name only.
LLD_LOG = f"""\
lld-link -lldmingw -out:ffmpeg_g.exe -verbose -machine:x64 {MINGW_LIB}crt2.o fftools/ffmpeg.o libavcodec/libavcodec.a
ld.lld: Reading {MINGW_LIB}crt2.o
ld.lld: Directives: {MINGW_LIB}crt2.o:  -aligncomm:"__defaultmatherr",2
ld.lld: Reading fftools/ffmpeg.o
ld.lld: Reading libavcodec/libavcodec.a
ld.lld: Reading /b/prefix/lib/libx264.a
ld.lld: Reading /b/prefix/lib/libdav1d.a
ld.lld: Reading /b/prefix/lib/libz.a
ld.lld: Reading {MINGW_LIB}libmingwex.a
ld.lld: Reading {MINGW_LIB}libkernel32.a
ld.lld: Reading {MINGW_LIB}libunwind.a
ld.lld: Reading /b/llvm-mingw/lib/clang/23/lib/windows/libclang_rt.builtins-x86_64.a
ld.lld: Reading libavcodec.a(h264dec.o)
ld.lld: Loaded libavcodec.a(h264dec.o) for ff_h264_decoder
ld.lld: Loaded libx264.a(encoder.o) for x264_encoder_open_165
ld.lld: Loaded libdav1d.a(lib.c.obj) for dav1d_open
ld.lld: Loaded libz.a(inflate.o) for inflate
ld.lld: Loaded libmingwex.a(lib64_libmingwex_a-mingw_vfprintf.o) for __mingw_vfprintf
ld.lld: Reading libkernel32.a(libkernel32s00012.o)
ld.lld: Loaded libkernel32.a(libkernel32s00012.o) for __imp_GetLastError
ld.lld: Loaded libclang_rt.builtins-x86_64.a(chkstk.S.obj) for ___chkstk_ms
"""

LD64_MAP = """\
# Path: ffmpeg_g
# Arch: arm64
# Object files:
[  0] linker synthesized
[  1] fftools/ffmpeg.o
[  2] libavcodec/libavcodec.a[12](h264dec.o)
[  3] /b/prefix/lib/libx264.a[3](encoder.o)
[  4] /b/prefix/lib/libdav1d.a[7](lib.c.o)
[  5] /Applications/Xcode_16.4.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk/usr/lib/libz.tbd
[  6] /Applications/Xcode_16.4.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/lib/clang/17/lib/darwin/libclang_rt.osx.a[2](os_version_check.c.o)
# Sections:
# Address	Size    	Segment	Section
0x100000000	0x00001000	__TEXT	__text
"""


def test_every_file_a_build_links_comes_from_a_pinned_source():
    win = fetch_ffmpeg.link_owners(LLD_LOG, "windows", DIRS)
    assert set(win.values()) == {"ffmpeg", "x264", "dav1d", "zlib", "mingw-w64", "llvm-runtime"}, win
    assert win["/b/prefix/lib/libx264.a"] == "x264" and win[MINGW_LIB + "libmingwex.a"] == "mingw-w64", (
        "a loaded member counts as its archive, by the archive's path on the link line"
    )
    assert win["libavcodec/libavcodec.a"] == "ffmpeg" and win["fftools/ffmpeg.o"] == "ffmpeg"
    assert MINGW_LIB + "libunwind.a" not in win, "an archive read but nothing taken from it adds nothing"
    assert fetch_ffmpeg.unpinned(win, "windows") == []
    mac = fetch_ffmpeg.link_owners(LD64_MAP, "macos", DIRS)
    assert set(mac.values()) == {"ffmpeg", "x264", "dav1d", "system"}, mac
    assert fetch_ffmpeg.unpinned(mac, "macos") == []


@pytest.mark.parametrize(
    "system, lines, text",
    [
        (
            "windows",
            "ld.lld: Reading /usr/lib/x86_64-linux-gnu/libbz2.a\nld.lld: Loaded libbz2.a(bzlib.o) for BZ2_bzlibVersion\n",
            "/usr/lib/x86_64-linux-gnu/libbz2.a",
        ),
        (
            "windows",
            "ld.lld: Reading /b/prefix/lib/libfoo.a\nld.lld: Loaded libfoo.a(foo.o) for foo\n",
            "/b/prefix/lib/libfoo.a",
        ),
        (
            "windows",
            f"ld.lld: Reading {MINGW_LIB}libomp.a\nld.lld: Loaded libomp.a(kmp.o) for __kmpc_fork_call\n",
            "libomp.a",
        ),  # the toolchain's OpenMP runtime: its source is not attached
        ("windows", f"ld.lld: Reading {MINGW_LIB}libc++.a\nld.lld: Loaded libc++.a(new.o) for _Znwy\n", None),
        (
            "windows",
            "ld.lld: Reading /b/prefix/lib/libtwice.a\nld.lld: Reading /opt/libtwice.a\n"
            "ld.lld: Loaded libtwice.a(x.o) for x\n",
            "libtwice.a",
        ),
        ("windows", "ld.lld: Loaded libghost.a(x.o) for x\n", "libghost.a"),
        ("windows", "ld.lld: Reading /opt/other/thing.o\n", "/opt/other/thing.o"),
        ("macos", "[  9] /opt/homebrew/lib/liblzma.a[1](lzma.o)\n", "/opt/homebrew/lib/liblzma.a"),
        ("macos", "[  9] /b/prefix/lib/libdav1d.a[7](lib.c.o)\n", None),
    ],
)
def test_a_library_from_no_pinned_source_stops_the_build(system, lines, text):
    """A library that came from somewhere else (installed on the build machine, built here but not
    pinned, part of the toolchain but not of the sources attached, an archive the log cannot tell
    apart) is named, and the build stops."""
    log = LLD_LOG + lines if system == "windows" else LD64_MAP.split("# Sections:")[0] + lines
    owners = fetch_ffmpeg.link_owners(log, system, DIRS)
    bad = fetch_ffmpeg.unpinned(owners, system)
    if text is None:
        assert bad == []
    else:
        assert len(bad) == 1 and text in bad[0], bad
        with pytest.raises(SystemExit, match=re.escape(text)):
            fetch_ffmpeg.check_links({"ffmpeg_g": log}, system, DIRS)


def test_a_link_log_that_names_nothing_is_refused():
    """A log in a form the parser does not know must not pass as a clean one."""
    with pytest.raises(SystemExit, match="names no file"):
        fetch_ffmpeg.check_links({"ffmpeg_g": "nothing here\n"}, "windows", DIRS)


@pytest.mark.parametrize(
    "system, deps, ok",
    [
        ("windows", ["KERNEL32.dll", "bcrypt.dll", "api-ms-win-crt-runtime-l1-1-0.dll"], True),
        ("windows", ["KERNEL32.dll", "libwinpthread-1.dll"], False),
        ("windows", ["zlib1.dll"], False),
        (
            "macos",
            [
                "/usr/lib/libSystem.B.dylib",
                "/System/Library/Frameworks/VideoToolbox.framework/Versions/A/VideoToolbox",
            ],
            True,
        ),
        ("macos", ["/opt/homebrew/opt/x264/lib/libx264.164.dylib"], False),
        ("macos", ["@rpath/libdav1d.7.dylib"], False),
    ],
)
def test_the_programs_load_only_the_systems_own_libraries(system, deps, ok):
    assert (fetch_ffmpeg.foreign_libraries(deps, system) == []) is ok


# -- the release gate ------------------------------------------------------------------------------

VERSION = "9.9.9"


def a_release(tmp_path, skip=(), wrong=(), unlisted=(), tarball="pinned"):
    """A release folder: the installers and every source archive, each listed in SHA256SUMS.txt,
    and the notices' table of them. The stand-in files cannot be the pinned FFmpeg tarball, so the
    gate's hashing reports the pin for it (or its own hash, with tarball="its own")."""
    out = tmp_path / "out"
    out.mkdir()
    names = [
        f"selamark-{VERSION}-win64-setup.exe",
        f"selamark-{VERSION}-macos-arm64.dmg",
        *fetch_ffmpeg.assets(),
    ]
    pins = {s.asset: s.sha256 for s in fetch_ffmpeg.SOURCES.values() if s.sha256}

    def hashes(p: Path):
        if not p.is_file():
            return None
        return (
            pins[p.name]
            if p.name in pins and tarball == "pinned"
            else hashlib.sha256(p.read_bytes()).hexdigest()
        )

    lines = []
    for name in names:
        if name in skip:
            continue
        (out / name).write_bytes(name.encode())
        if name not in unlisted:
            lines.append(f"{'0' * 64 if name in wrong else hashes(out / name)}  {name}")
    (out / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    notices = "\n".join(
        f"| [`{n}`](https://github.com/mohilaly/selamark/releases/download/v{VERSION}/{n}) | x |"
        for n in fetch_ffmpeg.assets()
    )
    return out, notices, hashes


def gate(release, notices=None):
    out, text, hashes = release
    return fetch_ffmpeg.check_release(out, VERSION, text if notices is None else notices, hashes=hashes)


def test_the_gate_passes_a_release_with_every_source_present_and_hashed(tmp_path):
    assert gate(a_release(tmp_path)) == []


def test_the_release_carries_every_source_archive():
    names = fetch_ffmpeg.assets()
    assert len(names) == len(set(names))
    assert {s.asset for s in fetch_ffmpeg.SOURCES.values()} | {fetch_ffmpeg.BUILD_SCRIPT} == set(names)
    for system in ("windows", "macos"):
        for key in fetch_ffmpeg.LINKED[system]:
            assert fetch_ffmpeg.SOURCES[key].asset in names


@pytest.mark.parametrize("case", ["missing", "unlisted", "wrong hash", "not in the notices"])
def test_the_gate_stops_a_release_without_one_of_its_sources(tmp_path, case):
    name = fetch_ffmpeg.SOURCES["x264"].asset
    release = a_release(
        tmp_path,
        skip=[name] if case == "missing" else (),
        unlisted=[name] if case == "unlisted" else (),
        wrong=[name] if case == "wrong hash" else (),
    )
    notices = None
    if case == "not in the notices":
        notices = "\n".join(line for line in release[1].splitlines() if name not in line)
    problems = gate(release, notices)
    assert problems and all(name in p for p in problems), problems


def test_the_gate_stops_a_release_whose_ffmpeg_tarball_is_not_the_pinned_one(tmp_path):
    """Present, listed, its hash right in SHA256SUMS.txt, but not the file the build was made from."""
    name = fetch_ffmpeg.SOURCES["ffmpeg"].asset
    problems = gate(a_release(tmp_path, tarball="its own"))
    assert problems and all(name in p and "pinned" in p for p in problems), problems


def test_the_gate_reads_the_notices_of_this_version_only(tmp_path):
    release = a_release(tmp_path)
    assert gate(release, release[1].replace(f"/v{VERSION}/", "/v0.0.1/"))


def test_the_gate_stops_a_release_without_its_installers(tmp_path):
    name = f"selamark-{VERSION}-macos-arm64.dmg"
    problems = gate(a_release(tmp_path, skip=[name]))
    assert problems and all(name in p for p in problems), problems


# -- the pinned build in packaging/ffmpeg ----------------------------------------------------------


@pytest.fixture
def stand_in(monkeypatch):
    """build() makes two small files, pinned as the windows build; it counts its runs."""
    runs = []

    def build(system, out):
        runs.append(system)
        out.mkdir(parents=True, exist_ok=True)
        (out / "ffmpeg.exe").write_bytes(b"ffmpeg")
        (out / "ffprobe.exe").write_bytes(b"ffprobe")
        return fetch_ffmpeg.check(system, out)

    monkeypatch.setattr(fetch_ffmpeg, "build", build)
    monkeypatch.setattr(fetch_ffmpeg, "can_build", lambda system: True)
    monkeypatch.setitem(
        fetch_ffmpeg.BINARIES,
        "windows",
        {
            "ffmpeg.exe": hashlib.sha256(b"ffmpeg").hexdigest(),
            "ffprobe.exe": hashlib.sha256(b"ffprobe").hexdigest(),
        },
    )
    return runs


def test_every_build_checks_the_ffmpeg_already_there(stand_in, tmp_path):
    """A replaced ffmpeg or a missing ffprobe is never shipped: each build checks both by SHA-256
    and builds them again when either is wrong or missing."""
    out = tmp_path / "ffmpeg"
    fetch_ffmpeg.ensure("windows", out)
    assert stand_in == ["windows"]
    fetch_ffmpeg.ensure("windows", out)
    assert stand_in == ["windows"], "the pinned build is kept as it is"
    (out / "ffmpeg.exe").write_bytes(b"another ffmpeg")
    fetch_ffmpeg.ensure("windows", out)
    assert (out / "ffmpeg.exe").read_bytes() == b"ffmpeg" and len(stand_in) == 2, (
        "a replaced ffmpeg is built again"
    )
    (out / "ffprobe.exe").unlink()
    fetch_ffmpeg.ensure("windows", out)
    assert (out / "ffprobe.exe").read_bytes() == b"ffprobe" and len(stand_in) == 3, "a missing ffprobe too"


def test_a_build_that_is_not_the_pinned_one_stops(stand_in, tmp_path, monkeypatch):
    monkeypatch.setitem(fetch_ffmpeg.BINARIES, "windows", {"ffmpeg.exe": "0" * 64, "ffprobe.exe": "0" * 64})
    with pytest.raises(SystemExit, match=hashlib.sha256(b"ffmpeg").hexdigest()):
        fetch_ffmpeg.ensure("windows", tmp_path / "ffmpeg")


def test_where_it_cannot_be_built_the_message_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_ffmpeg, "can_build", lambda system: False)
    with pytest.raises(SystemExit, match="ffmpeg-windows"):
        fetch_ffmpeg.ensure("windows", tmp_path / "ffmpeg")


def test_both_build_scripts_always_check():
    """Each build script runs the check as a line of its own: a comment naming it is not a check."""
    root = ROOT / "packaging"
    win, mac = (
        (root / "build_win.ps1").read_text(encoding="utf-8"),
        (root / "build_mac.sh").read_text(encoding="utf-8"),
    )
    runs = re.compile(r"^uv run python packaging[\\/]fetch_ffmpeg\.py(\s|$)", re.M)
    assert runs.search(win) and "Test-Path packaging\\ffmpeg" not in win
    assert runs.search(mac) and "[ -x packaging/ffmpeg" not in mac


# -- the real build, where this machine has it -----------------------------------------------------


def the_pinned_build() -> tuple[str, Path]:
    system = "windows" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else None
    d = os.environ.get("SELAMARK_FFMPEG_DIR")
    if not (system and d) or fetch_ffmpeg.wrong(system, Path(d)):
        pytest.skip("SELAMARK_FFMPEG_DIR does not hold the pinned build for this system")
    return system, Path(d)


def test_the_pinned_build_has_everything_the_app_runs_ffmpeg_with():
    system, d = the_pinned_build()
    missing = fetch_ffmpeg.missing_components(system, d)
    assert missing == [], missing


def test_the_pinned_build_loads_only_the_systems_own_libraries():
    system, d = the_pinned_build()
    for name in fetch_ffmpeg.BINARIES[system]:
        data = (d / name).read_bytes()
        deps, minos = (
            (fetch_ffmpeg.pe_imports(data), None)
            if system == "windows"
            else fetch_ffmpeg.macho_libraries(data)
        )
        assert deps and fetch_ffmpeg.foreign_libraries(deps, system) == [], deps
        if system == "macos":
            assert minos == fetch_ffmpeg.MACOS_MIN
    conf = subprocess.run(
        [str(d / f"ffmpeg{fetch_ffmpeg.EXE[system]}"), "-hide_banner", "-buildconf"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for a in fetch_ffmpeg.CONFIGURE[system]:
        assert a.split("=")[0] in conf, a


@pytest.mark.parametrize(
    "args, name",
    [
        (["-n", "src_vmaf_v0.6.1.json"], "src_vmaf_v0_6_1_json"),
        ([], "__1_model_json"),
        (["-n", "plain"], "plain"),
    ],
)
def test_the_builds_xxd_writes_the_c_array_libvmaf_compiles_its_models_from(tmp_path, args, name):
    """libvmaf runs `xxd -i -n src_<model file> IN OUT`; like xxd, the name becomes a C name."""
    xxd = tmp_path / "xxd"
    xxd.write_text(fetch_ffmpeg.XXD.format(python=sys.executable), encoding="utf-8")
    (tmp_path / "1.model.json").write_bytes(b'{"a": 1}\n' * 3)
    run = subprocess.run([sys.executable, str(xxd), "-i", *args, "1.model.json", "out.c"], cwd=tmp_path)
    assert run.returncode == 0
    text = (tmp_path / "out.c").read_text(encoding="utf-8")
    assert text.startswith(f"unsigned char {name}[] = {{\n  0x7b, 0x22, 0x61,"), text[:60]
    assert text.endswith(f"unsigned int {name}_len = 27;\n")
    assert subprocess.run([sys.executable, str(xxd), "-n", "test"], stdin=subprocess.DEVNULL).returncode == 0


def listing(kind: str, names) -> str:
    """`ffmpeg -<kind>` as ffmpeg prints it: flags, then the name."""
    if kind.endswith("muxers"):
        return "\n".join(f" DE  {n}  x" for n in names)
    return "\n".join(f" V....D {n}  x" for n in names)


@pytest.mark.parametrize("system", ["windows", "macos"])
def test_the_release_gate_names_a_missing_vp9_decoder(system, tmp_path, monkeypatch):
    """VP9 (WebM, most web downloads) is among the decoders of the films selamark reads: a build
    without it does not ship. Both release jobs run this gate on the programs they package."""

    def run(cmd, **k):
        kind = cmd[-1][1:]
        if kind == "filters":
            out = (fetch_ffmpeg.OLD_FILTERS / f"{system}.txt").read_text(encoding="utf-8")
        else:
            out = listing(
                kind,
                [
                    n
                    for n in fetch_ffmpeg.NEEDS[kind] + fetch_ffmpeg.NEEDS_ON[system].get(kind, ())
                    if n != "vp9"
                ],
            )
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(fetch_ffmpeg.subprocess, "run", run)
    assert fetch_ffmpeg.missing_components(system, tmp_path) == ["decoder vp9"]
    assert fetch_ffmpeg.release_needs(system, tmp_path) == ["decoder vp9"]
    assert fetch_ffmpeg.main(["--needs", system, str(tmp_path)]) == 1


def test_the_release_gate_names_a_filter_of_the_earlier_build_that_is_missing(tmp_path, monkeypatch):
    def run(cmd, **k):
        kind = cmd[-1][1:]
        if kind == "filters":
            out = (
                (fetch_ffmpeg.OLD_FILTERS / "windows.txt")
                .read_text(encoding="utf-8")
                .replace(" zscale ", " zscalf ")
            )
        else:
            out = listing(kind, fetch_ffmpeg.NEEDS[kind] + fetch_ffmpeg.NEEDS_ON["windows"].get(kind, ()))
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(fetch_ffmpeg.subprocess, "run", run)
    assert "filter zscale" in fetch_ffmpeg.release_needs("windows", tmp_path)


def test_both_release_jobs_run_the_gate_on_the_programs_they_package():
    import yaml

    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    for job, system in (("windows", "windows"), ("macos", "macos")):
        runs = [s.get("run", "") for s in flow["jobs"][job]["steps"]]
        gate = next(
            i
            for i, r in enumerate(runs)
            if f"fetch_ffmpeg.py --needs {system} packaging/ffmpeg/{system}" in r
        )
        build = next(i for i, r in enumerate(runs) if "build_win.ps1" in r or "build_mac.sh" in r)
        assert gate < build, job
