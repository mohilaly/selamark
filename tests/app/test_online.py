"""Jobs online as the window shows them: sign in, jobs that come and go up by themselves, sign out, and
copies removed only when a trace no longer needs anything of them."""

import hashlib
import io
from dataclasses import replace
from pathlib import Path

import pytest
from fake_bucket import FakeBucket
from PySide6.QtCore import QFile, QSize, Qt

from sela_mark.checks import checks_log
from sela_mark.embed import Manifest, Recipient
from sela_mark.reference import seal
from selamark_app import credentials, engine, online, vault
from selamark_app.jobs_page import recent_checks
from selamark_app.model import Phase
from selamark_app.search import Job
from selamark_app.vault import Saved
from selamark_app.widgets import Sheet

PASS = "correct horse battery"


@pytest.fixture
def fake():
    b = FakeBucket()
    yield b
    b.close()


@pytest.fixture
def kept(monkeypatch):
    """The system's credential store, one per place, in memory."""
    store: dict[Path, str] = {}
    monkeypatch.setattr(credentials, "keep", store.__setitem__)
    monkeypatch.setattr(credentials, "load", store.get)
    monkeypatch.setattr(credentials, "forget", lambda p: store.pop(p, None))
    return store


def make_job(root: Path, name: str = "Film", key: bytes = b"k" * 32):
    keys, out = root / "keys", root / "copies"
    keys.mkdir(parents=True, exist_ok=True)
    out.mkdir(exist_ok=True)
    buf = io.BytesIO()
    seal([b"small film"], buf, key)
    ref = buf.getvalue()
    (keys / f"{name}.reference").write_bytes(ref)
    (out / f"{name}_r001_NameOne.mp4").write_bytes(b"the copy")
    m = Manifest(
        2, name, key.hex(), str(root / "film.mp4"), "a" * 64, 1280, 720, "24", 240, 24, 900, [], {},
        [Recipient("r001", "Name One", f"{name}_r001_NameOne.mp4", hashlib.sha256(b"the copy").hexdigest())],
        chain="fps=24/1",
        reference=dict(file=f"{name}.reference", sha256=hashlib.sha256(ref).hexdigest(), size=len(ref),
                       plain_sha256=hashlib.sha256(b"small film").hexdigest(),
                       chain="setpts=PTS-STARTPTS,fps=24/1", width=640, height=360),
    )  # fmt: skip
    path = keys / f"{name}.manifest.json"
    m.save(path)
    return engine.entry_from_manifest(path, out)


def idle(qtbot, w):
    qtbot.waitUntil(lambda: not w.online.driver.busy and w.online.last is not None, timeout=20_000)


def fill(dlg, fake):
    for e, text in (
        (dlg.address, fake.endpoint),
        (dlg.bucket, fake.NAME),
        (dlg.key_id, fake.KEY_ID),
        (dlg.secret, fake.SECRET),
        (dlg.passphrase, PASS),
        (dlg.again, PASS),
    ):
        e.setText(text)


@pytest.fixture
def signed_in(window, make_store, tmp_path, fake, kept, qtbot):
    """A window signed in, with one job of its own, already online."""
    w = window(make_store("pc"))
    entry = make_job(tmp_path / "pc")
    w._job_made(entry)
    access, _ = vault.create(vault.Connection(fake.endpoint, fake.NAME, fake.KEY_ID, fake.SECRET), PASS)
    w.online.sign_in(online.Account(access, "code"))
    idle(qtbot, w)
    return w, entry


def test_the_whole_way_from_a_first_computer_to_a_second(
    window, make_store, tmp_path, fake, kept, qtbot, qapp
):
    pc = window(make_store("pc"))
    pc._job_made(make_job(tmp_path / "pc"))
    dlg = pc.open_online()
    assert not dlg.go.isEnabled()
    fill(dlg, fake)
    dlg.again.setText("something else")
    assert not dlg.go.isEnabled(), "the two passphrases must be the same"
    dlg.again.setText(PASS)
    dlg.start()
    qtbot.waitUntil(lambda: dlg.pages.currentIndex() == 1, timeout=20_000)
    recovery = dlg.recovery.text()
    dlg.reject()
    assert dlg.isVisible() and not dlg.done_btn.isEnabled(), "the recovery key is not passed by unread"
    dlg.kept.setChecked(True)
    dlg.done_btn.click()
    assert dlg.pages.currentIndex() == 2 and recovery not in dlg.recovery.text()
    idle(qtbot, pc)
    dlg.copy_code()
    code = qapp.clipboard().text()
    dlg.accept()
    assert PASS not in repr(kept) and fake.SECRET not in code

    mac = window(make_store("mac"))
    assert not mac.library.entries
    dlg = mac.open_online()
    dlg.which.setCurrentIndex(1)
    dlg.code.setPlainText(code)
    dlg.code_pass.setText("not the passphrase")
    dlg.start()
    qtbot.waitUntil(lambda: "does not open it" in dlg.msg.text.text(), timeout=20_000)
    dlg.code_pass.setText(PASS)
    dlg.start()
    qtbot.waitUntil(lambda: bool(mac.library.entries), timeout=20_000)
    (e,) = mac.library.entries
    assert e.job == "Film" and e.recipients == ("Name One",) and e.created == pc.library.entries[0].created
    assert e.manifest in {j.manifest for j in mac.trace.jobs()}, "a trace searches it"
    assert mac.jobs.model.data(mac.jobs.model.index(0, 8)) == "online" and mac.trace.fetch is not None
    dlg.accept()


def test_a_new_job_goes_online_by_itself(signed_in, tmp_path, fake, qtbot):
    w, entry = signed_in
    assert w.online.saved(entry.manifest) is Saved.COMPLETE
    n = sum(k.startswith("jobs/") for k in fake.objects)
    w.online.last = None
    w._job_made(make_job(tmp_path / "pc", "Second", b"2" * 32))
    idle(qtbot, w)
    assert sum(k.startswith("jobs/") for k in fake.objects) == n + 1


def test_the_sign_in_is_remembered_and_signing_out_leaves_only_this_computers_jobs(
    signed_in, window, make_store, tmp_path, fake, kept, qtbot
):
    pc, _ = signed_in
    mac = window(make_store("mac"))
    mac.online.sign_in(pc.online.account)
    qtbot.waitUntil(lambda: bool(mac.library.entries), timeout=20_000)
    own = make_job(tmp_path / "mac", "Own", b"3" * 32)
    mac._job_made(own)
    pulled = next(e for e in mac.library.entries if e.job == "Film")
    qtbot.waitUntil(lambda: not mac.online.driver.busy, timeout=20_000)
    again = window(make_store("mac"))
    assert again.online.signed_in and again.online.saved(pulled.manifest) is Saved.COMPLETE
    before = dict(fake.objects)
    again.online.sign_out()
    assert [e.job for e in again.library.entries] == ["Own"] and not pulled.manifest.exists()
    assert own.manifest.exists() and not kept.get(again.online.place) and again.trace.fetch is None
    assert all(fake.objects[k] == v for k, v in before.items())


def test_storage_out_of_reach_is_said_and_stops_nothing(signed_in, fake, qtbot):
    w, entry = signed_in
    fake.fail = lambda m, k, q: 403
    w.online.last = None
    w.online.sync()
    qtbot.waitUntil(lambda: bool(w.online.trouble), timeout=20_000)
    assert "refused SELAMARK's key" in w.online.words() and w.library.entries == (entry,)
    assert w.online.saved(entry.manifest) is Saved.COMPLETE, "what was found there last still holds"


def sheet_of(w) -> Sheet | None:
    return next((s for s in w.findChildren(Sheet) if s.isVisible()), None)


@pytest.fixture
def bin_(monkeypatch):
    gone = []
    monkeypatch.setattr(QFile, "moveToTrash", lambda p: (gone.append(Path(p).name), Path(p).unlink()))
    return gone


def test_copies_are_removed_once_the_job_is_online_and_after_a_yes(signed_in, bin_, qtbot):
    w, entry = signed_in
    copy = entry.copies_dir / "Film_r001_NameOne.mp4"
    w.jobs.remove_copies()
    qtbot.waitUntil(lambda: sheet_of(w) is not None, timeout=20_000)
    s = sheet_of(w)
    assert copy.exists() and "1 copy" in s.title.text() and "from any computer" in s.text.text()
    s.buttons["Remove Copies"].click()
    assert bin_ == [copy.name] and not copy.exists() and entry.manifest.exists()


def test_copies_are_not_offered_while_the_job_is_not_yet_online(signed_in, bin_, tmp_path, fake, qtbot):
    w, _ = signed_in
    fake.fail = lambda m, k, q: 403
    second = make_job(tmp_path / "pc", "Second", b"2" * 32)
    w._job_made(second)
    qtbot.waitUntil(lambda: bool(w.online.trouble), timeout=20_000)
    w.jobs.table.selectRow(0)
    assert w.jobs.selected() == second
    w.jobs.remove_copies()
    assert sheet_of(w) is None and "not online yet" in w.jobs.msg.text.text() and not bin_


def test_signed_out_copies_can_go_too_and_the_key_is_said_to_be_only_here(
    window, make_store, tmp_path, kept, bin_, qtbot
):
    w = window(make_store("pc"))
    entry = make_job(tmp_path / "pc")
    w._job_made(entry)
    w.jobs.remove_copies()
    qtbot.waitUntil(lambda: sheet_of(w) is not None, timeout=20_000)
    assert "only on this computer" in sheet_of(w).text.text()
    sheet_of(w).buttons["Cancel"].click()
    assert not bin_ and len(list(entry.copies_dir.iterdir())) == 1


def test_a_job_whose_reference_does_not_open_keeps_its_copies(
    window, make_store, tmp_path, kept, bin_, qtbot
):
    w = window(make_store("pc"))
    entry = make_job(tmp_path / "pc")
    ref = entry.manifest.parent / "Film.reference"
    ref.write_bytes(ref.read_bytes()[:-1] + b"\0")
    w._job_made(entry)
    w.jobs.remove_copies()
    qtbot.waitUntil(lambda: "not removed" in w.jobs.msg.text.text(), timeout=20_000)
    assert sheet_of(w) is None and not bin_


def test_in_the_smallest_window_every_tool_name_is_whole_or_an_icon(window, make_store, tmp_path, kept, qapp):
    w = window(make_store("pc"))
    w.show_page(2)
    for size, icons_alone in ((w.minimumSize(), True), (QSize(1920, 1000), False)):
        w.resize(size)
        qapp.processEvents()
        page = w.jobs
        tools = [
            page.reveal_btn,
            page.trace_btn,
            page.keys_btn,
            page.make_ref_btn,
            page.copies_btn,
            page.online_btn,
        ]
        assert all(t.width() >= t.sizeHint().width() for t in tools)
        assert (page.keys_btn.toolButtonStyle() is Qt.ToolButtonStyle.ToolButtonIconOnly) is icons_alone


def test_checks_are_listed_newest_first_whichever_computer_made_them(tmp_path):
    entry = make_job(tmp_path)
    lines = [
        f'{{"date": "2026-12-{d}T10:00:00", "suspect": "{d}.mp4", "verdict": "match"}}' for d in (20, 25, 22)
    ]
    checks_log(entry.manifest).write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert [ln.split()[2] for ln in recent_checks(entry)] == ["25.mp4", "22.mp4", "20.mp4"]


def test_signing_out_waits_for_a_trace(signed_in, monkeypatch):
    w, _ = signed_in
    dlg = w.open_online()
    monkeypatch.setattr(w.trace.driver, "run", replace(w.trace.driver.run, phase=Phase.RUNNING))
    dlg.ask_sign_out()
    assert sheet_of(dlg) is None and "trace" in dlg.state.text()
    dlg._sign_out()  # a trace that began while the question was open
    assert w.online.signed_in
    monkeypatch.undo()


def test_an_address_as_cloudflare_shows_it_is_taken_and_a_wrong_one_is_said(
    window, make_store, fake, kept, qtbot
):
    dlg = window(make_store("pc")).open_online()
    fill(dlg, fake)
    dlg.address.setText(f"{fake.endpoint}/{fake.NAME}")
    assert dlg.request().details[0] == fake.endpoint
    dlg.address.setText("my bucket")
    dlg.start()
    qtbot.waitUntil(lambda: "https://" in dlg.msg.text.text(), timeout=20_000)


def test_an_old_reference_is_fetched_again_when_the_job_has_a_new_one(tmp_path):
    from selamark_app.search import _Loaded, _References

    entry = make_job(tmp_path)
    j = _Loaded(Job(entry.manifest), Manifest.load(entry.manifest), tmp_path / "gone.mp4")
    refs = _References(None, None, fetch=lambda *a: None)
    assert not refs.online(j)
    (entry.manifest.parent / "Film.reference").write_bytes(b"an older one")
    assert refs.online(j)


def test_a_reference_that_does_not_open_is_fetched_once_more(tmp_path):
    from contextlib import ExitStack

    from selamark_app.search import DiskMemo, _Loaded, _References

    entry = make_job(tmp_path)
    ref = entry.manifest.parent / "Film.reference"
    good = ref.read_bytes()
    ref.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
    j = _Loaded(Job(entry.manifest), Manifest.load(entry.manifest), tmp_path / "gone.mp4")
    with ExitStack() as stack:
        refs = _References(stack, DiskMemo(tmp_path / "cache"), fetch=lambda *a: ref.write_bytes(good))
        assert refs.film(j).read_bytes() == b"small film"


def test_a_sync_leaves_the_chosen_job_chosen(signed_in, tmp_path):
    w, entry = signed_in
    w._job_made(make_job(tmp_path / "pc", "Second", b"2" * 32))
    w.jobs.table.selectRow(1)
    assert w.jobs.selected() == entry
    w.jobs.online_changed()
    assert w.jobs.selected() == entry


def test_signing_out_puts_away_the_evidence_drawn_from_an_online_job(signed_in, monkeypatch):
    w, _ = signed_in
    left = []
    monkeypatch.setattr(w.trace, "left", lambda: left.append(w.online.folder.exists()))
    w.online.sign_out()
    assert left
