# Working on Underprint

Underprint is two parts in one repository: the engine (`sela_mark/`, marks copies and reads marks) and the desktop app (`selamark_app/`, PySide6) over it. Start with `README.md`, then `docs/APP-PLAN.md` (architecture, the engine contract, the app's shape).

## Set up

Python 3.13 or 3.14 and [uv](https://docs.astral.sh/uv/). ffmpeg and ffprobe on `PATH`, or in a folder named by `SELAMARK_FFMPEG_DIR`. The packages carry ffmpeg built from exactly pinned sources by `packaging/fetch_ffmpeg.py`, into `packaging/ffmpeg/<system>`: the Windows build is made on Linux (`python3 packaging/fetch_ffmpeg.py --ensure windows`), the macOS build on an Apple silicon Mac with Xcode 16.4 (`python3 packaging/fetch_ffmpeg.py`). Every CI run keeps both as artifacts (`ffmpeg-windows`, and `ffmpeg-macos` from the release workflow): `gh run download <run id> -n ffmpeg-windows -D packaging/ffmpeg/windows` puts the Windows one where the build and `SELAMARK_FFMPEG_DIR` expect it. Each program is checked by its pinned SHA-256 before a build uses it. A release's own files rebuild it with no network: `python3 selamark-ffmpeg-build.py --fetch-tools windows`, then `python3 selamark-ffmpeg-build.py --build windows OUT --archives FOLDER` in the folder of the release's archives (`macos` on a Mac); the release workflow does this on every run (`rebuild-windows`, `rebuild-macos`), and `--runtime FOLDER` builds the Windows toolchain's runtime from its archive.

```
uv sync
python check.py                  # the one check before a push: public check, ruff format and lint, fast lane (CI runs the same)
uv run pytest -q -m "not slow" -n auto   # fast lane: pure and fake-engine tests, one worker per core (about a minute on 8 cores, 6 to 7 on one); run it after every change
uv run pytest -q                 # everything: real ffmpeg films, renders and traces (about 6 to 11 minutes)
uv run python -m selamark_app    # the app
uv run python -m sela_mark.cli embed ...   # the command line, see README
```

## Rules

- **No secrets in git.** A job manifest holds the secret key and the names: it lives in a private keys folder outside this repository, never beside the copies, never committed (`*.manifest.json` is ignored).
- **No real people or footage in git.** Tests and the bench use test names (`r001`, "Name One") and synthetic or local, ignored media (`work/`, `evidence/`).
- **Check before you push:** `python check.py` must pass (its steps are in `check.toml`; old lint findings are recorded per file at the end of `ruff.toml` and only shrink), and so must `uv run python tools/check_public.py`, and for a branch `uv run python tools/check_public.py --commits origin/main..HEAD`, which checks every commit's own tree and message (a pushed branch publishes its whole history, not only its last tree). It looks for private paths, e-mail addresses, manifests, keys and media, internal process wording, and the words in a local denylist when there is one (`internal/public-denylist.txt`, never committed). CI runs it on every pull request's commits too.
- **Claims need a measurement.** Any robustness, speed or invisibility claim in the README names the bench run, test or measurement behind it. Simulated is not field-tested: say which.
- **A pass needs the right names and the right verdict.** Never loosen a bench case or a test to make it pass without saying so in the commit.

## Tests

- **Test first** (red, then green). A test that makes films with ffmpeg, renders copies or traces is marked `@pytest.mark.slow`; in `tests/app` a test using the `media` fixture, or in a file listed in `SLOW_FILES` in `tests/app/conftest.py`, is marked for you.
- **Fixed keys in tests**, so a trace names the same person every run: pass `key=` to `embed`; the command line's key comes from `sela_mark.embed.new_key` (patch it); app renders in tests and the self-test use `Store(..., job_key=fixed_key)`. Two jobs of one film need two keys.
- **Fakes for window tests** (`tests/app/conftest.py`): `fake_source` (a clip the Mark page takes without decoding) and `fake_render` (an in-process engine, `fake_engine.renders`). Use them where only what the window shows is tested.
- **Windows never pop up:** the tests run Qt offscreen (`QT_QPA_PLATFORM=offscreen`, set in `tests/app/conftest.py`).
- **A test that starts the app in its own process** gives it files for stdout and stderr, never pipes: its engine child keeps them open after the app is killed, and `subprocess.run(capture_output=True)` then waits for ever. End any engine the test leaves (see `tests/app/test_interrupted.py`).
- **Packaging tests:** `tests/test_installer.py` needs PowerShell 7 on Windows (skipped elsewhere); `tests/test_fetch_ffmpeg.py` checks the pins, the linker-map and library checks, and the release gate without building; with `SELAMARK_FFMPEG_DIR` on the pinned build it also checks that build has everything the app runs ffmpeg with, and loads only the system's libraries; `tests/test_ffmpeg_filters.py` then checks it has every filter of the earlier builds (`packaging/ffmpeg-0.7-filters`) but those `NOT_CARRIED` names, with its reason. `tests/test_rebuild_from_archives.py` checks the build from a release's archives refuses a missing or different archive and uses no network. `tests/app/test_selftest.py::test_the_self_test_passes_from_source` runs the whole self-test (slow).

The engine surface the desktop app may call is the "Engine contract" in `docs/APP-PLAN.md`; `tests/test_engine_api.py` holds it to that.

## Build

- Windows: `pwsh packaging\build_win.ps1` makes `dist\selamark\` and, with Inno Setup 6 installed, `dist\selamark-<version>-win64-setup.exe`.
- macOS (Apple silicon): `bash packaging/build_mac.sh` makes `dist/Underprint.app` (ad-hoc signed) and `dist/selamark-<version>-macos-arm64.dmg`.
- Either build runs its own check: `selamark --selftest <folder>` renders, traces and reopens a job offscreen with the bundled ffmpeg and writes `selftest.json`.
- GitHub Actions (`.github/workflows/`): every `uses:` is pinned to a full commit SHA with its version in a comment; to update an action, change both together. Only the release workflow's `publish` job may write, and only for a pushed tag. `tests/test_workflows.py` checks all of this.
