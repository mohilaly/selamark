"""tools/sign_release.py signs a release only as GitHub's own runners built it at the exact commit
the signer names, merged into main; whatever GitHub's API answers, any single thing off signs
nothing. The answers are generated here, the signer's `gh` replaced: no network.

Bugs these guard: the draft's own list was trusted (an installer and its list swapped together got
signed), a 7-digit prefix matched another commit, a run with a self-hosted job was signed.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_sign_release import COMMIT, MAC, RUN, SECRET, TAG, WIN, built_files, sha, sign_release

from selamark_app import signature, update

FIXTURE_OK = [HealthCheck.function_scoped_fixture]  # monkeypatch: each example sets what it needs
OTHER = "2e" * 20
REPO = sign_release.REPO

# ---------- the run ----------

RUN_FIELDS = {
    "event": ["workflow_dispatch", "pull_request", None],
    "head_branch": ["v1.2.1", "main", None],
    "head_sha": [OTHER, COMMIT[:7], COMMIT.upper(), None],
    "path": [".github/workflows/ci.yml", "release.yml", None],
    "head_repository": [{"full_name": "someone/selamark"}, {}, None],
    "status": ["in_progress", "queued", None],
    "conclusion": ["failure", "cancelled", "skipped", None],
}


@st.composite
def runs(draw):
    """Release runs as GitHub lists them: each field as it should be or one of the ways it is not."""
    out = []
    for i in draw(st.lists(st.integers(1, 10_000), unique=True, max_size=5)):
        r = {**RUN, "id": i}
        for k in draw(st.lists(st.sampled_from(sorted(RUN_FIELDS)), max_size=2, unique=True)):
            r[k] = draw(st.sampled_from(RUN_FIELDS[k]))
        out.append(r)
    return out


def counts(r: dict) -> bool:
    """A run that may be signed: a completed, successful push run of release.yml of this repository,
    for the tag, at the commit."""
    return all(r.get(k) == v for k, v in RUN.items() if k not in ("id", "html_url"))


@settings(max_examples=400, deadline=None)
@given(runs())
def test_only_the_newest_successful_release_run_of_the_tag_at_its_commit_is_taken(rs):
    """Rule: the run signed for is the newest one that is a completed, successful push run of
    release.yml in this repository for the tag at the commit; with none, nothing is signed. Harm: a
    failed, manual, other-branch or forked run's files signed with the real key."""
    good = [r for r in rs if counts(r)]
    if good:
        assert sign_release.pick_run(rs, TAG, COMMIT)["id"] == max(r["id"] for r in good)
    else:
        with pytest.raises(SystemExit):
            sign_release.pick_run(rs, TAG, COMMIT)


jobs = st.lists(
    st.fixed_dictionaries(
        {
            "name": st.sampled_from(["Windows Setup.exe", "macOS", "Checksums", "Draft release"]),
            "conclusion": st.sampled_from(["success", "skipped", "failure", None]),
            "runner_group_id": st.sampled_from([0, 1, 3, None, "0"]),
            "runner_group_name": st.sampled_from(["GitHub Actions", "Default", "github actions", None]),
        }
    ),
    max_size=5,
)


def on_githubs_runners(js: list[dict]) -> bool:
    return all(
        j["conclusion"] == "skipped"
        or (j["runner_group_id"] == 0 and j["runner_group_name"] == "GitHub Actions")
        for j in js
    )


# ---------- the whole signing, against generated answers ----------


class GitHub:
    """`gh` as sign_release calls it, answering from what the example drew."""

    def __init__(self, built: Path, d: dict):
        self.built, self.d, self.uploaded = built, d, []

    def __call__(self, *args: str) -> str:
        d = self.d
        if args[0] == "api":
            path = args[1]
            if path.startswith(f"repos/{REPO}/releases"):
                return json.dumps([dict(tag_name=TAG, draft=d["draft"], assets=d["assets"])])
            if path == f"repos/{REPO}/commits/refs/tags/{TAG}":
                return json.dumps(dict(sha=d["tag_commit"]))
            if path.startswith(f"repos/{REPO}/compare/"):
                assert path == f"repos/{REPO}/compare/{d['tag_commit']}...main"
                return json.dumps(dict(status=d["compare"]))
            if path.startswith(f"repos/{REPO}/actions/workflows/release.yml/runs"):
                return json.dumps(dict(workflow_runs=d["runs"]))
            if path.startswith(f"repos/{REPO}/actions/runs/"):
                return json.dumps(dict(jobs=d["jobs"]))
        if args[:2] == ("run", "download"):
            out = Path(args[args.index("--dir") + 1])
            out.mkdir(parents=True)
            for p in self.built.iterdir():
                (out / p.name).write_bytes(p.read_bytes())
            return ""
        if args[:2] == ("release", "upload"):
            self.uploaded.append(Path(args[3]).read_bytes())
            return ""
        raise AssertionError(f"unexpected gh {args}")


named_commits = (
    st.sampled_from(
        [
            COMMIT,
            COMMIT.upper(),
            f"  {COMMIT}\n",
            COMMIT[:7],
            COMMIT[:12],
            COMMIT[:39],
            COMMIT + "0",
            COMMIT[:39] + "0",  # another commit, all but the last digit the same
            COMMIT[:7] + "0" * 33,  # another commit sharing the short SHA
            OTHER,
            "g" * 40,
            "",
        ]
    )
    | st.text(alphabet="0123456789abcdefABCDEF", min_size=38, max_size=42)
)
BUILT_CHANGES = ["none", "a file changed", "a file more", "a file less"]
DRAFT_CHANGES = ["none", "installer and list swapped together", "a digest", "no list", "a file more"]


def draft_assets(built: Path, sums: bytes, change: str) -> list[dict]:
    assets = [dict(name=p.name, digest=f"sha256:{sha(p.read_bytes())}") for p in sorted(built.iterdir())]
    if change == "installer and list swapped together":
        evil = sums.replace(sha(b"windows setup").encode(), sha(b"evil setup").encode())
        for a in assets:
            if a["name"] == WIN:
                a["digest"] = f"sha256:{sha(b'evil setup')}"
            if a["name"] == update.SUMS:
                a["digest"] = f"sha256:{sha(evil)}"
    elif change == "a digest":
        assets[0]["digest"] = "sha256:" + "f" * 64
    elif change == "no list":
        assets = [a for a in assets if a["name"] != update.SUMS]
    elif change == "a file more":
        assets.append(dict(name="extra.zip", digest="sha256:" + "d" * 64))
    return assets


GOOD = dict(
    named=COMMIT,
    tag_commit=COMMIT,
    compare="ahead",
    rs=[RUN],
    js=[
        dict(
            name="Windows Setup.exe",
            conclusion="success",
            runner_group_id=0,
            runner_group_name="GitHub Actions",
        )
    ],
    draft=True,
    built_change="none",
    draft_change="none",
)
ANY = dict(
    named=named_commits,
    tag_commit=st.sampled_from([COMMIT, OTHER]),
    compare=st.sampled_from(["ahead", "identical", "behind", "diverged"]),
    rs=runs(),
    js=jobs,
    draft=st.booleans(),
    built_change=st.sampled_from(BUILT_CHANGES),
    draft_change=st.sampled_from(DRAFT_CHANGES),
)


@st.composite
def answers(draw) -> dict:
    """GitHub's answers and the signer's --commit: all as they should be but one or two things,
    each drawn from every way it can be (which may still be right)."""
    off = draw(st.lists(st.sampled_from(sorted(ANY)), max_size=2, unique=True))
    return {k: draw(ANY[k]) if k in off else GOOD[k] for k in GOOD}


@settings(max_examples=150, deadline=None, suppress_health_check=FIXTURE_OK)
@given(answers())
def test_a_release_is_signed_only_when_everything_is_what_the_run_built_at_the_named_commit(monkeypatch, a):
    """Rule: `release` signs exactly when the release is a draft, the signer named the tag's commit
    by all 40 hex digits (any case), that commit is in main, a run that counts exists, its every
    job that ran was on GitHub's own runners, every file the run built is the one its list gives,
    and the draft holds exactly those files and that list. Any one thing off signs nothing. Harm: a
    forged installer signed with the real release key, installed by every copy that updates."""
    named, tag_commit, compare, rs, js = (a[k] for k in ("named", "tag_commit", "compare", "rs", "js"))
    draft, built_change, draft_change = a["draft"], a["built_change"], a["draft_change"]
    monkeypatch.setattr(update, "RELEASE_KEYS", (signature.public_key(SECRET).hex(),))
    monkeypatch.setenv("SELAMARK_SIGNING_KEY", SECRET.hex())
    rs = [{**r, "head_sha": tag_commit if r["head_sha"] == COMMIT else r["head_sha"]} for r in rs]
    with tempfile.TemporaryDirectory() as tmp:
        built = Path(tmp) / "artifact"
        sums = built_files(built)
        assets = draft_assets(built, sums, draft_change)
        if built_change == "a file changed":
            (built / MAC).write_bytes(b"changed after the list was made")
        elif built_change == "a file more":
            (built / "extra.zip").write_bytes(b"x")
        elif built_change == "a file less":
            (built / WIN).unlink()
        gh = GitHub(
            built, dict(draft=draft, assets=assets, tag_commit=tag_commit, compare=compare, runs=rs, jobs=js)
        )
        monkeypatch.setattr(sign_release, "gh", gh)
        code = sign_release.main(["release", TAG, "--commit", named])

    want = named.strip().lower()
    expected = (
        draft
        and len(want) == 40
        and all(c in "0123456789abcdef" for c in want)
        and want == tag_commit
        and compare in ("ahead", "identical")
        and any(
            counts({**r, "head_sha": COMMIT if r["head_sha"] == tag_commit else r["head_sha"]}) for r in rs
        )
        and on_githubs_runners(js)
        and built_change == "none"
        and draft_change == "none"
    )
    assert (code == 0) is expected
    assert len(gh.uploaded) == (1 if expected else 0)
    if expected:
        assert update.signed_sums(sums, gh.uploaded[0]) == update.parse_sums(sums)


@settings(max_examples=60, deadline=None, suppress_health_check=FIXTURE_OK)
@given(named_commits)
def test_only_the_tags_own_commit_by_all_40_digits_is_signed(monkeypatch, named):
    """Rule: with everything else right, a release is signed exactly when --commit is the tag's
    commit, all 40 hex digits (any case, spaces around it); a prefix, or another commit sharing the
    short SHA or all but one digit, signs nothing. Harm: a colliding commit signed (B109)."""
    test_a_release_is_signed_only_when_everything_is_what_the_run_built_at_the_named_commit.hypothesis.inner_test(
        monkeypatch, {**GOOD, "named": named}
    )


# ---------- the draft's files against the list ----------

LISTED = {WIN: "a" * 64, MAC: "b" * 64, "ffmpeg-9.1.tar.bz2": "c" * 64, "ffmpeg-9.1-mac.tar.bz2": "e" * 64}
digests = st.sampled_from(["a" * 64, "b" * 64, "f" * 64]).map(lambda h: f"sha256:{h}") | st.sampled_from(
    [None, "", "a" * 64, "sha256:" + "A" * 64, "sha1:" + "a" * 40]
)


@st.composite
def drafts(draw):
    """A list (SHA256SUMS.txt) and a draft's files as GitHub lists them with its own digests, some
    files left out, added, or with another digest."""
    listed = {n: h for n, h in LISTED.items() if draw(st.booleans()) or n in (WIN, MAC)}
    for n in draw(st.lists(st.sampled_from([WIN, MAC]), max_size=1)):
        listed.pop(n)
    sums = "".join(f"{h}  {n}\n" for n, h in listed.items()).encode()
    files = {n: f"sha256:{h}" for n, h in listed.items()}
    files[update.SUMS] = f"sha256:{sha(sums)}"
    for n in draw(
        st.lists(st.sampled_from([*LISTED, update.SUMS, update.SUMS_SIG, "extra.zip"]), max_size=3)
    ):
        if draw(st.booleans()):
            files.pop(n, None)
        else:
            files[n] = draw(digests)
    return sums, listed, [dict(name=n, digest=h) for n, h in files.items()]


@settings(max_examples=500, deadline=None)
@given(drafts())
def test_a_draft_passes_only_with_exactly_the_listed_files_and_the_list_the_run_made(case):
    """Rule: `check_release` finds nothing wrong exactly when every file on the draft but the list
    and its signature is in the list with GitHub's SHA-256 equal to the listed one, every listed file
    is on the draft, the draft's list is the run's own, and both installers are listed. Harm: a draft
    whose installer or list was swapped after the run is signed (B108)."""
    sums, listed, assets = case
    on_draft = {a["name"]: a["digest"] for a in assets}
    expected = (
        {n: h for n, h in on_draft.items() if n not in (update.SUMS, update.SUMS_SIG)}
        == {n: f"sha256:{h}" for n, h in listed.items()}
        and on_draft.get(update.SUMS) == f"sha256:{sha(sums)}"
        and WIN in listed
        and MAC in listed
    )
    problems = sign_release.check_release(sums, assets, version="1.2.0")
    assert (problems == []) is expected, problems


@settings(max_examples=150, deadline=None)
@given(
    st.lists(st.sampled_from([WIN, MAC, "ffmpeg-9.1.tar.bz2"]), unique=True),
    st.lists(st.sampled_from([WIN, MAC, "ffmpeg-9.1.tar.bz2"]), unique=True),
    st.booleans(),
)
def test_what_the_run_built_passes_only_when_every_file_is_the_listed_one(changed, removed, extra):
    """Rule: `check_built` finds nothing wrong exactly when the run's artifact holds every listed
    file, each with the listed SHA-256, and nothing unlisted. Harm: a file changed in the artifact
    after its list was made is signed (B108)."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        sums = built_files(folder)
        for n in changed:
            (folder / n).write_bytes((folder / n).read_bytes() + b"!")
        for n in removed:
            (folder / n).unlink(missing_ok=True)
        if extra:
            (folder / "extra.zip").write_bytes(b"x")
        problems = sign_release.check_built(folder, sums)
    assert (problems == []) is (not changed and not removed and not extra), problems
