---
name: verify-selamark
description: Drive the real SELAMARK desktop window (PySide6, selamark_app) offscreen with the real engine and ffmpeg through every user journey in its feature map (Mark, Trace, Show Evidence, PDF report, Jobs, Make Reference, watched folder, links) and keep screenshots and JSON evidence. Use after a change to the app or engine to prove the workflows a user clicks through still work, or to add a journey to the map.
---

# Verify SELAMARK

SELAMARK is a desktop app: one window (`selamark_app.main_window.MainWindow`) with three pages (Mark, Trace, Jobs) over the engine in `sela_mark/`, which runs in child processes and calls ffmpeg. `driver.py` here builds that real window with no screen (`QT_QPA_PLATFORM=offscreen`) and works it the way a user does: it clicks buttons found by their words, drops files on the drop areas, types names and links, and answers file dialogs by typing a path. Renders, traces, the saved reference, the watched folder and link downloads all run for real on synthetic films made with ffmpeg's `lavfi` sources.

The feature map is in [features/README.md](features/README.md). It lists every journey, how a user reaches it and what proves it works. Read it before you change a journey or add one.

## Where to run it

Use a machine that is not anyone's working desktop. The run renders and traces real video for a few minutes, using every core. Offscreen means no window appears on any screen. The driver never reads or writes the app's real data (`~/Library/Application Support/SELA`, `%APPDATA%\SELA`) or its QSettings. Each run gets its own settings file, library, copies and keys folders, and temp folder (`TMPDIR`/`TEMP`/`TMP`). The engine's processes inherit that temp folder, so the app's start-up sweep of opened references touches only this run's files.

To run on a remote Mac over SSH (`HOST` is its SSH name), copy the checkout to a scratch folder there, not into a real install:

```
git archive HEAD | ssh "$HOST" 'mkdir -p ~/Library/Caches/selamark-verify/code && tar -xf - -C ~/Library/Caches/selamark-verify/code'
ssh "$HOST" 'cd ~/Library/Caches/selamark-verify/code && export PATH=/opt/homebrew/bin:$PATH && uv sync'
```

To include uncommitted files, use `git ls-files -co --exclude-standard | tar -cf - -T -` in place of `git archive HEAD`. A copied tree has no `.git`. Pass `SELAMARK_VERIFY_COMMIT=$(git rev-parse HEAD)` so the doctor records which commit it drove. Start a run detached on the Mac (`nohup ... > run.log 2>&1 < /dev/null &`). Wait for it with `until ! pgrep -f "driver[.]py run"; do sleep 3; done`: the brackets stop the wait from matching its own command line. When you finish, remove the Mac's scratch folder (`rm -rf ~/Library/Caches/selamark-verify`).

## Launch

The app needs no server and no seed. Set up once per checkout:

```
uv sync
```

ffmpeg and ffprobe must be on `PATH`, or in `SELAMARK_FFMPEG_DIR`. The report journey reads the PDF's words with pypdf, which the project does not depend on, so start every command with `uv run --with pypdf`.

Every run starts a fresh window inside the driver's own process and closes it at the end. You never attach to a window that is already running. Readiness is part of each journey: the Mark journey waits for the film to load and the render to finish, and a trace waits until its search has ended.

## Doctor

```
uv run --with pypdf python .claude/skills/verify-selamark/driver.py doctor
```

It only reads, and prints JSON: the app's version and commit, Python, the ffmpeg and ffprobe in use and the first line of `ffmpeg -version`, the encoders that ffmpeg offers (`x264`, `nvenc`, `videotoolbox`), PySide6, pypdf, and `"ok"`. Exit code 1 means ffmpeg or PySide6 is missing, and then there is no point driving. `run` also runs the doctor first and saves its output as `evidence/doctor.json`.

## Drive

```
uv run --with pypdf python .claude/skills/verify-selamark/driver.py run                    # every journey, about 2.5 min on an Apple silicon Mac
uv run --with pypdf python .claude/skills/verify-selamark/driver.py run --only trace,link  # some of them; mark always runs first
uv run --with pypdf python .claude/skills/verify-selamark/driver.py run --keep-scratch     # keep films, copies, keys, state to look at
uv run --with pypdf python .claude/skills/verify-selamark/driver.py run --out DIR          # a run folder of your own
```

The journeys run in this order, in one window: `mark`, `trace`, `evidence`, `report`, `jobs`, `reference`, `watch`, `link`. Every journey after `mark` uses the copies the Mark journey made. A failed journey is recorded and the next one still runs. The exit code is 0 only if every journey passed. On stdout you get one JSON line per journey, then a summary line.

These are the driver's handles, all found the way a user would find them:

- **Pages:** the page bar's buttons `MARK`, `TRACE`, `JOBS`.
- **Buttons:** found by their visible words (`Render 3 Copies`, `Advanced…`, `More settings…`, `Done`, `Show Evidence`, `Reveal Hidden Mark`, `Export PDF Report`, `Hide Evidence`, `Trace a File`, `Make Reference`, `Watch a Folder…`). An icon-only button is found by the start of its tooltip (`Remove the selected names`, `Stop watching this folder`).
- **Files:** a real `QDragEnterEvent` and `QDropEvent` with file URLs, sent to the page's `DropZone` (the Mark page's film area, the Trace page's "Drop a video to trace").
- **Typing:** names in the `AddName` field followed by Enter, and a link in the Trace page's link field followed by Enter.
- **File dialogs:** the driver arms `answer_dialog(path)` before the click that opens a dialog. It finds the Qt file dialog, types the path into its `fileNameEdit` and presses Open or Choose. Offscreen there is no native dialog, so this is Qt's own widget dialog.
- **Fixed keys:** the window is built over `Store(..., job_key=fixed_key)`, as the self-test does, so a trace names the same person on every run.

The driver also reads the page's state to decide pass or fail: `MarkPage.outcome`, `TracePage.outcome` and the `Suspect` list. Every action it takes goes through a widget a user could touch. Do not replace a click with a call to `load_source`, `render`, `export_pdf`, `watch_folder` or any other page method. That would prove the method works, not the workflow.

## Evidence

Each run writes `work/verify/<timestamp>/evidence/`. The `work/` folder is in `.gitignore`, so never commit any of it.

- `doctor.json`: what was driven.
- `journeys.jsonl`: one line per journey with `journey`, `ok`, `seconds`, `screenshot`, `checks` (each check's words, ok, detail) and `shown` (what the page showed: the answer card's badge, head, how-found and source lines, list entries, the Jobs row, messages).
- `NN-<journey>.png`: a picture of the whole window at the end of each journey (`widget.grab()`). The reference and watch journeys also take one mid-journey.
- `reports/*.pdf`: the PDF the report journey exported.
- `summary.json`: pass or fail per journey, version, commit and total seconds.

These are the proof standards. Every action goes through the real user path. Side effects are checked on disk as well as on screen: copies and the key in their folders, the key file's reference entry, the PDF's bytes and words, the temp folder free of any opened reference. Each check records both the action and the state that resulted. The only stand-in is the link server: a `ThreadingHTTPServer` on 127.0.0.1 inside the run, which serves the file in place of a website. The app's own fetch code, its download and its trace all run for real.

## Cleanup

`run` closes the window, which ends its engine processes. It then ends any child process still alive and removes `scratch/` (films, state, copies, keys, temp), unless you passed `--keep-scratch`. `evidence/` always stays.

If a run was killed or hung:

```
uv run python .claude/skills/verify-selamark/driver.py cleanup work/verify/<timestamp>
```

This reads the driver's process id from `run.json` and ends that process and every process under it, and nothing else. It never matches by process name. Then it removes `scratch/` and prints what is left in `evidence/`.

## Helpers

- `driver.py`: `doctor`, `run`, `cleanup`, as shown above.
- `features/`: the map, one file per journey.

To add a journey, write a `j_<name>(self, j)` method on `Run`, add its name to `JOURNEYS`, and add a feature file with the four sections the map's README names. Use `self.click`, `self.drop`, `self.type_text` and `self.answer_dialog` for actions, `j.need` for a check the rest of the journey depends on, `j.check` for the others, and put what the page showed in `j.shown`.
