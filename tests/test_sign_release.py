"""tools/sign_release.py: the release key signs a release's SHA256SUMS.txt only as the release run
made it, at the commit the signer names (merged into main), once every file on the draft is the file
that run built, and only with the key whose public half the app carries."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("sign_release", ROOT / "tools" / "sign_release.py")
sign_release = importlib.util.module_from_spec(spec)
sys.modules["sign_release"] = sign_release
spec.loader.exec_module(sign_release)

from selamark_app import signature, update  # noqa: E402

SECRET = bytes(range(32))
WIN, MAC = "selamark-1.2.0-win64-setup.exe", "selamark-1.2.0-macos-arm64.dmg"


@pytest.fixture
def app_key(monkeypatch):
    monkeypatch.setattr(update, "RELEASE_KEYS", (signature.public_key(SECRET).hex(),))
    monkeypatch.setenv("SELAMARK_SIGNING_KEY", SECRET.hex())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sums_and_assets():
    """A release's SHA256SUMS.txt, and its files as GitHub's API lists them with their digests."""
    files = {WIN: "a" * 64, MAC: "b" * 64, "ffmpeg-9.1.tar.bz2": "c" * 64}
    sums = "".join(f"{h}  {n}\n" for n, h in files.items()).encode()
    assets = [dict(name=n, digest=f"sha256:{h}") for n, h in files.items()]
    return sums, assets + [dict(name="SHA256SUMS.txt", digest=f"sha256:{sha(sums)}")]


def test_keygen_prints_the_secret_for_the_vault_and_its_public_half(capsys):
    assert sign_release.main(["keygen"]) == 0
    out, err = capsys.readouterr()
    secret = bytes.fromhex(out.strip())
    assert len(secret) == 32 and out.count("\n") == 1, "only the secret on stdout, for the vault's input"
    assert signature.public_key(secret).hex() in err


def test_sign_writes_a_signature_the_app_accepts(app_key, tmp_path):
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_bytes(sums_and_assets()[0])
    assert sign_release.main(["sign", str(sums)]) == 0
    sig = (tmp_path / "SHA256SUMS.txt.sig").read_bytes()
    assert update.signed_sums(sums.read_bytes(), sig)[WIN] == "a" * 64
    assert sign_release.main(["verify", str(sums), str(tmp_path / "SHA256SUMS.txt.sig")]) == 0


def test_a_key_the_app_does_not_hold_signs_nothing(app_key, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SELAMARK_SIGNING_KEY", bytes(32).hex())
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_bytes(sums_and_assets()[0])
    assert sign_release.main(["sign", str(sums)]) != 0
    assert not (tmp_path / "SHA256SUMS.txt.sig").exists()
    assert "not the key" in capsys.readouterr().err


def test_no_key_signs_nothing(app_key, tmp_path, monkeypatch):
    monkeypatch.delenv("SELAMARK_SIGNING_KEY")
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_bytes(b"")
    assert sign_release.main(["sign", str(sums)]) != 0


def test_a_release_whose_files_are_the_ones_listed_passes():
    assert sign_release.check_release(*sums_and_assets(), version="1.2.0") == []


@pytest.mark.parametrize(
    "assets_change, words",
    [
        (lambda a: a[0].update(digest="sha256:" + "f" * 64), "GitHub's SHA-256"),
        (lambda a: a.pop(0), "not on the release"),
        (lambda a: a.append(dict(name="extra.zip", digest="sha256:" + "d" * 64)), "not in SHA256SUMS.txt"),
        (lambda a: a[1].update(digest=None), "GitHub's SHA-256"),
        (lambda a: a[3].update(digest="sha256:" + "e" * 64), "SHA256SUMS.txt on the release is not"),
    ],
)
def test_a_release_whose_files_differ_from_the_list_is_not_signed(assets_change, words):
    sums, assets = sums_and_assets()
    assets_change(assets)
    problems = sign_release.check_release(sums, assets, version="1.2.0")
    assert problems and any(words in p for p in problems), problems


def test_a_release_without_both_installers_is_not_signed():
    sums, assets = sums_and_assets()
    sums = b"".join(ln + b"\n" for ln in sums.splitlines() if MAC.encode() not in ln)
    assets = [a for a in assets if a["name"] != MAC]
    assert any("macOS" in p for p in sign_release.check_release(sums, assets, version="1.2.0"))


def test_the_release_is_read_from_github_as_a_draft(monkeypatch):
    calls = []

    def gh(*args):
        calls.append(args)
        return json.dumps([dict(tag_name="v1.2.0", draft=False, assets=[])])

    monkeypatch.setattr(sign_release, "gh", gh)
    with pytest.raises(SystemExit) as e:
        sign_release.draft("v1.2.0")
    assert "published" in str(e.value), "a published release is not signed after the fact"


# --- what the release run built: the trust root ---

COMMIT = "1f" * 20
TAG = "v1.2.0"
RUN = dict(
    id=900,
    html_url="https://github.com/mohilaly/selamark/actions/runs/900",
    event="push",
    head_branch=TAG,
    head_sha=COMMIT,
    path=".github/workflows/release.yml",
    status="completed",
    conclusion="success",
    head_repository=dict(full_name="mohilaly/selamark"),
)


def built_files(folder: Path) -> bytes:
    """The release run's artifact as `gh run download` leaves it: the files and their SHA256SUMS.txt."""
    folder.mkdir(parents=True, exist_ok=True)
    files = {WIN: b"windows setup", MAC: b"mac disk image", "ffmpeg-9.1.tar.bz2": b"source"}
    for name, data in files.items():
        (folder / name).write_bytes(data)
    sums = "".join(f"{sha(d)}  {n}\n" for n, d in files.items()).encode()
    (folder / "SHA256SUMS.txt").write_bytes(sums)
    return sums


def test_files_that_are_the_ones_listed_pass(tmp_path):
    sums = built_files(tmp_path)
    assert sign_release.check_built(tmp_path, sums) == []


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda f: (f / WIN).write_bytes(b"something else"), "not the SHA-256"),
        (lambda f: (f / MAC).unlink(), "not in what the run built"),
        (lambda f: (f / "extra.zip").write_bytes(b"x"), "not in SHA256SUMS.txt"),
    ],
)
def test_files_that_differ_from_the_list_fail(tmp_path, change, words):
    sums = built_files(tmp_path)
    change(tmp_path)
    problems = sign_release.check_built(tmp_path, sums)
    assert problems and any(words in p for p in problems), problems


def run_like(**change):
    return {**RUN, **change}


@pytest.mark.parametrize(
    "other",
    [
        run_like(id=901, head_sha="2e" * 20),
        run_like(id=902, event="workflow_dispatch"),
        run_like(id=903, conclusion="failure"),
        run_like(id=904, status="in_progress"),
        run_like(id=905, path=".github/workflows/ci.yml"),
        run_like(id=906, head_branch="v1.2.1"),
        run_like(id=907, head_repository=dict(full_name="someone/selamark")),
    ],
)
def test_only_a_successful_release_run_of_the_tag_at_its_commit_counts(other):
    assert sign_release.pick_run([other, RUN], TAG, COMMIT)["id"] == 900
    with pytest.raises(SystemExit) as e:
        sign_release.pick_run([other], TAG, COMMIT)
    assert "no successful release run" in str(e.value)


def test_the_newest_good_run_is_taken():
    assert sign_release.pick_run([RUN, run_like(id=950)], TAG, COMMIT)["id"] == 950


class FakeGitHub:
    """GitHub as `gh` answers sign_release: a draft, the tag's commit, main, the run and its artifact."""

    def __init__(self, tmp_path: Path):
        self.built = tmp_path / "artifact"
        self.sums = built_files(self.built)
        self.assets = [
            dict(name=p.name, digest=f"sha256:{sha(p.read_bytes())}") for p in sorted(self.built.iterdir())
        ]
        self.draft = True
        self.tag_commit = COMMIT
        self.compare = "ahead"
        self.runs = [RUN]
        self.jobs = [
            dict(
                name="Windows Setup.exe",
                conclusion="success",
                runner_group_id=0,
                runner_group_name="GitHub Actions",
            ),
            dict(name="Draft release", conclusion="skipped", runner_group_id=None, runner_group_name=None),
        ]
        self.uploaded: list[bytes] = []
        self.downloads: list[tuple] = []

    def __call__(self, *args: str) -> str:
        if args[0] == "api":
            path = args[1]
            if path.startswith(f"repos/{sign_release.REPO}/releases"):
                return json.dumps([dict(tag_name=TAG, draft=self.draft, assets=self.assets)])
            if path == f"repos/{sign_release.REPO}/commits/refs/tags/{TAG}":
                return json.dumps(dict(sha=self.tag_commit))
            if path == f"repos/{sign_release.REPO}/compare/{self.tag_commit}...main":
                return json.dumps(dict(status=self.compare))
            if path.startswith(f"repos/{sign_release.REPO}/actions/runs/{RUN['id']}/jobs"):
                return json.dumps(dict(total_count=len(self.jobs), jobs=self.jobs))
            if path.startswith(f"repos/{sign_release.REPO}/actions/workflows/release.yml/runs"):
                assert f"head_sha={self.tag_commit}" in path and "event=push" in path
                return json.dumps(dict(workflow_runs=self.runs))
        if args[:2] == ("run", "download"):
            self.downloads.append(args)
            out = Path(args[args.index("--dir") + 1])
            out.mkdir(parents=True, exist_ok=True)
            for p in self.built.iterdir():
                (out / p.name).write_bytes(p.read_bytes())
            return ""
        if args[:2] == ("release", "upload"):
            self.uploaded.append(Path(args[3]).read_bytes())
            return ""
        raise AssertionError(f"unexpected gh {args}")


@pytest.fixture
def github(monkeypatch, tmp_path, app_key):
    fake = FakeGitHub(tmp_path)
    monkeypatch.setattr(sign_release, "gh", fake)
    return fake


def test_a_release_is_signed_as_its_run_built_it(github, capsys):
    assert sign_release.main(["release", TAG, "--commit", COMMIT.upper()]) == 0
    assert len(github.uploaded) == 1
    assert update.signed_sums(github.sums, github.uploaded[0])[WIN] == sha(b"windows setup")
    run_id, name = github.downloads[0][2], github.downloads[0][github.downloads[0].index("--name") + 1]
    assert (run_id, name) == ("900", "selamark-1.2.0-release")
    out = capsys.readouterr().out
    assert COMMIT in out and RUN["html_url"] in out, (
        "the signer sees which commit and which run it signed for"
    )


def swap_on_draft(g: FakeGitHub):
    """Someone with the repository swaps the Windows installer on the draft and lists it in a new
    SHA256SUMS.txt: the draft agrees with itself, not with what the run built."""
    fake_sums = g.sums.replace(sha(b"windows setup").encode(), sha(b"evil setup").encode())
    for a in g.assets:
        if a["name"] == WIN:
            a["digest"] = f"sha256:{sha(b'evil setup')}"
        if a["name"] == "SHA256SUMS.txt":
            a["digest"] = f"sha256:{sha(fake_sums)}"


@pytest.mark.parametrize(
    "change, args, words",
    [
        (swap_on_draft, [], "GitHub's SHA-256"),
        (lambda g: setattr(g, "tag_commit", "3c" * 20), [], "not the commit you named"),
        (lambda g: None, ["--commit", "abc"], "all 40"),
        (lambda g: None, ["--commit", COMMIT[:39]], "all 40"),
        (lambda g: None, ["--commit", COMMIT[:12]], "all 40"),
        (
            lambda g: g.jobs.append(
                dict(
                    name="Windows Setup.exe",
                    conclusion="success",
                    runner_group_id=3,
                    runner_group_name="Default",
                )
            ),
            [],
            "not on GitHub's own runners",
        ),
        (
            lambda g: g.jobs.append(
                dict(name="Checksums", conclusion="success", runner_group_id=0, runner_group_name="Default")
            ),
            [],
            "not on GitHub's own runners",
        ),
        (lambda g: setattr(g, "compare", "diverged"), [], "not in main"),
        (lambda g: setattr(g, "runs", []), [], "no successful release run"),
        (lambda g: (g.built / MAC).write_bytes(b"changed after the sums"), [], "not the SHA-256"),
        (lambda g: setattr(g, "draft", False), [], "published"),
    ],
)
def test_a_release_that_is_not_what_was_built_at_the_named_commit_is_not_signed(
    github, capsys, change, args, words
):
    change(github)
    assert sign_release.main(["release", TAG, *(args or ["--commit", COMMIT])]) != 0
    assert github.uploaded == [], "nothing is signed"
    assert words in capsys.readouterr().err
