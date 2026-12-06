# Changelog

Each version's section is also the text of its GitHub Release (`tools/release_notes.py`).

## 0.9.0 (6 December 2026)

The visible watermark gets its own controls, and the app says its name in capitals with its version. Nothing changes how the hidden mark is made or read.

**New: the visible watermark's look (Mark page, Inspector > Visible watermark)**
- **Position.** Put the name left, centre or right, at the top, the middle or the bottom; type how far across and down it sits; or drag the name in the viewer. "Also on the opposite side" keeps a second name mirrored across the picture, as every copy had until now.
- **Size**, from 50% to 200%: it scales the name, the header and the footer together.
- **Opacity**, from 10% to 100% (41% is what every copy had until now).
- **Show: all the time, or now and then.** A card that comes and goes shows for the seconds you choose at the start of every stretch you choose (5 s of every 30 s, say) and fades in and out over the time you set; 0 makes it cut. Play the viewer to see it come and go. The hidden mark is on every frame either way.
- **Save as Default** makes this card (its lines, look and timing) what new jobs start with; **Reset** brings back the look SELAMARK comes with. Preferences > Watermark says which default is saved.
- **The card can be seen before anyone is added:** with no recipients yet, the viewer shows it with a sample name.
- A job that touches none of these makes exactly the card 0.8.0 made (the same pixels, checked for 56 cards of four names at seven picture sizes).
- From the command line: `--card-position X Y`, `--card-one-side`, `--card-size`, `--card-opacity`, `--card-show SECONDS EVERY`, `--card-fade`.

**New: SELAMARK, in capitals, with its version**
- The window's title bar and the bottom-left corner say **SELAMARK 0.9.0**, so the version in use is always in sight.
- The name is in capitals wherever the app, the installer, the Start menu and the Mac's Applications folder show it. On a Mac the app is now `SELAMARK.app`: drag it onto Applications and let it replace the old one.
- Your settings, jobs and key files stay where they are: only the name shown changed.

**Not in this version, and why**
- A card that moves around, a diagonal or tiled card, and a card in colour are left out. The hidden mark is kept out from under the visible card, so a card that covers much of the picture would leave too little room for the mark that names a leaker.

**Fixes from a review of 0.8.0**

- **A trace says why a job could not be checked.** A job whose key file names a picture filter this ffmpeg lacks now names the filter; before, the answer was "Needs the original film" and asked you to relink it. A damaged key file is named as damaged, and a file ffmpeg cannot read to its end is named as that file. Relink Original is offered only when an original is what is missing.
- **The Trace bar turns green only when a person is named.** A finished search that names nobody stays plain.
- **Playback runs a Pre-filter where a render does** (before the crop of an odd-sized picture), so what plays is what a paused frame and the copies show.
- **The update check cannot be redirected to this computer.** A redirect from GitHub to a local address ends the check, like any other redirect off `api.github.com`.
- **The Windows installer installs for you only.** It no longer asks "for all users?". If you chose "all users" with 0.8.0, uninstall that copy first (Settings > Apps): the new installer will not replace it.

**For developers**
- The release workflow runs the engine tests, the slow ones too, on Windows and an Apple silicon Mac before a release is drafted.
- The self-test also checks that a changed setting is there after reopening, and that the app opens again cleanly after a quit in the middle of a render.
- `docs/APP-PLAN.md` lists every engine name the app may use, and a fast test holds the app to it. New named errors: `UnreadableVideo`, `DamagedKeyFile`.
- `tools/make_field_kit.py` draws a fresh secret key for each kit (it used a fixed test key).
- The bench's lower pass bar for three copies averaged is stated in the README.

## 0.8.0 (4 December 2026)

The first release for people outside the studio: installers built and checked by GitHub Actions, and updates from inside the app.

**New**
- **Updates.** Help > Check for Updates asks GitHub for the latest release and offers it when it is newer; selamark also checks by itself when it opens, at most once a day (Preferences > Updates turns this off). Get It opens the release's page on GitHub in your browser; selamark downloads nothing itself. Check the installer you download against the release's `SHA256SUMS.txt` (see `SECURITY.md`). Nothing is sent but the request for the latest release.
- **Faster traces of long files.** The hidden mark of a long file is read on several processes at once: a whole 87-minute 2K feature, re-encoded, was traced to the right person in 9 minutes instead of 45 (Apple silicon Mac).
- **Two jobs of one film** share the work of lining a file up with the film, so a trace that reads both is quicker.
- **After a hard stop** (Cancel at the very end, or the engine crashing), the Mark page says which copies and key file are on disk instead of "No copies were kept".
- **On a drive without hard links** (FAT, exFAT, some network shares), a finished copy or key file takes its name in one step that never replaces a file, so a stop leaves only files that carry the render's own id, which are cleaned up, or finished ones. Where a drive cannot do even that, an empty file a stop may leave is named and left alone: selamark removes only files it can prove are its own.
- **About** shows the version, written in one place in the source.
- **macOS 15 Sequoia or later** on a Mac: the app now asks for the version its bundled OpenCV library is built for (it said macOS 13 before).
- **The ffmpeg inside is built from source for selamark:** FFmpeg 9.1 with x264 and dav1d on both systems (with NVENC on Windows and VideoToolbox on macOS), and the libraries of every filter the earlier builds had that a Pre-filter can name: zimg (zscale), FreeType, FriBidi, HarfBuzz, Fontconfig and libass (drawtext, subtitles, ass), Little CMS, vid.stab and libvmaf. All from exactly pinned sources. Each release carries the source of every library compiled into it and its build script, and each release run builds both programs again from those files alone, with no network, and checks they are the ones shipped (`THIRD-PARTY-NOTICES.md`).
- **A Pre-filter is checked when you type it:** a filter the bundled ffmpeg does not have is named under the field and the render does not start, instead of every copy failing. A trace whose key file names such a filter says which one.
- **NVIDIA NVENC needs driver 610.0 or later** (FFmpeg 9.1's NVENC interface); when it stops, the message says so.

**For developers**
- Tools to trace files from the command line (`tools/trace_files.py`), make and trace a field-test kit (`tools/make_field_kit.py`, `tools/field_test_trace.py`), and measure chance line-ups (`tools/chance_lineups.py`).
- `tools/check_public.py` checks that nothing private is committed; CI runs it with the fast tests on Windows and Apple silicon. `release.yml` builds and self-tests the installers and drafts a release from a tag.

**Measured on a real 87-minute 2K feature** (Apple silicon Mac): an issued copy, unchanged, was named exactly in under a second; the whole film re-encoded named the right person (9 minutes); 3-minute clips re-encoded the way WhatsApp sends video (848 and 640 pixels wide; simulated, not sent through WhatsApp) named the right person in 1.5 to 3.5 minutes; re-encodes of the unmarked film named nobody ("no mark found"). Simulated phone recordings of 1 and 3 minutes of the 87-minute feature gave "no mark found", nobody named: an honest answer, but the leak was not traced. (A simulated phone recording of the short 3:44 bench excerpt was named earlier: a match.)

## 0.7.0 (4 December 2026)

- **Trace needs only the file.** Drop a leaked file and selamark searches every job on the computer: an exact copy by its fingerprint (SHA-256), then the same film by motion and picture, then the hidden mark, job by job, until one names someone.
- Every answer is true for exactly the jobs it checked: a "nobody" answer never clears a job that was not checked; a job that cannot be checked (a key file on an unplugged drive, a moved original) is listed, with Relink Original where the original is the gap.
- A stretch of your film inside a file of something else is found from about 6 seconds.
- Show Evidence: the suspect and the original side by side at the same moment, Reveal Hidden Mark, the evidence along the film and every recipient against the bar for naming; Export PDF Report keeps the same pictures.
- Packaged for Windows (Setup.exe, per user, no administrator needed) and Apple silicon Macs (dmg, ad-hoc signed), each with its own ffmpeg.
