"""The Mark page's viewer: the source frame with the exact name card on top, a scrubber and transport.

Paused frames come from the engine's `grab_frame` (the source chain embed uses). Playback streams
frames from ffmpeg at preview size on a reader thread; the UI shows whichever frame is due.
"""

from __future__ import annotations

import math
import queue
import subprocess
import sys
import threading
import time
from dataclasses import astuple, dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from sela_mark.embed import Settings, card_level, preview_card
from sela_mark.video import Info, chain_problem, ffmpeg_paths, grab_frame, source_chain

from . import theme
from .model import CARD_XY, ClipFacts, file_stamp, timecode
from .theme import C
from .widgets import ElidedLabel, HugLabel, label, plain_tip, shortcut, tool_button

MAX_PREVIEW = (1280, 720)
CARD_DELAY_MS = 150  # typing in the inspector redraws the card once it pauses
END = "end"  # the stream ran out of frames


def no_source() -> tuple[str, str]:
    return "No film yet", f"Drop it on the Film panel (1, top left), or press {shortcut('Ctrl+O')}."


NO_WINDOW = dict(creationflags=subprocess.CREATE_NO_WINDOW) if sys.platform == "win32" else {}


def preview_size(facts: ClipFacts, avail: QSize, dpr: float) -> tuple[int, int]:
    """The decode size: fits the view (in device pixels), never above the source or 720p."""
    w = min(facts.width, MAX_PREVIEW[0], max(64, round(avail.width() * dpr)))
    h = round(w * facts.height / facts.width)
    if h > min(facts.height, MAX_PREVIEW[1], max(36, round(avail.height() * dpr))):
        h = min(facts.height, MAX_PREVIEW[1], max(36, round(avail.height() * dpr)))
        w = round(h * facts.width / facts.height)
    return max(2, w // 2 * 2), max(2, h // 2 * 2)


def to_qimage(rgb: np.ndarray) -> QImage:
    h, w, _ = rgb.shape
    return QImage(np.ascontiguousarray(rgb).data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


def card_qimage(name: str, size: tuple[int, int], s: Settings) -> QImage:
    im = preview_card(name, size, s).convert("RGBA")
    data = im.tobytes("raw", "RGBA")
    return QImage(data, im.width, im.height, 4 * im.width, QImage.Format.Format_RGBA8888).copy()


def card_for_view(name: str, size: tuple[int, int], full: tuple[int, int], s: Settings) -> QImage | str:
    """The card at the viewer's size, or why it cannot be drawn on the copy.

    The layout scales with the picture, but the smallest text is a fixed number of pixels, so a
    line refused at the smaller size is checked at the copy's own size and shown scaled down."""
    from .engine import explain

    try:
        return card_qimage(name, size, s)
    except ValueError as e:
        if size == full:
            return explain(e).message
    try:
        return card_qimage(name, full, s).scaled(
            *size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
    except ValueError as e:
        return explain(e).message


class FrameGrabber(QObject):
    """Paused frames on a worker thread; only the latest request is served. Each answer names the
    source and pre-filter it was decoded with, so an answer for a replaced source can be dropped."""

    ready = Signal(object, int, QImage)  # (path, pre_filter), frame, image
    failed = Signal(object, str)

    def __init__(self):
        super().__init__()
        self._cv = threading.Condition()
        # (path, frame, seconds, size, pre-filter, the film's probe, its file_stamp then)
        self._want: tuple[Path, int, float, tuple[int, int], str | None, Info | None, tuple | None] | None = (
            None
        )
        self._stop = False
        self.busy = False
        threading.Thread(target=self._loop, daemon=True, name="selamark-grab").start()

    def request(
        self,
        path: Path,
        frame: int,
        t: float,
        size: tuple[int, int],
        pre_filter: str | None,
        info: Info | None = None,
        stamp: tuple[int, int] | None = None,
    ) -> None:
        """`info`: the file as probed when it was opened, and `stamp` its file_stamp then: while the file
        still has that stamp, a frame does not probe it again."""
        with self._cv:
            self._want = (path, frame, t, size, pre_filter, info, stamp)
            self._cv.notify()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()

    def _loop(self) -> None:
        while True:
            with self._cv:
                while self._want is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                path, frame, t, size, pre, info, stamp = self._want
                self._want = None
                self.busy = True
            try:
                if info is not None and file_stamp(path) != stamp:  # replaced since: probed again
                    info = None
                signal, args = (
                    self.ready,
                    ((path, pre), frame, to_qimage(grab_frame(path, t, size, pre, info))),
                )
            except Exception as e:
                signal, args = self.failed, ((path, pre), str(e))
            finally:
                self.busy = False
            if self._stop:
                return
            try:
                signal.emit(*args)
            except RuntimeError:  # the viewer closed while this frame was decoding
                return


def stream_filters(facts: ClipFacts, size: tuple[int, int], pre_filter: str | None) -> str:
    """What playback reads the source through: the engine's own chain, so a Pre-filter sits where a
    render and a paused frame put it (before the crop to an even size), then the preview size.
    Made from what was read when the clip was loaded: the file is not probed again as playback
    starts (it may be gone by then, and this is the window's thread)."""
    w, h = size
    chain = facts.chain
    if pre_filter and chain_problem(pre_filter):
        pre_filter = None  # one Underprint does not run: the field says so, and nothing reads through it
    if pre_filter:
        chain = (
            source_chain(facts.info, pre_filter)
            if facts.info
            else ",".join(x for x in (chain, pre_filter) if x)
        )
    return f"{chain},scale={w}:{h}:flags=bilinear,format=rgb24" if chain else f"scale={w}:{h},format=rgb24"


class FrameStream:
    """Frames from `start` onward at preview size, decoded ahead on a reader thread."""

    def __init__(self, facts: ClipFacts, start_frame: int, size: tuple[int, int], pre_filter: str | None):
        self.size, self.next_index = size, start_frame
        self.frames: queue.Queue = queue.Queue(maxsize=12)
        w, h = size
        vf = stream_filters(facts, size, pre_filter)
        t = start_frame / float(facts.fps)
        cmd = (
            [ffmpeg_paths()[0], "-v", "error", "-nostdin"]
            + (["-ss", f"{t:.6f}"] if t > 0 else [])
            + ["-i", str(facts.path), "-map", "0:v:0", "-an", "-vf", vf, "-f", "rawvideo", "-"]
        )
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=w * h * 3 * 4, **NO_WINDOW
        )
        self._stop = threading.Event()
        threading.Thread(target=self._read, args=(start_frame,), daemon=True, name="selamark-play").start()

    def _read(self, i: int) -> None:
        w, h = self.size
        n = w * h * 3
        try:
            while not self._stop.is_set():
                buf = self.proc.stdout.read(n)
                if len(buf) < n:
                    break
                img = QImage(buf, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
                while not self._stop.is_set():
                    try:
                        self.frames.put((i, img), timeout=0.1)
                        break
                    except queue.Full:
                        continue
                i += 1
        finally:
            while not self._stop.is_set():
                try:
                    self.frames.put(END, timeout=0.1)
                    break
                except queue.Full:
                    continue

    def close(self) -> None:
        self._stop.set()
        if self.proc.poll() is None:
            self.proc.kill()
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            pass


class FrameView(QWidget):
    """Draws the frame letterboxed, with the name card scaled into exactly the same rectangle."""

    resized = Signal()
    pressed = Signal(float, float)  # where in the picture (0 to 1 across and down) a drag began,
    dragged = Signal(float, float)  # where it is now,
    released = Signal()  # and that it ended

    def __init__(self):
        super().__init__()
        self.setObjectName("Viewer")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 180)
        self.frame: QImage | None = None
        self.card: QImage | None = None
        self.card_strength = lambda: 1.0  # how strongly the card shows now (a card that comes and goes)
        self._press: QPointF | None = None  # where a press landed; it becomes a drag once it has moved
        self._dragging = self._movable = False
        self.aspect = 16 / 9
        self.empty_text, self.empty_hint = no_source()  # shown while there is no frame
        self.notice = ""

    def frame_rect(self) -> QRectF:
        r = QRectF(self.rect()).adjusted(16, 16, -16, -16)
        w = min(r.width(), r.height() * self.aspect)
        h = w / self.aspect
        return QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.resized.emit()

    def set_movable(self, on: bool) -> None:
        """Whether the card can be dragged here (there is one to drag)."""
        self.setCursor(Qt.CursorShape.OpenHandCursor if on else Qt.CursorShape.ArrowCursor)
        self._movable = on

    def _at(self, pos: QPointF) -> tuple[float, float]:
        fr = self.frame_rect()
        return (pos.x() - fr.left()) / max(1.0, fr.width()), (pos.y() - fr.top()) / max(1.0, fr.height())

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if (
            self._movable
            and e.button() == Qt.MouseButton.LeftButton
            and self.frame_rect().contains(e.position())
        ):
            self._press = e.position()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self._press is None:
            return
        if not self._dragging and (e.position() - self._press).manhattanLength() >= DRAG_PX:
            self._dragging = True  # a click alone moves nothing
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.pressed.emit(*self._at(self._press))
        if self._dragging:
            self.dragged.emit(*self._at(e.position()))

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if self._dragging:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.released.emit()
        self._press, self._dragging = None, False

    def paintEvent(self, e: QPaintEvent) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C["viewer"]))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        fr = self.frame_rect()
        if self.frame is None:
            p.setPen(QColor(C["faint"]))
            p.setFont(theme.ui_font(13, QFont.Weight.DemiBold))
            r = QRectF(self.rect())
            p.drawText(r.adjusted(0, -14, 0, -14), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            p.setFont(theme.ui_font(11))
            p.drawText(r.adjusted(0, 14, 0, 14), Qt.AlignmentFlag.AlignCenter, self.empty_hint)
        else:
            p.drawImage(fr, self.frame)
            if self.card is not None and (strength := self.card_strength()) > 0:
                p.setOpacity(strength)
                p.drawImage(fr, self.card)
                p.setOpacity(1.0)
            p.setPen(QPen(QColor("#26262b"), 1))
            p.drawRect(fr.adjusted(-0.5, -0.5, 0.5, 0.5))
        if self.notice:
            p.setFont(theme.ui_font(11, QFont.Weight.DemiBold))
            m = p.fontMetrics()
            tw = min(m.horizontalAdvance(self.notice) + 24, fr.width() - 16)
            box = QRectF(fr.center().x() - tw / 2, fr.top() + 10, tw, 26)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(44, 27, 26, 235))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("#f0a39c"))
            p.drawText(
                box.adjusted(8, 0, -8, 0),
                Qt.AlignmentFlag.AlignCenter,
                m.elidedText(self.notice, Qt.TextElideMode.ElideRight, int(box.width() - 16)),
            )


TICK_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)  # seconds between timeline ticks


def tick_step(secs: float) -> int:
    """Seconds between ticks: the smallest step that keeps the timeline to 40 ticks, whole hours
    for a film past 40 hours."""
    for s in TICK_STEPS:
        if secs / s <= 40:
            return s
    return 3600 * math.ceil(secs / 40 / 3600)


def tick_label(i: int, secs: float) -> str:
    """A tick's time: MM:SS, or H:MM:SS throughout when the film runs an hour or more."""
    if secs >= 3600:
        return f"{i // 3600}:{i // 60 % 60:02d}:{i % 60:02d}"
    return f"{i // 60:02d}:{i % 60:02d}"


class Scrubber(QWidget):
    """A timeline strip: second ticks, the played part, and an amber playhead you can drag."""

    scrubbed = Signal(int)
    released = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.frames, self.fps, self.pos = 0, Fraction(24), 0
        self._drag = False

    def set_clip(self, frames: int, fps: Fraction) -> None:
        self.frames, self.fps, self.pos = frames, fps, 0
        self.update()

    def set_pos(self, f: int) -> None:
        self.pos = f
        self.update()

    def _x(self, f: float) -> float:
        return 10 + (self.width() - 20) * (f / max(1, self.frames - 1))

    def _frame_at(self, x: float) -> int:
        return round(min(1, max(0, (x - 10) / max(1, self.width() - 20))) * max(0, self.frames - 1))

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if self.frames and e.button() == Qt.MouseButton.LeftButton:
            self._drag = True
            self.scrubbed.emit(self._frame_at(e.position().x()))

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self._drag:
            self.scrubbed.emit(self._frame_at(e.position().x()))

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if self._drag:
            self._drag = False
            self.released.emit()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(C["header"]))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = 19
        track = QRectF(10, y - 2, self.width() - 20, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(track, 2, 2)
        if not self.frames:
            return
        fps = float(self.fps)
        secs = self.frames / fps
        step = tick_step(secs)
        p.setFont(theme.mono_font(9))
        for i in range(0, int(secs) + 1, step):
            x = self._x(i * fps)
            major = i % (step * 5) == 0
            p.setPen(QPen(QColor("#4a4a52" if major else "#36363c"), 1))
            p.drawLine(QPointF(x, 3 if major else 7), QPointF(x, 12))
            if major and x < self.width() - 40:
                p.setPen(QColor(C["faint"]))
                p.drawText(QPointF(x + 3, 10), tick_label(i, secs))
        played = QRectF(10, y - 2, self._x(self.pos) - 10, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["accent_lo"]))
        p.drawRoundedRect(played, 2, 2)
        x = self._x(self.pos)
        p.setBrush(QColor(C["accent"]))
        p.drawRect(QRectF(x - 1, 2, 2, self.height() - 4))
        p.drawPolygon([QPointF(x - 5, 2), QPointF(x + 5, 2), QPointF(x, 8)])


SAMPLE_NAME = "Recipient Name"  # the card previewed before there is a recipient
DRAG_PX = 4  # a press must move this far before it drags the card


@dataclass
class Card:
    name: str | None
    settings: Settings
    visible: bool


class Viewer(QFrame):
    """Source viewer with transport and the name card of the recipient picked in `recipient`."""

    card_changed = Signal(str)
    card_moved = Signal(float, float)  # the name's new centre, dragged in the picture

    def __init__(self):
        super().__init__()
        self.facts: ClipFacts | None = None
        self.pos = 0
        self.rate = 0  # frames per frame-time: 0 paused, 1 play, 2/4 fast, -1/-2 reverse
        self.card_spec = Card(None, Settings(), True)
        self._card: tuple[tuple, QImage | str] | None = None  # the last card drawn, by what it shows
        self._grab = (False, 0.0, 0.0)  # the name a drag holds (the mirrored one?) and where it was taken
        self._stream: FrameStream | None = None
        self._ahead: tuple[int, QImage] | None = None
        self._clock = (0.0, 0)  # (monotonic start, frame at start)
        self._pre_filter: str | None = None
        self._problem = {"frame": "", "card": ""}  # why the frame or the card can't be shown
        self.grabber = FrameGrabber()
        self.grabber.ready.connect(self._on_grab)
        self.grabber.failed.connect(self._on_grab_failed)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.resize_timer = QTimer(self, singleShot=True, interval=120)
        self.resize_timer.timeout.connect(self._refresh)
        self.card_timer = QTimer(self, singleShot=True, interval=CARD_DELAY_MS)
        self.card_timer.timeout.connect(self._draw_card)
        self._build()

    # ---------- layout ----------

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        title = QFrame()
        title.setObjectName("ViewerTitle")
        t = QHBoxLayout(title)
        t.setContentsMargins(10, 0, 6, 0)
        t.setSpacing(8)
        self.title = label("PREVIEW", name="PanelTitle")
        # Whose copy the picture shows: the person picked in the list of recipients. With nobody
        # there yet it is a sample name, and says so.
        self.who = HugLabel("", "value")  # a long name shortens: it never widens the window
        self.clip = ElidedLabel("", "hint")
        t.addWidget(self.title)
        t.addWidget(self.who)
        t.addWidget(self.clip, 1)
        self.recipient = QComboBox(self)  # holds the names and the one picked; never shown
        self.recipient.hide()
        self.recipient.currentTextChanged.connect(self._recipient_picked)
        self._say_who()
        lay.addWidget(title)
        self.view = FrameView()
        self.view.card_strength = self._card_strength
        self.view.pressed.connect(self._card_grabbed)
        self.view.dragged.connect(self._card_dragged)
        self.view.resized.connect(self.resize_timer.start)
        lay.addWidget(self.view, 1)
        self.scrub = Scrubber()
        self.scrub.scrubbed.connect(self._scrubbed)
        lay.addWidget(self.scrub)
        bar = QFrame()
        bar.setObjectName("Transport")
        bar.setFixedHeight(40)
        b = QHBoxLayout(bar)
        b.setContentsMargins(12, 0, 12, 0)
        b.setSpacing(2)
        self.tc = QLabel("00:00:00:00")
        self.tc.setObjectName("Timecode")
        self.tc.setFixedWidth(130)
        self.dur = QLabel("00:00:00:00")
        self.dur.setObjectName("TimecodeDim")
        self.dur.setFixedWidth(130)
        self.dur.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        b.addWidget(self.tc)
        b.addStretch(1)
        self.buttons = {}
        for key, ic, tip, slot in (
            ("start", "to-start", f"Go to start ({shortcut('Home')})", self.go_start),
            ("back", "step-back", f"Back one frame ({shortcut('Left')})", lambda: self.step(-1)),
            ("play", "play", f"Play / pause ({shortcut('Space')})", self.toggle),
            ("fwd", "step-forward", f"Forward one frame ({shortcut('Right')})", lambda: self.step(1)),
            ("end", "to-end", f"Go to end ({shortcut('End')})", self.go_end),
        ):
            btn = tool_button("", ic, tip, "transport", slot)
            btn.setIcon(theme.icon(ic, C["text"] if key == "play" else C["dim"], C["text"], px=18))
            btn.setIconSize(QSize(18, 18) if key == "play" else QSize(15, 15))
            self.buttons[key] = btn
            b.addWidget(btn)
        b.addStretch(1)
        b.addWidget(self.dur)
        lay.addWidget(bar)
        self._enable(False)

    def _enable(self, on: bool) -> None:
        for btn in self.buttons.values():
            btn.setEnabled(on)
        self.scrub.setEnabled(on)

    # ---------- source and card ----------

    def load(self, facts: ClipFacts | None, pre_filter: str | None = None) -> None:
        self.pause()
        self.facts, self.pos, self._pre_filter = facts, 0, pre_filter
        self.view.frame = None
        self._card = None
        self._say_who()
        self._set_problem("frame", "")
        self._set_problem("card", "")
        if facts is None:
            self.view.empty_text, self.view.empty_hint = no_source()
            self.clip.setText("")
            self.scrub.set_clip(0, Fraction(24))
            self._enable(False)
            self.view.update()
            return
        self.view.aspect = facts.aspect
        fps = facts.fps
        self.scrub.set_clip(facts.frames, fps)
        self.dur.setText(timecode(max(0, facts.frames - 1), fps))
        self._enable(True)
        self._show_pos()
        self._request(0)
        self._update_card()

    def set_pre_filter(self, pre_filter: str | None) -> None:
        if pre_filter != self._pre_filter:
            self._pre_filter = pre_filter
            if self.facts:
                self._request(self.pos)

    def set_recipients(self, names: list[str]) -> None:
        current = self.recipient.currentText()
        self.recipient.blockSignals(True)
        self.recipient.clear()
        self.recipient.addItems(names)
        if current in names:
            self.recipient.setCurrentText(current)
        elif names:  # with a placeholder set, Qt leaves a refilled combo on index -1
            self.recipient.setCurrentIndex(0)
        self.recipient.blockSignals(False)
        self._recipient_picked(self.recipient.currentText())

    def show_recipient(self, name: str) -> None:
        self.recipient.setCurrentText(name)

    def set_card_settings(self, s: Settings, visible: bool) -> None:
        self.card_spec = Card(self.card_spec.name, s, visible)
        self._update_card()

    def _recipient_picked(self, name: str) -> None:
        self.card_spec = Card(name or None, self.card_spec.settings, self.card_spec.visible)
        self._say_who()
        self._update_card()
        self.card_changed.emit(name)

    def _say_who(self) -> None:
        name = self.card_spec.name
        if self.facts is None:  # no picture yet: nobody's copy to speak of
            self.who.setText("")
            return
        self.who.setText(
            f"Copy for {name}" if name else f"“{SAMPLE_NAME}” is a sample, until you add who gets a copy"
        )
        if name:  # the whole name, cut short or not, and how to see another's
            self.who.setToolTip(
                plain_tip(f"{self.who.text()}\nClick a name in the list to see that person's copy")
            )

    def _update_card(self) -> None:
        spec = self.card_spec
        self.view.set_movable(bool(self.facts) and spec.visible)
        if not self.facts or not spec.visible:
            self.card_timer.stop()
            self.view.card = None
            self._set_problem("card", "")
            return
        self.card_timer.start()

    def _draw_card(self) -> None:
        """The card of the recipient picked, or with no recipients yet, of a sample name: the look
        can be set before anyone is added."""
        spec = self.card_spec
        if not self.facts or not spec.visible:
            return
        name = spec.name or SAMPLE_NAME
        size, full = self._size(), (self.facts.width, self.facts.height)
        key = (name, astuple(spec.settings), size, full)
        if self._card is None or self._card[0] != key:
            self._card = (key, card_for_view(name, size, full, spec.settings))
        got = self._card[1]
        self.view.card = None if isinstance(got, str) else got
        self._set_problem("card", got if isinstance(got, str) else "")

    def _card_strength(self) -> float:
        """Paused, the card is shown whole, so its look can be set anywhere in the film; playing,
        a card that comes and goes does so as it will on the copies."""
        if not self.facts or not self.rate:
            return 1.0
        return card_level(self.pos / float(self.facts.fps), self.card_spec.settings)

    def _card_grabbed(self, x: float, y: float) -> None:
        """A drag began at (x, y): it moves the name nearest to it, and keeps hold of it where it was taken."""
        s = self.card_spec.settings
        mirrored = s.card_both and abs(x - (1 - s.card_x)) < abs(x - s.card_x)
        self._grab = (mirrored, (1 - s.card_x if mirrored else s.card_x) - x, s.card_y - y)

    def _card_dragged(self, x: float, y: float) -> None:
        mirrored, dx, dy = self._grab
        lo, hi = CARD_XY
        nx, ny = min(hi, max(lo, x + dx)), min(hi, max(lo, y + dy))
        self.card_moved.emit(round(1 - nx if mirrored else nx, 4), round(ny, 4))

    def _set_problem(self, kind: str, text: str) -> None:
        self._problem[kind] = text
        self.view.notice = self._problem["frame"] or self._problem["card"]
        self.view.update()

    # ---------- position ----------

    def _size(self) -> tuple[int, int]:
        return preview_size(self.facts, self.view.frame_rect().size().toSize(), self.devicePixelRatioF())

    def _request(self, frame: int) -> None:
        if self.facts:
            size = self._size()
            self._show_clip(size)
            if self.view.frame is None:
                self.view.empty_text, self.view.empty_hint = "Opening…", self.facts.path.name
                self.view.update()
            self.grabber.request(
                self.facts.path,
                frame,
                frame / float(self.facts.fps),
                size,
                self._pre_filter,
                self.facts.info,
                self.facts.stamp,
            )

    def _show_clip(self, size: tuple[int, int]) -> None:
        """The clip's facts, and the size the picture and card are drawn at when the screen is smaller."""
        f = self.facts
        scaled = f"   ·   preview at {size[0]}×{size[1]}" if size != (f.width, f.height) else ""
        self.clip.setText(f"{f.path.name}   ·   {f.width}×{f.height}   ·   {float(f.fps):.3g} fps{scaled}")
        self.clip.setToolTip(
            "The picture and the name card are drawn at the viewer's size. Each copy gets the "
            f"same card at {f.width}×{f.height}."
            if scaled
            else ""
        )

    def _current(self, source: tuple[Path, str | None]) -> bool:
        return self.facts is not None and source == (self.facts.path, self._pre_filter)

    def _on_grab(self, source: tuple[Path, str | None], frame: int, img: QImage) -> None:
        if not self._current(source):
            return
        self._set_problem("frame", "")
        if self.rate <= 0 or self._stream is None:
            self.view.frame = img
            self.view.update()

    def _on_grab_failed(self, source: tuple[Path, str | None], why: str) -> None:
        if not self._current(source):
            return
        if self.view.frame is None:
            self.view.empty_text, self.view.empty_hint = "No picture", self.facts.path.name
        self._set_problem("frame", "Can't show this frame: " + why[:80])

    def _refresh(self) -> None:
        if self.facts and self.rate == 0:
            self._request(self.pos)
        self._update_card()

    def _show_pos(self) -> None:
        if self.facts:
            self.tc.setText(timecode(self.pos, self.facts.fps))
            self.scrub.set_pos(self.pos)

    def _last(self) -> int:
        return max(0, self.facts.frames - 1) if self.facts else 0

    def seek(self, frame: int) -> None:
        if not self.facts:
            return
        frame = min(self._last(), max(0, frame))
        playing = self.rate
        if playing:
            self._stop_stream()
        self.pos = frame
        self._show_pos()
        if playing > 0:
            self._start_stream()
        elif not playing:
            self._request(frame)
        else:
            self._clock = (time.monotonic(), frame)

    def _scrubbed(self, frame: int) -> None:
        self.pause()
        self.seek(frame)

    def step(self, n: int) -> None:
        self.pause()
        self.seek(self.pos + n)

    def go_start(self) -> None:
        self.pause()
        self.seek(0)

    def go_end(self) -> None:
        self.pause()
        self.seek(self._last())

    # ---------- playback ----------

    def toggle(self) -> None:
        self.pause() if self.rate else self.play(1)

    def play(self, rate: int = 1) -> None:
        if not self.facts:
            return
        if rate > 0 and self.pos >= self._last():
            self.pos = 0
        self._stop_stream()
        self.rate = rate
        self._clock = (time.monotonic(), self.pos)
        if rate > 0:
            self._start_stream()
        self.timer.start(max(4, int(500 / float(self.facts.fps))))
        self.buttons["play"].setIcon(theme.icon("pause", C["text"], C["text"], px=18))

    def pause(self) -> None:
        was = self.rate
        self.rate = 0
        self.timer.stop()
        self._stop_stream()
        self.buttons["play"].setIcon(theme.icon("play", C["text"], C["text"], px=18))
        if was and self.facts:
            self._request(self.pos)

    def shuttle(self, direction: int) -> None:
        """J/K/L: K stops; L plays forward, faster on each press; J the same backwards."""
        if direction == 0:
            self.pause()
            return
        if self.rate and (self.rate > 0) == (direction > 0):
            self.play(max(-4, min(4, self.rate * 2)))
        else:
            self.play(direction)

    def _start_stream(self) -> None:
        self._stream = FrameStream(self.facts, self.pos, self._size(), self._pre_filter)
        self._clock = (time.monotonic(), self.pos)

    def _stop_stream(self) -> None:
        self._ahead = None
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def _tick(self) -> None:
        if not self.facts or not self.rate:
            return
        t0, f0 = self._clock
        due = f0 + int((time.monotonic() - t0) * float(self.facts.fps) * self.rate)
        if self.rate < 0:
            due = max(0, due)
            if due != self.pos and not self.grabber.busy:
                self.pos = due
                self._show_pos()
                self._request(due)
            if due == 0:
                self.pause()
            return
        shown = None
        while self._stream is not None:
            item = self._ahead
            self._ahead = None
            if item is None:
                try:
                    item = self._stream.frames.get_nowait()
                except queue.Empty:
                    break
            if item is None or item == END:
                self._stream.close()  # its ffmpeg has ended: wait for it, close its pipe
                self._stream = None
                break
            if item[0] > due:  # not due yet: keep it for the next tick
                self._ahead = item
                break
            shown = item
        if shown is not None:
            self.pos, self.view.frame = shown
            self.view.update()
            self._show_pos()
            if shown[0] < due - 2:  # decoding fell behind: slow the clock, don't skip ahead
                self._clock = (time.monotonic(), shown[0])
        if self._stream is None and shown is None:
            self.pause()

    def shutdown(self) -> None:
        self.pause()
        self.grabber.stop()
