"""The online vault (selamark_app/vault.py) without video: its locks, its format, and what a sync sends,
fetches and never does. The bucket is on this computer (fake_bucket.py)."""

import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fake_bucket import FakeBucket

from sela_mark.checks import checks_log
from sela_mark.embed import Manifest, Recipient
from sela_mark.progress import Cancelled
from selamark_app import s3, vault
from selamark_app.search import DiskMemo
from selamark_app.vault import Saved

PASS = "correct horse battery"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(s3, "PAUSES_S", ())
    monkeypatch.setattr(vault, "SCRYPT_N", 1 << 10)


@pytest.fixture
def fake():
    b = FakeBucket()
    yield b
    b.close()


@pytest.fixture
def conn(fake):
    return vault.Connection(fake.endpoint, fake.NAME, fake.KEY_ID, fake.SECRET)


@pytest.fixture
def access(conn):
    return vault.create(conn, PASS)[0]


class Computer:
    """One computer's keys folder, cache and online folder."""

    def __init__(self, root: Path, access: vault.Access):
        self.root, self.access = root, access
        self.keys, self.cache, self.online = root / "keys", root / "cache", root / "online"
        self.keys.mkdir(parents=True)
        self.jobs: list[vault.LocalJob] = []

    def job(self, name="Film", key=b"k" * 32, reference=b"sealed film", film="a" * 64) -> Path:
        ref = None
        if reference is not None:
            (self.keys / f"{name}.reference").write_bytes(reference)
            ref = dict(
                file=f"{name}.reference",
                sha256=hashlib.sha256(reference).hexdigest(),
                size=len(reference),
                plain_sha256="b" * 64,
                chain="setpts=PTS-STARTPTS,fps=24/1",
                width=640,
                height=360,
            )
        m = Manifest(
            2, name, key.hex(), str(self.root / "film.mp4"), film, 1280, 720, "24", 240, 24, 900, [],
            {"pre_filter": None}, [Recipient("r001", "Name One", f"{name}_r001.mp4", "c" * 64)],
            chain="fps=24/1", reference=ref,
        )  # fmt: skip
        path = self.keys / f"{name}.manifest.json"
        m.save(path)
        self.jobs.append(vault.LocalJob(path, "2026-12-25T10:00:00+03:00"))
        return path

    def sync(self) -> vault.Synced:
        got = vault.sync(vault.SyncRequest(self.access, tuple(self.jobs), self.cache, self.online))
        self.jobs += [vault.LocalJob(p.manifest, p.created) for p in got.pulled]
        return got


@pytest.fixture
def pc(tmp_path, access):
    return Computer(tmp_path / "pc", access)


@pytest.fixture
def mac(tmp_path, access):
    return Computer(tmp_path / "mac", access)


# ---------- locks ----------


def test_the_passphrase_or_the_recovery_key_opens_it_and_nothing_else_does(conn):
    access, recovery = vault.create(conn, PASS)
    assert vault.sign_in(conn, PASS) == access
    assert vault.sign_in(conn, recovery) == access
    assert vault.sign_in(conn, f" {recovery.lower().replace('-', ' ')} ") == access, "as people type it"
    for wrong in ("correct horse batterz", "", recovery[:-1] + ("A" if recovery[-1] != "A" else "B")):
        with pytest.raises(vault.VaultError) as e:
            vault.sign_in(conn, wrong)
        assert e.value.why is vault.Why.WRONG_PASSPHRASE


def test_a_second_vault_never_replaces_the_first(conn, fake):
    vault.create(conn, PASS)
    before = dict(fake.objects)
    with pytest.raises(vault.VaultError) as e:
        vault.create(conn, "another passphrase")
    assert e.value.why is vault.Why.EXISTS and fake.objects == before


def test_a_short_passphrase_is_refused_before_anything_is_sent(conn, fake):
    with pytest.raises(vault.VaultError) as e:
        vault.create(conn, "short")
    assert e.value.why is vault.Why.WEAK and not fake.log


def test_the_sign_in_code_says_nothing_without_the_passphrase(conn):
    code = vault.sign_in_code(conn, PASS)
    assert vault.read_code(f"\n{code[:40]}\n{code[40:]} ", PASS) == conn
    assert conn.secret not in code and code != vault.sign_in_code(conn, PASS)
    with pytest.raises(vault.VaultError) as e:
        vault.read_code(code, "another passphrase")
    assert e.value.why is vault.Why.WRONG_PASSPHRASE
    for bad in ("", "hello", code[:-20], "selamark-online-9:AAAA"):
        with pytest.raises(vault.VaultError):
            vault.read_code(bad, PASS)


def test_an_empty_bucket_and_a_later_version_are_told_apart(conn, fake):
    with pytest.raises(vault.VaultError) as e:
        vault.sign_in(conn, PASS)
    assert e.value.why is vault.Why.NO_VAULT
    vault.create(conn, PASS)
    d = json.loads(fake.objects["vault.json"])
    fake.objects["vault.json"] = json.dumps(d | {"version": 2}).encode()
    with pytest.raises(vault.VaultError) as e:
        vault.sign_in(conn, PASS)
    assert e.value.why is vault.Why.LATER_VERSION


def test_a_changed_vault_file_cannot_ask_for_endless_work(conn, fake):
    vault.create(conn, PASS)
    d = json.loads(fake.objects["vault.json"])
    for slot in d["slots"]:
        slot["n"] = 1 << 40
    fake.objects["vault.json"] = json.dumps(d).encode()
    with pytest.raises(vault.VaultError) as e:
        vault.sign_in(conn, PASS)
    assert e.value.why is vault.Why.DAMAGED


def test_secrets_are_not_in_any_repr(conn, access):
    for text in (repr(conn), repr(access)):
        assert conn.secret not in text and access.key.hex() not in text and repr(access.key) not in text
    assert vault.Access.loads(access.dumps()) == access


# ---------- the format ----------


def test_an_object_opens_only_where_it_was_put(access):
    sealed = vault.seal(access, "tracks/a", b"data")
    assert vault.unseal(access, "tracks/a", sealed) == b"data"
    other = replace(access, vault_id="0" * 32)
    for who, name, data in (
        (access, "tracks/b", sealed),
        (access, "jobs/a", sealed),
        (other, "tracks/a", sealed),
        (access, "tracks/a", sealed[:-1] + bytes([sealed[-1] ^ 1])),
        (access, "tracks/a", b""),
    ):
        with pytest.raises(vault.VaultError) as e:
            vault.unseal(who, name, data)
        assert e.value.why is vault.Why.DAMAGED


def test_nothing_readable_goes_online(pc, fake):
    pc.job("Secret Film", key=b"\x01" * 32)
    DiskMemo(pc.cache).put_track("a" * 64, "fps=24/1", np.ones((2, 240)))
    checks_log(pc.jobs[0].manifest).write_text('{"suspect": "leak of Name One.mp4"}\n', encoding="utf-8")
    pc.sync()
    everything = b"".join(k.encode() + v for k, v in fake.objects.items()) + repr(fake.log).encode()
    for word in (
        b"Secret",
        b"Name One",
        b"\x01" * 16,
        b"01" * 16,
        b"film.mp4",
        b"leak",
        b"c" * 64,
        b"a" * 64,
    ):
        assert word not in everything, word


# ---------- a job on another computer ----------


def test_a_job_made_on_one_computer_is_on_the_other_with_its_track_and_checks(pc, mac, fake):
    path = pc.job()
    track = np.arange(480.0).reshape(2, 240)
    DiskMemo(pc.cache).put_track("a" * 64, "fps=24/1", track)
    checks_log(path).write_text('{"date": "1", "verdict": "match"}\n', encoding="utf-8")
    sent = pc.sync()
    assert sent.saved == {path: Saved.COMPLETE} and not sent.pulled and not sent.problems
    got = mac.sync()
    (p,) = got.pulled
    assert p.manifest.is_relative_to(mac.online) and p.manifest.name == "Film.manifest.json"
    assert p.manifest.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
    assert p.created == "2026-12-25T10:00:00+03:00" and got.saved == {p.manifest: Saved.COMPLETE}
    assert checks_log(p.manifest).read_text(encoding="utf-8") == checks_log(path).read_text(encoding="utf-8")
    memo = DiskMemo(mac.cache)
    m = Manifest.load(p.manifest)
    for sha, chain in ((m.source_sha256, m.chain), (m.reference["plain_sha256"], m.reference["chain"])):
        assert np.array_equal(memo.known_track(sha, chain), track), (
            "read by a search with or without the film"
        )
    assert not any(k.startswith("refs/") and m == "GET" for m, k in fake.log), "no film is fetched for a list"
    vault.fetch_reference(mac.access, p.manifest)
    assert (p.manifest.parent / "Film.reference").read_bytes() == b"sealed film"


def test_a_sync_with_nothing_new_sends_nothing(pc, mac, fake):
    pc.job()
    pc.sync()
    mac.sync()
    for who in (pc, mac):
        fake.log.clear()
        got = who.sync()
        assert not got.pulled and {m for m, _ in fake.log} == {"GET"}
        assert all(k.startswith("?") for _, k in fake.log), "only lists are read"


def test_two_jobs_of_one_name_from_two_computers_are_both_kept(pc, mac):
    a, b = pc.job(key=b"1" * 32), mac.job(key=b"2" * 32)
    pc.sync()
    mac.sync()
    pc.sync()
    assert {Manifest.load(j.manifest).key_hex for j in pc.jobs} == {(b"1" * 32).hex(), (b"2" * 32).hex()}
    assert {Manifest.load(j.manifest).key_hex for j in mac.jobs} == {(b"1" * 32).hex(), (b"2" * 32).hex()}
    assert Manifest.load(a).key_hex == (b"1" * 32).hex() and Manifest.load(b).key_hex == (b"2" * 32).hex()


def test_a_job_is_listed_only_after_its_film_is_there(pc, mac, fake):
    path = pc.job()
    fake.fail = lambda m, k, q: 403 if m == "PUT" and k.startswith("refs/") else None
    got = pc.sync()
    assert got.saved == {path: Saved.NOT_YET} and got.problems
    assert not any(k.startswith("jobs/") for k in fake.objects) and not mac.sync().pulled
    fake.fail = lambda m, k, q: None
    assert pc.sync().saved == {path: Saved.COMPLETE} and mac.sync().pulled


def test_a_damaged_or_missing_reference_is_never_said_to_be_saved(pc, fake):
    path = pc.job()
    (pc.keys / "Film.reference").write_bytes(b"sealed filn")
    assert pc.sync().saved == {path: Saved.NOT_YET}
    (pc.keys / "Film.reference").unlink()
    assert pc.sync().saved == {path: Saved.NOT_YET} and not any(k.startswith("refs/") for k in fake.objects)


def test_a_job_with_no_reference_is_saved_as_its_key_alone_and_a_later_one_replaces_it(pc, mac, fake):
    path = pc.job(reference=None)
    assert pc.sync().saved == {path: Saved.KEY_ONLY}
    (p,) = mac.sync().pulled
    assert Manifest.load(p.manifest).reference is None
    first = dict(fake.objects)
    pc.jobs.clear()
    pc.job(reference=b"made later")
    assert pc.sync().saved == {path: Saved.COMPLETE}
    again = mac.sync()
    assert not again.pulled and again.saved == {p.manifest: Saved.COMPLETE}
    assert Manifest.load(p.manifest).reference["size"] == len(b"made later")
    assert all(fake.objects[k] == v for k, v in first.items()), "nothing online is written over"
    assert not [m for m, _ in fake.log if m == "DELETE"]


def test_checks_made_on_both_computers_meet_once_each(pc, mac):
    path = pc.job()
    pc.sync()
    p = mac.sync().pulled[0].manifest
    checks_log(path).write_text('{"date": "1"}\n', encoding="utf-8")
    checks_log(p).write_text('{"date": "2"}\n', encoding="utf-8")
    for who in (pc, mac, pc, mac):
        who.sync()
    for f in (path, p):
        assert sorted(checks_log(f).read_text(encoding="utf-8").splitlines()) == [
            '{"date": "1"}',
            '{"date": "2"}',
        ]


def test_a_job_taken_out_here_stays_out_here_and_stays_online(pc, mac, fake):
    pc.job()
    pc.sync()
    p = mac.sync().pulled[0]
    before = dict(fake.objects)
    mac.jobs.clear()
    shutil.rmtree(p.manifest.parent)
    assert not mac.sync().pulled and fake.objects == before


def test_one_unreadable_job_online_is_its_own_problem(pc, mac, fake):
    pc.job("One", key=b"1" * 32)
    pc.job("Two", key=b"2" * 32)
    pc.sync()
    bad = next(k for k in fake.objects if k.startswith("jobs/"))
    fake.objects[bad] = b"not ours"
    got = mac.sync()
    assert len(got.pulled) == 1 and len(got.problems) == 1


def test_a_job_name_from_online_never_leaves_its_folder(pc, mac):
    path = pc.job()
    m = Manifest.load(path)
    m.job = "..\\..\\evil/../x"
    m.save(path)
    pc.sync()
    (p,) = mac.sync().pulled
    assert p.manifest.resolve().is_relative_to(mac.online.resolve()) and p.manifest.exists()


def test_a_fetched_reference_that_is_not_the_jobs_is_not_kept(pc, mac, fake):
    pc.job()
    pc.sync()
    p = mac.sync().pulled[0].manifest
    ref = next(k for k in fake.objects if k.startswith("refs/"))
    fake.objects[ref] = b"sealed filn"
    with pytest.raises(s3.BucketError) as e:
        vault.fetch_reference(mac.access, p)
    assert e.value.why is s3.Why.DAMAGED
    assert [f.name for f in p.parent.iterdir()] == [p.name]


def test_a_job_fetched_by_a_sync_that_was_then_cut_off_is_still_brought_to_the_list(pc, mac, fake):
    pc.job("One", b"1" * 32)
    pc.job("Two", b"2" * 32, reference=b"another film")
    pc.sync()
    got = []

    def watch(method, key, _query):
        if method == "GET" and key.startswith("jobs/"):
            got.append(key)

    fake.fail = watch
    with pytest.raises(Cancelled):
        vault.sync(vault.SyncRequest(mac.access, (), mac.cache, mac.online), cancel=Stop(got))
    fake.fail = lambda m, k, q: None
    assert len(mac.sync().pulled) == 2, "the first one too, which the window never heard of"
    mac.sync()
    assert not mac.sync().pulled


class Stop:
    """Cancels as soon as one job was fetched."""

    def __init__(self, got):
        self.got = got

    def is_set(self) -> bool:
        return len(self.got) >= 1


def test_the_recovery_key_opens_a_vault_whose_passphrase_slot_is_damaged(conn, fake):
    access, recovery = vault.create(conn, PASS)
    d = json.loads(fake.objects["vault.json"])
    d["slots"][0]["nonce"] = "not hex"
    fake.objects["vault.json"] = json.dumps(d).encode()
    assert vault.sign_in(conn, recovery) == access
    with pytest.raises(vault.VaultError) as e:
        vault.sign_in(conn, PASS)
    assert e.value.why is vault.Why.DAMAGED


def test_a_code_made_with_the_recovery_key_opens_however_it_is_typed(conn):
    recovery = vault.create(conn, PASS)[1]
    code = vault.sign_in_code(conn, recovery)
    assert vault.read_code(code, recovery.lower().replace("-", " ")) == conn


def test_an_older_key_file_in_the_keys_folder_learns_of_the_reference_online(pc, mac, tmp_path):
    path = pc.job(reference=None)
    late = Computer(tmp_path / "late", pc.access)
    here = late.keys / "Film.manifest.json"
    m = Manifest.load(path)
    m.source = "another place/film.mp4"
    m.save(here)
    late.jobs.append(vault.LocalJob(here, "x"))
    pc.jobs.clear()
    pc.job(reference=b"made later")
    pc.sync()
    assert late.sync().saved[here] is Saved.COMPLETE
    assert Manifest.load(here).reference["size"] == len(b"made later")
    assert Manifest.load(here).source == "another place/film.mp4", "only the reference is taken"
    vault.fetch_reference(late.access, here)
    assert Manifest.load(mac.sync().pulled[0].manifest).reference, "and does not take its place there"


def test_a_job_saved_before_its_track_was_known_gets_one(pc, mac, monkeypatch, tmp_path):
    from contextlib import nullcontext

    path = pc.job()
    m = Manifest.load(path)
    monkeypatch.setattr(vault, "opened", lambda p: nullcontext(tmp_path / "film.mp4"))
    monkeypatch.setattr(vault, "activity_track", lambda p, chain, tick: np.ones((2, 240), np.float32))
    real, vault._Sync._send_track = vault._Sync._send_track, lambda self, *a: None
    try:
        pc.sync()
        mac.sync()
    finally:
        vault._Sync._send_track = real
    pc.sync()
    mac.sync()
    assert DiskMemo(mac.cache).known_track(m.source_sha256, m.chain).shape == (2, 240)


def test_a_damaged_check_online_holds_back_neither_its_job_nor_the_other_checks(pc, mac, fake):
    path = pc.job()
    checks_log(path).write_text('{"a": 1}\n{"a": 2}\n', encoding="utf-8")
    pc.sync()
    bad = next(k for k in fake.objects if k.startswith("checks/"))
    fake.objects[bad] = b"noise"
    got = mac.sync()
    assert len(got.pulled) == 1 and got.problems
    assert len(checks_log(got.pulled[0].manifest).read_text(encoding="utf-8").splitlines()) == 1


def test_a_reference_made_while_a_sync_sends_another_job_goes_up_at_the_next_one(pc, mac, fake):
    second = pc.job("Second", b"2" * 32, reference=None)
    pc.sync()
    pc.jobs.clear()
    pc.job("First", b"1" * 32)
    pc.jobs.append(vault.LocalJob(second, "x"))
    made = []

    def make_reference_now(method, key, _query):
        if method == "PUT" and key.startswith("refs/") and not made:
            made.append(1)
            jobs = list(pc.jobs)
            pc.job("Second", b"2" * 32, reference=b"made during the sync")
            pc.jobs[:] = jobs

    fake.fail = make_reference_now
    pc.sync()
    assert made
    assert pc.sync().saved[second] is Saved.COMPLETE
    got = {Manifest.load(p.manifest).job: Manifest.load(p.manifest) for p in mac.sync().pulled}
    assert got["Second"].reference is not None, "what is said to be online is online"


def test_a_damaged_track_online_hides_no_job(pc, mac, fake):
    m = Manifest.load(pc.job())
    DiskMemo(pc.cache).put_track(m.source_sha256, m.chain, np.ones((2, 240), np.float32))
    pc.sync()
    fake.objects[next(k for k in fake.objects if k.startswith("tracks/"))] = b"noise"
    got = mac.sync()
    assert len(got.pulled) == 1 and got.problems
