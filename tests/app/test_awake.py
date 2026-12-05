"""While the engine works the computer stays awake; however the run ends, it may sleep again."""
import multiprocessing as mp
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sela_mark.progress import Cancelled
from selamark_app import awake, runner
from selamark_app.model import CancelledEv, Failed, Finished, MarkJob, SearchRequest
from selamark_app.search import Job

JOB = MarkJob(Path("src.mp4"), "awake", ("Name One",), Path("copies"), Path("keys"))
TRACE = SearchRequest(Path("found.mp4"), (Job(Path("keys/awake.manifest.json")),), Path("cache"))


@pytest.fixture
def sleep_calls(monkeypatch):
    """The OS stay-awake call, stubbed: "hold" and "release" in the order they were made."""
    calls = []
    if sys.platform == "win32":
        import ctypes

        def set_state(flags):
            calls.append("hold" if flags & awake.ES_SYSTEM_REQUIRED else "release")
            return awake.ES_CONTINUOUS
        monkeypatch.setattr(ctypes.windll.kernel32, "SetThreadExecutionState", set_state)
    elif sys.platform == "darwin":
        class Caffeinate:
            def __init__(self, args, **kwargs):
                assert args[:3] == [awake.CAFFEINATE, "-i", "-w"]
                calls.append("hold")

            def terminate(self):
                calls.append("release")

            def wait(self, timeout=None):
                return 0
        monkeypatch.setattr(awake.subprocess, "Popen", Caffeinate)
    else:
        pytest.skip("selamark keeps only Windows and macOS awake")
    return calls


class Queue(list):
    put = list.append


def finishes():
    return "keys/awake.manifest.json"


def cancelled():
    raise Cancelled()


def fails():
    raise OSError("disk gone")


@pytest.mark.parametrize("ends, last", [(finishes, Finished), (cancelled, CancelledEv), (fails, Failed)])
def test_a_render_holds_the_computer_awake_only_while_the_engine_works(sleep_calls, monkeypatch, ends, last):
    during = []

    def engine(*args, **kwargs):
        during.append(list(sleep_calls))
        return ends()
    monkeypatch.setattr(runner, "embed", engine)
    q = Queue()
    runner.run_render(JOB, q, None)
    assert during == [["hold"]], "held while the engine works"
    assert sleep_calls == ["hold", "release"], "let go once it stops"
    assert isinstance(q[-1], last)


@pytest.mark.parametrize("ends, last", [(cancelled, CancelledEv), (fails, Failed)])
def test_a_trace_holds_the_computer_awake_only_while_the_engine_works(sleep_calls, monkeypatch, ends, last):
    during = []

    def engine(*args, **kwargs):
        during.append(list(sleep_calls))
        return ends()
    monkeypatch.setattr(runner, "search", engine)
    q = Queue()
    runner.run_search(TRACE, q, None)
    assert during == [["hold"]] and sleep_calls == ["hold", "release"]
    assert isinstance(q[-1], last)


def held_by_this_thread() -> bool:
    import ctypes
    f = ctypes.windll.kernel32.SetThreadExecutionState
    f.argtypes, f.restype = [ctypes.c_uint32], ctypes.c_uint32
    return bool(f(0) & awake.ES_SYSTEM_REQUIRED)        # 0 reads the state without changing it


def hold_in_child(q, go) -> None:
    with awake.keep_awake():
        q.put(held_by_this_thread() if sys.platform == "win32" else "holding")
        go.wait(60)
    q.put(held_by_this_thread() if sys.platform == "win32" else "released")


def caffeinated_for(pid: int) -> bool:
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    return f"on behalf of Process ID {pid}\n" in out


def wait_for(pred, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="selamark keeps only Windows and macOS awake")
def test_the_operating_system_sees_the_hold_and_its_end():
    ctx = mp.get_context("spawn")
    q, go = ctx.Queue(), ctx.Event()
    child = ctx.Process(target=hold_in_child, args=(q, go), daemon=True)
    child.start()
    first = q.get(timeout=30)
    if sys.platform == "win32":
        assert first is True, "Windows reports the engine thread's hold"
        go.set()
        assert q.get(timeout=30) is False, "and its end"
    else:
        assert wait_for(lambda: caffeinated_for(child.pid)), "pmset lists the hold for the engine's process"
        go.set()
        assert q.get(timeout=30) == "released"
        assert wait_for(lambda: not caffeinated_for(child.pid)), "and drops it once the run ends"
        never = ctx.Event()                 # held here: Process.start() drops its own reference to args
        killed = ctx.Process(target=hold_in_child, args=(q, never), daemon=True)
        killed.start()
        assert q.get(timeout=30) == "holding" and wait_for(lambda: caffeinated_for(killed.pid))
        killed.kill()
        assert wait_for(lambda: not caffeinated_for(killed.pid)), "a killed engine leaves no hold behind"
    child.join(10)
