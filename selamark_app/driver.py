"""Drives an engine run from the Qt event loop: start it, poll its events on a timer, cancel it."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from .model import CancelledEv, EngineEvent, Phase, Run
from .runner import EngineProcess


class RunDriver(QObject):
    """Owns one `Run` state and the process behind it. `changed` fires after every event."""

    changed = Signal(object, object)        # (Run, EngineEvent | None)

    def __init__(self, parent: QObject | None = None, interval_ms: int = 50):
        super().__init__(parent)
        self.run = Run()
        self.proc: EngineProcess | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._poll)

    @property
    def busy(self) -> bool:
        return self.run.busy

    def start(self, proc: EngineProcess) -> None:
        """Start the engine, then say the run is running. An engine that cannot be started raises
        here and leaves the run as it was: nothing would ever end a run with no engine behind it."""
        run = self.run.start(time.monotonic())  # refused while a run is on, before a second engine starts
        proc.start()
        self.run = run
        self.proc = proc
        self.timer.start()
        self.changed.emit(self.run, None)

    def edited(self) -> None:
        run = self.run.edited()
        if run is not self.run:
            self.run = run
            self.changed.emit(run, None)

    def cancel(self) -> None:
        if self.run.phase is Phase.RUNNING and self.proc is not None:
            self.proc.cancel()
            self.run = self.run.cancel()
            self.changed.emit(self.run, None)

    def _poll(self) -> None:
        if self.proc is None:
            return
        for ev in self.proc.poll():
            self._apply(ev)
        if self.proc.done:
            self.timer.stop()
            self.proc = None

    def _apply(self, ev: EngineEvent) -> None:
        self.run = self.run.apply(ev)
        self.changed.emit(self.run, ev)

    def stop_now(self) -> None:
        """When no event loop is left to wait in (the window is already gone): stop the engine at
        once and remove what its run made. A quit from the window cancels and waits instead."""
        if self.proc is None:
            return
        self.timer.stop()
        self.cancel()
        left = self.proc.kill_now()
        self.proc = None
        self._apply(CancelledEv(left))
