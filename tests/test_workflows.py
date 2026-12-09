"""The GitHub Actions workflows: every action pinned to a full commit SHA, no checkout keeps the
token, read-only by default, and write access only in the job that publishes from a tag, which
a pull request, a label or a run by hand can never reach."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
FLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
TAG_ONLY = ("github.event_name == 'push'", "startsWith(github.ref, 'refs/tags/v')")


def load(path: Path) -> dict:
    flow = yaml.safe_load(path.read_text(encoding="utf-8"))
    flow["on"] = flow.pop(True, flow.get("on"))  # YAML 1.1 reads the key `on` as True
    return flow


def steps(flow: dict):
    for name, job in flow["jobs"].items():
        for step in job.get("steps", []):
            yield name, step


def writes(permissions) -> bool:
    if permissions in ("write-all",):
        return True
    return isinstance(permissions, dict) and "write" in permissions.values()


def test_there_are_workflows():
    assert {p.name for p in FLOWS} >= {"ci.yml", "release.yml"}


@pytest.mark.parametrize("path", FLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_full_commit_sha_with_its_version(path):
    lines = [
        ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if re.match(r"\s*(- )?uses:", ln)
    ]
    assert lines
    for ln in lines:
        assert re.fullmatch(r"(- )?uses: [\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+(\.\d+)*", ln), (
            f"{path.name}: {ln!r} is not pinned to a commit SHA with a version comment"
        )


@pytest.mark.parametrize("path", FLOWS, ids=lambda p: p.name)
def test_no_checkout_keeps_the_token(path):
    for job, step in steps(load(path)):
        if step.get("uses", "").startswith("actions/checkout@"):
            assert (step.get("with") or {}).get("persist-credentials") is False, f"{path.name}: {job}"


@pytest.mark.parametrize("path", FLOWS, ids=lambda p: p.name)
def test_read_only_unless_a_job_says_otherwise(path):
    flow = load(path)
    assert flow.get("permissions") == {"contents": "read"}, f"{path.name}: top-level permissions"
    assert not {"pull_request_target", "workflow_run"} & set(flow["on"]), (
        f"{path.name}: a trigger that runs with a write token on someone else's code"
    )


@pytest.mark.parametrize("path", FLOWS, ids=lambda p: p.name)
def test_write_access_only_in_a_job_that_runs_on_a_pushed_tag(path):
    """A job that can write must be skipped for every trigger but a pushed v* tag: pull requests
    (labelled or not) and runs by hand get read-only jobs only."""
    flow = load(path)
    for name, job in flow["jobs"].items():
        if not writes(job.get("permissions")):
            continue
        cond = re.sub(r"\s+", " ", str(job.get("if", "")))
        assert all(c in cond for c in TAG_ONLY) and "||" not in cond and "!" not in cond, (
            f"{path.name}: job {name} can write but its if ({cond!r}) does not require a pushed v* tag"
        )
        assert "tags" in ((flow["on"].get("push") or {}) if isinstance(flow["on"], dict) else {}), (
            f"{path.name}: job {name} can write but the workflow is not started by tags"
        )
        assert job["permissions"] == {"contents": "write"}, (
            f"{path.name}: job {name} asks for more than contents"
        )


def test_ci_never_writes():
    flow = load(ROOT / ".github" / "workflows" / "ci.yml")
    assert not any(writes(j.get("permissions")) for j in flow["jobs"].values())


def test_the_release_is_published_by_its_own_job_after_every_check():
    """Checksums are made in a read-only job; the job that may write only downloads what the others
    made and drafts the release."""
    flow = load(ROOT / ".github" / "workflows" / "release.yml")
    jobs = flow["jobs"]
    writers = [n for n, j in jobs.items() if writes(j.get("permissions"))]
    assert writers == ["publish"]
    pub = jobs["publish"]
    assert {"checksums", "windows", "macos"} <= set(pub["needs"])
    assert not writes(jobs["checksums"].get("permissions"))
    used = [s.get("uses", "").split("@")[0] for s in pub["steps"]]
    assert "actions/checkout" not in used, "the publishing job runs no code from the repository"
    script = "\n".join(s.get("run", "") for s in pub["steps"])
    assert "gh release create" in script and "--draft" in script
    assert "> SHA256SUMS.txt" not in script and "sha256sum --check" in script, "checked here, made elsewhere"
    assert "> SHA256SUMS.txt" in "\n".join(s.get("run", "") for s in jobs["checksums"]["steps"])


def test_the_release_gate_checks_the_build_was_made_from_this_commit():
    """Each frozen self-test reports the commit its build was made from (the spec writes it into the
    app, "<sha> with uncommitted changes" when the tree was not clean); the gate fails unless it is
    exactly the commit the workflow runs for."""
    flow = load(ROOT / ".github" / "workflows" / "release.yml")
    for job in ("windows", "macos"):
        [step] = [s for s in flow["jobs"][job]["steps"] if "--selftest" in s.get("run", "")]
        assert "GITHUB_SHA" in step["run"] and "commit" in step["run"], job
    win = next(s["run"] for s in flow["jobs"]["windows"]["steps"] if "--selftest" in s.get("run", ""))
    assert "$r.commit -ne $env:GITHUB_SHA" in win
    mac = next(s["run"] for s in flow["jobs"]["macos"]["steps"] if "--selftest" in s.get("run", ""))
    assert 'r["commit"] != sys.argv[4]' in mac and '"$GITHUB_SHA"' in mac


def test_ci_checks_every_commit_of_a_pull_request_on_its_own():
    """Text added in one commit and removed in a later one is still published with the branch:
    CI checks each commit's own tree and message, not only the last tree."""
    flow = load(ROOT / ".github" / "workflows" / "ci.yml")
    runs = [s.get("run", "") for _, s in steps(flow)]
    assert any(
        "tools/check_public.py --commits" in r
        and "pull_request.base.sha" in r
        and "pull_request.head.sha" in r
        for r in runs
    )


def test_the_windows_ffmpeg_is_built_on_linux_from_the_pins_and_handed_to_the_windows_jobs():
    """No ffmpeg is downloaded prebuilt: a Linux job builds the Windows one from the pinned sources
    (or checks its cached build by each program's SHA-256) and hands it on as an artifact."""
    for name, user in (("ci.yml", "fast-lane-windows"), ("release.yml", "windows")):
        flow = load(ROOT / ".github" / "workflows" / name)
        job = flow["jobs"]["ffmpeg-windows"]
        assert job["runs-on"].startswith("ubuntu"), name
        assert "python3 packaging/fetch_ffmpeg.py --ensure windows" in [
            s.get("run", "") for s in job["steps"]
        ]
        [cache] = [s for s in job["steps"] if s.get("uses", "").startswith("actions/cache@")]
        assert "hashFiles('packaging/fetch_ffmpeg.py')" in cache["with"]["key"], "a new pin builds it again"
        assert "ffmpeg-windows" in flow["jobs"][user]["needs"], name
        got = [
            s
            for s in flow["jobs"][user]["steps"]
            if s.get("uses", "").startswith("actions/download-artifact@")
        ]
        assert any(s["with"].get("name") == "ffmpeg-windows" for s in got), name


def test_the_macos_ffmpeg_is_built_from_the_pins_on_the_runner_with_the_pinned_xcode():
    for name, job in (("ci.yml", "fast-lane-macos"), ("release.yml", "macos")):
        flow = load(ROOT / ".github" / "workflows" / name)
        runs = "\n".join(s.get("run", "") for s in flow["jobs"][job]["steps"])
        assert "packaging/fetch_ffmpeg.py --ensure" in runs, name
        [cache] = [
            s
            for s in flow["jobs"][job]["steps"]
            if s.get("uses", "").startswith("actions/cache@") and "ffmpeg" in s["with"]["path"]
        ]
        assert cache["with"]["key"] == "ffmpeg-macos-${{ hashFiles('packaging/fetch_ffmpeg.py') }}"
    assert load(ROOT / ".github" / "workflows" / "release.yml")["jobs"]["macos"]["runs-on"] == "macos-15", (
        "the image that carries Xcode 16.4"
    )


def test_the_release_pins_the_inno_setup_compiler():
    """The installer is made by one Inno Setup version: installed if the runner has another, checked
    by the compiler's own version, and handed to the build by its path."""
    flow = load(ROOT / ".github" / "workflows" / "release.yml")
    [step] = [s for s in flow["jobs"]["windows"]["steps"] if "ISCC" in s.get("run", "")]
    assert re.fullmatch(r"\d+\.\d+\.\d+", step["env"]["INNO_SETUP"])
    run = step["run"]
    assert "choco install innosetup --version $env:INNO_SETUP" in run
    assert "-ne $env:INNO_SETUP) { throw" in run, "any other version stops the build"
    # ISCC.exe carries no version resource (it reads 0.0.0.0): the compiler's own report is the version
    assert "Compiler engine version: Inno Setup" in run and "VersionInfo" not in run
    assert "SELAMARK_ISCC=" in run and "GITHUB_ENV" in run
    assert "$env:SELAMARK_ISCC" in (ROOT / "packaging" / "build_win.ps1").read_text(encoding="utf-8")


def test_no_release_is_drafted_before_the_engine_tests_pass_on_both_systems():
    """docs/APP-PLAN.md asks that "the engine tests pass on both systems" before a release, and no
    workflow ran them: CI runs the fast lane only, and nearly every engine test is a slow one."""
    flow = load(ROOT / ".github" / "workflows" / "release.yml")
    jobs = flow["jobs"]
    for name, system in (("engine-tests-windows", "windows"), ("engine-tests-macos", "macos")):
        job = jobs[name]
        assert job["runs-on"].startswith(system), name
        [tests] = [s["run"] for s in job["steps"] if "pytest" in s.get("run", "")]
        assert "not slow" not in tests and " -m " not in tests, (
            f"{name}: the slow tests are the engine's proof"
        )
        assert "tests --ignore=tests/app" in tests, f"{name}: every engine test"
        assert job["env"]["SELAMARK_FFMPEG_DIR"].endswith(f"packaging/ffmpeg/{system}"), (
            f"{name}: the pinned ffmpeg"
        )
        assert any(f"fetch_ffmpeg.py --ensure {system}" in s.get("run", "") for s in job["steps"]), name
        assert name in jobs["publish"]["needs"], f"publish waits for {name}"
        assert not writes(job.get("permissions"))


def test_a_release_build_restores_no_cache():
    """A cache is the repository's to write (any branch's run can save one that main's runs restore),
    and restoring it unpacks whatever its archive holds into the runner. The build that is signed
    therefore restores none: on a pushed tag every cache step is skipped and ffmpeg is built from the
    pinned sources."""
    flow = load(ROOT / ".github" / "workflows" / "release.yml")
    caches = [(job, s) for job, s in steps(flow) if s.get("uses", "").startswith("actions/cache")]
    assert caches, "the test would pass on nothing"
    for job, s in caches:
        assert s.get("if") == "${{ !startsWith(github.ref, 'refs/tags/') }}", f"{job}: {s.get('name')}"
