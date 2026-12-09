"""A search's answer in words a producer reads in one second: who, which copy, how sure, how it
was found, and which jobs were searched. Pure: the Trace page and the PDF report say the same."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime

from sela_mark import film as film_step
from sela_mark.embed import Manifest

from .model import (
    ANSWER_BADGE,
    ORIGINAL_GAPS,
    SOUND_FOUND,
    Answer,
    Film,
    LibraryEntry,
    ProblemKind,
    SearchOutcome,
    Tone,
    TraceOutcome,
    Tried,
    Verdict,
    clock_text,
    not_read,
    odds_sentence,
    unchecked,
)


@dataclass(frozen=True)
class Words:
    badge: str
    tone: Tone
    headline: str
    line: str  # which copy, or which film
    sure: str  # how sure, in words
    how: str  # how it was found
    phone: bool  # a phone recording could have ended here: say so


def made_text(created: str) -> str:
    """An ISO date and time as '4 Dec 2026, 04:21'."""
    try:
        d = datetime.fromisoformat(created)
    except ValueError:
        return created[:16].replace("T", " ")
    return f"{d.day} {d.strftime('%b %Y, %H:%M')}"


def wrong_odds(o: SearchOutcome) -> float:
    """log10 of the chance that a person named did not leak: the weakest named person's own bound,
    times every recipient of the job and every job planned for reading, the jobs the file could be
    (as the bar for naming is set). It holds for each person named."""
    t = o.trace
    named = [r for r in t.rows if r.accused] or list(t.rows[:1])
    weakest = max(r.log10_bound for r in named)
    return weakest + math.log10(max(1, len(t.rows))) + math.log10(max(1, o.tests))


def looked_text(o: SearchOutcome) -> str:
    """What the film step compared: the motion of the whole file, or of stretches of a long one, and
    the shortest stretch of one of our films it finds wherever that sits."""
    shortest = f"{film_step.SHORTEST_S:.0f} s"
    if not o.duration_s or o.duration_s <= film_step.WHOLE_S:
        return (
            "By motion: how its picture changes from frame to frame, over the whole file, against each job's "
            f"original film. A stretch of one of our films shorter than about {shortest} inside it may not be "
            "seen."
        )
    return (
        f"By motion: how its picture changes from frame to frame, over {film_step.EXCERPTS} stretches of "
        f"{film_step.EXCERPT_S:.0f} s spread through it ({clock_text(film_step.looked_at(o.duration_s))} of "
        f"{clock_text(o.duration_s)}), against each job's original film. A part of one of our films outside "
        f"those stretches, or shorter than about {shortest} inside them, would not be seen."
    )


def earlier_text(t: TraceOutcome) -> str:
    """Earlier checks of this very file (by its SHA-256) in the job's log: when, with what error
    chance, and what each found. Nothing to say for a file checked once; a log that could not be
    read says so."""
    from .engine import epsilon_words

    if t.earlier_unread:
        return "Earlier checks of this file could not be read: the job's log is damaged."
    if not t.earlier:
        return ""
    n = len(t.earlier)

    def one(r) -> str:
        who = r.get("accused") or []
        found = f"{r.get('verdict', '?')}" + (f" ({', '.join(map(str, who))})" if who else "")
        try:
            chance = f"error chance {epsilon_words(float(r['epsilon']))}"
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            chance = "error chance not recorded"
        return f"{made_text(str(r.get('date', '')))}, {chance}: {found}"

    shown = [one(r) for r in t.earlier[-3:]]
    more = f" (and {len(t.earlier) - 3} before)" if len(t.earlier) > 3 else ""
    head = (
        f"This file was checked {n + 1} times here; earlier: "
        if t.checks_recorded
        else f"This check could not be recorded; this file was checked {'once' if n == 1 else f'{n} times'} here "
        "before: "
    )
    return head + "; ".join(shown) + more + "."


def jobs_text(n: int) -> str:
    return f"{n} {'job' if n == 1 else 'jobs'}"


def film_text(o: SearchOutcome, job: LibraryEntry | None) -> str:
    """The film the file matched: its source file and every job made from it, so a clip of a film
    made into several jobs is not taken for a copy of the one job named."""
    if job is None:
        return "one of our films"
    same = [t.job for t in o.tried if t.film is Film.SAME]
    if len(same) > 1:
        return f"{job.source.name}, the film of jobs {', '.join(same[:-1])} and {same[-1]}"
    return f"the film of job {job.job} ({job.source.name})"


def shared_text(tests: int) -> str:
    """How the error chance was split: over every job planned for reading (the jobs the file could
    be), read or not, since a match ends the search; nothing to say when one was planned."""
    return f", shared over the {jobs_text(tests)} it could be" if tests > 1 else ""


def checked_text(rows: tuple[Tried, ...]) -> str:
    """What the jobs it could check found, when one of them is or may be our film (its picture
    matched, or its mark was read): an incomplete answer leads with it. Nothing to say when they
    were all another film."""
    ok = [t for t in rows if not (unchecked(t) or not_read(t))]
    if not any(t.film is Film.SAME or t.verdict is not None for t in ok):
        return ""
    listed = [f"{t.job} ({tried_text(t)})" for t in ok[:3]] + (["more"] if len(ok) > 3 else [])
    return f"In the {jobs_text(len(ok))} it could check: {and_text(listed)}."


def copy_files(o: SearchOutcome) -> tuple[str, ...]:
    """The issued file of each person named, as the job's key file records it."""
    if o.trace is None or not o.trace.accused or o.answer not in (Answer.EXACT, Answer.MATCH):
        return ()
    try:
        m = Manifest.load(o.manifest)
    except Exception:  # noqa: BLE001 - the answer stands without the file names
        return ()
    files = {r.name: r.file for r in m.recipients}
    return tuple(files[n] for n in o.trace.accused if n in files)


def and_text(items: list[str]) -> str:
    return ", ".join(items[:-1]) + f" and {items[-1]}" if len(items) > 1 else "".join(items)


def copy_line(who: tuple[str, ...], which: str, files: tuple[str, ...]) -> str:
    """Which copy: the person (or people) named, the job, and each issued file."""
    many = len(who) > 1
    return (
        f"The {'copies' if many else 'copy'} issued to {and_text(list(who))}: {which}"
        + (f", {'files' if len(files) > 1 else 'file'} {and_text(list(files))}" if files else "")
        + "."
    )


def differs_text(o: SearchOutcome) -> str:
    """With "use originals that differ" on: which jobs were compared with an original that is not
    the file their copies were made from."""
    jobs = [t.job for t in o.tried if t.differs]
    if not jobs:
        return ""
    return (
        f" The original used for {and_text(jobs)} is not the file its copies were made from (“Use originals "
        "that differ” was on), so the evidence there may be weaker."
    )


def reference_text(o: SearchOutcome) -> str:
    """Which jobs were read against their saved reference, and why: one plain sentence."""
    jobs = [t.job for t in o.tried if t.reference]
    if not jobs:
        return ""
    if len(jobs) == 1:
        return (
            f" Job {jobs[0]} was read against the job's saved reference, because its original film was not "
            "found."
        )
    return (
        f" Jobs {and_text(jobs)} were read against each job's saved reference, because their original films "
        "were not found."
    )


def words(o: SearchOutcome, job: LibraryEntry | None, files: tuple[str, ...] = ()) -> Words:
    """Everything the answer card says. `job` is the job the answer comes from; `files` the
    issued file of each person named."""
    w = _words(o, job, files)
    note = differs_text(o) + reference_text(o) + sound_text(o.trace)
    return replace(w, how=w.how + note) if note else w


def sound_text(t: TraceOutcome | None) -> str:
    """How found, when the job's sound mark took part in the answer: one plain sentence."""
    if t is None or t.sound != "used" or t.verdict is Verdict.EXACT:
        return ""
    return (
        f" Read from the picture and the sound: {t.sound_bits:,} of the sound's {t.sound_bits_total:,} bits."
    )


def sound_detail(t: TraceOutcome | None) -> str | None:
    """What came of the job's sound mark, for Details and the report; None when the job did not mark it."""
    if t is None or not t.sound or t.verdict is Verdict.EXACT:
        return None
    return {
        "used": f"{t.sound_bits:,} of {t.sound_bits_total:,} bits read, presence {t.sound_presence:.1f} "
        f"(found above {SOUND_FOUND:.0f})",
        "not found": f"Its mark was not found in the sound (presence {t.sound_presence:.1f}): the picture alone was read",
        "no sound": "The file has no sound: the picture alone was read",
        "not placed": "No stretch long enough to read the sound: the picture alone was read",
        "needs original": "The sound's mark is read against the original film only, and this trace read the saved "
        "reference: the picture alone was read",
    }.get(t.sound, "The picture alone was read")


def _words(o: SearchOutcome, job: LibraryEntry | None, files: tuple[str, ...]) -> Words:
    badge, tone = ANSWER_BADGE[o.answer]
    which = f"job {job.job}, made {made_text(job.created)}" if job else ""
    searched = jobs_text(len(o.tried))
    who = ", ".join(o.trace.accused) if o.trace else ""
    film = film_text(o, job)
    by = next((t for t in o.tried if t.manifest == o.manifest), None)
    match o.answer:
        case Answer.EXACT:
            return Words(
                badge,
                tone,
                who,
                copy_line(o.trace.accused, which, files),
                "Byte-for-byte identical copy.",
                "Exact copy: the file's fingerprint (SHA-256) is the one recorded when this copy was made.",
                False,
            )
        case Answer.IDENTICAL:
            copies = [f"{p} (job {j}, file {f})" for j, p, f in o.same_bytes]
            listed = ", ".join(copies[:-1]) + f" and to {copies[-1]}" if len(copies) > 1 else "".join(copies)
            return Words(
                badge,
                tone,
                "The same file went to more than one person",
                f"This file is byte for byte the copy issued to {listed or 'several people'}.",
                "Nobody named: each of them got this very file, so it can't tell which one leaked it.",
                "Exact copy: the file's fingerprint (SHA-256) is the one recorded for each of these copies.",
                False,
            )
        case Answer.MATCH:
            return Words(
                badge,
                tone,
                who,
                copy_line(o.trace.accused, which, files),
                odds_sentence(wrong_odds(o), many=len(o.trace.accused) > 1),
                "Found by the hidden mark: the file was changed (re-compressed, resized or cut), so it is "
                "no longer the issued file."
                + (
                    f" The error chance is shared over the {jobs_text(o.tests)} it could be."
                    if o.tests > 1
                    else ""
                ),
                False,
            )
        case Answer.MIXED:
            return Words(
                badge,
                tone,
                "One of our copies, nobody named",
                f"The hidden mark of {which} is in this file, but it fits no single copy.",
                "Nobody is named: copies may have been mixed together.",
                "Found by the hidden mark.",
                False,
            )
        case Answer.NEEDS_ORIGINAL:
            why = by.problem.message if by and by.problem else "Its original film is missing."
            matched = (
                "picture"
                if by and by.film is Film.SAME
                else "motion"
                if by and by.film is Film.UNKNOWN and round(by.seconds) >= 1
                else None
            )
            found = "" if matched else checked_text(tuple(t for t in o.tried if t is not by))
            return Words(
                badge,
                tone,
                "Needs the original film",
                (
                    f"The {matched} matches {film}, but the hidden mark can't be read without the original. "
                    if matched
                    else f"{found} Job {by.job} could not be checked. "
                    if found and by
                    else ""
                )
                + why,
                "Nobody named, nobody cleared yet.",
                "By motion and picture, against each job's original film. Relink Original points this "
                "job to its film, and the search runs again.",
                False,
            )
        case Answer.INCOMPLETE:
            gaps = [t for t in o.tried if unchecked(t) or not_read(t)]
            n_ok = len(o.tried) - len(gaps)
            why = "; ".join(f"{t.job} ({tried_text(t)})" for t in gaps[:3]) + (
                ", and more" if len(gaps) > 3 else ""
            )
            found = checked_text(o.tried)  # our film, or a mark read: lead with it
            own = [f"Job {t.job}: {t.problem.message}" for t in gaps if own_words(t)]
            told = (
                own[:2]
                + ([f"And {len(own) - 2} more."] if len(own) > 2 else [])
                + (
                    ["Make the others reachable (plug in their drive), then trace again."]
                    if len(own) < len(gaps)
                    else []
                )
            )
            return Words(
                badge,
                tone,
                "Not every job could be checked"
                if found
                else "Not found in the jobs it could check"
                if n_ok
                else "No job could be checked",
                (
                    f"{found} {len(gaps)} could not be checked: "
                    if found
                    else f"Not found in the {jobs_text(n_ok)} it could check; {len(gaps)} could not be checked: "
                    if n_ok
                    else f"None of the {jobs_text(len(gaps))} could be checked: "
                )
                + why
                + ".",
                "Nobody named, nobody cleared: the jobs it could not check may still hold this file.",
                "Exact copy, same film and hidden mark, in each job it could check. " + " ".join(told),
                False,
            )
        case Answer.DAMAGED:  # only ever our film, its pictures confirmed
            return Words(
                badge,
                tone,
                "Too damaged to tell",
                f"The picture matches {film}, but too little of the hidden mark survived to name anyone.",
                "Nobody named, nobody cleared.",
                "A very short clip, heavy compression or a camera pointed at a screen often ends here.",
                True,
            )
        case Answer.UNMARKED if by is not None and by.verdict is Verdict.NOT_ENOUGH:
            lined = (
                f"Its motion lines up with job {by.job} for {round(by.seconds)} s, but no picture matched"
                if round(by.seconds) >= 1
                else "It could not be lined up with any of our films"
            )
            return Words(
                badge,
                tone,
                "No mark of ours found",
                f"{lined} and too little could be read. It may be another film, or our film filmed off "
                "a screen.",
                "Nobody named, nobody cleared.",
                "No picture confirmed it is one of our films, so the hidden mark of each job it might be "
                "was read: too little could be read to tell either way.",
                True,
            )
        case Answer.NOT_OURS if o.source_file:
            gaps = [t for t in o.tried if unchecked(t)]
            read = [
                t for t in o.tried if t.verdict in (Verdict.NOT_FOUND, Verdict.NOT_ENOUGH)
            ]  # named nobody
            sure = (
                "Byte-for-byte the source file of the jobs it could check, but "
                + and_text([f"{t.job} ({tried_text(t)})" for t in gaps[:3]])
                + (", and more," if len(gaps) > 3 else "")
                + " could not be checked and may have issued this very file as a copy, so nobody is cleared."
                if gaps
                else "Byte-for-byte the source file. The hidden mark of "
                + and_text([f"{t.job} ({tried_text(t)})" for t in read[:3]])
                + (", and more," if len(read) > 3 else "")
                + " was read too and names nobody: nobody named, nobody cleared."
                if read
                else "Byte-for-byte the source file: it carries no one's mark."
            )
            return Words(
                "SOURCE FILE",
                tone,
                "The original film file, not a copy",
                f"This is the original film file itself: the untouched source of {which}.",
                sure,
                "Its fingerprint (SHA-256) is the one recorded for the job's source.",
                False,
            )
        case Answer.NOT_OURS:
            return Words(
                badge,
                tone,
                "Our film, no mark of ours found",
                f"The picture matches {film}, but none of our jobs' hidden marks was found in it. It may come "
                "from the original or another source of the film, or from a marked copy whose mark did not "
                "survive.",
                "Nobody named, nobody cleared.",
                "By motion, then picture, against each job's original film; then the hidden mark of each "
                "job of that film was read, and none was found.",
                True,
            )
        case Answer.UNMARKED:
            return Words(
                badge,
                tone,
                "No mark of ours found",
                f"No hidden mark from any of the {searched} was found in it.",
                "Nobody named, nobody cleared.",
                "Its picture could not be matched to a film for sure, so the mark of each job it might be "
                "was read instead.",
                True,
            )
        case Answer.OTHER_FILM:
            return Words(
                badge,
                tone,
                "Not our film",
                f"Its motion lines up with none of the films of the {searched} on this computer.",
                "Nobody named.",
                looked_text(o),
                False,
            )
    return Words(
        badge,
        tone,
        "No jobs to search",
        "There are no jobs on this computer yet.",
        "",
        "Make copies on the Mark page first, or add a job's manifest on the Jobs page.",
        False,
    )


def short_words(o: SearchOutcome) -> tuple[str, Tone]:
    """The answer in a few words, for a list of files: what was found, and who is named."""
    badge, tone = ANSWER_BADGE[o.answer]
    who = (
        ", ".join(o.trace.accused) if o.trace is not None and o.answer in (Answer.EXACT, Answer.MATCH) else ""
    )
    return (f"{badge.capitalize()} · {who}" if who else badge.capitalize()), tone


def own_words(t: Tried) -> bool:
    """A job that could not be checked for a reason only its problem's own sentence gives (a filter
    this ffmpeg lacks, a damaged key file, a read that failed): not a key file or an original to
    bring back."""
    return (
        unchecked(t)
        and t.problem is not None
        and t.problem.kind not in ORIGINAL_GAPS | {ProblemKind.MISSING_KEY}
    )


def tried_text(t: Tried) -> str:
    """What the search found in one job, in a few words (and that its film was its saved reference)."""
    said = _tried_text(t)
    return f"{said}, against its saved reference" if t.reference else said


def _tried_text(t: Tried) -> str:
    if t.verdict is Verdict.EXACT:
        return "exact copy"
    if t.by_hash is not None:
        return t.by_hash.value
    if t.problem is not None and t.problem.kind is ProblemKind.MISSING_ORIGINAL:
        return "original missing"
    if t.problem is not None and t.problem.kind is ProblemKind.WRONG_ORIGINAL:
        return "original is not the same file"
    if t.problem is not None and t.problem.kind is ProblemKind.BAD_ORIGINAL:
        return "original can't be read"
    if t.problem is not None and t.problem.kind is ProblemKind.MISSING_KEY:
        return "key file not found"
    if t.problem is not None and t.film is None:
        return "could not read its key file"
    if t.problem is not None:
        return "could not be checked"
    if t.verdict is not None:
        return {
            Verdict.MATCH: "hidden mark names someone",
            Verdict.NO_MATCH: "hidden mark, nobody named",
            Verdict.NOT_FOUND: "same film, no mark" if t.film is Film.SAME else "no mark",
            Verdict.NOT_ENOUGH: "too little mark left"
            if t.film is Film.SAME
            else "no picture matched, too little read",
        }[t.verdict]
    return {
        None: "different file",
        Film.SAME: "same film, not read",
        Film.OTHER: "another film",
        Film.UNKNOWN: "not read",
        Film.NO_ORIGINAL: "original missing",
    }[t.film]
