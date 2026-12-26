"""The PDF report on its own, without video: what it says for each answer, the suspect's
fingerprint on every page one, the pages it keeps together, and a write that fails out loud."""

from fractions import Fraction
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from selamark_app import report
from selamark_app.model import (
    Answer,
    ClipFacts,
    Film,
    Problem,
    ProblemKind,
    ScoreRow,
    SearchOutcome,
    TraceOutcome,
    Tried,
    Verdict,
)

SHA = "ab" * 32
M = Path("jobA.manifest.json")


def facts() -> ClipFacts:
    return ClipFacts(Path("found.mp4"), 64, 36, Fraction(24), 10.0, 240, False, None, False, 64)


def match(**kw) -> TraceOutcome:
    rows = (ScoreRow("r001", "Name One", 9.0, 0.9, -12.0, True), ScoreRow("r002", "Name Two", 0.1, 0.5, -0.2))
    return TraceOutcome(Verdict.MATCH, ("Name One",), rows, 9.0, 40, 40, 240, 1.0, 1e-6, 1, {}, 1, **kw)


def exact() -> TraceOutcome:
    return TraceOutcome(
        Verdict.EXACT,
        ("Name One",),
        (ScoreRow("r001", "Name One", exact=True, accused=True),),
        0.0,
        0,
        40,
        0,
        1.0,
        1e-6,
        1,
        {},
        1,
    )


@pytest.mark.parametrize(
    "o",
    [
        SearchOutcome(Answer.OTHER_FILM, (Tried(M, "jobA", Film.OTHER),), 0, 1e-6, suspect_sha256=SHA),
        SearchOutcome(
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
            suspect_sha256=SHA,
        ),
        SearchOutcome(Answer.NOT_OURS, (Tried(M, "jobA"),), 0, 1e-6, M, source_file=True, suspect_sha256=SHA),
        SearchOutcome(
            Answer.MATCH,
            (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH),),
            1,
            1e-6,
            M,
            match(),
            suspect_sha256=SHA,
        ),
    ],
    ids=lambda o: o.answer.value,
)
def test_every_report_names_the_suspects_fingerprint(qapp, o):
    """Only reports with a mark read carried the suspect's SHA-256."""
    assert SHA in report.report_html(report.Report(o, None, facts()))


def test_a_report_says_when_the_original_used_is_not_the_jobs(qapp):
    """With "use originals that differ" on, the card and the PDF said nothing of it."""
    from selamark_app.answer import words

    o = SearchOutcome(
        Answer.MATCH,
        (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH, differs=True),),
        1,
        1e-6,
        M,
        match(),
        suspect_sha256=SHA,
    )
    w = words(o, None)
    assert "not the file its copies were made from" in w.how, w.how
    assert "not the file its copies were made from" in report.report_html(report.Report(o, None, facts()))


def picture(w: int = report.PAGE_W, h: int = 160) -> QImage:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#808080"))
    return img


def test_an_exact_copy_report_rests_on_its_fingerprint_alone(qapp):
    """An exact copy's report showed the hidden mark and said the verdict rests on the
    statistics; it rests on the file's SHA-256 alone."""
    o = SearchOutcome(
        Answer.EXACT, (Tried(M, "jobA", verdict=Verdict.EXACT),), 0, 1e-6, M, exact(), suspect_sha256=SHA
    )
    pics = report.Pictures(
        picture(320),
        picture(320),
        "00:00:01:00",
        "00:00:01:00",
        picture(320),
        picture(),
        picture(),
        "Name One",
    )
    html = report.report_html(report.Report(o, None, facts(), pics))
    assert "statistics" not in html and "The hidden mark" not in html and "mark.png" not in html


def test_a_report_that_cannot_be_written_says_so(qapp, tmp_path):
    """A PDF that could not be written was reported saved."""
    o = SearchOutcome(Answer.OTHER_FILM, (Tried(M, "jobA", Film.OTHER),), 0, 1e-6, suspect_sha256=SHA)
    with pytest.raises(OSError):
        report.write_pdf(tmp_path / "no such folder" / "r.pdf", report.Report(o, None, facts()))
    good = report.write_pdf(tmp_path / "r.pdf", report.Report(o, None, facts()))
    assert good.read_bytes()[:5] == b"%PDF-"


def test_a_heading_stays_on_the_page_of_its_picture(qapp):
    """ "Evidence along the film" could end a page with its chart on the next. However long
    the list of jobs above it, every heading starts the page its picture is on, and a picture's
    caption stays on its page too."""
    from selamark_app import theme

    theme.apply(qapp)  # the app's own fonts: the pages break where the app's do
    pics = report.Pictures(
        picture(320, 180),
        picture(320, 180),
        "00:00:01:00",
        "00:00:01:00",
        picture(320, 180),
        picture(h=150),
        picture(h=220),
        "Name One",
        picture(320, 180),
        picture(h=120),
        "38 of the 40 bits read from this file are the ones the copy made for Name One carries.",
        "Name One",
    )
    seen = set()
    for n in range(0, 60):
        tried = tuple(Tried(Path(f"job{i}.manifest.json"), f"job{i}", Film.OTHER) for i in range(n))
        o = SearchOutcome(
            Answer.MATCH,
            (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH),) + tried,
            1,
            1e-6,
            M,
            match(),
            suspect_sha256=SHA,
        )
        doc = report.document(report.Report(o, None, facts(), pics))
        h = doc.pageSize().height()
        b = doc.begin()
        while b.isValid():
            if b.text() in (
                "Evidence along the film",
                "The same moment in both files",
                "The hidden mark",
                "The hidden code",
                "Every recipient against the bar for naming",
            ):
                seen.add(b.text())
                below = b.next()
                if b.text() in ("Evidence along the film", "The hidden code"):
                    below = below.next()  # the picture's caption
                # where the lines are: a caption that did not fit the foot of a page is on the next
                top, end = report.block_span(doc, b)[0], report.block_span(doc, below)[1]
                assert int(top // h) == int((end - 1) // h), (n, b.text())
            b = b.next()
    assert "The hidden code" in seen


def test_folders_made_under_the_old_name_stay_in_use(tmp_path):
    """A person with copies in Videos/SELAMARK keeps one folder of them, not two; a new one gets
    Underprint."""
    from selamark_app.model import default_copies_dir, named_folder

    assert default_copies_dir(tmp_path, "win32") == tmp_path / "Videos" / "Underprint"
    assert default_copies_dir(tmp_path, "darwin") == tmp_path / "Movies" / "Underprint"
    assert named_folder(tmp_path, " Reports") == tmp_path / "Underprint Reports"
    for old in ("Videos/SELAMARK", "SELAMARK Reports"):
        (tmp_path / old).mkdir(parents=True)
    assert default_copies_dir(tmp_path, "win32") == tmp_path / "Videos" / "SELAMARK"
    assert named_folder(tmp_path, " Reports") == tmp_path / "SELAMARK Reports"


def test_export_says_what_to_do_when_its_folder_is_a_file(window, tmp_path, monkeypatch):
    """Export PDF Report made its folder outside the error handler: a file where the folder
    should be stopped it with an error, and no message."""
    from selamark_app import trace_page
    from selamark_app.model import Phase, Run, SearchRequest

    blocked = tmp_path / "Underprint Reports"
    blocked.write_text("a file, not a folder", encoding="utf-8")
    monkeypatch.setattr(trace_page, "reports_folder", lambda store: blocked)
    t = window().trace
    o = SearchOutcome(Answer.OTHER_FILM, (Tried(M, "jobA", Film.OTHER),), 0, 1e-6, suspect_sha256=SHA)
    t.files = [
        trace_page.Suspect(
            facts(), SearchRequest(Path("found.mp4"), (), tmp_path / "cache"), Run(Phase.DONE, outcome=o)
        )
    ]
    t.shown = t.files[0]
    assert t.export_pdf() is None
    said = t.result_msg.text.text()
    assert (
        t.result_msg.isVisibleTo(t) and str(blocked) in said and "Choose a folder you can write to" in said
    ), said


def not_found() -> TraceOutcome:
    rows = (ScoreRow("r001", "Name One", 0.3, 0.51, -0.4), ScoreRow("r002", "Name Two", -0.1, 0.5, -0.1))
    return TraceOutcome(Verdict.NOT_FOUND, (), rows, 1.2, 40, 40, 240, 1.0, 1e-6, 1, {}, 1)


def test_the_report_says_only_what_each_answer_holds(qapp):
    """'How sure gives this answer's own odds' on reports with no odds; a statistics table on
    an exact copy's report; and the picture of a file where no mark was found headed 'The hidden
    mark'."""
    from selamark_app.model import BOUND_HEAD

    pics = report.Pictures(
        picture(320),
        picture(320),
        "00:00:01:00",
        "00:00:01:00",
        picture(320),
        picture(),
        picture(),
        "Name One",
    )
    none = SearchOutcome(
        Answer.NOT_OURS,
        (Tried(M, "jobA", Film.SAME, 20.0, Verdict.NOT_FOUND),),
        1,
        1e-6,
        M,
        not_found(),
        suspect_sha256=SHA,
    )
    html = report.report_html(report.Report(none, None, facts(), pics))
    assert "own figure" not in html and "own odds" not in html
    assert "<h3>Difference from the original</h3>" in html and "The hidden mark" not in html
    assert "no mark of ours was found" in html
    hit = SearchOutcome(
        Answer.MATCH,
        (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH),),
        1,
        1e-6,
        M,
        match(),
        suspect_sha256=SHA,
    )
    html = report.report_html(report.Report(hit, None, facts(), pics))
    assert "How sure gives this answer's own figure" in html and "<h3>The hidden mark</h3>" in html
    ex = SearchOutcome(
        Answer.EXACT, (Tried(M, "jobA", verdict=Verdict.EXACT),), 0, 1e-6, M, exact(), suspect_sha256=SHA
    )
    html = report.report_html(report.Report(ex, None, facts()))
    assert (
        "All recipients of this job" not in html and BOUND_HEAD not in html and "class='scores'" not in html
    )


def test_the_chart_caption_stands_alone_where_how_sure_has_no_figure(qapp):
    """The standings caption of a report where no mark was found said "as How sure
    gives it", but How sure there reads "Nobody named, nobody cleared": no figure to point to."""
    import re

    pics = report.Pictures(
        picture(320),
        picture(320),
        "00:00:01:00",
        "00:00:01:00",
        picture(320),
        picture(),
        picture(),
        "Name One",
    )
    none = SearchOutcome(
        Answer.NOT_OURS,
        (Tried(M, "jobA", Film.SAME, 20.0, Verdict.NOT_FOUND),),
        1,
        1e-6,
        M,
        not_found(),
        suspect_sha256=SHA,
    )
    html = report.report_html(report.Report(none, None, facts(), pics))
    caption = re.search(
        r"Every recipient against the bar for naming</h3>.*?<p class='cap'>(.*?)</p>", html, re.S
    )[1]
    assert "How sure" not in caption and "jobs read" not in caption and "every job read" not in caption, (
        caption
    )
    assert caption.startswith(
        "Each bar: someone who never had that person's copy would score this high at most this often"
    ), caption
    hit = SearchOutcome(
        Answer.MATCH,
        (Tried(M, "jobA", Film.SAME, verdict=Verdict.MATCH),),
        1,
        1e-6,
        M,
        match(),
        suspect_sha256=SHA,
    )
    html = report.report_html(report.Report(hit, None, facts(), pics))
    caption = re.search(
        r"Every recipient against the bar for naming</h3>.*?<p class='cap'>(.*?)</p>", html, re.S
    )[1]
    assert "as How sure gives it" in caption, (
        "a match's How sure gives the figure: the caption may point to it"
    )
