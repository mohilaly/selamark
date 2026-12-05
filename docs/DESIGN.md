# Design decisions

The decisions that shape selamark, and why. The engine contract and the app's layout are in `APP-PLAN.md`; how the mark works is in the README.

## Stack

- **Python and PySide6 (Qt 6), one code base for Windows and macOS.** The engine is Python (NumPy, SciPy, OpenCV), so the app imports it directly. Qt is the toolkit professional editing tools are built on and draws the same on both systems. Only `pyside6-essentials` is used: no QtMultimedia or WebEngine, which keeps the app small.
- **The engine runs in a child process** (`multiprocessing`, spawn), so the window never freezes and Cancel is clean: the cancel flag is one byte of shared memory with no lock, so an engine that dies mid-check cannot freeze the window. Long mark reads run on worker processes of their own.
- **ffmpeg is bundled, pinned and run as a program.** Each installer carries one exact ffmpeg and ffprobe build per system, made from exactly pinned sources and checked by SHA-256 on every build (`packaging/fetch_ffmpeg.py`): autodetection off, every file in the linker's map from a pinned source, only system libraries loaded. The viewer decodes with the same ffmpeg as the engine, so the preview is the output. selamark talks to ffmpeg through pipes; its stderr is drained on a thread so a chatty file never stalls a render. ffmpeg is GPL v3: the app carries the full GPL and LGPL texts (checked whole by the self-test), and every release attaches the source of every library compiled into the builds it ships, at the revision built, with the build script (`fetch_ffmpeg.py --sources`); the release gate stops a release that lacks one the notices list (`fetch_ffmpeg.py --check-release`).
- **Name cards are drawn with Qt**, from a bundled Arabic and Latin font (IBM Plex Sans Arabic), so a job's card is the same picture on both systems; Pillow's text shaping is not on every macOS build.
- **Packaging:** PyInstaller one-folder builds; Inno Setup on Windows (per user, no administrator rights); an ad-hoc signed `.app` in a dmg on macOS.

## Making copies

- **One copy per person, with a fresh secret key per job.** The key and the names are in the job's key file (its manifest), which lives in a private keys folder and never beside the copies; selamark refuses a keys folder inside the copies folder.
- **Copies appear only when all of them are made and checked.** Copies and the key file are published by claiming each name (a hard link, or an exclusive empty file where links are not possible), never by a rename that could replace a file. A run has an id; a partial file carries it, and clean-up after a crash removes only files that provably belong to that run, never a finished copy or a key file.
- **A source that cannot carry the mark is refused** (black, flat or near-white for most of its length).

## Tracing a file

- **One input: the file.** selamark searches every job on the computer, fastest test first: an exact copy by SHA-256 against every issued copy; then whether the file is one of the jobs' films, by motion lined up against each film and then by picture; then the hidden mark, job by job, the job the file name points to first, until one names someone.
- **A "nobody" answer never clears a job that was not checked.** A job that could not be checked (a key file on an unplugged drive, a moved or changed original) is listed and turns the answer into "Needs the original" or "Search incomplete"; it is never read as "not our film".
- **"Not our film" only on motion that lines up with none of the films**, and only when the file's motion is telling enough to line up with itself; motion that lines up while the pictures do not confirm it means the mark is read anyway. A stretch of a film inside another file is found from about 6 seconds.
- **The error chance is per file.** Each search plans its reads from the hash, motion and picture only, never from a key, and gives each job read a bar of epsilon / (people in the job x jobs the file could be). So the chance of naming anyone who did not leak this file is at most epsilon (1 in a million by default), however many jobs there are; N files traced carry at most N x epsilon, and every read is logged in the job's checks log beside its key.
- **Originals are trusted only after they are checked.** A kept hash of an original is reused only while a sample of its content still matches, and before a mark is read the original is read whole once per search.
- **The answer shows its evidence.** The suspect and the original side by side at the same moment, the residual the detector reads (amplified, labelled as including compression noise), the evidence along the film, and every person against the bar for naming; the PDF report keeps the same pictures and the file's SHA-256.

## Updates

- **From GitHub Releases, with nothing sent but the request.** The app reads the repository's latest published release (no token, a short timeout, never on the window's thread), at most once a day on launch (a Preferences switch) and on Help > Check for Updates. A launch check never shows a failure; a check the user asked for always says what happened.
- **The app offers a release; it does not fetch or open an installer.** The builds are not code-signed, and a checksum published on the same release cannot prove who built a file, so an in-app download and installer handoff would add trust the app cannot back. The offer shows the version, date and notes; Get It opens the release's page in the browser, and only a release's own page on github.com over HTTPS (`.../releases/tag/<tag>` or `.../releases/latest`; a download link or anything else in the answer is refused). The request itself goes only to `api.github.com` over HTTPS, a redirect elsewhere ends it, and a rate limit is answered with "try later" and the time GitHub gives. Users check a download against `SHA256SUMS.txt` by hand (`SECURITY.md`).
- **Releases are drafts until a person publishes them.** A tag `v<version>` (which must match `sela_mark.__version__`, the only place the version is written) builds both installers, runs each one's self-test, and drafts the release with the notes from `CHANGELOG.md`. The workflows are read-only except the one job that drafts the release, which runs only for a pushed `v*` tag and only uploads what the read-only jobs built, checked and checksummed; a pull request, its `build-release` label or a run by hand never gets write access. Every action is pinned to a commit and no checkout keeps the token (`tests/test_workflows.py`).

## Testing

- **A pass needs the right names and the right verdict.** Tests use fixed keys so a trace names the same person every run; test films are made with ffmpeg; no real people or footage are in the repository.
- **The self-test proves a build on the machine it runs on:** `selamark --selftest DIR` renders, traces two jobs of one film, changes a setting and reopens to find it and the jobs, cancels, quits mid-render and reopens again with nothing left half made (each reopening is a new window over the saved settings and library, in the one self-test process), offscreen, with the build's own ffmpeg, and checks the update path against a local server.
- **Simulated is not field-tested.** Robustness claims name the measurement behind them and say when a case (a phone recording of a screen, a messaging app's re-encode) was simulated.
