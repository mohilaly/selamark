# Trace

The user drops a suspect file on the Trace page, and SELAMARK searches every job by itself. An exact copy names its person from its fingerprint. A re-encoded clip names its person from the hidden mark. A file with none of the jobs' marks names nobody.

## Sub-features

- `trace-exact`: an unchanged copy gives the answer "Exact copy" and names its person.
- `trace-match`: a copy cut, shrunk and re-encoded gives "Match" and names the right person.
- `trace-unmarked`: the film itself, re-encoded without any mark, gives "No mark found" and names nobody.

## How to get to it (user POV)

- Open the Trace page (the `TRACE` page button) and drop the file on "Drop a video to trace", or click the area to browse.
- The search starts as soon as the file is dropped. No other step is needed.

## Driving it with driver.py

Preconditions:

- The Mark journey has passed, so its three copies and its job exist.

- **Exact copy.** `self.drop_trace(j, copies[2])`. The answer is `exact copy` naming `Name Three`, and the card's head says `Name Three`.
- **Re-encoded clip.** Make `leak.mp4` from copy 2, starting 1 s in, scaled to 480 wide, x264 at 400k with no sound, then `drop_trace`. The answer is `match` naming `Name Two`, and the card's head says `Name Two`.
- **Unmarked file.** Make `plain.mp4` by re-encoding the original film the same way, then `drop_trace`. The answer is `not ours` naming nobody, and no test name appears on the card.
- **Proof.** `shown.exact`, `shown.reencoded` and `shown.unmarked` in `journeys.jsonl` record each card's badge, head, line, how-sure and how-found text, and `02-trace.png` shows the last card.

## Gotchas

- "Named nobody" is the answer `not ours`, not `other film`: the picture matches the job's film, but no mark is found in it. A film from another source would give `other film` instead.
- The leak is cut 1 s in and scaled. A shorter or heavier cut tests something else, not this journey.
