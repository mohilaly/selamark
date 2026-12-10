"""The visible card, over generated settings, names and picture sizes: where it goes, how big, with or
without a header, a footer and a name opposite, on landscape and portrait pictures, with names short and
long in Latin and Arabic. The card is drawn for real (Qt offscreen, a few milliseconds a card); no film is
made.

The example tests are in tests/test_card.py."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import event, example, given, settings
from hypothesis import strategies as st

from sela_mark.card import draw
from sela_mark.embed import Settings, check_card
from sela_mark.errors import TextDoesNotFit

ARABIC = "اسمواحد"
NAMES = st.one_of(
    st.sampled_from(
        ["Name One", "N", "Name One Two Three Four Five", "اسم واحد", "اسم واحد اثنان ثلاثة أربعة", "A" * 120]
    ),
    st.text(alphabet="abcdefgh ABCDEF0123" + ARABIC, min_size=1, max_size=60).filter(str.strip),
)
SIZES = st.sampled_from(
    [(1920, 1080), (1280, 720), (640, 360), (426, 240), (360, 640), (720, 1280), (256, 144)]
)
# Places as the app sets them (to a tenth of a percent), with the edges and the middle's either side.
PLACE = st.one_of(
    st.integers(0, 1000).map(lambda k: k / 1000),
    st.sampled_from([0.0, 0.05, 0.45, 0.449, 0.55, 0.551, 0.95, 1.0]),
)


@st.composite
def cards(draw_) -> Settings:
    return Settings(
        card_x=draw_(PLACE),
        card_y=draw_(PLACE),
        card_both=draw_(st.booleans()),
        card_size=draw_(st.integers(25, 400)),
        card_opacity=draw_(st.integers(5, 100)),
        header=draw_(st.sampled_from([None, "Screener", "نسخة مراجعة خاصة"])),
        footer=draw_(st.sampled_from([None, "Copy for {name}", "{x} {2026} {name}"])),
    )


def ink(name: str, size: tuple[int, int], s: Settings) -> tuple[np.ndarray, list[list[float]]] | None:
    try:
        im, boxes = draw(name, size, s)
    except TextDoesNotFit:
        return None
    return np.asarray(im)[..., 3], boxes


@settings(max_examples=120, deadline=None)
@given(NAMES, SIZES, cards())
def test_a_card_stays_on_the_picture_and_its_keep_out_covers_it(name, size, s):
    """For any card settings, name and picture: either the card is refused (TextDoesNotFit), or every
    line is drawn inside the picture (no ink in its edge rows or columns), two names on either side of
    the middle never meet, and each rectangle given to keep the hidden mark out lies on the picture and
    together they cover every inked pixel. Harm: a name set near an edge left the picture and its keep-out starved the hidden mark; a
    long name ran off the picture or into the other."""
    got = ink(name, size, s)
    event("refused" if got is None else "drawn")
    if got is None:
        return
    a, boxes = got
    w, h = size
    assert not a[:, 0].any() and not a[:, -1].any(), "no line is cut by the left or right edge"
    if s.footer is None:  # a footer: see the next test
        assert not a[0].any() and not a[-1].any(), "no line is cut by the top or bottom edge"
    assert all(0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 for x0, y0, x1, y1 in boxes), boxes
    covered = np.zeros_like(a, bool)
    for x0, y0, x1, y1 in boxes:
        covered[math.floor(y0 * h) : math.ceil(y1 * h), math.floor(x0 * w) : math.ceil(x1 * w)] = True
    assert not (a.astype(bool) & ~covered).any(), "ink outside every keep-out rectangle"
    if s.card_both and s.footer is None and round(abs(s.card_x - 0.5), 6) >= 0.05:
        assert not a[:, w // 2].any(), "the two names meet in the middle"


@pytest.mark.xfail(
    strict=True,
    reason="live weakness: at a large card size the footer, set at 90% of the height and not moved in as the "
    "name and header are, is cut by the bottom edge (an Arabic letter's tail at 353%)",
)
@settings(max_examples=120, deadline=None)
@given(NAMES, SIZES, cards())
@example(
    "\u062d",
    (1920, 1080),
    Settings(
        footer="Copy for {name}", card_size=353, card_x=0.05, card_y=0.0, card_both=False, card_opacity=5
    ),
)
def test_a_footer_stays_on_the_picture(name, size, s):
    """For any card settings, name and picture, the footer too is refused or drawn inside the picture.
    Harm: every copy shows a footer cut off at the bottom."""
    got = ink(name, size, s)
    if got is not None:
        assert not got[0][0].any() and not got[0][-1].any(), "no line is cut by the top or bottom edge"


@settings(max_examples=80, deadline=None)
@given(NAMES, SIZES, cards())
def test_a_card_and_its_mirror_image_make_the_same_decisions(name, size, s):
    """With a name on both sides, a card set at x and one set at 1 - x are the same card: one name in
    the middle for both, or the same two names for both, pixel for pixel. Harm: at 45% the two names
    became one and at 55% they did not, so mirrored settings drew different cards."""
    s.card_both = True
    mirror = Settings(**{**s.__dict__, "card_x": round(1 - s.card_x, 6)})
    a, b = ink(name, size, s), ink(name, size, mirror)
    assert (a is None) == (b is None)
    if a is not None:
        assert np.array_equal(a[0], b[0])


@settings(max_examples=60, deadline=None)
@given(NAMES, SIZES, cards(), st.integers(451, 549))
def test_two_names_brought_to_the_middle_are_one(name, size, s, k):
    """With a name on both sides, any place nearer the middle than 5% draws exactly the single card in
    the middle, and is refused only when that card is. Harm: there even a short name was refused, as the
    two names had no room side by side."""
    s.card_x, s.card_both = k / 1000, True
    middle = Settings(**{**s.__dict__, "card_x": 0.5, "card_both": False})
    a, b = ink(name, size, s), ink(name, size, middle)
    assert (a is None) == (b is None)
    if a is not None:
        assert np.array_equal(a[0], b[0])


CARD_FIELDS = ["card_x", "card_y", "card_size", "card_opacity", "card_show_s", "card_every_s", "card_fade_s"]
ANY = st.one_of(
    st.floats(allow_nan=True, allow_infinity=True),
    st.floats(-1, 500),
    st.integers(-10, 500),
    st.sampled_from([10**400, -(10**400), "80", None, True, False, 0.5]),
)


def card_fine(v: dict) -> bool:
    """The card's settings as the app and the command line allow them, worked out here."""
    try:
        if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in v.values()):
            return False
    except OverflowError:
        return False
    if not (0 <= v["card_x"] <= 1 and 0 <= v["card_y"] <= 1 and 25 <= v["card_size"] <= 400):
        return False
    if not 5 <= v["card_opacity"] <= 100 or v["card_show_s"] < 0 or v["card_fade_s"] < 0:
        return False
    show = v["card_show_s"]
    return show == 0 or (v["card_every_s"] > show and 2 * v["card_fade_s"] <= show)


@settings(max_examples=400, deadline=None)
@given(st.fixed_dictionaries({}, optional={k: ANY for k in CARD_FIELDS}))
def test_a_card_setting_is_taken_only_as_a_finite_number_in_its_range(over):
    """For any values of the card's seven settings, the check passes only if each is a number that is
    finite as a float and in its range (and a card that comes and goes fades within its showing);
    otherwise it says which, as a ValueError, never OverflowError or another error. Harm: NaN passed
    every range check, and 10**400 stopped a render with OverflowError."""
    s = Settings(**over)
    if card_fine({k: getattr(s, k) for k in CARD_FIELDS}):
        check_card(s)
    else:
        with pytest.raises(ValueError, match="card"):
            check_card(s)


@settings(max_examples=60, deadline=None)
@given(st.text(alphabet="{}name x2026 ", max_size=30), NAMES)
def test_a_footer_with_any_braces_draws_with_only_its_name_filled_in(footer, name):
    """Any footer draws (or is refused as too long, as any line is) exactly as the same footer typed with
    the name where {name} is: only {name} is filled in, and any other brace is drawn as typed. Harm: a footer "{x}" or "{2026}"
    raised KeyError, so no card was drawn and the render failed."""
    s = Settings(footer=footer, card_both=False, card_x=0.5)
    typed = Settings(footer=footer.replace("{name}", f"\u2068{name}\u2069"), card_both=False, card_x=0.5)
    a, b = ink(name, (1280, 720), s), ink(name, (1280, 720), typed)
    assert (a is None) == (b is None)
    if a is not None:
        assert np.array_equal(a[0], b[0])
