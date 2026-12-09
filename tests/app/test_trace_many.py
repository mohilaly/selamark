"""Several suspect files at once on the Trace page: they are traced one after another, a list says
for each file who it names, and picking a file shows its own answer. One file is as it always was."""

import threading
from pathlib import Path

import pytest
from conftest import InlineEngine, wait_idle
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent

from selamark_app import trace_page
from selamark_app.model import (
    Answer,
    Failed,
    Film,
    Finished,
    Phase,
    Problem,
    ProblemKind,
    ScoreRow,
    SearchOutcome,
    TraceOutcome,
    Tried,
    Verdict,
)

M = Path("jobA.manifest.json")


def named(who: str) -> SearchOutcome:
    rows = (ScoreRow("r001", who, 9.0, 0.9, -12.0, True), ScoreRow("r002", "Somebody Else", 0.1, 0.5, -0.2))
    t = TraceOutcome(Verdict.MATCH, (who,), rows, 9.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 1)
    return SearchOutcome(
        Answer.MATCH,
        (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH),),
        1,
        1e-6,
        M,
        t,
        suspect_sha256="ab" * 32,
    )


def nothing() -> SearchOutcome:
    return SearchOutcome(
        Answer.OTHER_FILM, (Tried(M, "jobA", Film.OTHER),), 0, 1e-6, suspect_sha256="cd" * 32
    )


@pytest.fixture
def searches(monkeypatch):
    """Searches on the Trace page end as `answers` says for each file's name, in this process. A
    file named in `held` waits until the test lets it go (`held[name].set()`)."""
    answers: dict[str, SearchOutcome | str] = {}
    held: dict[str, threading.Event] = {}
    asked: list[str] = []
    deaf: set[str] = set()  # files whose search is past stopping: it ends with its answer all the same

    def run_search(req, q, cancel) -> None:
        name = req.suspect.name
        asked.append(name)
        gate = held.get(name)
        while gate is not None and not gate.wait(0.02):
            if cancel.is_set() and name not in deaf:
                from selamark_app.model import CancelledEv

                return q.put(CancelledEv())
        a = answers[name]
        q.put(Failed(Problem(ProblemKind.GENERAL, a)) if isinstance(a, str) else Finished(a))

    monkeypatch.setattr(trace_page, "EngineProcess", InlineEngine)
    monkeypatch.setattr(trace_page, "run_search", run_search)
    run_search.deaf = deaf
    return answers, held, asked


def page(window, monkeypatch):
    w = window()
    w.show_page(1)
    t = w.trace
    monkeypatch.setattr(t, "jobs", lambda: ("a job",))  # a search needs a job to look in; the fake reads none
    return w, t


def said(t) -> list[tuple[str, str]]:
    """What the list shows: each file's name and what is said of it."""
    return [
        (t.files_view.item(i).text(), t.files_view.item(i).data(trace_page.SAID))
        for i in range(t.files_view.count())
    ]


def test_several_files_are_traced_one_after_another_and_each_says_who(
    window, fake_source, searches, monkeypatch, qtbot, tmp_path
):
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a, b, c = fake_source("shot A.mp4"), fake_source("shot B.mp4"), fake_source("shot C.mp4")
    answers.update({a.name: named("Name One"), b.name: named("Name Two"), c.name: nothing()})
    held.update({p.name: threading.Event() for p in (a, b, c)})

    assert t.load_suspects([a, b, c])
    assert t.files_view.isVisible() and t.drop.full_title == "3 files"
    assert said(t) == [("shot A.mp4", "Tracing…"), ("shot B.mp4", "Waiting"), ("shot C.mp4", "Waiting")]
    assert t.driver.busy and "File 1 of 3" in t.bar.stage.text()
    assert t.suspect.path == a and t.steps.isVisible(), "the page shows the file being traced"

    held[a.name].set()
    qtbot.waitUntil(lambda: said(t)[1][1] == "Tracing…", timeout=5_000)
    assert said(t)[0] == ("shot A.mp4", "Match · Name One") and asked == [a.name, b.name], (
        "one at a time, in order"
    )
    assert t.suspect.path == b and "File 2 of 3" in t.bar.stage.text(), (
        "and the page follows the one being traced"
    )

    # A finished file can be looked at while the next is traced: its own card, its own report.
    t.files_view.setCurrentRow(0)
    assert t.suspect.path == a and t.card.isVisible() and not t.steps.isVisible()
    assert t.card.head.text() == "Name One" and t.suspect_facts.values["File"]._full == "shot A.mp4"
    assert t.pdf_btn.isEnabled() and t.result.suspect.path == a and t.outcome is answers[a.name]
    assert t.driver.busy and "File 2 of 3" in t.bar.stage.text() and t.cancel_btn.isEnabled()
    t.files_view.setCurrentRow(2)
    assert t.suspect.path == a, "a file still waiting has nothing to show: the page stays where it was"

    held[b.name].set()
    held[c.name].set()
    wait_idle(qtbot, t)
    assert said(t) == [
        ("shot A.mp4", "Match · Name One"),
        ("shot B.mp4", "Match · Name Two"),
        ("shot C.mp4", "Not our film"),
    ]
    assert t.suspect.path == a, "the page stays on the file that was picked"
    assert t.bar.stage.text() == "3 files traced: 2 name someone"
    from PySide6.QtWidgets import QLabel

    before = [lb for lb in t.card.findChildren(QLabel) if "on this computer" in lb.text()]
    t.files_view.setCurrentRow(1)
    assert t.card.head.text() == "Name Two" and t.outcome is answers[b.name]
    assert before and all(lb.isHidden() for lb in before), (
        "the jobs listed for the file before are off the card at once"
    )
    pdf = t.export_pdf(tmp_path / "b.pdf")
    assert pdf is not None and pdf.read_bytes()[:5] == b"%PDF-"
    t.files_view.setCurrentRow(2)
    assert t.card.isVisible() and t.card.badge.text() == "NOT OUR FILM" and t.suspect.path == c

    # Trace searches for every file again.
    asked.clear()
    assert t.trace()
    wait_idle(qtbot, t)
    assert asked == [a.name, b.name, c.name] and [s for _, s in said(t)][0] == "Match · Name One"


def test_one_file_is_as_it_always_was(window, fake_source, searches, monkeypatch, qtbot):
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a = fake_source("only.mp4")
    answers[a.name] = named("Name One")
    assert t.load_suspect(a)
    wait_idle(qtbot, t)
    assert not t.files_view.isVisible(), "no list for one file"
    assert t.drop.full_title == "only.mp4" and t.card.head.text() == "Name One"
    assert t.driver.run.phase is Phase.DONE and t.bar.stage.text() == "Trace finished"
    b = fake_source("next.mp4")
    answers[b.name] = nothing()
    assert t.load_suspect(b)
    wait_idle(qtbot, t)
    assert [f.facts.path for f in t.files] == [b], "another file takes the first one's place"
    assert t.card.badge.text() == "NOT OUR FILM"


def test_a_file_that_fails_does_not_stop_the_others_and_cancel_leaves_the_rest(
    window, fake_source, searches, monkeypatch, qtbot, tmp_path
):
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a, b, c = fake_source("one.mp4"), fake_source("two.mp4"), fake_source("three.mp4")
    missing = tmp_path / "gone.mp4"
    answers.update({a.name: "The file could not be read.", b.name: named("Name Two"), c.name: nothing()})
    held[b.name] = threading.Event()

    def facts(path, real=trace_page.engine.clip_facts):
        if Path(path) == missing:
            raise OSError("no such file")
        return real(path)

    monkeypatch.setattr(trace_page.engine, "clip_facts", facts)

    assert t.load_suspects([a, missing, b, c])
    assert "gone.mp4" in t.suspect_msg.text.text(), "a file that cannot be opened is named, and left out"
    qtbot.waitUntil(lambda: said(t)[1][1] == "Tracing…", timeout=5_000)
    assert said(t)[0] == ("one.mp4", "Could not be traced")
    t.files_view.setCurrentRow(0)
    assert (
        "could not be read" in t.result_msg.text.text()
        and not t.card.isVisible()
        and not t.pdf_btn.isEnabled()
    )
    t.cancel()
    wait_idle(qtbot, t)
    assert said(t) == [
        ("one.mp4", "Could not be traced"),
        ("two.mp4", "Not traced"),
        ("three.mp4", "Not traced"),
    ]
    assert asked == [a.name, b.name], "nothing is started after a cancel"
    assert t.trace_btn.isEnabled() and not t.driver.busy


def test_a_stop_asked_for_holds_when_the_search_still_ends_with_its_answer(
    window, fake_source, searches, monkeypatch, qtbot
):
    """Cancel, or Stop and Quit, pressed when the search going on is past stopping: it ends with its
    answer, not with "cancelled". The next file was started all the same, and so was the one after."""
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a, b, c = fake_source("k1.mp4"), fake_source("k2.mp4"), fake_source("k3.mp4")
    answers.update({a.name: named("Name One"), b.name: named("Name Two"), c.name: nothing()})
    held[a.name] = threading.Event()
    trace_page.run_search.deaf.add(a.name)
    assert t.load_suspects([a, b, c])
    t.driver.cancel()  # as Stop and Quit asks: of the driver, not of the page
    held[a.name].set()
    wait_idle(qtbot, t)
    assert asked == [a.name], "no file is started after a stop was asked for"
    assert said(t) == [("k1.mp4", "Match · Name One"), ("k2.mp4", "Not traced"), ("k3.mp4", "Not traced")]
    assert t.bar.stage.text() == "1 file traced: 1 names someone; 2 not traced" and t.trace_btn.isEnabled()
    assert t.trace()  # and the stop is not remembered: Trace searches for all of them
    wait_idle(qtbot, t)
    assert [x for _, x in said(t)] == ["Match · Name One", "Match · Name Two", "Not our film"]


def test_relink_waits_for_the_search_going_on(window, fake_source, searches, monkeypatch, qtbot, tmp_path):
    """Relink Original on a finished file while another was traced recorded the original and then
    searched for nothing, without a word."""
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a, b = fake_source("n1.mp4"), fake_source("n2.mp4")
    gap = SearchOutcome(
        Answer.NEEDS_ORIGINAL,
        (
            Tried(
                M,
                "jobA",
                Film.NO_ORIGINAL,
                problem=Problem(ProblemKind.MISSING_ORIGINAL, "The original video is not at x.mp4."),
            ),
        ),
        0,
        1e-6,
        M,
        suspect_sha256="ef" * 32,
    )
    answers.update({a.name: gap, b.name: nothing()})
    held[b.name] = threading.Event()
    assert t.load_suspects([a, b])
    qtbot.waitUntil(lambda: said(t)[1][1] == "Tracing…", timeout=5_000)
    t.files_view.setCurrentRow(0)
    assert t.card.badge.text() == "NEEDS THE ORIGINAL" and not t.card.relink_btn.isEnabled()
    changed = []
    t.entry_changed.connect(changed.append)
    t.relink(tmp_path / "film.mp4", M)
    assert not changed and "Another file is being traced" in t.result_msg.text.text()
    held[b.name].set()
    wait_idle(qtbot, t)
    assert t.card.relink_btn.isEnabled()


def test_an_engine_that_cannot_be_started_is_that_files_failure_and_the_rest_go_on(
    window, fake_source, searches, monkeypatch, qtbot
):
    """A file's name must never stand over another file's answer: when the engine for the second
    file cannot be started, that file says so, and the third is still traced."""
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a, b, c = fake_source("s1.mp4"), fake_source("s2.mp4"), fake_source("s3.mp4")
    answers.update({a.name: named("Name One"), c.name: named("Name Three")})

    class FailsFor(InlineEngine):
        def start(self) -> None:
            if self.request.suspect == b:
                raise OSError("no engine to be had")
            super().start()

    monkeypatch.setattr(trace_page, "EngineProcess", FailsFor)
    busy = []
    t.busy_changed.connect(busy.append)
    assert t.load_suspects([a, b, c])
    wait_idle(qtbot, t)
    assert said(t) == [
        ("s1.mp4", "Match · Name One"),
        ("s2.mp4", "Could not be traced"),
        ("s3.mp4", "Match · Name Three"),
    ]
    assert busy and busy[-1] is False and t.trace_btn.isEnabled(), "the page is free again"
    assert t.suspect.path == c and t.card.head.text() == "Name Three"
    t.files_view.setCurrentRow(1)
    assert t.suspect.path == b and not t.card.isVisible() and t.result is None and not t.pdf_btn.isEnabled()
    assert t.result_msg.isVisibleTo(t) and t.result_msg.text.text(), "and it says why"
    # the only file, and no engine: it says so and the page is not left busy
    assert t.load_suspect(b)
    assert not t.driver.busy and said(t) == [("s2.mp4", "Could not be traced")] and t.result_msg.text.text()
    assert t.bar.stage.text() == "Trace stopped: see the message" and t.trace_btn.isEnabled()


def test_several_files_can_be_dropped_or_chosen_together(window, fake_source, searches, monkeypatch, qtbot):
    answers, held, asked = searches
    w, t = page(window, monkeypatch)
    a, b = fake_source("d1.mp4"), fake_source("d2.mp4")
    answers.update({a.name: named("Name One"), b.name: named("Name Two")})
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(a)), QUrl.fromLocalFile(str(b))])
    t.drop.dropEvent(
        QDropEvent(
            QPointF(5, 5),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    wait_idle(qtbot, t)
    assert said(t) == [("d1.mp4", "Match · Name One"), ("d2.mp4", "Match · Name Two")]
    monkeypatch.setattr(trace_page.QFileDialog, "getOpenFileNames", lambda *a_, **k: ([str(b), str(a)], ""))
    t.browse_suspect()
    wait_idle(qtbot, t)
    assert [n for n, _ in said(t)] == ["d2.mp4", "d1.mp4"], "the browse window takes several files too"


def test_two_real_leaks_are_traced_in_turn_each_with_its_own_evidence(qtbot, window, media, tmp_path):
    """The real engine, twice in a row: each file names its own person, and Show Evidence opens the
    pictures of the file that is picked."""
    from conftest import reencode

    w = window()
    m, t = w.mark, w.trace
    assert m.load_source(media["clip"])
    m.job_name.setText("many")
    m.add_names(["Name One", "Name Two"])
    assert m.render(), m.rows_msg.text.text()
    wait_idle(qtbot, m)
    job = m.outcome
    w.show_page(1)
    one = reencode(job.copies[0], tmp_path / "leak one.mp4", "-vf", "scale=480:-2")
    two = reencode(job.copies[1], tmp_path / "leak two.mp4", "-vf", "scale=480:-2")
    assert t.load_suspects([one, two])
    wait_idle(qtbot, t)
    assert said(t) == [("leak one.mp4", "Match · Name One"), ("leak two.mp4", "Match · Name Two")]
    assert t.bar.stage.text() == "2 files traced: 2 name someone" and t.suspect.path == two
    t.card.evidence_btn.setChecked(True)
    assert t.evidence.isVisible() and "leak two.mp4" in t.pair.left_title.text()
    t.files_view.setCurrentRow(0)
    assert t.card.head.text() == "Name One" and not t.evidence.isVisible(), (
        "each answer starts with its evidence shut"
    )
    t.card.evidence_btn.setChecked(True)
    assert t.evidence.isVisible() and "leak one.mp4" in t.pair.left_title.text()
    assert t.chart.standings[0].name == "Name One" and t.chart.standings[0].named
