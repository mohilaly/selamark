"""The promise of the online vault, with real films: one computer makes the copies and is then gone,
copies, original film, key files and all; another signs in and names whose copy leaked."""

import shutil
from functools import partial

import pytest
from conftest import FFMPEG, reencode
from fake_bucket import FakeBucket

from sela_mark.embed import Manifest, Settings, embed
from selamark_app import s3, vault
from selamark_app.model import Answer, Film, SearchRequest
from selamark_app.search import Job, SourceTrack, search

pytestmark = pytest.mark.slow
FINE = Settings(seg_seconds=0.5, tiles_x=8, tiles_y=8)


def film(path, source: str):
    import subprocess

    subprocess.run(
        [*FFMPEG, "-f", "lavfi", "-i", f"{source}=s=640x360:r=24", "-t", "20", "-c:v", "libx264", "-crf", "14",
         "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip
    return path


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    d = tmp_path_factory.mktemp("online")
    fake = FakeBucket()
    mp = pytest.MonkeyPatch()
    mp.setattr(vault, "SCRYPT_N", 1 << 10)
    mp.setattr(s3, "PAUSES_S", ())
    access, _ = vault.create(
        vault.Connection(fake.endpoint, fake.NAME, fake.KEY_ID, fake.SECRET), "a passphrase here"
    )
    pc, jobs = d / "pc", []
    pc.mkdir()
    for name, source, key in (("Ours", "testsrc2", b"1" * 32), ("Other", "mandelbrot", b"2" * 32)):
        src = film(pc / f"{name}.mp4", source)
        track = SourceTrack(src, None, None)
        m = embed(src, pc / "copies", ["Name One", "Name Two"], name, FINE, pc / "keys", key=key)
        track.keep(m, pc / "cache")
        jobs.append(vault.LocalJob(m, "2026-12-25T10:00:00+03:00"))
    leak = reencode(pc / "copies" / Manifest.load(jobs[0].manifest).recipients[1].file, d / "leak.mp4",
                    "-ss", "4", "-t", "12", "-vf", "scale=480:-2")  # fmt: skip
    exact = d / "sent.mp4"
    shutil.copy(pc / "copies" / Manifest.load(jobs[1].manifest).recipients[0].file, exact)
    vault.sync(vault.SyncRequest(access, tuple(jobs), pc / "cache", pc / "online"))
    shutil.rmtree(pc)
    yield d, fake, access, leak, exact
    mp.undo()
    fake.close()


@pytest.fixture
def mac(world, tmp_path):
    _d, fake, access, _leak, _exact = world
    got = vault.sync(vault.SyncRequest(access, (), tmp_path / "cache", tmp_path / "online"))
    jobs = tuple(Job(p.manifest) for p in got.pulled)
    fake.log.clear()

    def trace(suspect):
        return search(
            SearchRequest(suspect, jobs, tmp_path / "cache", fetch=partial(vault.fetch_reference, access))
        )

    return trace, jobs, fake


def fetched(fake) -> int:
    return sum(m == "GET" and k.startswith("refs/") for m, k in fake.log)


def test_a_leak_is_named_on_another_computer_from_what_is_online_alone(world, mac):
    trace, _jobs, fake = mac
    o = trace(world[3])
    assert o.answer is Answer.MATCH and o.trace.accused == ("Name Two",) and o.trace.used_reference
    assert {t.job: t.film for t in o.tried} == {"Ours": Film.SAME, "Other": Film.OTHER}
    assert fetched(fake) == 1, "the other film was ruled out by its track, not by downloading it"
    assert trace(world[3]).answer is Answer.MATCH and fetched(fake) == 1, "and it is fetched once"


def test_a_copy_sent_out_is_known_by_its_bytes_with_no_film_fetched(world, mac):
    trace, _jobs, fake = mac
    o = trace(world[4])
    assert o.answer is Answer.EXACT and o.trace.accused == ("Name One",) and not fake.log


def test_with_the_storage_out_of_reach_nobody_is_named_or_cleared(world, mac):
    trace, _jobs, fake = mac
    fake.fail = lambda m, k, q: 503
    try:
        o = trace(world[3])
    finally:
        fake.fail = lambda m, k, q: None
    assert o.answer is Answer.NEEDS_ORIGINAL and o.trace is None
    ours = next(t for t in o.tried if t.job == "Ours")
    assert "is online and could not be downloaded" in ours.problem.message, ours.problem.message
