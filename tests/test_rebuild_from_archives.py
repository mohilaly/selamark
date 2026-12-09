"""Each release's source archives are a working way to build its ffmpeg again: the build script it
attaches builds from those archives alone (--build SYSTEM DIR --archives FOLDER), checks each one
by its pinned SHA-256 before anything is built, and uses no network. The release workflow does
exactly that on every run: the Windows programs rebuilt from the archives are the shipped ones byte
for byte, the macOS ones the same in every segment and section (only the code signature may
differ), and the Windows toolchain's own runtime (compiler-rt, libunwind, libc++) builds from its
archive too."""

import gzip
import hashlib
import importlib.util
import io
import struct
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("fetch_ffmpeg", ROOT / "packaging" / "fetch_ffmpeg.py")
fetch_ffmpeg = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fetch_ffmpeg
spec.loader.exec_module(fetch_ffmpeg)
FLOW = ROOT / ".github" / "workflows" / "release.yml"


def tar_of(name: str, text: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as t:
        info = tarfile.TarInfo(f"{name}/configure")
        info.size, info.mtime = len(text), 0
        t.addfile(info, io.BytesIO(text))
    return buf.getvalue()


@pytest.fixture
def release(tmp_path, monkeypatch):
    """A release folder with two archives, a file pinned by its SHA-256 and a git source pinned by
    its tar, standing in for the Windows build's sources."""
    folder = tmp_path / "release"
    folder.mkdir()
    tarball = b"a release tarball"
    (folder / "lib-1.tar.bz2").write_bytes(tarball)
    tar = tar_of("tool-2", b"the source\n")
    (folder / "tool-2.tar.gz").write_bytes(gzip.compress(tar, mtime=0))
    sources = {
        "lib": fetch_ffmpeg.Source(
            "lib",
            "lib-1.tar.bz2",
            "x",
            "x",
            "https://example.invalid/lib-1.tar.bz2",
            sha256=hashlib.sha256(tarball).hexdigest(),
        ),
        "tool": fetch_ffmpeg.Source(
            "tool",
            "tool-2.tar.gz",
            "x",
            "x",
            "https://example.invalid/tool.git",
            commit="1" * 40,
            tar_sha256=hashlib.sha256(tar).hexdigest(),
        ),
    }
    monkeypatch.setattr(fetch_ffmpeg, "SOURCES", sources)
    monkeypatch.setattr(fetch_ffmpeg, "BUILT", {"windows": ("tool", "lib")})
    monkeypatch.setattr(fetch_ffmpeg, "OFFLINE", False)
    monkeypatch.setattr(fetch_ffmpeg, "can_build", lambda system: True)

    def nothing_may_be_built(*a, **k):
        raise AssertionError("the build started before every archive was checked")

    monkeypatch.setattr(fetch_ffmpeg, "_tools", nothing_may_be_built)
    return folder, tar


def test_every_archive_that_is_the_pinned_one_is_taken(release):
    folder, _ = release
    assert fetch_ffmpeg.check_archives("windows", folder) == [
        folder / "tool-2.tar.gz",
        folder / "lib-1.tar.bz2",
    ]


def test_a_git_archive_is_the_pinned_one_whichever_gzip_packed_it(release):
    folder, tar = release
    (folder / "tool-2.tar.gz").write_bytes(gzip.compress(tar, compresslevel=1, mtime=12345))
    assert fetch_ffmpeg.archive_problem(fetch_ffmpeg.SOURCES["tool"], folder) is None


@pytest.mark.parametrize(
    "case", ["missing tarball", "missing git archive", "other tarball", "other git archive", "not gzip"]
)
def test_a_build_from_archives_stops_before_building_on_a_missing_or_different_archive(
    release, tmp_path, case
):
    folder, tar = release
    if case == "missing tarball":
        (folder / "lib-1.tar.bz2").unlink()
        said = "lib-1.tar.bz2: not in"
    elif case == "missing git archive":
        (folder / "tool-2.tar.gz").unlink()
        said = "tool-2.tar.gz: not in"
    elif case == "other tarball":
        (folder / "lib-1.tar.bz2").write_bytes(b"a release tarball, changed")
        said = "lib-1.tar.bz2: its SHA-256 is"
    elif case == "other git archive":
        (folder / "tool-2.tar.gz").write_bytes(
            gzip.compress(tar_of("tool-2", b"the source, changed\n"), mtime=0)
        )
        said = "tool-2.tar.gz: the SHA-256 of its tar is"
    else:
        (folder / "tool-2.tar.gz").write_bytes(tar)
        said = "tool-2.tar.gz: not a gzip archive"
    with pytest.raises(SystemExit) as e:
        fetch_ffmpeg.build("windows", tmp_path / "out", archives=folder)
    assert said in str(e.value) and "Not built from these archives" in str(e.value)
    assert not (tmp_path / "out").exists()
    with pytest.raises(SystemExit):
        fetch_ffmpeg.main(["--build", "windows", str(tmp_path / "out"), "--archives", str(folder)])


def test_a_build_from_archives_uses_no_network(release, tmp_path, monkeypatch):
    folder, _ = release
    monkeypatch.setattr(fetch_ffmpeg, "_build_root", lambda: tmp_path / "root")
    with pytest.raises(AssertionError, match="before every archive"):
        fetch_ffmpeg.build("windows", tmp_path / "out", archives=folder)  # checked, then on to the tools
    assert fetch_ffmpeg.OFFLINE
    with pytest.raises(SystemExit, match="uses no network"):
        fetch_ffmpeg._get("https://example.invalid/anything")
    with pytest.raises(SystemExit, match="fetches no source"):
        fetch_ffmpeg.fetch_source(fetch_ffmpeg.SOURCES["tool"], tmp_path / "src")
    with pytest.raises(SystemExit, match="uses no network"):  # a tool not in the tool cache
        fetch_ffmpeg._cached("https://example.invalid/tool.tar.xz", "0" * 64)


def test_the_runtime_build_stops_before_building_without_its_two_archives(release, tmp_path, monkeypatch):
    folder, tar = release
    monkeypatch.setitem(fetch_ffmpeg.SOURCES, "llvm-runtime", fetch_ffmpeg.SOURCES["tool"])
    monkeypatch.setitem(fetch_ffmpeg.SOURCES, "llvm-mingw", fetch_ffmpeg.SOURCES["lib"])
    monkeypatch.setattr(fetch_ffmpeg, "_venv", lambda *a: (_ for _ in ()).throw(AssertionError("built")))
    (folder / "lib-1.tar.bz2").unlink()
    with pytest.raises(SystemExit, match="lib-1.tar.bz2: not in"):
        fetch_ffmpeg.build_runtime(folder)
    with pytest.raises(SystemExit, match="lib-1.tar.bz2: not in"):
        fetch_ffmpeg.main(["--runtime", str(folder)])


def test_archives_go_with_a_build_only():
    with pytest.raises(SystemExit):
        fetch_ffmpeg.main(["--ensure", "windows", "--archives", "somewhere"])


def test_the_llvm_archive_carries_what_the_runtime_build_reads():
    """compiler-rt's and libunwind's CMake files include LLVM's shared CMake modules
    (cmake/Modules/CMakePolicy.cmake among them) and the runtimes build; libc++ is built through
    runtimes/ too. The release job builds all three from the archive (--runtime)."""
    paths = fetch_ffmpeg.SOURCES["llvm-runtime"].paths
    for part in (
        "cmake",
        "runtimes",
        "compiler-rt",
        "libunwind",
        "libcxx",
        "libcxxabi",
        "llvm/cmake",
        "LICENSE.TXT",
    ):
        assert part in paths, part


def test_the_notices_carry_the_licences_of_the_toolchains_runtime():
    files = fetch_ffmpeg.LICENCE_FILES["llvm-runtime"]
    for f in (
        "compiler-rt/LICENSE.TXT",
        "libunwind/LICENSE.TXT",
        "libcxx/LICENSE.TXT",
        "libcxxabi/LICENSE.TXT",
    ):
        assert f in files, f
    text = fetch_ffmpeg.LIBRARY_NOTICES.read_text(encoding="utf-8")
    s = fetch_ffmpeg.SOURCES["llvm-runtime"]
    for f in files:
        assert f"{s.url}, {s.commit}: {f}" in text, f


# -- the macOS programs: the same code, whatever signed them ----------------------------------------


def macho(text: bytes, sig: bytes, symbols: bytes = b"symbols", uuid: bytes = bytes(range(16))) -> bytes:
    """A small 64-bit Mach-O program: __TEXT with one __text section, an LC_UUID, __LINKEDIT, and a
    code signature at the end of __LINKEDIT."""
    seg, sect, cs, uu = 72, 80, 16, 24
    sizeofcmds = seg + sect + uu + seg + cs
    text_off, linkedit_off = 0x200, 0x400
    sig_off = linkedit_off + len(symbols)
    data = bytearray(sig_off + len(sig))
    struct.pack_into("<IiiIIIII", data, 0, 0xFEEDFACF, 0x0100000C, 0, 2, 4, sizeofcmds, 0, 0)
    struct.pack_into(
        "<II16sQQQQiiII",
        data,
        32,
        0x19,
        seg + sect,
        b"__TEXT",
        0x100000000,
        0x4000,
        0,
        linkedit_off,
        5,
        5,
        1,
        0,
    )
    struct.pack_into(
        "<16s16sQQIIIIIIII",
        data,
        32 + seg,
        b"__text",
        b"__TEXT",
        0x100000200,
        len(text),
        text_off,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    )
    o = 32 + seg + sect
    struct.pack_into("<II16s", data, o, 0x1B, uu, uuid)
    o += uu
    struct.pack_into(
        "<II16sQQQQiiII",
        data,
        o,
        0x19,
        seg,
        b"__LINKEDIT",
        0x100004000,
        0x4000 + len(sig),
        linkedit_off,
        len(data) - linkedit_off,
        1,
        1,
        0,
        0,
    )
    struct.pack_into("<IIII", data, o + seg, 0x1D, cs, sig_off, len(sig))
    data[text_off : text_off + len(text)] = text
    data[linkedit_off:sig_off] = symbols
    data[sig_off:] = sig
    return bytes(data)


def uuid_of(data: bytes) -> bytes:
    return data[32 + 72 + 80 + 8 : 32 + 72 + 80 + 24]


def test_a_program_gets_its_uuid_from_its_own_content():
    """Xcode 16.4's linker gave ffprobe a different LC_UUID in builds of the same code (3 UUIDs in
    4 builds, every other byte but the signature the same): the build sets each program's UUID
    from a hash of its content, so two builds of the same code are the same program."""
    code = b"\x1f\x20\x03\xd5" * 8
    a = macho(code, b"linker signature", uuid=bytes.fromhex("c0bbe9a3bb43386f8d58b356e7cb6058"))
    b = macho(code, b"another signature, longer", uuid=bytes.fromhex("9b878698b0693cb786aca96b92dbdf21"))
    assert fetch_ffmpeg.compare_macho(a, b) == ["__TEXT"], "the load commands, in __TEXT, hold the UUID"
    ua, ub = fetch_ffmpeg.set_content_uuid(a), fetch_ffmpeg.set_content_uuid(b)
    assert uuid_of(ua) == uuid_of(ub) != uuid_of(a)
    assert fetch_ffmpeg.compare_macho(ua, ub) == []
    assert uuid_of(fetch_ffmpeg.set_content_uuid(ua)) == uuid_of(ua), "the same whatever UUID it had"
    assert uuid_of(ua)[6] >> 4 == 5 and uuid_of(ua)[8] >> 6 == 2, (
        "a name-based UUID (RFC 9562, version 5 layout)"
    )
    other = fetch_ffmpeg.set_content_uuid(macho(code[:-4] + b"\xc0\x03\x5f\xd6", b"linker signature"))
    assert uuid_of(other) != uuid_of(ua), "other code, another UUID"
    with pytest.raises(ValueError, match="LC_UUID"):
        fetch_ffmpeg.set_content_uuid(macho(code, b"sig")[:32] + bytes(400))


def test_two_signatures_of_the_same_program_are_the_same_program():
    a = macho(b"\x1f\x20\x03\xd5" * 8, b"ad-hoc signature, linker-signed")
    b = macho(b"\x1f\x20\x03\xd5" * 8, b"a longer signature, made by codesign for the app bundle")
    assert a != b and len(a) != len(b)
    assert fetch_ffmpeg.compare_macho(a, b) == []


def test_different_code_is_named_by_segment_and_section():
    a = macho(b"\x1f\x20\x03\xd5" * 8, b"sig")
    b = macho(b"\x1f\x20\x03\xd5" * 7 + b"\xc0\x03\x5f\xd6", b"sig")
    assert fetch_ffmpeg.compare_macho(a, b) == ["__TEXT", "__TEXT,__text"]
    c = macho(b"\x1f\x20\x03\xd5" * 8, b"sig", symbols=b"symbolz")
    assert fetch_ffmpeg.compare_macho(a, c) == ["__LINKEDIT"]
    with pytest.raises(ValueError):
        fetch_ffmpeg.macho_parts(b"MZ not a Mach-O file" + bytes(40))


def test_the_command_line_compares_two_programs(tmp_path):
    (tmp_path / "a").write_bytes(macho(b"\x00" * 16, b"one"))
    (tmp_path / "b").write_bytes(macho(b"\x00" * 16, b"another one"))
    (tmp_path / "c").write_bytes(macho(b"\x01" * 16, b"one"))
    assert fetch_ffmpeg.main(["--compare-macho", str(tmp_path / "a"), str(tmp_path / "b")]) == 0
    assert fetch_ffmpeg.main(["--compare-macho", str(tmp_path / "a"), str(tmp_path / "c")]) == 1


# -- the release workflow rebuilds both from the archives it attaches -------------------------------


def jobs() -> dict:
    return yaml.safe_load(FLOW.read_text(encoding="utf-8"))["jobs"]


def runs(job: dict) -> str:
    return "\n".join(s.get("run", "") for s in job["steps"])


def downloads(job: dict) -> set[str]:
    return {
        s["with"].get("name") or s["with"].get("pattern")
        for s in job["steps"]
        if s.get("uses", "").startswith("actions/download-artifact@")
    }


def test_the_release_rebuilds_the_windows_programs_from_its_archives_alone():
    j = jobs()["rebuild-windows"]
    assert j["runs-on"].startswith("ubuntu")
    assert not any(s.get("uses", "").startswith("actions/checkout@") for s in j["steps"]), (
        "the release's own build script and archives, not the repository"
    )
    assert {"ffmpeg-source", "ffmpeg-windows"} <= downloads(j) and {"ffmpeg-source", "ffmpeg-windows"} <= set(
        j["needs"]
    )
    script = runs(j)
    assert "selamark-ffmpeg-build.py --fetch-tools windows" in script
    build = next(
        s["run"] for s in j["steps"] if "--archives" in s.get("run", "") and "--build windows" in s["run"]
    )
    assert "unshare --net" in build, "the build runs with no network"
    assert "cmp" in script and "ffmpeg.exe" in script and "ffprobe.exe" in script, (
        "byte for byte, the shipped ones"
    )
    runtime = next(s["run"] for s in j["steps"] if "--runtime" in s.get("run", ""))
    assert "unshare --net" in runtime


def test_the_release_rebuilds_the_macos_programs_and_compares_their_code_with_the_app():
    j = jobs()["rebuild-macos"]
    assert j["runs-on"] == "macos-15"
    assert not any(s.get("uses", "").startswith("actions/checkout@") for s in j["steps"])
    assert "ffmpeg-source" in downloads(j) and {"ffmpeg-source", "macos"} <= set(j["needs"])
    script = runs(j)
    assert "selamark-ffmpeg-build.py --fetch-tools macos" in script
    build = next(
        s["run"] for s in j["steps"] if "--archives" in s.get("run", "") and "--build macos" in s["run"]
    )
    assert (
        'sandbox-exec -p "$NO_NETWORK"' in build
        and "(deny network-outbound (remote ip))" in j["env"]["NO_NETWORK"]
    ), "the build runs with no network"
    assert "--compare-macho" in script and "hdiutil attach" in script, "against the programs inside the dmg"


def test_no_release_is_drafted_unless_both_rebuilds_match():
    pub = jobs()["publish"]
    assert {"rebuild-windows", "rebuild-macos"} <= set(pub["needs"])
