"""Sign a SELAMARK release with the release key, so installed copies can update to it.

The app installs an update only when the release's SHA256SUMS.txt carries an Ed25519 signature
(SHA256SUMS.txt.sig) of the release key whose public half it carries (selamark_app/update.py,
RELEASE_KEYS). The secret half never goes to GitHub: it is in the team's password vault, and this
tool reads it from SELAMARK_SIGNING_KEY (64 hex digits) for one command.

    python tools/sign_release.py release v0.12.0 --commit <sha>   # the draft on GitHub: check, sign, attach
    python tools/sign_release.py sign SHA256SUMS.txt  # writes SHA256SUMS.txt.sig beside it
    python tools/sign_release.py verify SHA256SUMS.txt SHA256SUMS.txt.sig
    python tools/sign_release.py keygen               # a new key: the secret on stdout (for the vault), its public half on stderr

`release` signs only what the release workflow built, never what the draft says about itself
(someone holding the repository could swap a draft's installer and its SHA256SUMS.txt together):
- the tag must be at the commit the signer names with --commit (the one reviewed and merged, all
  40 hex digits, as recorded at the review), and that commit must be in main;
- the release run of that tag at that commit must have succeeded, every job of it on GitHub's own
  runners (a release build restores no cache: .github/workflows/release.yml); its artifact
  selamark-<version>-release (the installers, the ffmpeg sources and SHA256SUMS.txt, as the checksums
  job made them) is downloaded, and every file in it must have the SHA-256 its SHA256SUMS.txt gives;
- the release must still be a draft, with exactly those files: GitHub's own SHA-256 of each file on
  the draft, SHA256SUMS.txt too, must be the run's, and both installers must be there.
Then the run's SHA256SUMS.txt is signed. After it, a person publishes the release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from selamark_app import signature, update  # noqa: E402

REPO = update.REPO
KEY_ENV = "SELAMARK_SIGNING_KEY"
WORKFLOW = ".github/workflows/release.yml"


def fail(msg: str) -> int:
    print(f"sign_release: {msg}", file=sys.stderr)
    return 1


def secret_key() -> bytes:
    raw = os.environ.get(KEY_ENV, "").strip()
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise SystemExit(f"sign_release: {KEY_ENV} must hold the release key (64 hex digits), from the vault")
    return key


def sign_bytes(sums: bytes) -> bytes:
    """The signature file's content, once the app's own check accepts it."""
    sig = signature.sign(secret_key(), sums).hex().encode() + b"\n"
    try:
        update.signed_sums(sums, sig)
    except update.UpdateError:
        raise SystemExit(
            "sign_release: this is not the key whose public half the app carries "
            "(selamark_app/update.py RELEASE_KEYS); nothing was signed"
        ) from None
    return sig


def check_release(sums: bytes, assets: list[dict], version: str) -> list[str]:
    """What stops a release from being signed: SHA256SUMS.txt and the files on the release differ,
    or an installer is missing."""
    try:
        listed = update.parse_sums(sums)
    except update.UpdateError as e:
        return [str(e)]
    on_release = {a.get("name"): a for a in assets}
    problems = []
    for name, digest in listed.items():
        if name not in on_release:
            problems.append(f"{name} is in SHA256SUMS.txt but not on the release")
        elif on_release[name].get("digest") != f"sha256:{digest}":
            problems.append(f"GitHub's SHA-256 of {name} is {on_release[name].get('digest')}, not {digest}")
    for name in on_release:
        if name not in listed and name not in (update.SUMS, update.SUMS_SIG):
            problems.append(f"{name} is on the release but not in SHA256SUMS.txt")
    sums_digest = f"sha256:{hashlib.sha256(sums).hexdigest()}"
    if (on_release.get(update.SUMS) or {}).get("digest") != sums_digest:
        problems.append(f"{update.SUMS} on the release is not the one the release run made")
    for system, name in (
        ("Windows", f"selamark-{version}-win64-setup.exe"),
        ("macOS", f"selamark-{version}-macos-arm64.dmg"),
    ):
        if name not in listed:
            problems.append(f"no {system} installer ({name}) in SHA256SUMS.txt")
    return problems


def check_built(folder: Path, sums: bytes) -> list[str]:
    """What stops the files the release run built (its artifact, in `folder`) from being signed:
    one is not the file its SHA256SUMS.txt lists, or is missing, or is not listed."""
    try:
        listed = update.parse_sums(sums)
    except update.UpdateError as e:
        return [str(e)]
    here = {p.name: p for p in folder.iterdir() if p.is_file() and p.name != update.SUMS}
    problems = []
    for name, digest in listed.items():
        if name not in here:
            problems.append(f"{name} is in SHA256SUMS.txt but not in what the run built")
        elif update.sha256_of(here[name]) != digest:
            problems.append(f"{name} as the run built it is not the SHA-256 SHA256SUMS.txt gives")
    problems += [f"{name} was built but is not in SHA256SUMS.txt" for name in here if name not in listed]
    return problems


def pick_run(runs: list[dict], tag: str, commit: str) -> dict:
    """The newest successful release run of the pushed tag `tag` at `commit`, in this repository."""
    good = [
        r
        for r in runs
        if r.get("event") == "push"
        and r.get("head_branch") == tag
        and r.get("head_sha") == commit
        and r.get("path") == WORKFLOW
        and (r.get("head_repository") or {}).get("full_name") == REPO
        and r.get("status") == "completed"
        and r.get("conclusion") == "success"
    ]
    if not good:
        raise SystemExit(
            f"sign_release: no successful release run of {tag} at {commit}; "
            "sign only what the release workflow built"
        )
    return max(good, key=lambda r: r["id"])


def tag_commit(tag: str) -> str:
    return json.loads(gh("api", f"repos/{REPO}/commits/refs/tags/{tag}"))["sha"]


def in_main(commit: str) -> bool:
    """The commit is main or an ancestor of it."""
    return json.loads(gh("api", f"repos/{REPO}/compare/{commit}...main"))["status"] in ("ahead", "identical")


def release_run(tag: str, commit: str) -> dict:
    runs = json.loads(
        gh(
            "api",
            f"repos/{REPO}/actions/workflows/release.yml/runs?event=push&head_sha={commit}&per_page=100",
        )
    )
    return pick_run(runs.get("workflow_runs") or [], tag, commit)


def off_github_runners(run_id: int) -> list[str]:
    """The jobs of the run that ran anywhere but on GitHub's own runners (a self-hosted runner is
    the repository's to choose, so it could build anything)."""
    jobs = json.loads(gh("api", f"repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100")).get("jobs") or []
    return [
        j.get("name", "?")
        for j in jobs
        if j.get("conclusion") != "skipped"
        and (j.get("runner_group_id") != 0 or j.get("runner_group_name") != "GitHub Actions")
    ]


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def draft(tag: str) -> dict:
    """The release `tag` as GitHub's API gives it; only a draft is signed."""
    releases = json.loads(gh("api", f"repos/{REPO}/releases?per_page=100"))
    rel = next((r for r in releases if r.get("tag_name") == tag), None)
    if rel is None:
        raise SystemExit(f"sign_release: no release {tag} in {REPO}")
    if not rel.get("draft"):
        raise SystemExit(f"sign_release: {tag} is already published; sign a release while it is a draft")
    return rel


def release(tag: str, named: str) -> int:
    rel = draft(tag)
    version = tag.removeprefix("v")
    named = named.strip().lower()
    if len(named) != 40 or any(c not in "0123456789abcdef" for c in named):
        return fail(
            "--commit must name the reviewed commit by all 40 hex digits of its SHA "
            "(a short one could be matched by another commit)"
        )
    commit = tag_commit(tag)
    if commit != named:
        return fail(f"{tag} is at {commit}, not the commit you named ({named}); nothing was signed")
    if not in_main(commit):
        return fail(f"{tag}'s commit {commit} is not in main; nothing was signed")
    run = release_run(tag, commit)
    if elsewhere := off_github_runners(run["id"]):
        return fail(
            f"run {run['id']} ran jobs not on GitHub's own runners ({', '.join(elsewhere)}); "
            "nothing was signed"
        )
    with tempfile.TemporaryDirectory() as tmp:
        built = Path(tmp) / "built"
        gh(
            "run",
            "download",
            str(run["id"]),
            "--repo",
            REPO,
            "--name",
            f"selamark-{version}-release",
            "--dir",
            str(built),
        )
        sums_file = built / update.SUMS
        if not sums_file.is_file():
            return fail(f"run {run['id']} left no {update.SUMS}; nothing was signed")
        sums = sums_file.read_bytes()
        problems = check_built(built, sums) + check_release(sums, rel.get("assets") or [], version)
        if problems:
            return fail("not signed:\n  " + "\n  ".join(problems))
        sig = Path(tmp) / update.SUMS_SIG
        sig.write_bytes(sign_bytes(sums))
        gh("release", "upload", tag, str(sig), "--repo", REPO, "--clobber")
    print(
        f"{tag}: {update.SUMS_SIG} attached; {len(update.parse_sums(sums))} files signed, as release run "
        f"{run['html_url']} built them at {commit}. Publish the release when it is ready."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen")
    s = sub.add_parser("sign")
    s.add_argument("sums", type=Path)
    v = sub.add_parser("verify")
    v.add_argument("sums", type=Path)
    v.add_argument("sig", type=Path)
    r = sub.add_parser("release")
    r.add_argument("tag")
    r.add_argument(
        "--commit", required=True, help="the commit the tag must be at: the one reviewed and merged"
    )
    a = ap.parse_args(argv)
    try:
        if a.cmd == "keygen":
            secret = signature.new_secret()
            print(secret.hex())
            print(f"public key (for RELEASE_KEYS): {signature.public_key(secret).hex()}", file=sys.stderr)
            return 0
        if a.cmd == "sign":
            sig = sign_bytes(a.sums.read_bytes())
            a.sums.with_name(a.sums.name + ".sig").write_bytes(sig)
            print(f"signed: {a.sums.with_name(a.sums.name + '.sig')}")
            return 0
        if a.cmd == "verify":
            n = len(update.signed_sums(a.sums.read_bytes(), a.sig.read_bytes()))
            print(f"good: the release key signed {a.sums} ({n} files)")
            return 0
        return release(a.tag, a.commit)
    except update.UpdateError as e:
        return fail(str(e))
    except SystemExit as e:
        if isinstance(e.code, str):
            return fail(e.code.removeprefix("sign_release: "))
        raise


if __name__ == "__main__":
    sys.exit(main())
