"""The Trace page's pictures: the suspect and the original side by side, the hidden mark made
visible, the evidence along the film's timeline, every recipient against the bar, and the
verdict's strength on one meter.

Frames and the mark come from a loader thread (latest request first, then the examples ahead of
time), so scrubbing never waits on ffmpeg. The painters take a palette, so the PDF report draws
the very same pictures on paper.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from sela_mark.detect import Evidence, mark_given, mark_residual
from sela_mark.video import grab_frame

from . import theme
from .evidence import (
    CodeData,
    Column,
    Moment,
    Standing,
    TimeMap,
    block_segments,
    blocks,
    clips,
    code_dense,
    code_shares,
    code_window,
    detail_range,
    heat_rgba,
    parts_across,
    running_total,
)
from .model import timecode
from .theme import C
from .viewer import Scrubber, to_qimage
from .widgets import ElidedLabel, label, tool_button

MAX_FRAME = (1280, 720)
CACHE = 64
DIM = 150  # how far the picture under the revealed mark is darkened (of 255)
REVEAL_CAPTION = (
    "FOUND IN THE SUSPECT  ·  suspect minus original, amplified 100×  ·  includes compression noise"
)


def given_caption(name: str) -> str:
    """Over the right-hand picture: the mark is drawn from the key, not read from a file."""
    return f"PAINTED INTO THE COPY FOR {name}  ·  made from the job's key, amplified 100×"


SCREEN = dict(
    base="#141416",
    lane="#18181b",
    grid="#2a2a30",
    text=C["text"],
    dim=C["dim"],
    faint=C["faint"],
    clip="#2f4b6c",
    clip_edge="#4f79a8",
    clip_text="#d5e3f3",
    agree=C["green"],
    against=C["red"],
    neutral="#3e3e45",
    unread="#26262b",
    hatch="#34343a",
    accent=C["accent"],
    info=C["blue"],
    bar="#55555d",
    named=C["green"],
    select="#2a2620",
    track="#232327",
    head="#1e1e22",
    one="#f0963c",
    zero="#3c8cf0",
)
PRINT = dict(
    base="#ffffff",
    lane="#f4f4f6",
    grid="#d6d6dc",
    text="#1d1d20",
    dim="#5f5f68",
    faint="#9a9aa3",
    clip="#d3e0ef",
    clip_edge="#7d9cc0",
    clip_text="#1f3a5a",
    agree="#2e8b57",
    against="#c0392b",
    neutral="#cfcfd5",
    unread="#ececef",
    hatch="#d8d8dd",
    accent="#d08a1e",
    info="#2f6fb8",
    bar="#b9b9c1",
    named="#2e8b57",
    select="#fbf1e0",
    track="#ececf0",
    head="#ececf0",
    one="#d9822b",
    zero="#2f6fb8",
)


def mix(a: str, b: str, t: float) -> QColor:
    ca, cb = QColor(a), QColor(b)
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t),
        round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t),
    )


QUIET_Z, LOUD_Z = 1.5, 4.0  # a block is grey up to QUIET_Z (chance does that), full colour from LOUD_Z


def z_colour(z: float, pal: dict) -> QColor:
    """Grey where a block says nothing beyond chance, greener as it agrees, redder as it contradicts."""
    t = min(1.0, max(0.0, (abs(z) - QUIET_Z) / (LOUD_Z - QUIET_Z)))
    return mix(pal["neutral"], pal["agree"] if z >= 0 else pal["against"], t)


def short_clock(frames: float, fps: float, long: bool) -> str:
    s = max(0, int(frames / fps))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if long else f"{s // 60:02d}:{s % 60:02d}"


# ---------- frames: the loader ----------


@dataclass(frozen=True)
class TraceSource:
    """The files of one finished trace, and how their frames line up."""

    manifest: Path
    suspect: Path
    original: Path
    fps: Fraction  # the original's: the clock every frame number here counts on
    suspect_fps: Fraction
    suspect_size: tuple[int, int]
    original_size: tuple[int, int]
    pre_filter: str | None
    reference: bool = (
        False  # `original` is the job's saved reference, opened: its original film was not found
    )


@dataclass(frozen=True)
class Shown:
    """What the two panes show for one moment."""

    suspect: QImage | None
    original: QImage | None
    backdrop: QImage | None = None  # the original, grey and dim, under the mark
    heat: QImage | None = None  # the mark in false colour, on the mark grid
    problem: str = ""
    given: QImage | None = None  # the mark one recipient's copy was given at this moment, drawn the same way
    who: str | None = None  # the id of that recipient


REFERENCE_TIP = (
    "The job's saved reference, read because the original film was not found: a small copy of the film "
    "kept with its key, so it looks softer than the film itself."
)


def original_title(name: str, reference: bool) -> str:
    """The title over the right-hand picture: the original film, or the saved reference read in its place."""
    return "SAVED REFERENCE (LOW RESOLUTION)" if reference else f"ORIGINAL   {name}"


def fit(size: tuple[int, int], avail: tuple[int, int]) -> tuple[int, int]:
    """A decode size for a pane: fits it, never above the clip or 720p, even numbers."""
    w0, h0 = size
    w = min(w0, MAX_FRAME[0], max(64, avail[0]))
    h = round(w * h0 / w0)
    if h > min(h0, MAX_FRAME[1], max(36, avail[1])):
        h = min(h0, MAX_FRAME[1], max(36, avail[1]))
        w = round(h * w0 / h0)
    return max(2, w // 2 * 2), max(2, h // 2 * 2)


class PairLoader(QObject):
    """Decodes the pair of frames (and the mark) for a moment on its own thread. Only the latest
    request is served; with none waiting, the examples are made ready ahead of time. Results are
    kept, so a moment seen once comes back at once."""

    ready = Signal(object, object)  # Moment, Shown

    def __init__(self):
        super().__init__()
        self._cv = threading.Condition()
        self._want: tuple | None = None
        self._ahead: list[tuple] = []
        self._stop = False
        self._src: TraceSource | None = None
        self._cache: OrderedDict = OrderedDict()
        self._pool = ThreadPoolExecutor(3, thread_name_prefix="selamark-pair")
        threading.Thread(target=self._loop, daemon=True, name="selamark-pairs").start()

    def set_source(self, src: TraceSource | None) -> None:
        with self._cv:
            self._src, self._want, self._ahead = src, None, []
            self._cache.clear()

    def request(
        self, m: Moment, sizes: tuple[tuple[int, int], tuple[int, int]], reveal: bool, who: str | None = None
    ) -> None:
        """`who`: the recipient whose copy's mark is drawn beside the suspect's, when revealed."""
        with self._cv:
            self._want = (self._src, m, sizes, reveal, who)
            self._cv.notify()

    def prepare(self, moments: list[Moment], sizes, reveal: bool, who: str | None = None) -> None:
        with self._cv:
            self._ahead = [(self._src, m, sizes, reveal, who) for m in moments]
            self._cv.notify()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while True:
            with self._cv:
                while self._want is None and not self._ahead and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                if self._want is not None:
                    job, self._want, answer = self._want, None, True
                else:
                    job, answer = self._ahead.pop(0), False
            src, m, sizes, reveal, who = job
            if src is None:
                continue
            try:
                shown = self.make(src, m, sizes, reveal, who)
            except (RuntimeError, CancelledError):  # stopped while this was decoding
                return
            with self._cv:
                if self._stop:
                    return
                if src is not self._src:
                    continue
            if answer:
                try:
                    self.ready.emit(m, shown)
                except RuntimeError:  # the page closed while this was decoding
                    return

    def _cached(self, key, make):
        with self._cv:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        try:
            val = make()
        except Exception as e:  # noqa: BLE001 - shown in the pane, never fatal
            val = e
        with self._cv:
            self._cache[key] = val
            while len(self._cache) > CACHE:
                self._cache.popitem(last=False)
        return val

    def make(self, src: TraceSource, m: Moment, sizes, reveal: bool, who: str | None = None) -> Shown:
        """The pair for one moment, now (from the cache where it can)."""
        s_size, o_size = sizes
        jobs = {}
        if m.suspect is not None:
            jobs["s"] = self._pool.submit(
                self._cached,
                ("s", src.suspect, m.suspect, s_size),
                lambda: to_qimage(grab_frame(src.suspect, m.suspect / src.fps, s_size)),
            )
        if m.original is not None:
            jobs["o"] = self._pool.submit(
                self._cached,
                ("o", src.original, m.original, o_size),
                lambda: to_qimage(
                    grab_frame(
                        src.original, m.original / src.fps, o_size, None if src.reference else src.pre_filter
                    )
                ),
            )
        if reveal and m.suspect is not None and m.original is not None:
            jobs["r"] = self._pool.submit(
                self._cached,
                ("r", src.manifest, src.suspect, m.suspect, m.original),
                lambda: mark_residual(
                    src.manifest,
                    src.suspect,
                    None if src.reference else src.original,
                    m.suspect,
                    m.original,
                    src.original if src.reference else None,
                ),
            )
        if reveal and who and m.original is not None:
            jobs["g"] = self._pool.submit(
                self._cached,
                ("g", src.manifest, src.original, m.original, who),
                lambda: mark_given(
                    src.manifest,
                    None if src.reference else src.original,
                    m.original,
                    who,
                    src.original if src.reference else None,
                ),
            )
        got = {k: f.result() for k, f in jobs.items()}
        problems = [
            str(v).splitlines()[0][:90] for k, v in got.items() if isinstance(v, Exception) and k != "g"
        ]
        img = {k: (None if isinstance(v, Exception) else v) for k, v in got.items()}
        backdrop = heat = given = None
        if reveal and img.get("o") is not None:
            backdrop = img["o"].convertToFormat(QImage.Format.Format_Grayscale8)
            if "r" in jobs and img.get("r") is None and not problems:
                problems.append("This frame could not be lined up with the original; try another moment.")
            elif img.get("r") is not None:
                heat = heat_image(img["r"])
            if img.get("g") is not None:
                given = heat_image(img["g"])
        return Shown(
            img.get("s"),
            img.get("o"),
            backdrop,
            heat,
            "  ".join(problems),
            given,
            who if given is not None else None,
        )


def heat_image(r: np.ndarray) -> QImage:
    """A signed difference on the mark's grid as a false-colour picture (see `heat_rgba`)."""
    rgba = heat_rgba(r)
    h, w, _ = rgba.shape
    return QImage(np.ascontiguousarray(rgba).data, w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()


# ---------- the two panes ----------


class Pane(QWidget):
    """One frame, letterboxed; or a grey backdrop with the mark over it; or why there is no frame."""

    resized = Signal()

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(200, 112)
        self.aspect = 16 / 9
        self.image: QImage | None = None
        self.backdrop: QImage | None = None
        self.heat: QImage | None = None
        self.caption = ""
        self.empty = ("", "")
        self.notice = ""

    def frame_rect(self) -> QRectF:
        r = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        w = min(r.width(), r.height() * self.aspect)
        h = w / self.aspect
        return QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.resized.emit()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C["viewer"]))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        fr = self.frame_rect()
        if self.heat is not None and self.backdrop is not None:
            p.drawImage(fr, self.backdrop)
            p.fillRect(fr, QColor(0, 0, 0, DIM))
            p.drawImage(fr, self.heat)
        elif self.image is not None:
            p.drawImage(fr, self.image)
        else:
            p.fillRect(fr, QColor("#0e0e10"))
            p.setPen(QColor(C["faint"]))
            p.setFont(theme.ui_font(12, QFont.Weight.DemiBold))
            p.drawText(fr.adjusted(0, -12, 0, -12), Qt.AlignmentFlag.AlignCenter, self.empty[0])
            p.setFont(theme.ui_font(11))
            p.drawText(
                fr.adjusted(12, 12, -12, 12),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.empty[1],
            )
        p.setPen(QPen(QColor("#26262b"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(fr.adjusted(-0.5, -0.5, 0.5, 0.5))
        if self.caption and self.heat is not None:
            p.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
            m = p.fontMetrics()
            lines = caption_lines(self.caption, m, int(fr.width() - 26))
            lh = m.height() + 3
            box = QRectF(
                fr.left() + 6,
                fr.bottom() - 10 - lh * len(lines),
                max(m.horizontalAdvance(t) for t in lines) + 14,
                lh * len(lines) + 4,
            )
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(box, 3, 3)
            p.setPen(QColor("#f2d9a8"))
            for i, t in enumerate(lines):
                p.drawText(
                    QRectF(box.left() + 7, box.top() + 2 + i * lh, box.width() - 14, lh),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    t,
                )
        if self.notice:
            p.setFont(theme.ui_font(11, QFont.Weight.DemiBold))
            m = p.fontMetrics()
            tw = min(m.horizontalAdvance(self.notice) + 24, fr.width() - 16)
            flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
            th = m.boundingRect(0, 0, int(tw - 16), 1000, flags, self.notice).height()
            box = QRectF(fr.center().x() - tw / 2, fr.top() + 10, tw, th + 10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(44, 27, 26, 235))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("#f0a39c"))
            p.drawText(box.adjusted(8, 0, -8, 0), flags, self.notice)


def caption_lines(caption: str, m: QFontMetrics, width: int) -> list[str]:
    """The caption's parts (split at its dots) on as few lines as fit, so no part is ever cut."""
    lines: list[str] = []
    for part in caption.split("  ·  "):
        joined = f"{lines[-1]}  ·  {part}" if lines else part
        if lines and m.horizontalAdvance(joined) <= width:
            lines[-1] = joined
        else:
            lines.append(part)
    return lines


class PairViewer(QFrame):
    """The suspect and the original at the same moment, one scrubber over the suspect that moves
    both through the time map, and the hidden mark revealed on demand."""

    moved = Signal(object)  # Moment

    def __init__(self):
        super().__init__()
        self.setObjectName("Viewer")
        self.src: TraceSource | None = None
        self.map: TimeMap | None = None
        self.samples: list[Moment] = []
        self.moment = Moment(None, None)
        self.who: tuple[str, str] | None = (
            None  # (id, name) of the recipient whose copy's mark is drawn at the right
        )
        self.loader = PairLoader()
        self.loader.ready.connect(self._on_ready)
        self.resize_timer = QTimer(self, singleShot=True, interval=120)
        self.resize_timer.timeout.connect(self._load)
        self._build()

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        cols = QHBoxLayout()
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(1)
        self.left, self.right = Pane(), Pane()
        heads = {}
        for side, pane in (("left", self.left), ("right", self.right)):
            col = QVBoxLayout()
            col.setSpacing(0)
            head = QFrame()
            head.setObjectName("ViewerTitle")
            h = QHBoxLayout(head)
            h.setContentsMargins(10, 0, 10, 0)
            h.setSpacing(8)
            title = ElidedLabel("", "")
            title.setObjectName("PanelTitle")
            note = label("", "hint")
            tc = QLabel("--:--:--:--")
            tc.setObjectName("Timecode")
            h.addWidget(title, 1)
            h.addWidget(note)
            h.addWidget(tc)
            heads[side] = (title, note, tc)
            col.addWidget(head)
            col.addWidget(pane, 1)
            pane.resized.connect(self.resize_timer.start)
            cols.addLayout(col, 1)
        self.left_title, self.left_note, self.left_tc = heads["left"]
        self.right_title, self.right_note, self.right_tc = heads["right"]
        lay.addLayout(cols, 1)

        bar = QFrame()
        bar.setObjectName("Transport")
        bar.setFixedHeight(38)
        b = QHBoxLayout(bar)
        b.setContentsMargins(8, 0, 8, 0)
        b.setSpacing(2)
        self.buttons = {}
        for key, ic, tip, slot in (
            ("prev", "prev-mark", "Previous example of the mark ([)", lambda: self.example(-1)),
            ("back", "step-back", "Back one frame (Left)", lambda: self.step(-1)),
            ("fwd", "step-forward", "Forward one frame (Right)", lambda: self.step(1)),
            ("next", "next-mark", "Next example of the mark (])", lambda: self.example(1)),
        ):
            btn = tool_button("", ic, tip, "transport", slot)
            btn.setIcon(theme.icon(ic, C["dim"], C["text"], px=16))
            btn.setIconSize(QSize(15, 15))
            self.buttons[key] = btn
            b.addWidget(btn)
        b.addSpacing(6)
        self.scrub = Scrubber()
        self.scrub.setToolTip("The suspect file from start to end: drag to move both pictures")
        self.scrub.scrubbed.connect(lambda f: self.show_suspect(f))
        b.addWidget(self.scrub, 1)
        b.addSpacing(8)
        self.example_note = label("", "hint")
        b.addWidget(self.example_note)
        b.addSpacing(8)
        self.reveal_btn = QToolButton()
        self.reveal_btn.setObjectName("RevealButton")
        self.reveal_btn.setText("Reveal Hidden Mark")
        self.reveal_btn.setCheckable(True)
        self.reveal_btn.setIcon(theme.icon("eye", C["text"], C["on_accent"]))
        self.reveal_btn.setIconSize(QSize(15, 15))
        self.reveal_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reveal_btn.setToolTip(
            "Left: what the suspect holds beyond the original, the invisible mark amplified "
            "100 times so it can be seen (it includes compression noise). Right: the mark "
            "that was painted into the shown person's copy at this moment, made from the "
            "job's key. At any one moment other copies can carry the same mark: the answer "
            "rests on the statistics over the whole file, not on these pictures. (R)"
        )
        self.reveal_btn.toggled.connect(self._reveal_toggled)
        b.addWidget(self.reveal_btn)
        lay.addWidget(bar)

    # ---------- a trace in ----------

    def set_trace(
        self, src: TraceSource | None, ev: Evidence | None, speed: float, names: tuple[str, str]
    ) -> None:
        self.src = src
        self.loader.set_source(src)
        self.left.image = self.right.image = self.left.heat = self.right.heat = None
        self.who = None
        if src is None or ev is None:
            self.map, self.samples = None, []
            self.moment = Moment(None, None)
            return
        self.map = TimeMap(ev, speed)
        self.samples = [Moment(s, o) for s, o in ev.samples]
        self.left.aspect = src.suspect_size[0] / src.suspect_size[1]
        self.right.aspect = src.original_size[0] / src.original_size[1]
        self.left_title.setText(f"SUSPECT   {names[0]}")
        self.right_title.setText(original_title(names[1], src.reference))
        self.left_title.setToolTip(str(src.suspect))
        self.right_title.setToolTip(REFERENCE_TIP if src.reference else str(src.original))
        self.scrub.set_clip(ev.suspect_frames, src.fps)
        for k in ("prev", "next"):
            self.buttons[k].setEnabled(len(self.samples) > 1)
        start = self.samples[0] if self.samples else self.map.at_suspect(ev.suspect_frames // 3)
        self.show_moment(start)
        self.loader.prepare(self.samples, self._sizes(), self.reveal_btn.isChecked())

    def show_copy_of(self, rid: str | None, name: str = "") -> None:
        """Whose copy's mark Reveal draws at the right, beside what the suspect holds (None: nobody's,
        the original stays as it is)."""
        who = (rid, name) if rid else None
        if who == self.who:
            return
        self.who = who
        if self.src is not None and self.reveal_btn.isChecked():
            self._load()
            self.loader.prepare(self.samples, self._sizes(), True, rid)

    # ---------- moving ----------

    def show_suspect(self, j: int) -> None:
        if self.map:
            self.show_moment(self.map.at_suspect(j))

    def show_original(self, o: int) -> None:
        if self.map:
            self.show_moment(self.map.at_original(o))

    def show_moment(self, m: Moment) -> None:
        self.moment = m
        if m.suspect is not None:
            self.scrub.set_pos(m.suspect)
        self._labels()
        self._load()
        self.moved.emit(m)

    def step(self, n: int) -> None:
        if self.map:
            base = self.moment.suspect if self.moment.suspect is not None else self.scrub.pos
            self.show_suspect(base + n)

    def example(self, d: int) -> None:
        """The next (d=1) or previous (d=-1) example frame, by suspect time."""
        if not self.samples:
            return
        here = self.moment.suspect if self.moment.suspect is not None else -1
        if d > 0:
            later = [m for m in self.samples if m.suspect > here]
            m = later[0] if later else self.samples[0]
        else:
            earlier = [m for m in self.samples if m.suspect < here]
            m = earlier[-1] if earlier else self.samples[-1]
        self.show_moment(m)

    def _labels(self) -> None:
        m, src = self.moment, self.src
        if src is None:
            return
        if m.suspect is not None:
            t = m.suspect / src.fps
            self.left_tc.setText(timecode(round(t * src.suspect_fps), src.suspect_fps))
        else:
            self.left_tc.setText("--:--:--:--")
        self.right_tc.setText(timecode(m.original, src.fps) if m.original is not None else "--:--:--:--")
        self.left_note.setText("" if m.suspect is not None else "not in the suspect")
        self.right_note.setText("" if m.original is not None else "not lined up")
        if m in self.samples:
            self.example_note.setText(f"Example {self.samples.index(m) + 1} of {len(self.samples)}")
            self.example_note.setToolTip(
                "One of a few frames that carried the mark well, spread through the suspect"
            )
        else:
            self.example_note.setText("")

    def _sizes(self) -> tuple[tuple[int, int], tuple[int, int]]:
        dpr = self.devicePixelRatioF()
        out = []
        for pane, size in ((self.left, self.src.suspect_size), (self.right, self.src.original_size)):
            r = pane.frame_rect()
            out.append(fit(size, (round(r.width() * dpr), round(r.height() * dpr))))
        return out[0], out[1]

    def _load(self) -> None:
        if self.src is None:
            return
        m = self.moment
        self.left.empty = (
            ("Opening…", "")
            if m.suspect is not None
            else ("Not in the suspect file", "This part of the film is not in the suspect file.")
        )
        self.right.empty = (
            ("Opening…", "")
            if m.original is not None
            else ("Not lined up", "This frame of the suspect did not line up with any part of the original.")
        )
        if m.suspect is None:
            self.left.image = self.left.heat = None
        if m.original is None:
            self.right.image = None
            self.left.heat = self.right.heat = None
        self.left.update()
        self.right.update()
        self.loader.request(m, self._sizes(), self.reveal_btn.isChecked(), self.who[0] if self.who else None)

    def _reveal_toggled(self, on: bool) -> None:
        if not on:
            self.left.heat = self.right.heat = None
            self.left.notice = ""
            self.left.update()
            self.right.update()
        if self.src is not None:
            self._load()
            self.loader.prepare(self.samples, self._sizes(), on, self.who[0] if self.who else None)

    def _on_ready(self, m: Moment, shown: Shown) -> None:
        if m != self.moment:
            return
        reveal = self.reveal_btn.isChecked()
        if m.suspect is not None:
            self.left.image = shown.suspect
        if m.original is not None:
            self.right.image = shown.original
        self.left.backdrop = self.right.backdrop = shown.backdrop
        self.left.heat = shown.heat if reveal else None
        self.left.caption = REVEAL_CAPTION if reveal else ""
        self.left.notice = shown.problem
        # A picture asked for while another recipient was shown is not this one's: the one asked for since comes next.
        self.right.heat = shown.given if reveal and self.who and shown.who == self.who[0] else None
        self.right.caption = given_caption(self.who[1]) if self.right.heat is not None else ""
        self.left.update()
        self.right.update()

    def snapshot(self, width: int = 960, mark: bool = True) -> Shown | None:
        """The moment in view at print size, with the mark unless `mark` is off, made now (for the
        report)."""
        if self.src is None:
            return None
        sizes = (fit(self.src.suspect_size, (width, width)), fit(self.src.original_size, (width, width)))
        return self.loader.make(
            self.src, self.moment, sizes, mark, self.who[0] if mark and self.who else None
        )

    def shutdown(self) -> None:
        self.loader.stop()


# ---------- the timeline ----------


@dataclass(frozen=True)
class TimelineData:
    ev: Evidence
    fps: float
    track: list[float] | None  # the shown recipient's agreement per segment
    who: str  # whose agreement the evidence lanes show
    suspect_name: str
    _blocks: dict = field(default_factory=dict, compare=False, repr=False)

    def blocks(self, first: int, stop: int, per: int) -> list[tuple[int, int, Column]]:
        """The evidence lane's blocks, kept: a timeline repaints on every move of the playhead."""
        key = (first, stop, per)
        if key not in self._blocks:
            self._blocks.clear()
            self._blocks[key] = blocks(self.ev, self.track, first, stop, per)
        return self._blocks[key]


HEAD_W = 100
TOTAL_FLOOR = 6.0  # the running total's scale never shrinks below this z, so noise stays small


class TimelineLayout:
    """Where each lane sits in a rectangle, and which frame each x stands for."""

    def __init__(self, d: TimelineData, rect: QRectF):
        self.d = d
        ev = d.ev
        self.lo, self.hi = detail_range(ev)
        self.zoomed = (self.lo, self.hi) != (0, ev.n_frames)
        x0, w = rect.left() + HEAD_W, rect.width() - HEAD_W - 8
        self.x0, self.w = x0, max(10.0, w)
        y = rect.top()
        self.overview = QRectF(x0, y + 2, self.w, 10) if self.zoomed else None
        y += 18 if self.zoomed else 0
        self.ruler = QRectF(x0, y, self.w, 18)
        y += 20
        self.suspect = QRectF(x0, y, self.w, 20)
        y += 23
        self.evidence = QRectF(x0, y, self.w, 22)
        y += 25
        self.total = QRectF(x0, y, self.w, 30) if not ev.exact and d.track is not None else None
        y += 33 if self.total is not None else 0
        self.bottom = y
        self.rect = rect
        sf = ev.seg_frames
        self.per = block_segments(ev, (self.hi - self.lo) / d.fps)
        self.first_seg = self.lo // sf
        self.stop_seg = min(len(ev.covered), max(self.first_seg + 1, math.ceil(self.hi / sf)))

    @staticmethod
    def height(d: TimelineData) -> float:
        return TimelineLayout(d, QRectF(0, 0, 400, 10)).bottom

    def x_of(self, frame: float) -> float:
        return self.x0 + self.w * (frame - self.lo) / max(1, self.hi - self.lo)

    def frame_at(self, x: float, y: float) -> int:
        if self.overview is not None and y < self.ruler.top():
            f = (x - self.x0) / self.w * self.d.ev.n_frames
        else:
            f = self.lo + (x - self.x0) / self.w * (self.hi - self.lo)
        return int(min(self.d.ev.n_frames - 1, max(0, f)))


def paint_timeline(
    p: QPainter, rect: QRectF, d: TimelineData, pal: dict, playhead: int | None = None
) -> None:
    L = TimelineLayout(d, rect)
    ev = d.ev
    sf = ev.seg_frames
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    long = ev.n_frames / d.fps >= 3600

    def head(r: QRectF | None, text: str) -> None:
        if r is None:
            return
        p.fillRect(QRectF(rect.left(), r.top(), HEAD_W - 6, r.height()), QColor(pal["head"]))
        p.setPen(QColor(pal["dim"]))
        p.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        p.drawText(
            QRectF(rect.left() + 8, r.top(), HEAD_W - 16, r.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )

    # whole film, with the stretch the lanes below show
    if L.overview is not None:
        o = L.overview
        p.fillRect(o, QColor(pal["track"]))
        for a, b in clips(ev):
            p.fillRect(
                QRectF(
                    o.left() + o.width() * a / ev.n_frames,
                    o.top(),
                    max(1.5, o.width() * (b - a) / ev.n_frames),
                    o.height(),
                ),
                QColor(pal["clip_edge"]),
            )
        vx0 = o.left() + o.width() * L.lo / ev.n_frames
        vx1 = o.left() + o.width() * L.hi / ev.n_frames
        p.setPen(QPen(QColor(pal["text"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(vx0, o.top() - 1.5, max(3.0, vx1 - vx0), o.height() + 3))
        head(o.adjusted(0, -3, 0, 3), "WHOLE FILM")

    # ruler
    r = L.ruler
    p.fillRect(QRectF(rect.left(), r.top(), rect.width(), r.height()), QColor(pal["lane"]))
    secs = (L.hi - L.lo) / d.fps
    step = next(
        (s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600) if secs / s <= r.width() / 70),
        7200,
    )
    p.setFont(theme.mono_font(9))
    first = math.ceil(L.lo / d.fps / step) * step
    t = first
    while t * d.fps <= L.hi:
        x = L.x_of(t * d.fps)
        p.setPen(QPen(QColor(pal["grid"]), 1))
        p.drawLine(QPointF(x, r.bottom() - 6), QPointF(x, r.bottom()))
        if x < r.right() - 40:
            p.setPen(QColor(pal["faint"]))
            p.drawText(QPointF(x + 3, r.bottom() - 6), short_clock(t * d.fps, d.fps, long))
        t += step

    # where the suspect sits in the film
    s = L.suspect
    p.fillRect(s, QColor(pal["lane"]))
    p.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
    shown = [(max(a, L.lo), min(b, L.hi)) for a, b in clips(ev) if b > L.lo and a < L.hi]
    for a, b in shown:
        box = QRectF(L.x_of(a), s.top() + 1, max(2.0, L.x_of(b) - L.x_of(a)), s.height() - 2)
        p.fillRect(box, QColor(pal["clip"]))
        p.fillRect(QRectF(box.left(), box.top(), box.width(), 2), QColor(pal["clip_edge"]))
        if box.width() > 60:
            p.setPen(QColor(pal["clip_text"]))
            p.drawText(
                box.adjusted(6, 1, -4, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                QFontMetrics(p.font()).elidedText(
                    d.suspect_name, Qt.TextElideMode.ElideRight, int(box.width() - 10)
                ),
            )
    if not shown:
        p.setPen(QColor(pal["faint"]))
        p.setFont(theme.ui_font(10))
        p.drawText(
            s.adjusted(8, 0, 0, 0),
            Qt.AlignmentFlag.AlignVCenter,
            "The suspect file did not line up with any part of the film.",
        )
    head(s, "SUSPECT")

    # how each second agrees with the shown recipient
    e = L.evidence
    p.fillRect(e, QColor(pal["lane"]))
    if ev.exact:
        for a, b in shown:
            p.fillRect(
                QRectF(L.x_of(a), e.top() + 1, max(2.0, L.x_of(b) - L.x_of(a)), e.height() - 2),
                QColor(pal["info"]),
            )
        p.setPen(QColor("#ffffff"))
        p.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        p.drawText(e, Qt.AlignmentFlag.AlignCenter, f"Every frame identical to the copy issued to {d.who}")
    else:
        hatch = QBrush(QColor(pal["hatch"]), Qt.BrushStyle.BDiagPattern)
        for a, b, c in d.blocks(L.first_seg, L.stop_seg, L.per):
            if c.inside == 0:
                continue
            x0, x1 = L.x_of(a * sf), L.x_of(min(b * sf, ev.n_frames))
            gap = 1.0 if x1 - x0 >= 4 else 0.0
            box = QRectF(x0, e.top() + 1, max(1.0, x1 - x0 - gap), e.height() - 2)
            if c.read == 0:
                p.fillRect(box, QColor(pal["unread"]))
                p.fillRect(box, hatch)
            else:
                p.fillRect(box, z_colour(c.z, pal))
    head(e, "EVIDENCE" if not ev.exact else "IDENTICAL")

    # the evidence so far
    if L.total is not None:
        tr = L.total
        p.fillRect(tr, QColor(pal["lane"]))
        tot = running_total(ev, d.track)
        vmax = max(TOTAL_FLOOR, float(np.abs(tot).max()))
        base = tr.top() + tr.height() * 0.72
        p.setPen(QPen(QColor(pal["grid"]), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(tr.left(), base), QPointF(tr.right(), base))
        path = QPainterPath()
        lo_seg, hi_seg = L.lo // sf, min(len(tot), max(L.lo // sf + 1, math.ceil(L.hi / sf)))
        pts = []
        for k in range(lo_seg, hi_seg):
            x = L.x_of(min((k + 1) * sf, ev.n_frames))
            y = base - (tot[k] / vmax) * tr.height() * 0.66
            pts.append(QPointF(x, min(tr.bottom() - 1, max(tr.top() + 1, y))))
        if pts:
            first_x = L.x_of(lo_seg * sf)
            start_y = base - ((tot[lo_seg - 1] if lo_seg > 0 else 0.0) / vmax) * tr.height() * 0.66
            path.moveTo(first_x, base)
            path.lineTo(first_x, start_y)
            for q in pts:
                path.lineTo(q)
            path.lineTo(pts[-1].x(), base)
            path.closeSubpath()
            end = float(tot[hi_seg - 1])
            col = QColor(pal["agree"] if end >= 0 else pal["against"])
            fill = QColor(col)
            fill.setAlpha(70)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawPath(path)
            line = QPainterPath()
            line.moveTo(first_x, start_y)
            for q in pts:
                line.lineTo(q)
            p.setPen(QPen(col, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(line)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        head(tr, "RUNNING TOTAL")

    # playhead
    if playhead is not None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(pal["accent"]))
        if L.overview is not None:
            x = L.overview.left() + L.overview.width() * playhead / ev.n_frames
            p.drawRect(QRectF(x - 0.75, L.overview.top() - 2, 1.5, L.overview.height() + 4))
        if L.lo <= playhead <= L.hi:
            x = L.x_of(playhead)
            p.drawRect(QRectF(x - 1, L.ruler.top() + 2, 2, L.bottom - L.ruler.top() - 4))
            p.drawPolygon(
                [
                    QPointF(x - 5, L.ruler.top() + 2),
                    QPointF(x + 5, L.ruler.top() + 2),
                    QPointF(x, L.ruler.top() + 8),
                ]
            )
    p.restore()


class EvidenceTimeline(QWidget):
    """The film's timeline: where the suspect sits, how each second agrees with the shown
    recipient, and the running total. Click or drag to move the viewer there."""

    seeked = Signal(int)  # original frame

    def __init__(self):
        super().__init__()
        self.data: TimelineData | None = None
        self.playhead: int | None = None
        self._drag = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_data(self, d: TimelineData | None) -> None:
        self.data = d
        self.setFixedHeight(int(TimelineLayout.height(d)) + 4 if d else 0)
        self.update()

    def set_playhead(self, frame: int | None) -> None:
        self.playhead = frame
        self.update()

    def layout_(self) -> TimelineLayout:
        return TimelineLayout(self.data, QRectF(self.rect()))

    def point_for(self, frame: int) -> QPoint:
        L = self.layout_()
        return QPointF(L.x_of(frame), L.evidence.center().y()).toPoint()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(SCREEN["base"]))
        if self.data:
            paint_timeline(p, QRectF(self.rect()), self.data, SCREEN, self.playhead)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if self.data and e.button() == Qt.MouseButton.LeftButton and e.position().x() >= HEAD_W:
            self._drag = True
            self.seeked.emit(self.layout_().frame_at(e.position().x(), e.position().y()))

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if not self.data:
            return
        L = self.layout_()
        x, y = e.position().x(), e.position().y()
        if self._drag:
            self.seeked.emit(L.frame_at(x, y))
        elif x >= L.x0 and L.evidence.top() <= y <= L.evidence.bottom() and not self.data.ev.exact:
            seg = min(len(self.data.ev.covered) - 1, L.frame_at(x, y) // self.data.ev.seg_frames)
            a = L.first_seg + (seg - L.first_seg) // L.per * L.per
            QToolTip.showText(e.globalPosition().toPoint(), self._tip(a, min(a + L.per, L.stop_seg)), self)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        self._drag = False

    def _tip(self, a: int, b: int) -> str:
        """What one block of the evidence lane (segments a..b-1) says."""
        ev, d = self.data.ev, self.data
        long = ev.n_frames / d.fps >= 3600
        when = short_clock(a * ev.seg_frames, d.fps, long)
        if b - a > 1:
            when += f" to {short_clock(min(b * ev.seg_frames, ev.n_frames), d.fps, long)}"
        c = blocks(ev, d.track, a, b, b - a)[0][2]
        if not c.inside:
            return f"{when}: not in the suspect file"
        if not c.read:
            return f"{when}: in the suspect, but no mark could be read here (too dark, flat or damaged)"
        word = (
            "agrees with"
            if c.z >= QUIET_Z
            else "goes against"
            if c.z <= -QUIET_Z
            else "says nothing clear about"
        )
        return f"{when}: {word} {d.who}’s code (z {c.z:+.1f})"


class Legend(QWidget):
    """What the evidence lane's colours mean, with the very swatches it paints."""

    ITEMS = (
        ("agree", "agrees"),
        ("against", "goes against"),
        ("neutral", "says little"),
        ("unread", "not readable"),
        ("lane", "not in the suspect"),
    )
    WIDTH = 440

    def __init__(self):
        super().__init__()
        self.setFixedHeight(16)
        self.setMinimumWidth(self.WIDTH)

    def swatches(self) -> dict[str, QColor]:
        return dict(
            agree=z_colour(LOUD_Z, SCREEN),
            against=z_colour(-LOUD_Z, SCREEN),
            neutral=QColor(SCREEN["neutral"]),
            unread=QColor(SCREEN["unread"]),
            lane=QColor(SCREEN["lane"]),
        )

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setFont(theme.ui_font(10))
        fm = p.fontMetrics()
        widths = [12 + 5 + fm.horizontalAdvance(t) + 14 for _, t in self.ITEMS]
        x = self.width() - sum(widths) + 14
        swatch = self.swatches()
        for (key, text), w in zip(self.ITEMS, widths):
            box = QRectF(x, 3, 12, 10)
            p.fillRect(box, swatch[key])
            if key == "unread":
                p.fillRect(box, QBrush(QColor(SCREEN["hatch"]), Qt.BrushStyle.BDiagPattern))
            if key == "lane":
                p.setPen(QPen(QColor(SCREEN["grid"]), 1))
                p.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
            p.setPen(QColor(C["faint"]))
            p.drawText(QRectF(x + 17, 0, w, 16), Qt.AlignmentFlag.AlignVCenter, text)
            x += w


# ---------- the hidden code ----------

CODE_ROW = 7  # px for each tile's row of bits
CODE_CELL = (
    9  # a segment's column is at least this wide: a long film shows the stretch around the moment in view
)
CODE_GAP = 5
SHARE_H = 36  # a fine code's lane: each step's bits as a stack, read as given at the bottom
PARTS_W, PARTS_H = 96, 54  # a fine code's bits at the moment in view, laid out as the picture's parts
PARTS_GAP = 28
PARTS_HEAD = 14  # each such picture's caption


class CodeLayout:
    """Where the code strip's lanes sit, and which segment each column stands for. It shows as
    many segments as fit, with the one in view near the middle.

    A code of a few bits a step has three lanes of bits: given, read, the same. A fine one
    (`dense`) has one lane, `share`, and under it the bits of the step in view as three small
    pictures of the film's parts: `given`, `read` and `same` are those pictures then."""

    def __init__(self, d: CodeData, rect: QRectF, at: int):
        x0, w = rect.left() + HEAD_W, max(10.0, rect.width() - HEAD_W - 8)
        cols = min(d.segments, max(1, int(w // CODE_CELL)))
        self.cw = w / cols  # the whole width, as the timeline under it has
        self.first, self.stop = code_window(d.segments, min(max(0, at), d.segments - 1), cols)
        self.x0, self.w = x0, self.cw * cols
        self.dense = code_dense(d)
        self.across = parts_across(d.given.shape[1])
        self.down = d.given.shape[1] // self.across
        y = rect.top()
        self.ruler = QRectF(x0, y, self.w, 16)
        y += 18
        self.share = self.read = self.same = None
        if self.dense:
            if d.read is not None:
                self.share = QRectF(x0, y, self.w, SHARE_H)
                y += SHARE_H + CODE_GAP
            y += PARTS_HEAD
            self.given = QRectF(x0, y, PARTS_W, PARTS_H)
            if d.read is not None:
                self.read = self.given.translated(PARTS_W + PARTS_GAP, 0)
                self.same = self.read.translated(PARTS_W + PARTS_GAP, 0)
            y += PARTS_H + CODE_GAP
        else:
            lane = d.given.shape[1] * CODE_ROW
            self.given = QRectF(x0, y, self.w, lane)
            y += lane + CODE_GAP
            if d.read is not None:
                self.read = QRectF(x0, y, self.w, lane)
                y += lane + CODE_GAP
                self.same = QRectF(x0, y, self.w, lane)
                y += lane + CODE_GAP
        self.bottom = y
        self.rect = rect

    @property
    def track(self) -> QRectF:
        """The lane whose columns stand for the film's steps: where a click moves the viewer."""
        return (self.share or self.ruler) if self.dense else self.given

    def pictures(self) -> list[tuple[str, QRectF]]:
        """A fine code's pictures of the step in view, by name."""
        return [
            (k, r)
            for k, r in (("given", self.given), ("read", self.read), ("same", self.same))
            if r is not None
        ]

    def part(self, picture: QRectF, tile: int) -> QRectF:
        """Where one part of the picture sits in a fine code's picture: parts run across, then down."""
        w, h = picture.width() / self.across, picture.height() / self.down
        return QRectF(picture.left() + tile % self.across * w, picture.top() + tile // self.across * h, w, h)

    def part_at(self, pos: QPointF) -> tuple[str, int] | None:
        """Which picture of a fine code, and which of its parts, a point is in."""
        for name, r in self.pictures() if self.dense else ():
            if r.contains(pos):
                col = min(self.across - 1, int((pos.x() - r.left()) / r.width() * self.across))
                row = min(self.down - 1, int((pos.y() - r.top()) / r.height() * self.down))
                return name, row * self.across + col
        return None

    @staticmethod
    def height(d: CodeData) -> float:
        return CodeLayout(d, QRectF(0, 0, 400, 10), 0).bottom

    def x_of(self, seg: int) -> float:
        return self.x0 + (seg - self.first) * self.cw

    def seg_at(self, x: float) -> int | None:
        k = int((x - self.x0) // self.cw)
        return self.first + k if 0 <= k < self.stop - self.first else None

    def cell(self, lane: QRectF, seg: int, tile: int) -> QRectF:
        return QRectF(self.x_of(seg), lane.top() + tile * CODE_ROW, max(1.0, self.cw - 1), CODE_ROW - 1)


def paint_code(p: QPainter, rect: QRectF, d: CodeData, pal: dict, at: int | None = None) -> None:
    """The code strip: the bits the shown copy was given, the bits read from the suspect, and
    whether each read bit is the one given. `at`: the segment in view."""
    L = CodeLayout(d, rect, at if at is not None else 0)
    tiles = d.given.shape[1]
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    long = d.segments * d.seg_frames / d.fps >= 3600
    p.fillRect(QRectF(rect.left(), L.ruler.top(), rect.width(), L.ruler.height()), QColor(pal["lane"]))
    step = next((s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * L.cw >= 64), 600)
    p.setFont(theme.mono_font(9))
    for seg in range(L.first, L.stop):
        if seg % step == 0:
            x = L.x_of(seg)
            p.setPen(QPen(QColor(pal["grid"]), 1))
            p.drawLine(QPointF(x, L.ruler.bottom() - 6), QPointF(x, L.ruler.bottom()))
            if x < L.ruler.right() - 40:
                p.setPen(QColor(pal["faint"]))
                p.drawText(QPointF(x + 3, L.ruler.bottom() - 5), short_clock(seg * d.seg_frames, d.fps, long))
    p.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
    if L.dense:
        _paint_fine_code(p, rect, d, pal, L, at)
        p.restore()
        return
    for lane, text in ((L.given, "CODE GIVEN"), (L.read, "CODE READ"), (L.same, "THE SAME?")):
        if lane is None:
            continue
        p.fillRect(QRectF(rect.left(), lane.top(), HEAD_W - 6, lane.height() - 1), QColor(pal["head"]))
        p.setPen(QColor(pal["dim"]))
        p.drawText(
            QRectF(rect.left() + 8, lane.top(), HEAD_W - 16, lane.height() - 1),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
        p.fillRect(QRectF(lane.left(), lane.top(), lane.width(), lane.height() - 1), QColor(pal["lane"]))
    one, zero = pal["one"], pal["zero"]
    for seg in range(L.first, L.stop):
        for i in range(tiles):
            g = d.given[seg, i]
            p.fillRect(L.cell(L.given, seg, i), QColor(one if g > 0 else zero))
            if L.read is None or not d.covered[seg]:
                continue
            y = float(d.read[seg, i])
            if y == 0:
                for lane in (L.read, L.same):
                    p.fillRect(L.cell(lane, seg, i), QColor(pal["unread"]))
                    p.fillRect(L.cell(lane, seg, i), QBrush(QColor(pal["hatch"]), Qt.BrushStyle.BDiagPattern))
                continue
            sure = 0.3 + 0.7 * min(1.0, abs(y))
            p.fillRect(L.cell(L.read, seg, i), mix(pal["lane"], one if y > 0 else zero, sure))
            p.fillRect(
                L.cell(L.same, seg, i),
                mix(pal["lane"], pal["agree"] if (y > 0) == (g > 0) else pal["against"], sure),
            )
    if at is not None and L.first <= at < L.stop:
        last = L.same or L.given
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(pal["accent"]), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(L.x_of(at) - 1, L.given.top() - 2, L.cw + 1, last.bottom() - L.given.top() + 2))
    p.restore()


def _paint_fine_code(
    p: QPainter, rect: QRectF, d: CodeData, pal: dict, L: CodeLayout, at: int | None
) -> None:
    """A fine code: each step's bits as one stack (read as given from the bottom, read as the other
    above them, not readable on top, with a line at half), and the bits of the step in view as
    pictures of the film's parts."""
    tiles = d.given.shape[1]
    hatch = QBrush(QColor(pal["hatch"]), Qt.BrushStyle.BDiagPattern)

    def head(top: float, height: float, text: str) -> None:
        p.fillRect(QRectF(rect.left(), top, HEAD_W - 6, height), QColor(pal["head"]))
        p.setPen(QColor(pal["dim"]))
        p.drawText(
            QRectF(rect.left() + 8, top, HEAD_W - 16, height),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )

    if L.share is not None:
        lane = L.share
        head(lane.top(), lane.height(), "READ AS GIVEN")
        p.fillRect(lane, QColor(pal["lane"]))
        read, same = code_shares(d)
        for seg in range(L.first, L.stop):
            if not d.covered[seg]:
                continue
            x, w = L.x_of(seg), max(1.0, L.cw - 1)
            good = lane.height() * same[seg] / tiles
            bad = lane.height() * (read[seg] - same[seg]) / tiles
            none = lane.height() - good - bad
            if none > 0:
                box = QRectF(x, lane.top(), w, none)
                p.fillRect(box, QColor(pal["unread"]))
                p.fillRect(box, hatch)
            p.fillRect(QRectF(x, lane.top() + none, w, bad), QColor(pal["against"]))
            p.fillRect(QRectF(x, lane.bottom() - good, w, good), QColor(pal["agree"]))
        p.setPen(QPen(QColor(pal["grid"]), 1))  # half: what a copy that is not this one reads at
        p.drawLine(QPointF(lane.left(), lane.center().y()), QPointF(lane.right(), lane.center().y()))
    seg = min(max(0, at or 0), d.segments - 1)
    top = L.given.top() - PARTS_HEAD
    head(
        top,
        PARTS_HEAD + L.given.height(),
        "AT " + short_clock(seg * d.seg_frames, d.fps, d.segments * d.seg_frames / d.fps >= 3600),
    )
    one, zero = pal["one"], pal["zero"]
    for (name, box), text in zip(L.pictures(), ("CODE GIVEN", "CODE READ", "THE SAME?")):
        p.setPen(QColor(pal["dim"]))
        p.drawText(
            QRectF(box.left(), top, box.width() + PARTS_GAP, PARTS_HEAD - 2),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
        p.fillRect(box, QColor(pal["lane"]))
        for i in range(tiles):
            g = d.given[seg, i]
            cell = L.part(box, i).adjusted(0, 0, -1, -1)
            if name == "given":
                p.fillRect(cell, QColor(one if g > 0 else zero))
                continue
            if not d.covered[seg]:
                continue
            y = float(d.read[seg, i])
            if y == 0:
                p.fillRect(cell, QColor(pal["unread"]))
                p.fillRect(cell, hatch)
                continue
            sure = 0.3 + 0.7 * min(1.0, abs(y))
            p.fillRect(
                cell,
                mix(
                    pal["lane"],
                    (one if y > 0 else zero)
                    if name == "read"
                    else pal["agree"]
                    if (y > 0) == (g > 0)
                    else pal["against"],
                    sure,
                ),
            )
    if at is not None and L.first <= at < L.stop and L.share is not None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(pal["accent"]), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(L.x_of(at) - 1, L.share.top() - 2, L.cw + 1, L.share.height() + 3))


class CodeStrip(QWidget):
    """The hidden code around the moment in view: what the shown copy was given, what was read
    from the suspect, and whether they are the same, a column for each segment and a row for each
    tile. Click a column to move the viewer there."""

    seeked = Signal(int)  # original frame

    def __init__(self):
        super().__init__()
        self.data: CodeData | None = None
        self.at: int | None = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(0)

    def set_data(self, d: CodeData | None) -> None:
        self.data = d
        self.setFixedHeight(int(CodeLayout.height(d)) + 2 if d else 0)
        self.update()

    def set_playhead(self, frame: int | None) -> None:
        d = self.data
        self.at = min(d.segments - 1, frame // d.seg_frames) if d is not None and frame is not None else None
        self.update()

    def layout_(self) -> CodeLayout:
        return CodeLayout(self.data, QRectF(self.rect()), self.at or 0)

    def point_for(self, seg: int) -> QPoint:
        L = self.layout_()
        return QPointF(L.x_of(seg) + L.cw / 2, L.track.center().y()).toPoint()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(SCREEN["base"]))
        if self.data is not None:
            paint_code(p, QRectF(self.rect()), self.data, SCREEN, self.at)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if self.data is None or e.button() != Qt.MouseButton.LeftButton:
            return
        L = self.layout_()
        if L.dense and e.position().y() > L.track.bottom() + 1:
            return  # the pictures under the lane show the moment in view: nowhere to go
        seg = L.seg_at(e.position().x())
        if seg is not None:
            self.seeked.emit(seg * self.data.seg_frames + self.data.seg_frames // 2)

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self.data is None:
            return
        L = self.layout_()
        seg = L.seg_at(e.position().x())
        if L.dense:
            part = L.part_at(e.position())
            if part is not None and self.at is not None:
                QToolTip.showText(e.globalPosition().toPoint(), self.tip(self.at, part[1]), self)
            elif seg is not None and L.share is not None and L.share.contains(e.position()):
                QToolTip.showText(e.globalPosition().toPoint(), self.step_tip(seg), self)
            return
        tile = int((e.position().y() - L.given.top()) % (L.given.height() + CODE_GAP) // CODE_ROW)
        if seg is not None and e.position().y() >= L.given.top() and 0 <= tile < self.data.given.shape[1]:
            QToolTip.showText(e.globalPosition().toPoint(), self.tip(seg, tile), self)

    def step_tip(self, seg: int) -> str:
        """What one step of a fine code's lane says."""
        d = self.data
        when = short_clock(seg * d.seg_frames, d.fps, d.segments * d.seg_frames / d.fps >= 3600)
        if not d.covered[seg]:
            return f"{when}: this moment is not in the suspect file"
        tiles = d.given.shape[1]
        read, same = (int(x[seg]) for x in code_shares(d))
        if not read:
            return f"{when}: nothing could be read here"
        count = f"all {tiles} bits read" if read == tiles else f"{read} of {tiles} bits read"
        return f"{when}: {count}, {same} of them as the copy made for {d.who} was given ({same / read:.0%})"

    def tip(self, seg: int, tile: int) -> str:
        """What one bit of the strip says."""
        d = self.data
        when = short_clock(seg * d.seg_frames, d.fps, d.segments * d.seg_frames / d.fps >= 3600)
        g = 1 if d.given[seg, tile] > 0 else 0
        out = f"{when}, part {tile + 1} of the picture: the copy made for {d.who} was given {g}"
        if d.read is None:
            return out
        if not d.covered[seg]:
            return out + "; this second is not in the suspect file"
        y = float(d.read[seg, tile])
        if y == 0:
            return out + "; nothing could be read here"
        r = 1 if y > 0 else 0
        how = "clearly" if abs(y) >= 0.7 else "faintly" if abs(y) < 0.3 else "fairly clearly"
        return out + f"; read {r}, {how}: {'the same' if r == g else 'not the same'}"


class CodeLegend(Legend):
    """The code strip's colours."""

    BITS = (("one", "1"), ("zero", "0"))
    ITEMS = BITS + (("agree", "read as given"), ("against", "read as the other"), ("unread", "not readable"))
    WIDTH = 380

    def set_read(self, read: bool) -> None:
        """A file that was not read (an exact copy) has only the code it was given to show."""
        self.ITEMS = type(self).ITEMS if read else self.BITS
        self.update()

    def swatches(self) -> dict[str, QColor]:
        return dict(
            one=QColor(SCREEN["one"]),
            zero=QColor(SCREEN["zero"]),
            agree=QColor(SCREEN["agree"]),
            against=QColor(SCREEN["against"]),
            unread=QColor(SCREEN["unread"]),
        )


# ---------- recipients against the bar ----------

MAX_ROWS = 8


def tick_word(exp: int) -> str:
    return {3: "1k", 6: "1M", 9: "1B", 12: "1T"}.get(exp, f"10^{exp}")


class StandingsLayout:
    ROW = 20
    NAME_W = 150
    VALUE_W = 118

    def __init__(self, rows: list[Standing], bar: float | None, rect: QRectF):
        self.rows = rows[:MAX_ROWS]
        self.more = len(rows) - len(self.rows)
        self.bar = bar
        finite = [s.strength for s in rows if math.isfinite(s.strength)]
        self.top = max([3.0, *(f * 1.08 for f in finite)] + ([bar * 1.5] if bar else []))
        self.rect = rect
        self.y0 = rect.top() + 16
        self.x0 = rect.left() + self.NAME_W
        self.w = max(20.0, rect.width() - self.NAME_W - self.VALUE_W)

    def row_rect(self, i: int) -> QRectF:
        return QRectF(self.rect.left(), self.y0 + i * self.ROW, self.rect.width(), self.ROW)

    def x_of(self, strength: float) -> float:
        return self.x0 + self.w * (1.0 if math.isinf(strength) else min(1.0, strength / self.top))

    @staticmethod
    def height(n: int) -> float:
        return 16 + StandingsLayout.ROW * min(n, MAX_ROWS) + (18 if n > MAX_ROWS else 0) + 18


def paint_standings(
    p: QPainter, rect: QRectF, rows: list[Standing], bar: float | None, pal: dict, selected: str | None = None
) -> None:
    L = StandingsLayout(rows, bar, rect)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for i, s in enumerate(L.rows):
        r = L.row_rect(i)
        if selected and s.id == selected:
            p.fillRect(r, QColor(pal["select"]))
        p.setFont(theme.ui_font(11, QFont.Weight.DemiBold if s.named else QFont.Weight.Normal))
        p.setPen(QColor(pal["text"] if s.named or s.id == selected else pal["dim"]))
        p.drawText(
            r.adjusted(8, 0, -(r.width() - L.NAME_W + 8), 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            QFontMetrics(p.font()).elidedText(s.name, Qt.TextElideMode.ElideRight, L.NAME_W - 16),
        )
        track = QRectF(L.x0, r.center().y() - 4, L.w, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(pal["track"]))
        p.drawRoundedRect(track, 2, 2)
        if s.strength > 0:
            col = pal["info"] if math.isinf(s.strength) else pal["named"] if s.named else pal["bar"]
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(L.x0, track.top(), max(2.0, L.x_of(s.strength) - L.x0), 8), 2, 2)
        p.setFont(theme.ui_font(11))
        p.setPen(
            QColor(
                pal["named"]
                if s.named and not math.isinf(s.strength)
                else pal["info"]
                if math.isinf(s.strength)
                else pal["faint"]
            )
        )
        p.drawText(
            QRectF(L.x0 + L.w + 10, r.top(), L.VALUE_W - 12, r.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            s.text,
        )
    y_end = L.y0 + L.ROW * len(L.rows)
    if L.more:
        p.setPen(QColor(pal["faint"]))
        p.setFont(theme.ui_font(10))
        p.drawText(
            QRectF(rect.left() + 8, y_end, rect.width(), 18),
            Qt.AlignmentFlag.AlignVCenter,
            f"and {L.more} more, all weaker",
        )
        y_end += 18
    if bar is None:  # an exact copy: no odds to put on an axis
        p.restore()
        return
    p.setFont(theme.ui_font(9))
    exp = 3
    while exp <= L.top:
        x = L.x_of(exp)
        p.setPen(QPen(QColor(pal["grid"]), 1))
        p.drawLine(QPointF(x, L.y0), QPointF(x, y_end))
        p.setPen(QColor(pal["faint"]))
        p.drawText(QRectF(x - 20, y_end + 2, 40, 14), Qt.AlignmentFlag.AlignCenter, tick_word(exp))
        exp += 3 if L.top < 30 else 6
    p.drawText(
        QRectF(L.x0 - 60, y_end + 2, 56, 14),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        "odds  1 in",
    )
    if bar is not None:
        x = L.x_of(bar)
        p.setPen(QPen(QColor(pal["accent"]), 1.2, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x, L.y0 - 2), QPointF(x, y_end))
        p.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        p.setPen(QColor(pal["accent"]))
        p.drawText(QRectF(x - 120, rect.top(), 240, 14), Qt.AlignmentFlag.AlignCenter, "BAR FOR NAMING")
    p.restore()


class StandingsChart(QWidget):
    """Every recipient's evidence as a bar against the bar for naming. Click one to show their
    agreement on the timeline."""

    picked = Signal(str)  # recipient id

    def __init__(self):
        super().__init__()
        self.standings: list[Standing] = []
        self.bar: float | None = None
        self.selected: str | None = None
        self.pickable: set[str] = set()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(
        self, rows: list[Standing], bar: float | None, pickable: set[str], selected: str | None
    ) -> None:
        self.standings, self.bar, self.pickable, self.selected = rows, bar, pickable, selected
        self.setFixedHeight(int(StandingsLayout.height(len(rows))))
        self.setCursor(Qt.CursorShape.PointingHandCursor if pickable else Qt.CursorShape.ArrowCursor)
        self.update()

    def select(self, rid: str | None) -> None:
        self.selected = rid
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        if self.standings:
            paint_standings(p, QRectF(self.rect()), self.standings, self.bar, SCREEN, self.selected)

    def row_point(self, i: int) -> QPoint:
        return StandingsLayout(self.standings, self.bar, QRectF(self.rect())).row_rect(i).center().toPoint()

    def mousePressEvent(self, e: QMouseEvent) -> None:
        L = StandingsLayout(self.standings, self.bar, QRectF(self.rect()))
        i = int((e.position().y() - L.y0) // L.ROW)
        if 0 <= i < len(L.rows) and L.rows[i].id in self.pickable:
            self.select(L.rows[i].id)
            self.picked.emit(L.rows[i].id)


# ---------- pictures for paper ----------


def picture(width: int, height: int, paint, scale: float = 2.0) -> QImage:
    """Draw `paint(p, rect)` into an image `scale` times the size, for a crisp page."""
    img = QImage(round(width * scale), round(height * scale), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    p.scale(scale, scale)
    paint(p, QRectF(0, 0, width, height))
    p.end()
    return img


def reveal_picture(shown: Shown, aspect: float, width: int = 800, given: bool = False) -> QImage | None:
    """The mark over the grey original, as the Reveal pane draws it: the one found in the suspect,
    or (`given`) the one painted into the shown recipient's copy."""
    heat = shown.given if given else shown.heat
    if heat is None or shown.backdrop is None:
        return None
    h = round(width / aspect)
    img = QImage(width, h, QImage.Format.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    r = QRectF(0, 0, width, h)
    p.drawImage(r, shown.backdrop)
    p.fillRect(r, QColor(0, 0, 0, DIM))
    p.drawImage(r, heat)
    p.end()
    return img
