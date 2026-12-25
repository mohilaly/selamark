# SELAMARK verification map

This map lists what a user does in SELAMARK and how to prove each of those workflows still works. Read this index before you drive the app, then use the matching feature file as the recipe. `../driver.py` carries out every file here: the `j_<name>` method on `Run` matches the file of the same name.

## Baseline preconditions

- Run `uv sync`, then run `driver.py doctor`. Do not drive unless it reports `"ok": true`, an ffmpeg with `x264` among its encoders, and the version and commit you meant to test.
- Run on a machine that is not someone's working desktop (see `../SKILL.md`, Where to run it).
- Each run makes its own `work/verify/<timestamp>/`: `scratch/` holds the settings file, library, copies and keys folders, and temp folder, and `evidence/` holds the proof. Never point a run at the app's real data.
- The films are synthetic, made with ffmpeg's `lavfi` (`testsrc2`, `mandelbrot`, `sine`), 640x360 at 24 fps, 12 s. The people are test names (`Name One` to `Name Three`, `Name Eight`, `Name Nine`). Keys are fixed per job (`store.fixed_key`), so the same person is named on every run.

## Driving conventions

- Journeys run in the order of `JOURNEYS` in one window. `mark` comes first, and every later journey uses its copies.
- Every action goes through a widget a user touches: a page-bar button, a button found by its words or its tooltip, a file dropped on a `DropZone`, text typed and Enter pressed, or a path typed into a Qt file dialog.
- Read state to judge the result. Never call a page method in place of a click.
- A precondition the run cannot provide makes the journey fail, and the reason goes in that feature's Gotchas. Never weaken a check to make it pass.

## Proof and failure reporting

- Each journey writes one line to `evidence/journeys.jsonl`: every check with its detail, plus `shown`, which records what the page said.
- Each journey also saves a screenshot of the whole window, `evidence/NN-<journey>.png`.
- Check side effects on disk too: copies, the key and its reference entry, the PDF, the temp folder.
- A journey that stops early records `journey ran to its end: false` and the check it stopped at.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing what the user sees. Four H2 sections follow, in this order:

1. `Sub-features`: short IDs, one line each.
2. `How to get to it (user POV)`: every way a user reaches the feature.
3. `Driving it with driver.py`: starts with `Preconditions:`, then bullets that each pair a user action with the driver's step and the result you can observe.
4. `Gotchas`: traps that can waste or invalidate a run.

## Features

- [Mark](./mark.md): render copies of a film for a list of people, with the Fine pattern.
- [Trace](./trace.md): an exact copy, a re-encoded clip and an unmarked file.
- [Show Evidence](./evidence.md): the dual viewer and Reveal Hidden Mark.
- [Export PDF Report](./report.md): the report file and what it says.
- [Jobs](./jobs.md): the job and its people; Trace a File against a job.
- [Make Reference](./reference.md): a saved reference for an older job, used once the original is moved.
- [Watched folder](./watch.md): a file that lands in the folder is traced once.
- [Links](./link.md): a link to a video file is fetched and traced.

## Not covered yet

Add a feature file here before you count any of these as verified:

- Add to Queue and Render Queue.
- Cancel and quit while a render runs.
- Relink Original.
- Several files dropped at once.
- Marking the sound.
- Paste List and Import File.
- Preferences.
- Update Now.
- Add from Manifest.
- Remove from Library.
- Restart persistence.
- The packaged app (the driver runs from source).
- Windows (every run so far was on macOS).
- The system notice for a watched file (offscreen has no tray).

The packaged app's `--selftest` covers several of these (`selamark_app/selftest.py`), but it calls page methods directly rather than clicking.
