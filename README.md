# selamark

**A forensic watermark for film and video screeners, by SELA Studios.** selamark makes one copy of a video for each person you send it to. Every copy shows the person's name on screen (if you want) and carries a hidden mark that no one can see. If a copy leaks, give selamark the leaked file: it tells you whose copy it was, and how sure it is.

It is a desktop app for Windows and Apple silicon Macs. Everything happens on your computer: your films, names and keys never leave it.

![The Mark page: a source film, four people, a copy for each](docs/images/mark.png)

## What it does

- **Mark.** Drop a film, add the people (type, paste a list, or import a CSV), check each person's name card in the viewer (set where it sits, its size, its opacity, and whether it stays on the picture or comes and goes), and press Render All. You get one MP4 per person, named after them, and a key file for the job.
- **Trace.** Drop a file you found online. selamark searches every job on your computer by itself: first whether the file is a copy someone was given, byte for byte; then whether it is one of your films at all; then the hidden mark. It names the person, or says plainly why it cannot: not your film, your film but no mark found, too damaged to tell, or which job it could not check.
- **Show the evidence.** The leaked file and your original side by side at the same moment, the hidden mark made visible, where the file sits in the film, and every person against the bar for naming. Export it all as a PDF report.
- **Jobs.** Every job made on this computer: who got a copy, where the copies and the key are, and every trace made against it.

![A trace names the person whose copy leaked](docs/images/trace-answer.png)

![The evidence behind the answer](docs/images/trace-evidence.png)

## Download and install

Download the installer for your computer from the [Releases page](https://github.com/mohilaly/selamark/releases/latest). Each release lists the SHA-256 of its files in `SHA256SUMS.txt` (see `SECURITY.md` to check one).

### Windows

1. Run `selamark-<version>-win64-setup.exe`. It installs for you only (no administrator rights) and adds selamark to the Start menu.
2. The installer is not signed with a code-signing certificate yet, so Windows SmartScreen may say "Windows protected your PC". Click **More info**, then **Run anyway**.

### Mac (Apple silicon)

1. Open `selamark-<version>-macos-arm64.dmg` and drag **SELAMARK** onto **Applications**.
2. The app is not signed with an Apple Developer ID yet, so the first time you open it macOS says it cannot check it. Click **Done** (or **Cancel**), open **System Settings > Privacy & Security**, scroll down to "selamark was blocked", click **Open Anyway** and confirm. You do this once; after that selamark opens normally.

ffmpeg is built in: there is nothing else to install.

### System requirements

| | Windows | Mac |
|---|---|---|
| System | Windows 10 or 11, 64-bit (x64) | macOS 15 Sequoia or later, Apple silicon (M1 or later) |
| Disk | About 500 MB for the app | About 270 MB for the app |
| Fast encoding (optional) | An NVIDIA graphics card (NVENC) with driver 610.0 or later | Built in (VideoToolbox) |

If NVIDIA NVENC is missing from the encoder list, or a render with it stops, update the NVIDIA driver to 610.0 or later (FFmpeg 9.1's NVENC needs it) or use x264.

Each copy is about the size of your source at the default quality; the Mark page shows the size and time it expects before it starts. Input: any video ffmpeg can read; output: MP4 (H.264, 8-bit), first audio track kept.

## Updating

selamark checks for a new version when it opens, at most once a day, and tells you when there is one. **Update Now** downloads it, checks that it is signed with SELAMARK's release key (see `SECURITY.md`), then closes selamark, installs it and opens it again; your jobs, keys and settings stay as they are, and nothing is installed while a render or a trace runs. **Release Page** opens the release on GitHub instead. Where selamark cannot update itself (a Mac copy opened from Downloads rather than Applications, or a folder it cannot write to) the sheet says why and offers **Download**, which checks the release the same way and saves the installer in your Downloads folder; install it as the first time (on Windows run it; on a Mac drag selamark onto Applications and choose **Replace**). A release that is not signed is named as such and is never installed or offered. Versions before 0.12.0 cannot update themselves: install 0.12.0 by hand once, from the release's page, after checking it (`SECURITY.md`). **Help > Check for Updates** checks at any time. To stop the daily check, turn it off in **Preferences > Updates**. The check asks GitHub for the latest release and sends nothing else.

Updating never touches your jobs, keys or settings.

![An update on offer](docs/images/update.png)

## Your keys: keep them private, back them up

Every job has a **key file** in your keys folder: the job's secret key and the list of who got a copy. It is the only way to trace that job's copies, and it cannot be made again.

- **Where:** unless you chose another folder in Preferences > Folders, `%APPDATA%\SELA\selamark\keys` on Windows and `~/Library/Application Support/SELA/selamark/keys` on a Mac.
- **Keep it private:** anyone with it can read that job's hidden marks and sees who got a copy. Never send it with the copies; selamark will not put it in the copies folder.
- **Back it up** after every job (an encrypted drive or a password manager's file vault). Lose it and a leaked copy of that job can no longer be traced.

## What it can and cannot do

Measured on a real 87-minute 2K feature film on an Apple silicon Mac, with the 0.7.1 test build, whose engine is the one in 0.8.0 (the film is not in this repository):

| The file found | What selamark said | Time |
|---|---|---|
| A copy exactly as it was given | Exact copy, the right person | under 1 second |
| The whole film re-encoded | Match, the right person | 9 minutes (45 with 0.7.0) |
| 3-minute clips re-encoded the way WhatsApp sends video, 848 and 640 pixels wide (simulated, not sent through WhatsApp) | Match, the right person | 1.5 to 3.5 minutes |
| The unmarked film re-encoded | No mark found, nobody named | |
| Simulated phone recordings of the screen, 1 and 3 minutes | No mark found, nobody named | |

Limits, stated plainly:

- **Phone recordings of a screen may not be traced.** They have been tested on simulated recordings only. On the 87-minute feature above, simulated recordings of 1 and 3 minutes gave "No mark found", nobody named: an honest answer, but the leak was not traced. On the short 3:44 bench excerpt (Bench results, below), a simulated recording was named: a match. A real phone recording has not been tested yet.
- **A real messaging-app round trip has not been tested yet**, only re-encodes made to look like one; nor has a blind viewing test of the hidden mark.
- **A long file is sampled when selamark decides whether it is one of your films:** a file up to 5 minutes is compared whole, a longer one in 10 stretches of 30 seconds. A part of your film outside those stretches, or shorter than about 6 seconds inside a file of something else, may not be seen; the answer says so.
- **It needs your original film** to read the mark, and the job's key file.
- **Answers are careful, not generous.** selamark names someone only when the chance that a person who never had that copy would score as high is below 1 in a million (you can change this). "No mark found" and "too damaged to tell" never clear anyone.
- **Scope:** screeners and demos for up to about 100 people per job. Not a broadcast or streaming system, no HDR or 10-bit output, no audio watermark, no DCPs.
- **The installers are not code-signed yet** (see Download and install).

## Learn more

- [Quick start](docs/QUICKSTART.md): every page and every answer, step by step.
- [Design decisions](docs/DESIGN.md) and the [app plan and engine contract](docs/APP-PLAN.md).
- [Security](SECURITY.md): keys, what is sent over the network, reporting a vulnerability.
- [Changelog](CHANGELOG.md), [third-party notices](THIRD-PARTY-NOTICES.md), [licence](LICENSE): the source is all rights reserved, SELA Studios; the released app is free to download, install and use for viewing and tracing, not to redistribute.
- [Working on selamark](CONTRIBUTING.md): setting up, tests, builds.

## How it works

1. **Signal.** Time is cut into segments (1 s by default) and the picture into 2 x 2 soft tiles. Each segment gets a keyed random low-frequency luma pattern (2 to 14 cycles per picture width). Each tile of each segment carries one bit: the pattern is added (+1) or subtracted (-1) there. Strength is about 1.2 luma levels, raised in texture and dropped to zero in black, highlights and the visible name cards. Segment edges fade over 3 frames so a sign change never pops. All tiles of a segment share one pattern: two colluders whose bits differ in one tile learn that tile's pattern and a little of its neighbour (soft edges); this only weakens their evidence, it can never name an innocent.
2. **Code.** Each recipient's bits are a Tardos fingerprint codeword drawn from the job key (HMAC-SHA256), with per-bit biases on an arcsine law. This is the code that still names a member of a group who mix their copies.
3. **Detect.**
   - Time: a per-frame activity track (scene changes, brightness changes) of the suspect is matched to the original in 20 s and 6 s windows, at playback speeds 1, ±4% and ±10%. A window counts only if its best offset clearly beats every other. Trims, re-cuts, frame-rate and speed changes are lined up. A still with nothing moving is placed by the job's own segment patterns (sign-free, no codeword), and only moved from the start if it beats each of 8 decoy pattern sets by 2x.
   - Space: each chosen frame is registered onto the original with SIFT and a homography (crop, scale, rotation, keystone, mirror). A fit needs 15 inliers spread over the picture; a frame that fails reuses the last fit only within 2 s on the same unbroken stretch.
   - Signal: residual = suspect minus a brightness/gamma fit of the original, on the low-resolution grid, leaving out the name cards. The fit is robust: grid cells the original cannot explain (black boxes or blur over the names, burned-in subtitles, a logo) are found, widened by two cells and left out, and the fit is redone. A frame counts only if the original explains what is left (correlation 0.85 or more). Correlated with each tile's pattern in the pass band to give a soft bit.
   - Identity: symmetric Tardos score per recipient. The soft bits are fixed before any codeword is looked at, and a codeword of a recipient whose copy was not used is independent of them, so a Chernoff bound on that recipient's score needs no model of the video or the attack. Any value of the Chernoff parameter gives a valid bound, so an imperfect search only makes it looser. Computed in log10, so it never underflows. A recipient is named only when the bound x recipients x tests <= epsilon (1e-6 by default).

## Compared with commercial systems

| | selamark | Commercial (NexGuard and similar) |
|---|---|---|
| Recipients | Up to about 100 per job (one encode per copy; one decode feeds 8 encoders) | Millions, via A/B segment switching at the CDN |
| Needs the original to detect | Yes (informed detection) | Usually no |
| Proof | Mathematical bound on false accusation; open method | Vendor's certified process |
| Phone recording of a screen | Simulated only: a match on the 3:44 bench excerpt; no mark found, nobody named, on 1- and 3-minute clips of an 87-minute feature | Proven in the field |

Not covered: HDR/10-bit output (copies are 8-bit yuv420p), multi-track audio (first track only), audio watermarking, DCPs, detection without the original. Not yet tested: a real phone recording of a screen and a real WhatsApp round trip; a blind viewing test of the hidden mark.

## Bench results (22 Nov 2026)

On a 3:44, 854x480, 24 fps film excerpt (not in this repository), 4 recipients, default settings (1 s segments, 2 x 2 tiles, 900 bits). Invisibility, marked copy vs a plain encode with the same encoder: VMAF 95.7, PSNR 46.7 dB (lowest frame 41.0), SSIM 0.998. A case passes only with the right names and the right verdict. One case has a lower bar, set in `bench/run_bench.py`: three copies averaged passes when at least one of the three is named and nobody else is, because a mix of several copies is only promised to give up one of its makers; the table shows what the run named.

| Attack | Named | z of the right recipient (highest other) |
|---|---|---|
| Re-encode | right one | 23.4 (1.6) |
| 640 px, 350 kbps | right one | 22.7 (0.8) |
| 426 px, 150 kbps | right one | 22.9 (0.6) |
| 22% crop, stretched | right one | 22.6 (0.4) |
| 50 s excerpt | right one | 10.2 (1.0) |
| 20 s excerpt | right one | 8.2 (0.7) |
| 30 fps | right one | 22.8 (0.5) |
| Mirror, 2 degree rotation, rescale | right one | 22.6 (0.5) |
| Simulated phone recording | right one | 12.1 (0.5) |
| Played 10% faster | right one | 22.6 (0.8) |
| 15% crop + 640 px + 25 fps + 500 kbps | right one | 22.8 (0.4) |
| HEVC (x265) re-compress, 640 px | right one | 22.4 (0.5) |
| Visible names and footer blacked out | right one | 23.4 (1.5) |
| Burned-in subtitles | right one | 22.6 (0.6) |
| Logo and social handle stamped on | right one | 22.9 (0.5) |
| Two copies averaged | both | 13.8, 13.8 (0.5) |
| Two copies alternating every 5 s | both | 11.9, 11.6 (0.3) |
| Three copies averaged | all three | 10.6, 10.3, 8.4 (-0.7) |
| Unmarked encode (control) | nobody, "mark not found" | (1.8) |

Mark presence (found above 5): 20 s excerpt 10.8, simulated phone recording 6.1, unmarked encode 0.8.

100 recipients, 60 s 720p synthetic clip (`bench/many_recipients.py`, NVENC, 9.4 min to make the 100 copies): three single leaks at 640 px / 350 kbps each named the right person (log10 bound -26 to -38, bar -8); two copies averaged named both and nobody else (-12.1, -9.3); an unmarked encode gave "mark not found". No innocent came closer than 10^-1.5.

Speed: making copies is bound by the encoders. Ten 1080p 24 fps copies of a 2-minute clip (`bench/copy_speed.py`, PC with a Ryzen 9 9950X3D and an RTX 3090 Ti, median of 4 runs): NVENC 127 s, x264 128 s (239 s and 273 s before the speed-up of 3 Dec 2026). NVENC is at the encoder's own rate: fed unmarked frames, the NVENC encoders alone take 124 s. x264 shares the 32 hardware threads with the marking: alone it takes 94 to 98 s. Projected from these runs on a test-pattern clip, not measured on a film: 20 copies of a 2-hour 1080p film take 4.2 to 4.3 hours with either encoder. Detecting takes 60 to 110 s per 3:44 at 854x480; a whole 87-minute 2K feature, re-encoded, took 9 minutes on an Apple silicon Mac with 0.7.1 (45 with 0.7.0).

## Command line

The engine also runs without the app, from a checkout (see `CONTRIBUTING.md` to set one up).

```powershell
uv run python -m sela_mark.cli embed "<source.mp4>" --names "Name One" "Name Two" --job Demo `
    --out "<copies folder>" --keys "<private keys folder>" `
    --header "نسخة خاصة لعناية الفنان" --footer "نسخة خاصة لعناية الفنان {name} · يمنع النشر أو التداول" `
    [--pre-filter "delogo=x=..:y=..:w=..:h=.."] [--no-visible] [--encoder nvenc|videotoolbox] [--parallel 8] `
    [--card-position 50 20] [--card-one-side] [--card-size 100] [--card-opacity 41] [--card-show 5 30] [--card-fade 0.5]

uv run python -m sela_mark.cli detect "<keys folder>\Demo.manifest.json" "<leaked file>" [--original "<source.mp4>"] [--tests N]
```

- Copies are named `<job>_r001_<name>.mp4`, so two names never share a file. Nothing is overwritten; one run per job at a time (a lock in the keys folder and one in the copies folder); copies appear only when all of them are encoded, frame-counted and found distinct, and a failed publish removes what that run made. A source that leaves no room for the hidden mark (black, flat or near-white for most of its length: fewer than 8 seconds, or 25%, strong enough) is refused, with names on or off.
- **The manifest holds the secret key and the names.** It goes to `--keys`, which may not be the copies folder: keep it private, never in this repo, never sent with the copies.
- The visible card's look: `--card-position X Y` is the name's centre in percent of the width and height (17.6 51.25 as it comes, with a second name mirrored opposite unless `--card-one-side`); `--card-size` and `--card-opacity` are percent; `--card-show 5 30` shows the card for 5 s at the start of every 30 s, fading over `--card-fade` seconds (without it the card is on all the time). A card that is always on is laid by ffmpeg; one that comes and goes is laid by the engine frame by frame, and the two look the same at full strength (`tests/test_card.py`). The hidden mark is kept out from under the card in both cases.
- The visible card is drawn with Qt from the bundled IBM Plex Sans Arabic (SIL OFL, `sela_mark/fonts`), so Arabic and Latin names are shaped the same on Windows and macOS (`Settings.font_bold` / `font_regular` take other font files). Same picture on both: card pixels agree within 5/255 at letter edges and the excluded areas within 1e-5.
- Both commands print progress lines; Ctrl+C cancels at the next frame, removes what the run made, and exits 130.
- ffmpeg and ffprobe are taken from `SELAMARK_FFMPEG_DIR`, then from beside a packaged app, then from PATH. Encoders: `x264` everywhere, `nvenc` on NVIDIA (driver 610.0 or later), `videotoolbox` on a Mac (q:v mapped from `--crf`; q:v 75 matched x264 crf 17 in PSNR on a 720p test clip).
- `detect` needs the untouched source; it refuses a source whose SHA-256 differs from the manifest's (`--force` to try anyway).
- Verdicts: **exact copy** (byte-for-byte an issued file), **match** (names the copy or copies used), **no match** (this job's hidden mark is clearly in the file but fits no issued copy), **mark not found** (nobody named, nobody cleared: unmarked, another job, or the mark destroyed), **not enough evidence** (too little survived for even a perfect fit to clear the bar). Mark presence is tested against 8 decoy patterns that were never embedded, without using any recipient's codeword.
- The bound covers one check decided in advance. If you will check several leaked files against the same manifest, say how many with `--tests N` and the error budget is split between them; re-running with new settings spends more of it. Every check is recorded in `<job>.checks.jsonl` beside the manifest (date, file hashes, epsilon, tests, verdict, tool version), and detect warns once the checks outnumber `--tests`.
- The desktop app's Trace asks only for the file and searches every job on the computer: an exact copy by SHA-256, then the same film by motion and picture (`sela_mark/film.py`), then the hidden mark, the job the file name points to first. A file that is a job's untouched source is said so only when no other job's mark is found in it. For each file it splits epsilon over the jobs it plans to read, the jobs the file could be (`tests` = that number, chosen from the hash, the motion and the picture only, never from a key or codeword), stops at the first job whose mark names someone (a mark that names nobody does not stop it), and records each read in that job's checks log. Its bound is per file: N files traced carry at most N x epsilon in all, and the checks logs count them. Tests: `tests/app/test_search.py`.

Input handling, the same for embed and detect: rotation flags are applied (portrait phone clips stay portrait), interlaced sources are deinterlaced, frame rate is made constant at the average rate, odd sizes are cropped by one pixel, display shape (non-square pixels) and the audio sync offset are kept, audio is copied when MP4 can hold it (else AAC 256k), colour tags are kept.
