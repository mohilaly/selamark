"""Every text in the app reads at 4.5:1 or more against what it is drawn on (WCAG AA), so hints,
counts and timecodes stay legible on a dim screen. Disabled controls are the exception WCAG makes:
they use `disabled`, and only in disabled states."""

import re

import pytest

from selamark_app import theme


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    """Worked out here, apart from the theme's own sum, so one checks the other."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def colour(name: str) -> str:
    return theme.C.get(name, name)


PAIRS = [(fg, bg) for fg, bgs in theme.TEXT_ON.items() for bg in bgs]


@pytest.mark.parametrize("fg, bg", PAIRS, ids=[f"{fg} on {bg}" for fg, bg in PAIRS])
def test_text_reads_at_4_5_to_1(fg, bg):
    assert contrast(colour(fg), colour(bg)) >= 4.5, f"{fg} {colour(fg)} on {bg} {colour(bg)}"


def test_hints_are_no_longer_dimmer_than_the_rule():
    assert contrast(theme.C["faint"], theme.C["panel"]) >= 4.5  # was 2.6:1


def test_every_text_colour_in_the_style_sheet_is_one_that_is_checked():
    """Each `color:` the sheet gives, outside disabled states, is a colour checked above."""
    unchecked = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", theme.QSS.template):
        for value in re.findall(r"(?<![-\w])color:\s*([$#]?\w+)", body):
            name = value.lstrip("$")
            if name == "transparent":
                continue
            if ":disabled" in selector:
                assert name in ("disabled", "accent_off_text"), (selector.strip(), name)
                continue
            if name not in theme.TEXT_ON:
                unchecked.append((selector.strip(), name))
    assert unchecked == []


def test_placeholders_and_disabled_text_take_their_own_colours(qapp):
    theme.apply(qapp)
    pal = qapp.palette()
    assert pal.color(pal.ColorRole.PlaceholderText).name() == theme.C["dim"]
    assert pal.color(pal.ColorGroup.Disabled, pal.ColorRole.Text).name() == theme.C["disabled"]


# ---------- a main colour and an accent of one's own (Preferences > Appearance) ----------


@pytest.fixture
def own_colours():
    """Put the palette back as it came, whatever a test made of it."""
    yield
    theme.set_colours()
    assert theme.C == theme.DEFAULTS


def unreadable(c: dict) -> list:
    return [
        (fg, bg, round(contrast(c.get(fg, fg), c.get(bg, bg)), 2))
        for fg, bg in PAIRS
        if contrast(c.get(fg, fg), c.get(bg, bg)) < 4.5
    ]


def test_with_no_colour_chosen_the_palette_is_the_one_it_always_was():
    assert theme.palette() == theme.DEFAULTS == theme.palette(theme.MAINS[0][1], theme.ACCENTS[0][1])
    assert theme.palette("nonsense", "#12") == theme.DEFAULTS, "what is no colour changes nothing"


COMBOS = [(m, a) for _, m in theme.MAINS for _, a in theme.ACCENTS]
ODD = [
    ("#ffffff", "#000000"),
    ("#000000", "#ffffff"),
    ("#ff0000", "#0000ff"),
    ("#00ff00", "#101010"),
    ("#808080", "#808080"),
    ("#fffacd", "#3b0a0a"),
]


@pytest.mark.parametrize("main, accent", COMBOS + ODD, ids=[f"{m} {a}" for m, a in COMBOS + ODD])
def test_every_palette_that_can_be_chosen_reads_at_4_5_to_1(main, accent):
    """Each colour Preferences offers, each pair of them, and the worst a person could pick."""
    c = theme.palette(main, accent)
    assert unreadable(c) == []
    assert luminance(c["panel"]) < 0.05, "still a dark app"
    assert set(c) == set(theme.DEFAULTS)


def test_a_main_colour_tints_the_panels_and_an_accent_the_buttons():
    c = theme.palette("#131a2c", "#4a9eff")
    assert c["panel"] == "#131a2c" and c["accent"] == "#4a9eff", (
        "a colour that already reads is used as it is"
    )
    assert (
        c["window"] != theme.DEFAULTS["window"]
        and c["alt"] != theme.DEFAULTS["alt"]
        and c["select"] != theme.DEFAULTS["select"]
    )
    assert (c["red"], c["green"]) == (theme.DEFAULTS["red"], theme.DEFAULTS["green"]), (
        "what a colour means stays"
    )
    only_main = theme.palette("#131a2c")
    assert (only_main["accent"], only_main["accent_hi"], only_main["accent_lo"]) == tuple(
        theme.DEFAULTS[k] for k in ("accent", "accent_hi", "accent_lo")
    )
    assert theme.palette("", "#101080")["accent"] != "#101080", "an accent too dark to read is lightened"


def test_the_colours_chosen_are_the_ones_the_app_wears(qapp, own_colours):
    theme.set_colours("#131a2c", "#4a9eff")
    assert theme.C["accent"] == "#4a9eff" and theme.TONE["warning"] == "#4a9eff"
    sheet = theme.stylesheet()
    assert "#4a9eff" in sheet and theme.DEFAULTS["accent"] not in sheet
    assert "#131a2c" in sheet and theme.DEFAULTS["panel"] not in sheet, "no surface keeps the old grey"


def test_the_colours_are_kept_with_the_preferences_and_read_when_the_app_opens(make_store):
    from dataclasses import replace

    from selamark_app.app import stored_colours
    from selamark_app.model import Preferences

    store = make_store()
    base = store.prefs()
    assert (base.main_colour, base.accent_colour) == ("", "") and stored_colours(store.settings) == ("", "")
    store.save_prefs(replace(base, main_colour="#131a2c", accent_colour="#4a9eff"))
    assert (store.prefs().main_colour, store.prefs().accent_colour) == ("#131a2c", "#4a9eff")
    assert stored_colours(store.settings) == ("#131a2c", "#4a9eff")
    odd = {**base.to_raw(), "main_colour": "blue", "accent_colour": "#12345"}
    got = Preferences.from_raw(odd, base)
    assert (got.main_colour, got.accent_colour) == ("", ""), "a stored value that is no colour is the default"


def test_preferences_offer_the_colours_and_show_what_they_make(window, make_store, monkeypatch):
    from selamark_app.prefs import PrefsDialog

    w = window(make_store())
    dlg = PrefsDialog(w.prefs, [w.prefs.encoder], w)
    assert [dlg.nav.item(i).text() for i in range(dlg.nav.count())].count("Appearance") == 1
    assert (dlg.main_colour.value(), dlg.accent_colour.value()) == (
        "",
        "",
    ) and dlg.look.colours == theme.DEFAULTS
    dlg.accent_colour.buttons[1].click()
    dlg.main_colour.buttons[3].click()
    main, accent = theme.MAINS[3][1], theme.ACCENTS[1][1]
    assert (dlg.prefs().main_colour, dlg.prefs().accent_colour) == (main, accent)
    assert dlg.look.colours == theme.palette(main, accent), "the preview is drawn in what was picked"
    monkeypatch.setattr(dlg.accent_colour, "ask", lambda start: "#ff8800")
    dlg.accent_colour.own_btn.click()
    assert dlg.prefs().accent_colour == "#ff8800" and dlg.look.colours["accent"] == "#ff8800"
    monkeypatch.setattr(dlg.accent_colour, "ask", lambda start: None)
    dlg.accent_colour.buttons[2].click()
    dlg.accent_colour.own_btn.click()
    assert dlg.prefs().accent_colour == theme.ACCENTS[2][1], "asked for one's own and chose none: as it was"
    dlg.accent_colour.buttons[0].click()
    assert dlg.prefs().accent_colour == "", "the first is the one Underprint comes with"
    again = PrefsDialog(dlg.prefs(), [w.prefs.encoder], w)
    assert again.main_colour.value() == main and again.prefs() == dlg.prefs()
    assert theme.C == theme.DEFAULTS, "nothing changes until the app opens again"
    for d in (dlg, again):
        d.deleteLater()


def test_preferences_name_the_quality_and_how_many_at_once(window, make_store):
    from selamark_app.prefs import PrefsDialog
    from selamark_app.widgets import QualityBox

    w = window(make_store())
    dlg = PrefsDialog(w.prefs, [w.prefs.encoder], w)
    assert isinstance(dlg.crf, QualityBox) and dlg.crf.name.text() == "High"
    assert "same as the source" in dlg.quality_note.text() and dlg.parallel.text() == "8 copies"
    dlg.crf.setValue(23)
    assert dlg.prefs().crf == 23 and "Small" in dlg.crf.name.text()
    dlg.deleteLater()
