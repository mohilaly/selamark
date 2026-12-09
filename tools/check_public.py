"""Check that nothing private is about to be published: run it before every push.

    python tools/check_public.py                  # the files git tracks (the index), as they are on disk
    python tools/check_public.py --rev main       # the tree of a commit instead
    python tools/check_public.py --log main..HEAD # also the commit messages and authors in a range
    python tools/check_public.py --commits origin/main..HEAD   # each commit's own tree and message

It looks for:
  - the words in a denylist (default internal/public-denylist.txt, never committed: it holds the
    real names; pass --denylist to use another). Without one only the patterns below are checked,
    which is what CI does;
  - absolute paths into a user's home folder, cloud-drive folders and network shares;
  - e-mail addresses (outside the third-party licence files that carry their authors' addresses);
  - the team's own process words: a brief's deadline, a user-test date, notes to an assistant,
    review panels and the models on them, instructions dated in brackets;
  - files that must never be committed: job manifests and checks logs (they hold a job's secret
    key and its people), keys, video and audio, and pictures outside the folders meant for them.

Exit status 0 when nothing is found, 1 with one line per hit, 2 when it could not run.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DENYLIST = ROOT / "internal" / "public-denylist.txt"

# Each pattern is written so that its own source text does not match it (the brackets), so this
# file can be checked like any other.
PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        "a Windows user folder",
        re.compile(r"\b[A-Za-z]:[\\/]+[U]sers[\\/]+(?!(?:Public|Default|<|\{|%|\$))[^\\/\s]+", re.I),
    ),
    ("a macOS user folder", re.compile(r"(?<![\w.:])/[U]sers/(?!(?:Shared|<|\{|\$))[A-Za-z0-9._-]+")),
    ("a Linux home folder", re.compile(r"(?<![\w.])/[h]ome/(?!(?:runner|<|\{|\$))[a-z_][a-z0-9_-]*/")),
    ("a cloud-drive folder", re.compile(r"One[D]rive|Dropbox [(]|Google [D]rive/|Cloud[S]torage/")),
    ("a network share", re.compile(r"(?<![\\\w])\\\\[A-Za-z0-9][A-Za-z0-9.-]*\\[A-Za-z0-9$]")),
    # (not a Windows library named in code, as Inno Setup's 'OpenProcess@kernel32.dll': there is no .dll domain)
    (
        "an e-mail address",
        re.compile(
            r"\b[A-Za-z0-9._%+-]+@(?!example\.)(?![A-Za-z0-9-]+\.dll(?![\w.-]))"
            r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"
        ),
    ),
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "an access token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})\b"),
    ),
    # The team's own process, not the product: briefs and their deadlines, user-test dates, notes to
    # an assistant, review panels and the models on them, instructions dated in brackets.
    (
        "internal wording",
        re.compile(
            r"\b[c]ome back only\b|\b[u]ser test\b|\b[t]ell the [a]gent\b|\b[c]ouncil\b"
            r"|\b[t]he brief \(",
            re.I,
        ),
    ),
    (
        "a reviewing model's name",
        re.compile(r"\b(?:[O]pus|[S]onnet|[G]emini|[G]rok|[C]odex)\b|\b[G]PT[ -][A-Z0-9]"),
    ),
    (
        "a dated instruction",
        re.compile(
            r"\([A-Z][a-z]+, \d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
            r"[a-z]* \d{4}\)"
        ),
    ),
]

# Third-party licence texts name their authors' addresses; that is allowed there only.
EMAIL_OK = ["*LICENSE*.txt", "*/OFL.txt", "THIRD-PARTY-NOTICES.md", "packaging/licenses/*.txt"]
# Commits on GitHub carry GitHub's no-reply addresses and the co-author line of the tool that wrote them.
EMAIL_OK_IN_LOG = [re.compile(r"@users\.noreply\.github\.com$"), re.compile(r"^noreply@anthropic\.com$")]

NEVER = [
    ("a job manifest (it holds a secret key and the names)", ["*.manifest.json"]),
    ("a checks log (it names a job's people)", ["*.checks.jsonl"]),
    ("a key or credential", ["*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", ".env", "*.env"]),
    (
        "video or audio",
        [
            "*.mp4",
            "*.mov",
            "*.m4v",
            "*.mkv",
            "*.avi",
            "*.webm",
            "*.mxf",
            "*.mts",
            "*.y4m",
            "*.wav",
            "*.mp3",
            "*.aac",
            "*.m4a",
            "*.flac",
        ],
    ),
]
PICTURES = [
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.webp",
    "*.tif",
    "*.tiff",
    "*.bmp",
    "*.heic",
    "*.ico",
    "*.icns",
]
PICTURE_FOLDERS = ["docs/images/", "selamark_app/assets/"]


@dataclass(frozen=True)
class Hit:
    where: str
    what: str
    text: str

    def __str__(self) -> str:
        return f"{self.where}: {self.what}: {self.text}"


def load_denylist(path: Path) -> list[tuple[str, re.Pattern]]:
    """One term per line; whole word, any case; "cs:" case-sensitive; "re:" a regular expression."""
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("re:"):
            out.append((line, re.compile(line[3:], re.I)))
            continue
        flags = 0 if line.startswith("cs:") else re.I
        term = line[3:] if line.startswith("cs:") else line
        left = r"(?<![A-Za-z0-9])" if term[0].isalnum() else ""
        right = r"(?![A-Za-z0-9])" if term[-1].isalnum() else ""
        out.append((term, re.compile(left + re.escape(term) + right, flags)))
    return out


def _git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def files_in_index() -> list[tuple[str, bytes | None]]:
    out = []
    for name in _git("ls-files", "-z").decode("utf-8").split("\0"):
        if name:
            p = ROOT / name
            out.append((name, p.read_bytes() if p.is_file() else None))
    return out


def tree_of(rev: str) -> list[tuple[str, str, str]]:
    """(name, kind, object id) of every file in a commit's tree."""
    out = []
    for entry in _git("ls-tree", "-r", "-z", rev).decode("utf-8").split("\0"):
        if entry:
            meta, name = entry.split("\t", 1)
            kind, sha = meta.split()[1:3]
            out.append((name, kind, sha))
    return out


def blobs(shas: list[str]) -> dict[str, bytes]:
    """The contents of many blobs, read by one git process."""
    if not shas:
        return {}
    raw = subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "--batch"],
        input="".join(f"{s}\n" for s in shas).encode(),
        check=True,
        capture_output=True,
    ).stdout
    out, at = {}, 0
    for sha in shas:
        header_end = raw.index(b"\n", at)
        size = int(raw[at:header_end].split()[2])
        out[sha] = raw[header_end + 1 : header_end + 1 + size]
        at = header_end + 1 + size + 1
    return out


def files_in_rev(rev: str) -> list[tuple[str, bytes | None]]:
    entries = tree_of(rev)
    data = blobs([sha for _, kind, sha in entries if kind == "blob"])
    return [(name, data.get(sha) if kind == "blob" else None) for name, kind, sha in entries]


def _matches(name: str, globs: list[str], any_case: bool = False) -> bool:
    """Whether a path or its file name matches one of the globs, the same way on every system
    (fnmatch.fnmatch ignores case on Windows only): exactly, or in any case for any_case."""
    fold = str.lower if any_case else str
    base = name.rsplit("/", 1)[-1]
    return any(
        fnmatch.fnmatchcase(fold(name), fold(g)) or fnmatch.fnmatchcase(fold(base), fold(g)) for g in globs
    )


def check_text(
    where: str,
    text: str,
    deny: list[tuple[str, re.Pattern]],
    email_ok: bool = False,
    email_allowed: list[re.Pattern] = (),
    patterns: list[tuple[str, re.Pattern]] = PATTERNS,
) -> list[Hit]:
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        at = f"{where}:{n}"
        for term, rx in deny:
            m = rx.search(line)
            if m:
                hits.append(Hit(at, f"denylisted word {term!r}", line.strip()[:160]))
        for what, rx in patterns:
            for m in rx.finditer(line):
                if what == "an e-mail address" and (
                    email_ok or any(a.search(m.group()) for a in email_allowed)
                ):
                    continue
                hits.append(Hit(at, what, line.strip()[:160]))
                break
    return hits


def check_files(files: list[tuple[str, bytes | None]], deny: list[tuple[str, re.Pattern]]) -> list[Hit]:
    hits = []
    for name, data in files:
        hits += check_text(f"(file name) {name}", name, deny)
        for what, globs in NEVER:
            if _matches(name, globs, any_case=True):
                hits.append(Hit(name, f"must not be committed: {what}", name))
        if _matches(name, PICTURES, any_case=True) and not any(name.startswith(f) for f in PICTURE_FOLDERS):
            hits.append(Hit(name, "a picture outside " + " and ".join(PICTURE_FOLDERS), name))
        if data is None or b"\0" in data[:8192]:
            continue  # binary: fonts, icons, pictures (looked at by people)
        hits += check_text(name, data.decode("utf-8", "replace"), deny, email_ok=_matches(name, EMAIL_OK))
    return hits


def check_log(range_: str, deny: list[tuple[str, re.Pattern]], *more: str) -> list[Hit]:
    hits = []
    raw = _git("log", "-z", "--format=%H%n%an <%ae>%n%cn <%ce>%n%B", *more, range_).decode("utf-8", "replace")
    for commit in filter(None, raw.split("\0")):
        sha, author, committer, body = (commit.split("\n", 3) + ["", "", ""])[:4]
        for who in (author, committer):
            hits += check_text(f"commit {sha[:9]} (author)", who, deny, email_allowed=EMAIL_OK_IN_LOG)
        for line in body.splitlines():
            hits += check_commit_line(f"commit {sha[:9]}", line, deny)
    return hits


def check_commits(range_: str, deny: list[tuple[str, re.Pattern]]) -> tuple[list[Hit], int]:
    """Each commit in the range, oldest first: its own tree (every file, as that commit has it) and
    its message. Text added by one commit and removed by a later one is still found. A file that
    several commits share is read and checked once."""
    hits: list[Hit] = []
    seen: dict[tuple[str, str], list[Hit]] = {}
    commits = _git("rev-list", "--reverse", range_).decode("ascii").split()
    for sha in commits:
        entries = tree_of(sha)
        new = [(name, kind, oid) for name, kind, oid in entries if (name, oid) not in seen]
        data = blobs([oid for _, kind, oid in new if kind == "blob"])
        for name, kind, oid in new:
            seen[(name, oid)] = check_files([(name, data.get(oid) if kind == "blob" else None)], deny)
        for name, _, oid in entries:
            hits += [Hit(f"commit {sha[:9]}: {h.where}", h.what, h.text) for h in seen[(name, oid)]]
        hits += check_log(sha, deny, "-1")
    return hits, len(commits)


def check_commit_line(where: str, line: str, deny: list[tuple[str, re.Pattern]]) -> list[Hit]:
    """A line of a commit message. The co-author line of the tool that wrote the commit (its address
    allowed above) names a model: only its name part is checked, and only against the denylist."""
    m = re.match(r"\s*Co-Authored-By:\s*.*<([^>]+)>", line, re.I)
    if m and any(a.search(m.group(1)) for a in EMAIL_OK_IN_LOG):
        return check_text(where, line.split("<")[0], deny, patterns=[])
    return check_text(where, line, deny)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rev", help="check this commit's tree instead of the index")
    ap.add_argument("--log", metavar="RANGE", help="also check the commit messages and authors in RANGE")
    ap.add_argument(
        "--commits", metavar="RANGE", help="check every commit in RANGE: its own tree and its message"
    )
    ap.add_argument("--denylist", type=Path, default=DEFAULT_DENYLIST)
    ap.add_argument("--require-denylist", action="store_true", help="fail when the denylist is missing")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # hits may quote Arabic text
    try:
        if a.denylist.is_file():
            deny = load_denylist(a.denylist)
        elif a.require_denylist:
            print(f"check_public: no denylist at {a.denylist}", file=sys.stderr)
            return 2
        else:
            deny = []
            print("check_public: no denylist here, checking the generic patterns only")
        if a.commits:
            hits, count = check_commits(a.commits, deny)
        else:
            hits = check_files(files_in_rev(a.rev) if a.rev else files_in_index(), deny)
        if a.log:
            hits += check_log(a.log, deny)
    except (subprocess.CalledProcessError, OSError, re.error) as e:
        print(f"check_public: could not run: {e}", file=sys.stderr)
        return 2
    for h in hits:
        print(h)
    what = (
        f"{count} commit(s) {a.commits} (each tree and message)"
        if a.commits
        else f"tree of {a.rev}"
        if a.rev
        else "tracked files"
    )
    print(
        f"check_public: {len(hits)} hit(s) in the {what}"
        + (f" and the commits {a.log}" if a.log else "")
        + f" ({len(deny)} denylisted words)"
    )
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
