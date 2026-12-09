"""tools/check_public.py stops a push that would publish something private. The private strings
below are built by joining parts, so this file itself passes the check."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("check_public", ROOT / "tools" / "check_public.py")
cp = importlib.util.module_from_spec(spec)
sys.modules["check_public"] = cp
spec.loader.exec_module(cp)


def deny(tmp_path, *lines):
    f = tmp_path / "deny.txt"
    f.write_text("# a comment\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return cp.load_denylist(f)


def whats(hits):
    return sorted({h.what for h in hits})


def test_a_denylisted_word_is_found_as_a_whole_word_in_any_case(tmp_path):
    d = deny(tmp_path, "Secret Film", "cs:SF", "re:secretfilm")
    assert cp.check_text("a.md", "notes on the secret FILM cut", d)
    assert cp.check_text("a.md", "job SF_20261204", d), "an underscore ends a word: job names are found"
    assert cp.check_text("a.md", "job SF ready", d)
    assert not cp.check_text("a.md", "the sf ready", d), "cs: is case-sensitive"
    assert not cp.check_text("a.md", "SFX and Secret Filmmaker", d), (
        "a word inside a longer word is not a hit"
    )
    assert cp.check_text("a.md", "copy_r001_SecretFilm.mp4", d), "re: finds names run together"


def test_a_term_ending_in_an_underscore_matches_as_a_prefix(tmp_path):
    d = deny(tmp_path, "cs:XY_")
    assert cp.check_text("a.md", "XY_Budget_v3.xlsx", d)
    assert not cp.check_text("a.md", "AXY_Budget", d)


@pytest.mark.parametrize(
    "line, what",
    [
        ("C:" + "\\Users\\someone\\Desktop\\x.mp4", "a Windows user folder"),
        ("see /" + "Users/someone/Library", "a macOS user folder"),
        ("/" + "home/someone/films", "a Linux home folder"),
        ("D:\\One" + "Drive - Studio\\Projects", "a cloud-drive folder"),
        ("\\\\" + "nas01\\films", "a network share"),
        ("mail me at some.one" + "@" + "studio.com", "an e-mail address"),
        ("mail me at dll" + "@" + "studio.com", "an e-mail address"),
        ("mail me at me" + "@" + "host.dll.studio.org", "an e-mail address"),
        ("mail me at me" + "@" + "mail.dll-studio.com", "an e-mail address"),
        ("-----BEGIN RSA " + "PRIVATE KEY-----", "a private key"),
        ("token gh" + "p_" + "a" * 36, "an access token"),
    ],
)
def test_generic_patterns_find_private_paths_addresses_and_keys(line, what):
    assert whats(cp.check_text("a.md", line, [])) == [what]


@pytest.mark.parametrize(
    "line",
    [
        "C:" + "\\Users\\Public\\Documents",
        "%LOCALAPPDATA%\\Programs\\selamark",
        "~/Library/Application Support/SELA",
        "/" + "Users/<you>/Downloads",
        "/" + "home/runner/work",
        "someone" + "@" + "example.com",
        "https://github.com/owner/repo/releases",
        "external 'OpenProcess" + "@" + "kernel32.dll stdcall';",
    ],
)
def test_ordinary_text_passes(line):
    assert cp.check_text("a.md", line, []) == []


def test_files_that_must_never_be_committed():
    files = [
        ("keys/job.manifest" + ".json", b"{}"),
        ("keys/job.checks" + ".jsonl", b""),
        ("clip.mp" + "4", b"\0\0"),
        ("docs/frame.pn" + "g", b"\0"),
        ("docs/images/mark.png", b"\0"),
        ("selamark_app/assets/icons/app.png", b"\0"),
        ("notes/.env", b"X=1"),
    ]
    hit = {h.where for h in cp.check_files(files, [])}
    assert hit == {
        "keys/job.manifest" + ".json",
        "keys/job.checks" + ".jsonl",
        "clip.mp" + "4",
        "docs/frame.pn" + "g",
        "notes/.env",
    }


def test_licence_files_may_carry_their_authors_addresses():
    text = b"Copyright 2020 The Authors (someone" + b"@" + b"fonts.org)"
    assert cp.check_files([("selamark_app/assets/fonts/Inter-LICENSE.txt", text)], []) == []
    assert cp.check_files([("README.md", text)], [])


def test_this_repository_passes_its_generic_checks():
    """What CI runs: the generic patterns over every tracked file."""
    assert [str(h) for h in cp.check_files(cp.files_in_index(), [])] == []


# Words of a team's own process, not of the product: made-up lines of each kind. The parts are
# joined so this file passes the check.
@pytest.mark.parametrize(
    "line",
    [
        "The br" + "ief (1 Jan 2030): a sample. Come back " + "only at us" + "er test.",
        "- **Page** (a sample, since the us" + "er test of 1 Jan 2030).",
        "When you are done, tell the ag" + 'ent: "a sample".',
        "Co" + "uncil notes: a sample.",
        "a sample rule (Sam" + ", 1 Jan 2030)",
        '"""Case 1 (GP' + "T-5): a sample",
        '"""As Op' + "us set it up: a sample",
        "Case 2 (Gem" + "ini 3): a sample",
    ],
)
def test_internal_wording_is_found_without_a_denylist(line):
    assert cp.check_text("docs/a.md", line, []), line


@pytest.mark.parametrize(
    "line",
    [
        "The results are taken in the suspect's order.",
        "a User-Agent header",
        "a sales agent's screener",
        "## 0.8.0 (4 December 2026)",
    ],
)
def test_ordinary_words_near_the_internal_ones_pass(line):
    assert cp.check_text("docs/a.md", line, []) == []


def test_a_co_author_line_of_a_commit_is_not_internal_wording():
    """Commits end with the co-author line of the tool that wrote them; only its name part is
    checked, and only against the denylist."""
    line = "Co-Authored-By: Claude Op" + "us 5.5 <noreply" + "@anthropic.com>"
    assert cp.check_commit_line("commit x", line, []) == []


def _repo(tmp_path):
    """A scratch repository: a clean commit, one that adds internal wording (and says it in its
    message), and one that removes it again, so the last tree is clean."""
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test" + "@" + "users.noreply.github.com",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    (repo / "README.md").write_text("selamark\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "First")
    base = git("rev-parse", "HEAD")
    (repo / "notes.md").write_text("Co" + "uncil notes: a sample.\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "Add notes for the Secret Film cut")
    added = git("rev-parse", "HEAD")
    (repo / "notes.md").unlink()
    git("add", "-A")
    git("commit", "-q", "-m", "Remove the notes")
    return repo, base, added


def test_commits_checks_the_tree_and_message_of_every_commit_in_a_range(tmp_path, monkeypatch, capsys):
    """A history can carry what its last tree no longer does: --commits checks each commit's own
    tree and message, so text added and removed again within a branch is still found."""
    repo, base, added = _repo(tmp_path)
    monkeypatch.setattr(cp, "ROOT", repo)
    d = tmp_path / "deny.txt"
    d.write_text("Secret Film\n", encoding="utf-8")
    assert cp.main(["--rev", "HEAD", "--denylist", str(d)]) == 0, "the last tree alone is clean"
    capsys.readouterr()
    assert cp.main(["--commits", f"{base}..HEAD", "--denylist", str(d)]) == 1
    out = capsys.readouterr().out
    assert f"commit {added[:9]}: notes.md:1: internal wording" in out
    assert f"commit {added[:9]}:1: denylisted word 'Secret Film'" in out, "its message, as --log says it"
    assert "2 commit(s)" in out


def test_commits_passes_a_clean_range(tmp_path, monkeypatch, capsys):
    repo, base, added = _repo(tmp_path)
    monkeypatch.setattr(cp, "ROOT", repo)
    assert cp.main(["--commits", f"{base}..{base}", "--denylist", str(tmp_path / "none.txt")]) == 0
    assert cp.main(["--commits", f"{added}..HEAD", "--denylist", str(tmp_path / "none.txt")]) == 0


def test_names_match_the_same_way_on_every_system():
    """fnmatch ignores case on Windows and not on Linux, so an exemption held on a PC and failed in
    CI. Exemptions match a name exactly, on every system; what must never be committed matches in
    any case."""
    mail = b"Copyright 2002 Some One <some.one" + b"@" + b"courtesan.com>"
    assert cp.check_files([("docs/my-license.txt", mail)], []), "not a licence file the exemption names"
    assert cp.check_files([("packaging/licenses/ffmpeg-libraries.txt", mail)], []) == [], (
        "the third-party licence texts the app ships"
    )
    assert cp.check_files([("clips/Leak.MP" + "4", b"\0\0")], []), "a video, whatever the case of its name"
