"""What the documents say about phone recordings of a screen is what was measured, the same in each.
Since 0.14: one real recording traced, every other test simulated; simulated recordings of an
87-minute feature were named from 20 seconds up with the fine pattern, and one of 10 seconds named
nobody; a simulated recording of the short 3:44 bench excerpt was named (a match). The changelog's
0.8.0 part keeps what was measured then: clips of the feature gave "no mark found", nobody named."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
DOCS = ["README.md", "docs/QUICKSTART.md", "CHANGELOG.md"]


def phone_text(doc: str) -> str:
    """Every sentence about phone recordings of a screen in a document's 0.8.0 part."""
    text = (ROOT / doc).read_text(encoding="utf-8")
    if doc == "CHANGELOG.md":
        text = text[text.index("## 0.8.0") : text.index("## 0.7.0")]
    text = text.replace("\n", " ")
    return " ".join(
        s
        for s in re.split(r"(?<=[.!?])\s+", text)
        if re.search(r"phone recording", s, re.I) and "portrait phone clips" not in s
    )


@pytest.mark.parametrize("doc", DOCS)
def test_phone_recordings_are_described_as_measured(doc):
    said = phone_text(doc).lower()
    assert "simulated" in said, doc
    assert "nobody named" in said and "87-minute" in said, f"{doc}: the feature's result"
    if doc == "CHANGELOG.md":
        assert "no mark found" in said, f"{doc}: what 0.8.0 measured"
    else:
        assert "10 seconds" in said and "20 seconds" in said, (
            f"{doc}: how short a recording was named, and was not"
        )
        assert "one real" in said, f"{doc}: one real recording, the rest simulated"
    assert "3:44" in said and "match" in said, f"{doc}: the bench excerpt's result"
    for stronger in (
        "are not caught",
        "is not traced",
        "not caught.",
        "never traced",
        "are always traced",
        "is always traced",
        "proven in the field for",
    ):
        assert stronger not in said, f"{doc}: {stronger!r} claims more than was measured"
