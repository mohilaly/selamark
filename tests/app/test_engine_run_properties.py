"""An engine run always ends, once, and Cancel always ends it within its grace: checked on the real
`runner.EngineProcess` over any order of what its engine does (reports, says its last word, dies with
or without one, hears Cancel or not, leaves files that are slow to remove) and of when the window
polls it and presses Cancel.

The engine process, its queue and its cancel flag are stood in for, and the clock is the `now` the
window passes to `poll`; the rules under test are EngineProcess's own. After every step:
- the run gives exactly one last word (Finished, Failed or CancelledEv), as its last event, and
  nothing after it;
- an engine's own last word is the one given: never replaced by one the window makes up;
- an engine is killed only after Cancel and once its grace is over, never before;
- once Cancel was pressed, the run has ended by its grace plus the clean-up time;
- a run that ends without the engine's own word has tried to remove every file it left, and names
  those it could not remove.
"""

from __future__ import annotations

import queue

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from selamark_app.model import CancelledEv, Failed, Finished, Progressed
from selamark_app.runner import CLEANUP_S, EngineProcess

GRACE = 10.0
LAST = (Finished, Failed, CancelledEv)


class Proc:
    def __init__(self):
        self.alive, self.killed_at, self.exitcode, self.pid = True, None, None, 4242

    def is_alive(self) -> bool:
        return self.alive

    def kill(self) -> None:
        self.alive, self.exitcode = False, -9
        self.killed_at = Run.now

    def join(self, timeout=None) -> None:
        pass


class Flag:
    def __init__(self):
        self.on = False

    def set(self) -> None:
        self.on = True

    def is_set(self) -> bool:
        return self.on


class Queue:
    def __init__(self):
        self.items: list = []

    def get_nowait(self):
        if not self.items:
            raise queue.Empty
        return self.items.pop(0)

    def get(self, timeout=None):
        return self.get_nowait()

    def close(self) -> None:
        pass


class Leftover:
    """A file the run left: removed at once, or only after a while (ffmpeg still holding it)."""

    def __init__(self, name: str, free_at: float):
        self.name, self.free_at, self.gone = name, free_at, False

    def unlink(self, missing_ok=False) -> None:
        if Run.now < self.free_at:
            raise PermissionError(self.name)
        self.gone = True


class Run(RuleBasedStateMachine):
    now = 0.0

    @initialize(stuck=st.lists(st.sampled_from([0.0, 3.0, 30.0]), max_size=3))
    def begin(self, stuck):
        Run.now = 0.0
        self.files = [Leftover(f"part{i}", t) for i, t in enumerate(stuck)]
        self.e = EngineProcess(
            lambda *a: None, None, leftovers_of=lambda: [f for f in self.files if not f.gone]
        )
        self.e._proc, self.e._q, self.e._cancel = Proc(), Queue(), Flag()
        self.got: list = []
        self.said = None  # the engine's own last word, once it has put it on the queue
        self.cancel_at = None

    # ---- the engine ----

    @precondition(lambda self: self.e._proc.alive and self.said is None)
    @rule(done=st.floats(0, 1))
    def reports(self, done):
        self.e._q.items.append(Progressed("encode", done))

    @precondition(lambda self: self.e._proc.alive and self.said is None)
    @rule(word=st.sampled_from(["finished", "failed", "cancelled"]))
    def says_its_last_word(self, word):
        if word == "cancelled" and not self.e._cancel.on:
            word = "finished"  # an engine reports Cancelled only once asked to stop
        self.said = {"finished": Finished(None), "failed": Failed(None), "cancelled": CancelledEv()}[word]
        self.e._q.items.append(self.said)

    @precondition(lambda self: self.e._proc.alive)
    @rule()
    def exits(self):
        self.e._proc.alive, self.e._proc.exitcode = False, 0 if self.said else 1

    # ---- the window ----

    @rule(seconds=st.sampled_from([0.0, 0.25, 1.0, 5.0, GRACE, 30.0]))
    def polls(self, seconds):
        Run.now += seconds
        self.got += self.e.poll(Run.now)

    @rule()
    def presses_cancel(self):
        if self.cancel_at is None and not self.e.done:
            self.cancel_at = Run.now
        self.e.cancel(Run.now)

    # ---- what must always hold ----

    @invariant()
    def one_last_word_at_the_end(self):
        if not hasattr(self, "e"):
            return
        last = [i for i, ev in enumerate(self.got) if isinstance(ev, LAST)]
        assert len(last) <= 1, self.got
        if last:
            assert last[0] == len(self.got) - 1, self.got
            assert self.e.done
        else:
            assert not self.e.done

    @invariant()
    def the_engines_own_word_is_kept(self):
        if not hasattr(self, "e") or not self.got or not isinstance(self.got[-1], LAST):
            return
        if self.said is not None and self.e._proc.killed_at is None:
            assert self.got[-1] is self.said, (self.got[-1], self.said)

    @invariant()
    def killed_only_after_the_grace(self):
        if not hasattr(self, "e") or self.e._proc.killed_at is None:
            return
        assert self.cancel_at is not None, "killed without Cancel"
        assert self.e._proc.killed_at >= self.cancel_at + GRACE

    @invariant()
    def cancel_ends_the_run_in_time(self):
        """Polled once the grace and the clean-up time are over, a cancelled run has ended."""
        if not hasattr(self, "e") or self.cancel_at is None or self.e.done:
            return
        assert Run.now < self.cancel_at + GRACE + CLEANUP_S + 30.0, "still running long after Cancel"
        if Run.now >= self.cancel_at + GRACE + CLEANUP_S:
            self.got += self.e.poll(Run.now)
            Run.now += CLEANUP_S
            self.got += self.e.poll(Run.now)
            assert self.e.done, "Cancel did not end the run"

    @invariant()
    def leftovers_removed_or_named(self):
        if not hasattr(self, "e") or not self.got or not isinstance(self.got[-1], (Failed, CancelledEv)):
            return
        if self.got[-1] is self.said:
            return  # the engine cleaned up itself
        named = set(self.got[-1].leftovers)
        for f in self.files:
            assert f.gone or f in named, f"{f.name} neither removed nor named"


def test_an_engine_run_ends_once_and_cancel_always_ends_it():
    from hypothesis.stateful import run_state_machine_as_test

    run_state_machine_as_test(Run, settings=settings(max_examples=300, stateful_step_count=25, deadline=None))
