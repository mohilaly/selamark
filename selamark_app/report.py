"""The trace report as a PDF: the answer in plain words (who, which copy, how sure, how found),
every job searched and what was found there, the pictures of the evidence (the two files side by
side, the hidden mark, the evidence along the film, every recipient against the bar), and every
score of the job that answered."""

from __future__ import annotations

import errno
import html
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QTextBlockFormat,
    QTextCursor,
    QTextDocument,
)

from sela_mark.checks import checks_log

from . import engine
from .answer import copy_files, earlier_text, shared_text, sound_detail, tried_text, words
from .evidence import counted
from .model import (
    BOUND_HEAD,
    PHONE_NOTE,
    Answer,
    ClipFacts,
    LibraryEntry,
    SearchOutcome,
    Verdict,
    breaks_at_separators,
    odds_text,
)
from .theme import ARABIC_FALLBACK, TONE, UI_FONT

PAGE_W = 640  # the text width at 96 dpi: A4 less 2 cm each side
DPI = 96  # the document's own units
PAGE = QSizeF(210 / 25.4 * DPI, 297 / 25.4 * DPI)  # A4
MARGIN = 2 / 2.54 * DPI  # 2 cm, as Qt keeps when it prints a document
MARK_NOTE = (
    "What the suspect file holds beyond the original at this moment, lined up and amplified 100 times "
    "so the invisible mark can be seen: warm where the file is brighter, cool where it is darker. "
    "It includes compression noise; the verdict rests on the statistics, not on this picture."
)
GIVEN_NOTE = (
    "The picture on the right is made from the job's key and the original alone: it is the mark that copy "
    "was given at this moment. At any one moment other copies can carry the same mark: the verdict rests on "
    "the statistics over the whole file, not on these pictures."
)
CODE_NOTE = (
    "A column for each step of the code around the moment shown above, a row for each part of the picture: "
    "the bit the copy was given (top), the bit read from the file (middle, fainter where it was read less "
    "clearly) and whether the two are the same (bottom: green the same, red not). Orange is 1, blue is 0. "
    "The orange frame marks the moment shown above."
)
CODE_NOTE_EXACT = (
    "A column for each step of the code around the moment shown above, a row for each part of the "
    "picture. Orange is 1, blue is 0. The orange frame marks the moment shown above."
)
DIFF_NOTE = (
    "What the suspect file holds beyond the original at this moment, lined up and amplified 100 times: "
    "warm where the file is brighter, cool where it is darker. It is mostly compression noise: no mark "
    "of ours was found in this file."
)


@dataclass(frozen=True)
class Pictures:
    """The trace's evidence as images, drawn by the Trace page for paper."""

    suspect: QImage | None
    original: QImage | None
    suspect_tc: str
    original_tc: str
    mark: QImage | None
    timeline: QImage | None
    standings: QImage | None
    who: str  # whose agreement the timeline shows
    given: QImage | None = None  # the mark painted into the shown recipient's copy at the same moment
    code: QImage | None = None  # the code that copy was given, beside the bits read from the file
    code_words: str = ""
    code_who: str = ""  # whose copy `given` and `code` are of


@dataclass(frozen=True)
class Report:
    outcome: SearchOutcome
    job: LibraryEntry | None  # the job the answer comes from
    suspect: ClipFacts
    pictures: Pictures | None = None


def pictures_html(r: Report) -> str:
    pics = r.pictures
    if pics is None:
        return ""
    exact = r.outcome.trace.verdict is Verdict.EXACT  # rests on the file's SHA-256 alone: no mark shown
    half = (PAGE_W - 12) // 2
    out = []
    if pics.suspect is not None or pics.original is not None:
        cells = []
        for img, name, title, tc in (
            (pics.suspect, "suspect.png", "Suspect file", pics.suspect_tc),
            (
                pics.original,
                "original.png",
                "Saved reference (low resolution)" if r.outcome.trace.used_reference else "Original",
                pics.original_tc,
            ),
        ):
            body = (
                f"<img src='{name}' width='{half}'>"
                if img is not None
                else "<p class='sub'>Not in this file at this moment.</p>"
            )
            cells.append(
                f"<td width='{half}' valign='top'>{body}<br><span class='cap'>{title}"
                f"&nbsp;&nbsp;<span class='mono'>{html.escape(tc)}</span></span></td>"
            )
        out.append(
            "<h3>The same moment in both files</h3><table cellspacing='0' cellpadding='0'><tr>"
            + "<td width='12'></td>".join(cells)
            + "</tr></table>"
        )
    if pics.mark is not None and not exact:
        marked = r.outcome.trace.verdict in (Verdict.MATCH, Verdict.NO_MATCH)  # our mark is there
        title, note = (
            ("The hidden mark", MARK_NOTE) if marked else ("Difference from the original", DIFF_NOTE)
        )
        if pics.given is not None:
            out.append(
                f"<h3>{title}</h3><table cellspacing='0' cellpadding='0'><tr><td width='{half}' valign='top'>"
                f"<img src='mark.png' width='{half}'><br><span class='cap'>Found in the suspect file</span></td>"
                f"<td width='12'></td><td width='{half}' valign='top'><img src='given.png' width='{half}'><br>"
                f"<span class='cap'>Painted into the copy made for {html.escape(pics.code_who)}</span></td>"
                f"</tr></table><p class='cap'>{note} {GIVEN_NOTE}</p>"
            )
        else:
            out.append(
                f"<h3>{title}</h3><table cellspacing='0' cellpadding='0'><tr><td width='{half}'>"
                f"<img src='mark.png' width='{half}'></td><td width='12'></td><td valign='top' class='cap'>"
                f"{note}</td></tr></table>"
            )
    if pics.code is not None:
        out.append(
            f"<h3>The hidden code</h3><p><img src='code.png' width='{PAGE_W}'></p>"
            f"<p class='cap'>{html.escape(pics.code_words)} {CODE_NOTE if not exact else CODE_NOTE_EXACT}</p>"
        )
    if pics.timeline is not None:
        if exact:
            words = (
                "Every frame of the suspect file is the issued copy's own: the file is byte for byte the copy. "
                "The orange line marks the moment shown above."
            )
        else:
            who = f" with the copy issued to {html.escape(pics.who)}" if pics.who else ""
            words = (
                f"Where the suspect file sits in the film, and how each second of it agrees{who}: green agrees, "
                "red goes against, grey says little, hatched could not be read, empty is not in the suspect. "
                "The running total ends at the recipient's overall score. The orange line marks the moment "
                "shown above."
            )
        out.append(
            f"<h3>Evidence along the film</h3><p><img src='timeline.png' width='{PAGE_W}'></p>"
            f"<p class='cap'>{words}</p>"
        )
    if pics.standings is not None:
        title, words = (
            (
                "Which issued copy this file is",
                "Only one issued copy has this file's SHA-256 fingerprint; "
                "every other copy is a different file.",
            )
            if exact
            else (
                "Every recipient against the bar for naming",
                "Each bar: someone who never had that "
                "person's copy would score this high at most this often, counted over every recipient and "
                "every job the file could be"
                + (", as How sure gives it" if r.outcome.answer is Answer.MATCH else "")
                + ". A recipient is named only past the dashed bar: the error chance set for this file.",
            )
        )
        out.append(
            f"<h3>{title}</h3><p><img src='standings.png' width='{PAGE_W}'></p><p class='cap'>{words}</p>"
        )
    return "".join(out)


def add_pictures(doc: QTextDocument, pics: Pictures | None) -> None:
    if pics is None:
        return
    for name, img in (
        ("suspect.png", pics.suspect),
        ("original.png", pics.original),
        ("mark.png", pics.mark),
        ("given.png", pics.given),
        ("code.png", pics.code),
        ("timeline.png", pics.timeline),
        ("standings.png", pics.standings),
    ):
        if img is not None:
            doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), img)


def report_html(r: Report) -> str:
    o, e, t = r.outcome, r.job, r.outcome.trace

    def esc(text: str) -> str:
        """Escape, and let long paths break at their separators."""
        return breaks_at_separators(html.escape(text))

    w = words(o, e, copy_files(o))
    col = TONE[w.tone.value]
    rec = t.record if t else {}
    digest = o.suspect_sha256 or str(rec.get("suspect_sha256", ""))
    facts = [
        (
            "Suspect file",
            esc(str(r.suspect.path))
            + (f"<br><span class='mono'>SHA-256 {esc(digest)}</span>" if digest else ""),
        )
    ]
    if e:
        facts += [
            ("Job", f"{esc(e.job)} (made {esc(e.created[:10])}, {len(e.recipients)} recipients)"),
            (
                "Original",
                esc(str(e.original_path))
                + (
                    " (not found: the job's saved reference was read in its place)"
                    if t is not None and t.used_reference
                    else ""
                ),
            ),
        ]
    if rec:
        facts += [
            ("Manifest", f"<span class='mono'>SHA-256 {esc(str(rec.get('manifest_sha256', '')))}</span>"),
            (
                "Check record",
                f"check {t.checks_recorded} in {esc(checks_log(o.manifest).name)}, "
                f"dated {esc(str(rec.get('date', '')))}"
                + (f"<br>{esc(earlier_text(t))}" if earlier_text(t) else ""),
            ),
        ]
    elif t is not None and earlier_text(t):
        facts += [("Check record", esc(earlier_text(t)))]
    if t is not None and t.verdict is not Verdict.EXACT:
        facts += [
            (
                "Error chance",
                f"Set to {engine.epsilon_words(o.epsilon)} for this file{shared_text(o.tests)}: "
                "someone is named only if a person who never had their copy would score as high "
                "at most this often."
                + (" How sure gives this answer's own figure." if t.verdict is Verdict.MATCH else ""),
            ),
            ("Hidden bits read", f"{t.usable_bits:,} of {t.total_bits:,}"),
            ("Mark presence", f"{t.presence:.1f} (found above 5)"),
            ("Lined up", f"{t.mapped_frames:,} frames at {t.speed:.3f}× speed"),
        ]
        if (sound := sound_detail(t)) is not None:
            facts += [("Sound", esc(sound))]
    fact_rows = "".join(f"<tr><td class='k'>{k}</td><td>{v}</td></tr>" for k, v in facts)
    searched = "".join(
        f"<tr><td class='k'>{esc(x.job)}</td><td>{esc(tried_text(x))}</td></tr>" for x in o.tried
    )
    rows = []
    for i, s in enumerate(
        t.rows if t and t.verdict is not Verdict.EXACT else (), 1
    ):  # an exact copy: no statistics
        if s.exact:
            rows.append(
                f"<tr><td>{i}</td><td>{esc(s.name)}</td><td colspan='3'>byte-for-byte the issued file</td>"
                f"<td class='tag' style='color:#2f6fb8'>EXACT COPY</td></tr>"
            )
        else:
            rows.append(
                f"<tr><td>{i}</td><td>{esc(s.name)}</td><td class='n'>{s.z:.2f}</td>"
                f"<td class='n'>{s.bit_agreement:.1%}</td><td class='n'>{odds_text(counted(t, s.log10_bound))}</td>"
                f"<td class='tag' style='color:#2e8b57'>{'MATCH' if s.accused else ''}</td></tr>"
            )
    scores = (
        (
            "<h3>All recipients of this job, strongest evidence first</h3><table class='scores' width='100%'>"
            f"<tr><th>#</th><th>Recipient</th><th>z</th><th>Bits agree</th><th>{BOUND_HEAD}</th><th></th>"
            "</tr>" + "".join(rows) + "</table>"
        )
        if rows
        else ""
    )  # the chart's caption says what the figure is
    note = f"<p class='note'>{esc(PHONE_NOTE)}</p>" if w.phone else ""
    warned = "".join(f"<p class='warn'>{esc(x)}</p>" for x in o.warnings)
    pictures = pictures_html(r) if t else ""
    exact = t is not None and t.verdict is Verdict.EXACT
    how = (
        "An exact copy is named by its SHA-256 fingerprint alone: the file is byte for byte the one recorded when "
        "that copy was made."
        if exact
        else "A recipient is named only when the chance that someone whose copy was not used scores as high is below "
        "the error chance, divided between all recipients of the job and all jobs the file could be. The bound "
        "needs no model of the video or of what was done to it."
    )
    return f"""<html><head><style>
body {{ color: #1d1d20; font-size: 10pt; }}
h1 {{ font-size: 18pt; font-weight: 600; margin: 0; }}
.sub {{ color: #6b6b73; font-size: 9pt; }}
.badge {{ font-size: 11pt; font-weight: 700; letter-spacing: 1px; color: {col}; }}
.head {{ font-size: 15pt; font-weight: 600; }}
table.facts td {{ padding: 3px 10px 3px 0; vertical-align: top; }}
td.k {{ color: #6b6b73; width: 120px; }}
table.scores {{ border-collapse: collapse; width: 100%; }}
table.scores th {{ text-align: left; color: #6b6b73; font-size: 8pt; border-bottom: 1px solid #c9c9cf; padding: 4px 8px; }}
table.scores td {{ padding: 4px 8px; border-bottom: 1px solid #ececef; }}
td.n {{ text-align: right; }}
td.tag {{ font-weight: 700; font-size: 8pt; }}
.mono {{ font-family: 'JetBrains Mono', Consolas, Menlo; font-size: 8pt; color: #55555c; }}
.warn {{ color: #8a5a10; }}
.foot {{ color: #8b8b93; font-size: 8pt; }}
.cap {{ color: #5f5f68; font-size: 8pt; }}
.k {{ color: #6b6b73; font-size: 8pt; }}
.odds {{ font-size: 13pt; font-weight: 600; color: {col}; }}
.note {{ color: #5f5f68; }}
h3 {{ font-size: 11pt; font-weight: 600; margin-top: 14px; }}
</style></head><body>
<h1>Underprint trace report</h1>
<p class='sub'>Made {datetime.now().strftime("%d %b %Y, %H:%M")} with Underprint {engine.ENGINE_VERSION}</p>
<p><span class='badge'>{w.badge}</span><br><span class='head'>{esc(w.headline)}</span></p>
<p>{esc(w.line)}</p>
{warned}
<table class='facts'><tr><td class='k'>How sure</td><td>{esc(w.sure)}</td></tr>
<tr><td class='k'>How found</td><td>{esc(w.how)}</td></tr></table>
{note}
<h3>Jobs searched</h3>
<table class='facts'>{searched}</table>
{pictures}
<h3>Facts</h3>
<table class='facts'>{fact_rows}</table>
{scores}
<p class='foot'>Underprint searched every job on this computer: first for an exact copy (the file's SHA-256), then
for the same film (its motion and picture), then for the hidden mark. {how} Each check is also recorded in that job's checks
log beside its key.</p>
</body></html>"""


def block_span(doc: QTextDocument, b) -> tuple[float, float]:
    """Where a block's lines are on the document's pages, top and bottom. A paragraph that did not
    fit the foot of a page has its lines on the next one while `blockBoundingRect` still gives the
    place it would have had, so the lines are asked. (A block in a table cell places its lines
    from the cell, not the document: for it the rectangle is right.)"""
    r = doc.documentLayout().blockBoundingRect(b)
    tl = b.layout()
    if tl is None or not tl.lineCount() or QTextCursor(b).currentTable() is not None:
        return r.top(), r.bottom()
    y0 = tl.position().y()
    lines = [tl.lineAt(i) for i in range(tl.lineCount())]
    return y0 + min(ln.y() for ln in lines), y0 + max(ln.y() + ln.height() for ln in lines)


def keep_sections_together(doc: QTextDocument) -> None:
    """A section (a heading and what follows, up to the next heading) that would run over a page
    break starts the next page, when it fits on one; a longer one at least keeps its heading with
    its first block. So a heading never ends a page, nor a caption leave its picture."""
    h = doc.pageSize().height()
    room = h - 2 * MARGIN
    auto = QTextBlockFormat.PageBreakFlag.PageBreak_Auto

    def page(y: float) -> int:
        return int(y // h)

    for _ in range(64):  # each move lays out the rest again; a heading moves at most once
        b = doc.begin()
        while b.isValid():
            f = b.blockFormat()
            section, nxt = [b], b.next()
            while nxt.isValid() and not nxt.blockFormat().headingLevel():
                section.append(nxt)
                nxt = nxt.next()
            if f.headingLevel() and f.pageBreakPolicy() == auto and len(section) > 1:
                top = block_span(doc, b)[0]
                bottom = max(block_span(doc, x)[1] for x in section)
                first = block_span(doc, section[1])[1]
                if page(top) != page(bottom - 1) and (bottom - top <= room or page(top) != page(first - 1)):
                    f.setPageBreakPolicy(QTextBlockFormat.PageBreakFlag.PageBreak_AlwaysBefore)
                    QTextCursor(b).setBlockFormat(f)
                    break
            b = nxt
        else:
            return


def document(r: Report) -> QTextDocument:
    """The report laid out on A4 pages, as it is written."""
    doc = QTextDocument()
    font = QFont()
    font.setFamilies([UI_FONT, ARABIC_FALLBACK])
    font.setPointSizeF(10)
    doc.setDefaultFont(font)
    add_pictures(doc, r.pictures)
    doc.setHtml(report_html(r))
    root = doc.rootFrame().frameFormat()
    root.setMargin(MARGIN)
    doc.rootFrame().setFrameFormat(root)
    doc.setPageSize(PAGE)
    keep_sections_together(doc)
    return doc


def write_pdf(path: Path, r: Report) -> Path:
    """Write the report; raise OSError, saying why, when it could not be written. It is written
    beside its place first, so a report half written never takes the name."""
    path = Path(path)
    doc = document(r)
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.{os.urandom(3).hex()}.tmp")
    w = QPdfWriter(str(tmp))
    w.setPageLayout(
        QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4),
            QPageLayout.Orientation.Portrait,
            QMarginsF(0, 0, 0, 0),
            QPageLayout.Unit.Millimeter,
        )
    )
    w.setResolution(300)
    w.setTitle(f"Underprint trace report: {r.suspect.path.name}")
    w.setCreator(f"Underprint {engine.ENGINE_VERSION}")
    p = QPainter()
    try:
        if not p.begin(w):
            why = errno.EACCES if path.parent.is_dir() else errno.ENOENT
            raise OSError(why, os.strerror(why), str(path))
        page, scale = doc.pageSize(), w.width() / doc.pageSize().width()
        for i in range(doc.pageCount()):
            if i:
                w.newPage()
            p.save()
            p.scale(scale, scale)
            p.translate(0, -i * page.height())
            doc.drawContents(p, QRectF(0, i * page.height(), page.width(), page.height()))
            p.restore()
            p.save()  # the page number, where Qt prints it
            p.scale(scale, scale)
            number = QFont(doc.defaultFont())
            number.setPixelSize(11)  # 8 pt on the page
            p.setFont(number)
            p.setPen(QColor("#8b8b93"))
            p.drawText(
                QRectF(0, page.height() - MARGIN, page.width() - MARGIN, MARGIN / 2),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                str(i + 1),
            )
            p.restore()
        p.end()
        del w
        with open(tmp, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise OSError(errno.EIO, "the report came out empty", str(path))
        os.replace(tmp, path)
    finally:
        if p.isActive():
            p.end()
        tmp.unlink(missing_ok=True)
    return path
