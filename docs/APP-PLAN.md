# selamark desktop app: architecture and engine contract

How the app is put together, the engine surface it may call, and the shape of its pages. Why each choice was made is in `DESIGN.md`.

## What a release must pass

1. A packaged build for each system, made on that system: Windows `selamark-<version>-win64-setup.exe` and macOS arm64 `selamark-<version>-macos-arm64.dmg` holding `SELAMARK.app`. Both carry their own ffmpeg and ffprobe; nothing else to install.
2. On each system the packaged app (not a development environment) passes its own self-test (`selamark --selftest DIR`): load a source, add recipients, render copies with progress, trace a copy to the right person, trace an unmarked file and another film, reopen the app and find the settings and the jobs, cancel a render and quit mid-render leaving no partial files, and show a clear message for a bad input.
3. The engine tests pass on both systems: every test outside `tests/app`, the slow ones too (real films, renders and traces), run by the release workflow on Windows and on an Apple silicon Mac with the pinned ffmpeg (`engine-tests-windows`, `engine-tests-macos`); no release is drafted unless both pass. The app's own slow tests (`tests/app`) run on a developer's machine before a release; the packaged app's self-test (item 2) covers its journey on each system.

## Architecture

- **Language and UI:** Python (3.14 for the Windows builds, 3.13 for the macOS builds; `requires-python` allows exactly these two) with PySide6 (Qt 6, the toolkit DaVinci Resolve's own UI is built on). One code base, the engine imported directly.
- **Engine:** `sela_mark/`, the marking and tracing maths. Runs in a child process (`multiprocessing`, spawn) so the UI never freezes and Cancel is clean.
- **ffmpeg:** bundled per OS, built from exactly pinned sources by `packaging/fetch_ffmpeg.py` (Windows: FFmpeg 9.1 with x264, dav1d, zlib and NVENC, cross-built with llvm-mingw; macOS arm64: FFmpeg 9.1 with x264, dav1d and VideoToolbox, built with Xcode 16.4; both with zimg, FreeType, FriBidi, HarfBuzz, Fontconfig, libass, Little CMS, vid.stab and libvmaf, so every filter of the earlier builds a chain can name is there: `tests/test_ffmpeg_filters.py`). A chain's filters are checked against the ffmpeg in use before any work (`video.check_filters`; the Pre-filter field checks as you type). `sela_mark.video` finds it: env `SELAMARK_FFMPEG_DIR`, then next to the frozen app, then PATH.
- **Packaging:** PyInstaller one-folder build per OS; Inno Setup on Windows; `hdiutil` dmg on macOS (ad-hoc signed; first open by right-click, Open).
- **No QtMultimedia** (`pyside6-essentials` only). The viewer decodes with the bundled ffmpeg, so preview and output use the same decoder.

- **Jobs online:** `selamark_app/vault.py` (what is kept, how it is locked, the sync) over `selamark_app/s3.py` (a small S3 client on `urllib`), in engine processes started by `selamark_app/online.py` (sign-in, the sync's timing, the dialog). `selamark_app/credentials.py` keeps the sign-in in the system's store; `selamark_app/copies.py` decides which copies can go. The bucket is append-only: a reference first, then the job that names it, as numbered revisions, so a job listed there can be traced from there.

## Engine contract (`sela_mark`), what the app may call

```python
from sela_mark.progress import Progress, Batch, Meter, Cancelled, CancelToken, Reporter, check
from sela_mark.embed import Settings, Manifest, embed, preview_card, card_level, output_names, sha256
from sela_mark.embed import REFERENCE_NOT_SAVED
from sela_mark.reference import opened, sweep, status, make, Status
from sela_mark.detect import detect, Result, Evidence, mark_residual, mark_given, recipient_code
from sela_mark.detect import exact_result, activity_track, Memo
from sela_mark.film import look, lined_up, enough, partial, same_picture, telling, looked_at, Lineup
from sela_mark.film import SHORTEST_S, WHOLE_S, EXCERPTS, EXCERPT_S
from sela_mark.checks import record_check, checks_log, checks_of, checks_made
from sela_mark.video import probe, Info, grab_frame, available_encoders, ffmpeg_paths, bundle_dirs
from sela_mark.video import source_chain, check_filters, chain_filters, available_filters, chain_problem
from sela_mark.errors import EngineError    # and each of its subclasses named below

embed(source, out_dir, names, job, s: Settings, keys_dir, visible=True, key=None,
      progress: Reporter | None = None, cancel: CancelToken | None = None, run_id=None) -> Path   # manifest path
                                           # run_id (8 hex digits, else one is drawn) names this run's partial
                                           # copies and is written in its locks: what a run left is told from
                                           # anyone else's
detect(manifest_path, suspect, original=None, frames_per_segment=6, epsilon=1e-6, tests=1,
       force=False, log=print, progress=None, cancel=None, memo=None, reference=None) -> Result
                                           # memo: sha256(path, tick) and track(path, chain, tick) the caller
                                           # keeps; must give what embed.sha256 and activity_track give
                                           # reference: an opened saved reference read in place of the original
                                           # (no original hash check); with none, a job whose original is not
                                           # found opens its own. Result.used_reference says it was read.
# The saved reference (sela_mark/reference.py): a 640-wide H.264 copy of the film through the job's chain, its
# first sound track copied, encrypted (AES-256-GCM, 1 MiB chunks, key from the job's key by HKDF) beside the key
# file; Manifest.reference names it (None: the job has none). Settings.save_reference (True) makes it after the
# copies; a failure there keeps the job and is said as a "reference" stage message starting REFERENCE_NOT_SAVED.
opened(manifest_path) -> ContextManager[Path]   # the reference unencrypted, in a private temp folder removed on exit
                                           # ReferenceDamaged if it is not this job's as saved; FileNotFoundError if gone
sweep(root=None) -> list[Path]             # removes what a killed run left of an opened reference; call at start
status(manifest_path) -> Status            # NONE, SAVED, MISSING or DAMAGED (size), at a glance, nothing decrypted
make(manifest_path, original=None, progress=None, cancel=None, force=False) -> dict
                                           # saves one for an older job from its original (checked by SHA-256);
                                           # the key file is replaced whole, never written in place
exact_result(m: Manifest, r: Recipient, epsilon, tests) -> Result     # an issued file, unchanged: no original needed
activity_track(path, chain, tick, start=None, frames=None, threads=None) -> np.ndarray    # (2, n) per frame, the time-alignment signal; threads caps the decoder (same track)
look(suspect, fps, duration, tick) -> Look     # the suspect's activity over up to 10 x 30 s stretches (whole under 5 min)
lined_up(source_track, look) -> Lineup         # seconds that line up with a job's film, and the best moments
enough(lineup, look) -> bool; same_picture(suspect, original, chain, fps, lineup) -> bool   # checked as pictures
telling(look) -> bool                          # not lining up means another film only if the look lines up with itself
record_check(manifest, suspect, res, original, force, frames_per_segment, suspect_sha256=None) -> (record, n)
preview_card(name: str, size: tuple[int, int], s: Settings) -> PIL.Image.Image   # RGBA, exactly what embed overlays
card_level(t: float, s: Settings) -> float   # how strongly the card shows t seconds in: 1 always, unless it comes and goes
# The card's look is Settings' own: card_x, card_y (the name's centre, 0 to 1), card_both (a second name mirrored
# opposite), card_size and card_opacity (percent), card_show_s / card_every_s / card_fade_s (0 / 0: all the time;
# else shown card_show_s at the start of every card_every_s, fading over card_fade_s). As they come they draw the
# card of 0.8.0. A value out of range is a ValueError before any work.
grab_frame(path, t_seconds: float, size: tuple[int, int], pre_filter=None, info=None) -> np.ndarray   # RGB uint8 (h, w, 3), source chain applied
source_chain(info: Info, pre_filter=None) -> str   # the chain a source is read through before marking, and its original when tracing
check_filters(chain) -> None               # FilterUnavailable, naming them, if the ffmpeg in use lacks a filter of the chain
chain_problem(chain) -> str | None         # why SELAMARK does not run a chain (None: it may): only the filters of
                                           # video.SAFE_FILTERS, none of their file options, no quotes, escapes, links
                                           # or ';'. Manifest.load refuses a key file whose chains fail it
                                           # (DamagedKeyFile); embed and every reader refuse one (UnsafeChain)
chain_filters(chain) -> list[str]; available_filters() -> frozenset[str]
bundle_dirs() -> list[Path]                # where a packaged app keeps its own ffmpeg (empty from source)
Manifest.load(path) -> Manifest            # a job's key file, every field checked: DamagedKeyFile, OtherScheme, or OSError when it is not there
sha256(path, tick=None) -> str             # a file's SHA-256, as embed records it
checks_log(manifest) -> Path; checks_of(manifest, suspect_sha256) -> list[dict]; checks_made(manifest) -> int
looked_at(duration) -> float; partial(lineup) -> bool   # seconds `look` takes of a file; one steady run long enough to read the mark
mark_residual(manifest_path, suspect, original, suspect_frame, original_frame, reference=None) -> np.ndarray | None
                                           # what detect reads at one moment: band-passed residual on the mark grid
mark_given(manifest_path, original, original_frame, recipient_id, reference=None) -> np.ndarray | None
                                           # what embed painted into that recipient's copy at that frame, on the same grid
                                           # and band-passed the same way: made from the key and the original alone
recipient_code(manifest_path, recipient_id) -> np.ndarray | None
                                           # that copy's hidden code: +1 or -1 per segment and tile, (segments, tiles)
Result.evidence: Evidence                  # time map (one pair per second), per-segment coverage, frames read,
                                           # soft-bit energy and each strongest recipient's share of their score,
                                           # a few sample frames; plain lists (JSON as is); exact copies: 1:1
                                           # Evidence.soft: per segment and tile, each bit as read, -1 to 1 (0: not read;
                                           # empty for an exact copy): held against recipient_code
available_encoders() -> list[str]          # subset of ["x264", "nvenc", "videotoolbox"], each proven by a 1-frame encode, cached
ffmpeg_paths() -> tuple[str, str]          # (ffmpeg, ffprobe) in use
Settings gains: font_bold: str | None, font_regular: str | None  (None = bundled IBM Plex Sans Arabic)
Settings.encoder: "x264" | "nvenc" | "videotoolbox"
Settings.seg_seconds, tiles_x, tiles_y: the pattern (1.0, 2, 2 unless said: classic; the app's fine pattern is 0.5, 8, 8);
                                           # a manifest records them, and detect reads a copy with its own
Progress.batch: Batch(first, stop, done) | None   # embed's encode stage: recipients first..stop-1 and how far their encode is
Settings.audio: bool = False               # also mark the first sound track (re-encoded as AAC); a source with no
                                           # sound, or False, makes every copy as before (its sound copied as it is)
Manifest.sound -> dict | None              # how the job's sound was marked (settings["audio"]), None when it was not
Result.sound: str                          # "" (the job's sound was not marked), "used" (its bits are in the score),
                                           # "not found", "no sound" (the file has none), "not placed"
Result.sound_bits, Result.sound_bits_total: int   # bits read from the sound and scored, of those the stretches read hold
Result.sound_presence: float               # how clearly the job's sound mark is there (t, about 0 if not)
# A row of Result.rows has "sound_score" and "sound_agreement" when the sound took part. A leak that is only
# sound (an audio file, or the sound under another picture) is not traced: the sound is read where the picture
# places it.
```

Cancellation raises `Cancelled` and leaves no partial copies, no manifest and no locks.

Failures a user can act on raise a named `sela_mark.errors.EngineError` subclass (`KeysInsideCopies`, `JobLocked`, `WouldOverwrite`, `Unmarkable`, `TextDoesNotFit`, `OriginalDiffers`, `NotAVideo`, `TooShort`, `WrongDuration`, `OtherScheme`, `BadJobName`, `EncoderFailed`, `NoFfmpeg`, `FilterUnavailable`, `UnsafeChain`, `DiskFull`, `SourceChanged`, `UnreadableVideo`, `DamagedKeyFile`, `ReferenceDamaged`, `ReferenceFailed`, `ReferenceNotMade`), each also the built-in type it was before. The app maps them by type (`selamark_app.engine.explain`), and tells which file a failure is about by the path it carries, never by message text.

The import block above is every `sela_mark` name the app may use (the package's own `__version__` and `__file__` too). `tests/test_engine_api.py` reads it: an app module that imports or calls any other engine name, or a private one, fails the fast tests, and so does an error class missing from the list.

## App shape (`selamark_app/`)

Pages on a bottom page bar, as in Resolve: **Mark**, **Trace**, **Jobs**.

- **Mark.** In the order of work, its panels numbered. Left column: 1 Film (drop or browse, clip facts) and under it 2 Who gets a copy (the one place names are typed: add, paste many, import CSV/TXT, remove; a list with per-row status and progress; clicking a name previews that person's copy). Centre, for the whole height: Preview (frame with the exact name card, scrubber, timecode, play; its title says whose copy is shown, or that the name is a sample; the name can be dragged to place it; while playing, a card that comes and goes does so as on the copies). Right, for the whole height and with nothing to scroll at 1440 by 900: 3 Copy settings, with three open sections: Name on the picture (a switch in its header; header, footer, a nine-spot position grid with the exact spot on request, size, opacity, all the time or on-for and off-for with a fade), Save (job name, copies folder, quality as a named slider, how many copies are made at once; the key folder and the encoder behind More settings, in the section's header), Hidden mark (Lighter, Standard or Stronger, each put through the attack bench, with what its tests showed; the Pattern, Fine (64 parts of the picture, every 0.5 s: what a job starts with) or Classic (4 parts, every 1 s: what a job started with before 0.14), and the Pre-filter behind Advanced: the page offers only patterns `bench/strength_grid.py` was run on, and says of each what its tests showed, `model.MARK_BENCH`). Above the bar: what the page has to say about the job. Bottom: a Render bar (Render N Copies, Add to Queue, Cancel, the next thing to do or overall progress and time left, the queue's button). A queued job is kept in the app's data folder (`queue.json`) until its copies are made; Render Queue makes the queued jobs in order, each shown on the page as it is made.
- **Trace** (one input). Left: drop or open the suspect file, or several (they are traced one after another; a list says of each what was found and who it names, and the file picked there is the one the page shows, also while the others are traced); the search starts at once over every job this computer knows (the library, plus manifests in the keys folder), fastest first: exact copy by SHA-256 against every issued copy (`selamark_app/search.py`; the suspect is read whole every search; an original's hash is kept by path, size and modified time in the app's data folder `cache/hashes`, with a SHA-256 of its size and first, middle and last 4 MB, and trusted only while that sample still matches; before a mark is read against an original, the original is read whole once in that search), same film by motion and picture (each job's activity track, kept by the source's SHA-256 and chain in `cache/tracks-v2`, only once the original it was made from was checked to be the job's, made while its copies render or on its first search; the suspect's stretches lined up by detect's own `align`, then checked as pictures by `register`), then the hidden mark for the jobs of that film, the file name's job first, the error chance split over them (Bonferroni) and each read recorded in that job's checks log. Advanced, collapsed: error chance, frames read, use originals that differ. Centre while searching: the three steps (done, under way with what it is doing, to come), cancellable. Centre after: the answer card (badge; who or why nobody, large; which copy: job, date made, file; how sure in words; how found; every job searched and what was found there; Relink Original only when the answer needs a missing original); Show Evidence opens the pictures below it: a dual viewer, suspect and original at the same moment with timecodes, one scrubber over the suspect that moves both through the engine's time map, frame steps, the engine's example frames, and Reveal Hidden Mark (left: the residual detect reads, in false colour over the dimmed picture, labelled as amplified 100x with compression noise; right: the mark `mark_given` says was painted into the shown recipient's copy at that frame, drawn the same way and labelled as made from the job's key; under them the hidden code, a column per segment and a row per tile (a pattern of more than 8 tiles: a bar per segment for the share of the bits read that are as given, and the tiles of the segment in view as three small pictures: given, read, the same?): the bits `recipient_code` gives that copy, the bits read (`Evidence.soft`) and whether each is the same, for the stretch of film around the moment in view; an exact copy shows the code it carries and nothing read); the evidence timeline over the film's duration (where the suspect sits, per second how it agrees with the shown recipient, a running total; a whole-film overview when the suspect covers a short stretch; click to move the viewer); every recipient as a bar against the bar for naming (click to show their agreement on the timeline); the facts. The evidence lane sums blocks (about 90 across: a second each for a short clip, a minute each for a feature) and stays grey up to z 1.5. Reveal starts off for each answer. Frames and the mark are decoded on a loader thread and cached. Details shows z, bits agree, mark presence, bits read and the full table. Export a PDF report: the answer, every job searched, the same pictures.
- **Jobs.** The library of every job made on this machine: date, job, source, recipients, copies folder, keys folder, checks made, its saved reference (saved, none, missing, damaged). Actions: reveal copies, trace a file against this job, open keys folder, Make Reference (an older job whose original is at hand: `reference.make` in an engine process, with progress and Cancel), remove from library (never deletes files). A trace of a job whose original is not found reads its saved reference (`reference.opened`, for that search only), and Show Evidence opens it again while the pictures show.
- **Preferences.** Default folders, default encoder, default visible lines, UI scale.

Data shapes: typed dataclasses in `selamark_app/model.py` (MarkJob, Recipient row, SearchRequest, Tried, SearchOutcome with its Answer, LibraryEntry); a render state machine (`Idle -> Running -> Cancelling -> Done | Failed | Cancelled`) and the same for a trace; engine events as one tagged union (`Started`, `Progressed`, `Logged`, `Finished`, `Failed`, `CancelledEv`) carried over a multiprocessing queue.

## Style

Dark, quiet, dense, like Resolve, Premiere and Media Composer: charcoal panels (#1b1b1e to #2a2a2e), 1 px separators, small (12 px) UI text in a neutral sans (bundled Inter), uppercase 11 px panel headers, one accent colour for primary actions and focus (warm amber #e8a33d). The signal colours each mean one thing: green says a good result (a trace that names a person, evidence that agrees with a recipient, a copy that finished), so the Trace bar turns green only when a person is named and stays plain for every other finished search; red says an error, "Cancel", or evidence against a recipient; blue marks an exact copy, the answer that needs no odds. Flat controls, 3 to 4 px radii on controls and 6 to 8 px on cards and sheets, compact rows (24 px), monospace timecode. Splitters between panels; panel sizes remembered. Keyboard: Space play, J/K/L, Ctrl/Cmd+R render, Ctrl/Cmd+1/2/3 pages, Ctrl/Cmd+O open source. Every long action shows progress and can be cancelled; every error says what to do next.
