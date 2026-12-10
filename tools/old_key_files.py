"""Keep a released version's key file, and what that version's own code reads from it, for
tests/test_old_key_files.py: every key file a release wrote must read the same with the code of today.

    uv run python tools/old_key_files.py v0.14.1 [v0.15.0 ...]

For each tag: its code is taken from Git into a temporary folder; with that code a job of two people
("Name One", "Name Two") is made from a 12 s test film with a fixed test key, once for each pattern
that release offered (PATTERNS), with its sound marked and its reference saved where it could; then, still with that code, the job's key file is read into what a trace
uses (the code's biases and each person's codeword, the patterns, decoys, tiles, the area left out, and
the sound's biases, codewords and carrier where the release marked sound), each kept as its SHA-256 where it is exact
(codeword bits) and as 64 of its values, its mean and mean size where it is computed in floating point.
The key file (its source path cut to the file name; named <tag>-<pattern>.keyfile.json, since a
*.manifest.json is never committed) and those digests are written to tests/data/old_key_files/. Run it once per release, as it is published.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "data" / "old_key_files"
KEY = bytes(range(32))  # a test key, not a secret

# The patterns each release offered, from the release it came in (CHANGELOG): the classic 2 x 2 once a
# second from the first; 0.13's 2 x 2 every half second in 0.13 only (a queued job kept it after); the
# fine 8 x 8 every half second from 0.14.
PATTERNS = {
    "classic": ((0, 0), None, dict(seg_seconds=1.0, tiles_x=2, tiles_y=2)),
    "half-second": ((0, 13), (0, 14), dict(seg_seconds=0.5, tiles_x=2, tiles_y=2)),
    "fine": ((0, 14), None, dict(seg_seconds=0.5, tiles_x=8, tiles_y=8)),
}


def offered(tag: str) -> dict[str, dict]:
    v = tuple(int(x) for x in tag.lstrip("v").split(".")[:2])
    return {n: s for n, (since, until, s) in PATTERNS.items() if since <= v and (until is None or v < until)}


# Run with the released code first on sys.path: make the job, then read its key file.
WITH_RELEASE = r"""
import dataclasses, hashlib, json, sys
from pathlib import Path
code, clip, out, tag, key = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], bytes.fromhex(sys.argv[5])
pattern = json.loads(sys.argv[6])
sys.path.insert(0, code)
import numpy as np
from sela_mark import keys, pattern as pt
from sela_mark.embed import Manifest, Settings, embed

fields = {f.name for f in dataclasses.fields(Settings)}
want = dict(pattern, audio=True, save_reference=True)
s = Settings(**{k: v for k, v in want.items() if k in fields})
man = embed(clip, out / "copies", ["Name One", "Name Two"], "old_" + tag.replace(".", "_"), s, out / "keys", key=key)
m = Manifest.load(man)
print(json.dumps(dict(manifest=str(man), read=read(m, key))))
"""


def read(m, key: bytes) -> dict:
    """What a trace takes from a key file, as SHA-256 per part. Also run inside WITH_RELEASE, with the
    released code's modules, so it uses only what every release has had."""
    import hashlib

    import numpy as np

    from sela_mark import keys
    from sela_mark import pattern as pt

    def h(*arrays) -> str:
        """Values that are exact (codeword bits): their SHA-256."""
        d = hashlib.sha256()
        for a in arrays:
            d.update(np.ascontiguousarray(a).tobytes())
        return d.hexdigest()

    def f(*arrays) -> list[float]:
        """Values computed with sin, exp or an FFT differ in their last bits between machines (up to
        7e-7 in a pattern): 64 of them at fixed places, their mean and their mean size, to compare
        within a tolerance."""
        a = np.concatenate([np.ravel(np.asarray(x)) for x in arrays])
        if np.iscomplexobj(a):
            a = np.concatenate([a.real, a.imag])
        a = a.astype(np.float64)
        at = np.linspace(0, len(a) - 1, 64).astype(np.int64)
        return [*(float(v) for v in a[at]), float(a.mean()), float(np.abs(a).mean())]

    gw, gh = pt.grid_size(m.width, m.height)
    tx, ty = m.settings.get("tiles_x", 1), m.settings.get("tiles_y", 1)
    p = keys.biases(key, m.n_bits, m.settings.get("tardos_cutoff", 0.05))
    segs = range(min(m.n_bits // (tx * ty), 24))
    out = dict(
        grid=[gw, gh],
        n_bits=m.n_bits,
        seg_frames=m.seg_frames,
        biases=f(p),
        codewords={r.id: h(keys.codeword(key, r.id, p)) for r in m.recipients},
        patterns=f(*[pt.segment_pattern(key, s, gw, gh) for s in segs]),
        decoys=f(*[pt.decoy_pattern(key, j, s, gw, gh) for j in range(4) for s in range(3)]),
        keep=f(pt.keep_mask(gw, gh, m.exclude)),
        tiles=f(pt.tile_windows(gw, gh, tx, ty)),
    )
    a = m.settings.get("audio")
    if a:
        from sela_mark import audio

        ps = audio.biases(key, a["bits"], a.get("cutoff", 0.05))
        out["sound"] = dict(
            biases=f(ps),
            codewords={r.id: h(audio.codeword(key, r.id, ps)) for r in m.recipients},
            carrier=f(*[audio.carrier_chips(key, w, 64, 40, 7) for w in ("mark", 0, 1)]),
        )
    return out


def film(path: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=12", "-f", "lavfi",
         "-i", "sine=frequency=330:duration=12", "-vf", "noise=alls=5:allf=t", "-c:v", "libx264", "-crf", "14",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )  # fmt: skip


def keep(tag: str, work: Path, clip: Path) -> None:
    code = work / f"code-{tag}"
    code.mkdir()
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", tag], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-xf", "-", "-C", str(code)], input=archive, check=True)
    import inspect

    script = WITH_RELEASE.replace(
        "m = Manifest.load(man)", inspect.getsource(read) + "\nm = Manifest.load(man)"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    for name, pattern in offered(tag).items():
        run = subprocess.run(
            [sys.executable, "-c", script, str(code), str(clip), str(work / f"{tag}-{name}"), tag, KEY.hex(),
             json.dumps(pattern)],
            check=True,
            capture_output=True,
            text=True,
            cwd=work,
        )  # fmt: skip
        made = json.loads(run.stdout.strip().splitlines()[-1])
        d = json.loads(Path(made["manifest"]).read_text(encoding="utf-8"))
        d["source"] = Path(d["source"]).name  # the folder it was made in is this machine's
        (OUT / f"{tag}-{name}.keyfile.json").write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
        (OUT / f"{tag}-{name}.read.json").write_text(
            json.dumps(made["read"], indent=1) + "\n", encoding="utf-8"
        )
        print(f"{tag} {name}: kept")


def main() -> None:
    tags = sys.argv[1:]
    if not tags:
        sys.exit(__doc__)
    work = Path(tempfile.mkdtemp(prefix="selamark-old-keys-"))
    try:
        clip = work / "clip.mp4"
        film(clip)
        for tag in tags:
            keep(tag, work, clip)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
