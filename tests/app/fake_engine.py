"""Engine stand-ins for the child process (importable by name, as spawn needs)."""

import os
import time

from sela_mark.errors import TextDoesNotFit, Unmarkable
from selamark_app import engine
from selamark_app.model import CancelledEv, Failed, Finished, Progressed, RenderOutcome, Started


def hang(request, q, cancel) -> None:
    """An engine that never answers Cancel."""
    q.put(Started(os.getpid()))
    while True:
        time.sleep(1)


def checks_cancel(request, q, cancel) -> None:
    """An engine that does nothing but check Cancel, as the real one does every frame."""
    q.put(Started(os.getpid()))
    while not cancel.is_set():
        pass


def checks_cancel_then_says_so(job, q, cancel, key=None) -> None:
    """A render that waits for Cancel and then stops as the engine does: with its last word."""
    q.put(Started(os.getpid()))
    q.put(Progressed("encode", 0.1))
    while not cancel.is_set():
        time.sleep(0.01)
    q.put(CancelledEv())


def finishes_though_cancelled(job, q, cancel, key=None) -> None:
    """A render that was in its last step when Cancel came: it ends as finished, not as cancelled."""
    q.put(Started(os.getpid()))
    q.put(Progressed("publish", 0.99))
    while not cancel.is_set():
        time.sleep(0.01)
    out = engine.expected_outputs(job)
    q.put(Finished(RenderOutcome(out[-1], tuple(out[:-1]))))


def renders(job, q, cancel, key=None) -> None:
    """A render that writes nothing: it reports each stage, then finishes, or fails as the engine
    does for a black source when the source's name says "black"."""
    q.put(Started(os.getpid()))
    for stage, done in (("prepare", 0.01), ("encode", 0.5), ("verify", 0.95), ("publish", 0.99)):
        if cancel.is_set():
            q.put(CancelledEv())
            return
        q.put(Progressed(stage, done))
    if "black" in job.source.name:
        q.put(Failed(engine.explain(Unmarkable("source leaves no room for the hidden mark", 0, 10))))
        return
    out = engine.expected_outputs(job)
    q.put(Finished(RenderOutcome(out[-1], tuple(out[:-1]))))


def refuses_the_longest_name(job, q, cancel, key=None) -> None:
    """A render the engine refuses because one name does not fit the picture."""
    q.put(Started(os.getpid()))
    q.put(Failed(engine.explain(TextDoesNotFit(max(job.names, key=len), (1920, 1080)))))


def dies(request, q, cancel) -> None:
    """An engine that says something on stderr and then dies without a last word, as a crash in
    native code would (no crash dialog: the process just ends)."""
    import faulthandler
    import sys

    print("the engine's last words", file=sys.stderr, flush=True)
    print(f"faulthandler on: {faulthandler.is_enabled()}", file=sys.stderr, flush=True)
    os._exit(3)


def finishes(request, q, cancel) -> None:
    import sys

    print("a warning on the way", file=sys.stderr, flush=True)
    q.put(Started(os.getpid()))
    q.put(Finished(None))


def waits(job, q, cancel, key=None) -> None:
    """A render that stays in its encode stage until it is cancelled, writing nothing."""
    q.put(Started(os.getpid()))
    q.put(Progressed("encode", 0.5))
    while not cancel.is_set():
        time.sleep(0.01)
    q.put(CancelledEv())


def stages_files(job, q, cancel, key=None) -> None:
    """A render stopped mid-encode: it has taken its locks and started its partial copies, under the
    engine's own names, and goes no further until it is killed."""
    from selamark_app.engine import expected_outputs

    job.copies_dir.mkdir(parents=True, exist_ok=True)
    job.keys_dir.mkdir(parents=True, exist_ok=True)
    for lock in (job.keys_dir / f"{job.job}.lock", job.copies_dir / f".{job.job}.lock"):
        lock.write_text(job.run_id, encoding="ascii")
    for copy in expected_outputs(job)[:-1]:
        copy.with_name(f"{copy.name}.{job.run_id}.partial").write_bytes(b"half a copy")
    q.put(Started(os.getpid()))
    q.put(Progressed("encode", 0.5))
    while True:
        time.sleep(1)


def publishes_then_dies(job, q, cancel, key=None) -> None:
    """A render that published its key file and every copy and then died before its last word (as
    in SourceTrack.keep()), with one partial copy of its own still there (a hard link made, its
    partial name not yet removed)."""
    from selamark_app.engine import expected_outputs

    q.put(Started(os.getpid()))
    job.copies_dir.mkdir(parents=True, exist_ok=True)
    job.keys_dir.mkdir(parents=True, exist_ok=True)
    *copies, manifest = expected_outputs(job)
    manifest.write_text("{}", encoding="utf-8")
    for copy in copies:
        copy.write_bytes(b"a published copy")
    copies[0].with_name(f"{copies[0].name}.{job.run_id}.partial").write_bytes(b"a published copy")
    os._exit(3)


def _publish(job, copies: int | None = None) -> None:
    """Put the key file and the first `copies` copies (all by default) where a render publishes them."""
    from selamark_app.engine import expected_outputs

    job.copies_dir.mkdir(parents=True, exist_ok=True)
    job.keys_dir.mkdir(parents=True, exist_ok=True)
    from sela_mark.embed import Manifest

    *made, manifest = expected_outputs(job)
    Manifest(2, job.job, "00" * 32, str(job.source), "0" * 64, 64, 36, "24/1", 24, 24, 4, [], {}).save(
        manifest
    )
    for copy in made[:copies]:
        copy.write_bytes(b"a published copy, finished and checked " * 4)


def publishes_then_is_stopped(job, q, cancel, key=None) -> None:
    """A render that published its key file and every copy, then was killed after Cancel's grace
    (EngineProcess then says CancelledEv)."""
    q.put(Started(os.getpid()))
    _publish(job)
    q.put(CancelledEv())


def publishes_then_crashes(job, q, cancel, key=None) -> None:
    """A render that published its key file and every copy, then died before its last word
    (EngineProcess then says the engine stopped unexpectedly)."""
    from selamark_app.model import Problem, ProblemKind

    q.put(Started(os.getpid()))
    _publish(job)
    q.put(
        Failed(
            Problem(
                ProblemKind.ENGINE_CRASHED,
                "The engine stopped unexpectedly. Try again; if it keeps happening, restart selamark.",
                "exit code 3",
            )
        )
    )


def publishes_one_then_crashes(job, q, cancel, key=None) -> None:
    """A render killed while publishing: its key file and its first copy are in place, no other."""
    from selamark_app.model import Problem, ProblemKind

    q.put(Started(os.getpid()))
    _publish(job, copies=1)
    q.put(
        Failed(
            Problem(
                ProblemKind.ENGINE_CRASHED,
                "The engine stopped unexpectedly. Try again; if it keeps happening, restart selamark.",
                "exit code 3",
            )
        )
    )


def reads_on_workers(request, q, cancel) -> None:
    """A long mark read's start, as detect makes it in the engine: its pool of worker processes,
    given one segment to read. Its last word says whether the workers started."""
    import numpy as np

    import sela_mark.detect as dt
    from selamark_app.model import Problem, ProblemKind

    q.put(Started(os.getpid()))
    try:
        r = dt._SegmentReader(
            10**6, bytes(32), 16, 16, np.ones((16, 16), np.float32), np.ones((1, 16, 16), np.float32)
        )
        try:
            ok = r.pool is not None and r.submit(0, []).result(timeout=60) == []
        finally:
            r.close()
        q.put(Finished(ok))
    except BaseException as e:
        q.put(Failed(Problem(ProblemKind.ENGINE_CRASHED, f"{type(e).__name__}: {e}")))


def leaves_at_the_key_name(
    job, q, cancel, key=None, content: bytes | None = None, copy: bytes | None = None
) -> None:
    """A render killed while it published its key file on a drive without hard links: the key's
    name reserved and never filled (holding `content`; None: the run id, as the engine writes it),
    and, given `copy`, a file with those bytes at the first copy's name. Then killed after Cancel."""
    from selamark_app.engine import expected_outputs

    q.put(Started(os.getpid()))
    job.copies_dir.mkdir(parents=True, exist_ok=True)
    job.keys_dir.mkdir(parents=True, exist_ok=True)
    *made, manifest = expected_outputs(job)
    manifest.write_bytes(job.run_id.encode("ascii") if content is None else content)
    if copy is not None:
        made[0].write_bytes(copy)
    q.put(CancelledEv())


def makes_reference(request, q, cancel) -> None:
    """Make Reference as the engine does it, without a film: the key file gains its reference field,
    replaced whole, and the sealed file is beside it."""
    import json

    manifest, original = request
    q.put(Started(os.getpid()))
    q.put(Progressed("hash", 0.1))
    q.put(Progressed("reference", 0.6))
    d = json.loads(manifest.read_text(encoding="utf-8"))
    field = {
        "file": "oldjob.reference",
        "sha256": "ef" * 32,
        "size": 6,
        "plain_sha256": "01" * 32,
        "chain": "setpts=PTS-STARTPTS,fps=24/1",
        "width": 640,
        "height": 360,
    }
    (manifest.parent / field["file"]).write_bytes(b"sealed")
    d["reference"] = field
    tmp = manifest.with_name(manifest.name + ".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, manifest)
    q.put(Finished(field))


def search_with_a_bug(request, q, cancel) -> None:
    """The real search target, its search failing as a bug would (an error nobody foresaw)."""
    from selamark_app import runner

    def bug(*a, **k):
        raise TypeError(
            "int() argument must be a string, a bytes-like object or a real number, not 'NoneType'"
        )

    runner.search = bug
    return runner.run_search(request, q, cancel)
