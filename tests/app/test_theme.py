"""Every text in the app reads at 4.5:1 or more against what it is drawn on (WCAG AA), so hints,
counts and timecodes stay legible on a dim screen. Disabled controls are the exception WCAG makes:
they use `disabled`, and only in disabled states."""
import re

import pytest

from selamark_app import theme


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def colour(name: str) -> str:
    return theme.C.get(name, name)


PAIRS = [(fg, bg) for fg, bgs in theme.TEXT_ON.items() for bg in bgs]


@pytest.mark.parametrize("fg, bg", PAIRS, ids=[f"{fg} on {bg}" for fg, bg in PAIRS])
def test_text_reads_at_4_5_to_1(fg, bg):
    assert contrast(colour(fg), colour(bg)) >= 4.5, f"{fg} {colour(fg)} on {bg} {colour(bg)}"


def test_hints_are_no_longer_dimmer_than_the_rule():
    assert contrast(theme.C["faint"], theme.C["panel"]) >= 4.5      # was 2.6:1


def test_every_text_colour_in_the_style_sheet_is_one_that_is_checked():
    """Each `color:` the sheet gives, outside disabled states, is a colour checked above."""
    unchecked = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", theme.QSS.template):
        for value in re.findall(r"(?<![-\w])color:\s*([$#]?\w+)", body):
            name = value.lstrip("$")
            if name == "transparent":
                continue
            if ":disabled" in selector:
                assert name in ("disabled", "#8d7a5c"), (selector.strip(), name)
                continue
            if name not in theme.TEXT_ON:
                unchecked.append((selector.strip(), name))
    assert unchecked == []


def test_placeholders_and_disabled_text_take_their_own_colours(qapp):
    theme.apply(qapp)
    pal = qapp.palette()
    assert pal.color(pal.ColorRole.PlaceholderText).name() == theme.C["dim"]
    assert pal.color(pal.ColorGroup.Disabled, pal.ColorRole.Text).name() == theme.C["disabled"]
