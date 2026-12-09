"""An engine that dies leaves what it said, and the traceback of a fatal error, in a log in the
app's data folder; the message names that file. A run that ends normally leaves no log."""

import time

import fake_engine

from selamark_app.model import Failed, Finished, ProblemKind
from selamark_app.runner import EngineProcess


def run(proc: EngineProcess, seconds: float = 30) -> list:
    proc.start()
    events, deadline = [], time.monotonic() + seconds
    while not proc.done:
        assert time.monotonic() < deadline, events
        events += proc.poll()
        time.sleep(0.02)
    return events


def test_a_crashed_engine_leaves_its_last_words_in_a_log_the_message_names(tmp_path):
    events = run(EngineProcess(fake_engine.dies, None, log_dir=tmp_path / "logs"))
    last = events[-1]
    assert isinstance(last, Failed) and last.problem.kind is ProblemKind.ENGINE_CRASHED
    log = last.problem.path
    assert log is not None and log.parent == tmp_path / "logs" and str(log) in last.problem.message
    said = log.read_text(encoding="utf-8")
    assert "the engine's last words" in said and "faulthandler on: True" in said
    assert "exit code 3" in last.problem.detail


def test_an_engine_that_finishes_leaves_no_log(tmp_path):
    proc = EngineProcess(fake_engine.finishes, None, log_dir=tmp_path / "logs")
    assert isinstance(run(proc)[-1], Finished)
    proc._proc.join(10)
    assert list((tmp_path / "logs").iterdir()) == []


def test_old_logs_are_pruned(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    for i in range(30):
        (logs / f"engine-20260101-0000{i:02d}-1-{i}.log").write_text("old", encoding="utf-8")
    run(EngineProcess(fake_engine.dies, None, log_dir=logs))
    assert len(list(logs.glob("engine-*.log"))) <= 20
