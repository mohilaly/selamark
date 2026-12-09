"""The visible name card's own controls: where it sits, how big, how strong, and when it shows."""

import subprocess

import numpy as np
import pytest

from sela_mark.card import draw
from sela_mark.detect import detect
from sela_mark.embed import Settings, card_level, embed, preview_card
from sela_mark.video import grab_frame

NAME = "Name One"
SIZE = (1280, 720)


def alpha(s: Settings, name: str = NAME, size: tuple[int, int] = SIZE) -> np.ndarray:
    return np.asarray(preview_card(name, size, s))[..., 3]


def box(a: np.ndarray) -> tuple[int, int, int, int]:
    """The ink's bounding box: x0, y0, x1, y1."""
    ys, xs = np.flatnonzero(a.any(1)), np.flatnonzero(a.any(0))
    return int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1


def test_the_card_as_it_always_was_is_the_default():
    """A name in each side third at mid-height, 41% strong, all the time: the settings 0.8.0 had no
    controls for, now written down."""
    s = Settings()
    assert (s.card_x, s.card_y, s.card_both, s.card_size, s.card_opacity) == (0.176, 0.5125, True, 100, 41)
    assert s.card_show_s == 0 and card_level(123.4, s) == 1.0
    a = alpha(s)
    assert a.max() == 105 and a[:, :427].any() and a[:, 853:].any() and not a[:, 427:853].any()


def test_the_name_goes_where_it_is_put():
    a = alpha(Settings(card_x=0.5, card_y=0.2, card_both=False))
    x0, y0, x1, y1 = box(a)
    assert abs((x0 + x1) / 2 - 640) < 3 and abs((y0 + y1) / 2 - 144) < 12, (x0, y0, x1, y1)
    right = alpha(Settings(card_x=0.824, card_y=0.8, card_both=False))
    x0, y0, x1, y1 = box(right)
    assert x0 > 853 and y0 > 480, "one name, on the right, low: nothing on the left"


def test_a_name_on_both_sides_is_mirrored_and_one_in_the_middle_is_drawn_once():
    a = alpha(Settings(card_x=0.3, card_y=0.4, card_both=True))
    x0, _, x1, _ = box(a)
    assert abs((x0 + x1) / 2 - 640) < 3 and a[:, :640].any() and a[:, 640:].any()
    once, twice = alpha(Settings(card_x=0.5, card_both=False)), alpha(Settings(card_x=0.5, card_both=True))
    assert np.array_equal(once, twice), "two names on one spot would be drawn twice as strong"


def test_the_header_stays_above_the_name_wherever_it_goes():
    plain = Settings(card_x=0.5, card_y=0.6, card_both=False)
    with_header = Settings(header="Screener", card_x=0.5, card_y=0.6, card_both=False)
    assert (
        box(alpha(with_header))[1] < box(alpha(plain))[1]
        and box(alpha(with_header))[3] == box(alpha(plain))[3]
    )


def test_size_scales_every_line():
    def heights(size):
        a = alpha(
            Settings(footer="Do not share", card_x=0.5, card_y=0.4, card_both=False, card_size=size),
            name="Nn",
        )
        name, footer = box(a[:560]), box(a[590:])
        return name[3] - name[1], footer[3] - footer[1]

    small, normal, big = heights(50), heights(100), heights(200)
    assert 0.4 < small[0] / normal[0] < 0.6 and 1.8 < big[0] / normal[0] < 2.2, (small, normal, big)
    assert 0.4 < small[1] / normal[1] < 0.6 and 1.8 < big[1] / normal[1] < 2.2, (small, normal, big)
    plain = Settings(card_x=0.5, card_y=0.6, card_both=False, card_size=200)
    gap = box(alpha(plain))[1] - box(alpha(Settings(**{**plain.__dict__, "header": "Screener"})))[1]
    one = Settings(card_x=0.5, card_y=0.6, card_both=False)
    assert gap > 1.6 * (
        box(alpha(one))[1] - box(alpha(Settings(**{**one.__dict__, "header": "Screener"})))[1]
    )


@pytest.mark.parametrize("opacity, name_alpha", [(10, 26), (41, 105), (70, 178), (100, 255)])
def test_opacity_is_the_names_own_strength(opacity, name_alpha):
    a = alpha(Settings(footer="Do not share", card_opacity=opacity))
    assert a[300:420].max() == name_alpha
    assert a[600:].max() == min(255, round(name_alpha * 150 / 105)), "the footer stays a little stronger"


def test_the_hidden_mark_is_kept_out_from_under_the_card_wherever_it_is():
    """The rectangles the engine leaves unmarked follow the card."""
    s = Settings(
        header="Screener", footer="Do not share", card_x=0.7, card_y=0.25, card_both=False, card_size=150
    )
    im, boxes = draw(NAME, SIZE, s)
    ink = np.asarray(im)[..., 3] > 0
    covered = np.zeros_like(ink)
    for x0, y0, x1, y1 in boxes:
        covered[int(y0 * 720) : int(np.ceil(y1 * 720)), int(x0 * 1280) : int(np.ceil(x1 * 1280))] = True
    assert ink.any() and not (ink & ~covered).any()
    assert covered.mean() < 0.25, "and no more than the card needs"


@pytest.mark.parametrize(
    "bad",
    [
        dict(card_x=-0.1),
        dict(card_x=1.2),
        dict(card_y=1.5),
        dict(card_size=10),
        dict(card_size=900),
        dict(card_opacity=0),
        dict(card_opacity=140),
        dict(card_show_s=5, card_every_s=5),
        dict(card_show_s=5, card_every_s=3),
        dict(card_show_s=2, card_every_s=30, card_fade_s=1.5),
        dict(card_show_s=-1, card_every_s=30),
        dict(card_show_s=5, card_every_s=30, card_fade_s=-1),
    ],
)
def test_a_card_setting_out_of_range_is_refused_by_name(bad):
    with pytest.raises(ValueError, match="card"):
        preview_card(NAME, SIZE, Settings(**bad))
    with pytest.raises(ValueError, match="card"):
        card_level(0.0, Settings(**bad))


def test_a_card_that_comes_and_goes_fades_in_holds_and_fades_out():
    s = Settings(card_show_s=6, card_every_s=30, card_fade_s=1)
    assert [card_level(t, s) for t in (0.0, 0.5, 1.0, 3.0, 5.0, 5.5, 6.0, 20.0)] == [
        0,
        0.5,
        1,
        1,
        1,
        0.5,
        0,
        0,
    ]
    assert card_level(30.5, s) == 0.5 and card_level(63.0, s) == 1, "the same in every stretch"
    cut = Settings(card_show_s=6, card_every_s=30, card_fade_s=0)
    assert [card_level(t, cut) for t in (0.0, 5.99, 6.0)] == [1, 1, 0], "no fade: it cuts in and out"


# ---- on the copies ----


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """12 s of moving, textured picture."""
    path = tmp_path_factory.mktemp("card") / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360:r=24:d=12",
            "-vf",
            "noise=alls=6:allf=t",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def card_fit(copy, clip, t: float, s: Settings, name: str) -> tuple[float, float]:
    """How much of the previewed card the copy shows at `t` (1: all of it, 0: none), and how far the
    picture beside the card is from the source (grey levels)."""
    size = (640, 360)
    src = grab_frame(clip, t, size).astype(np.float32)
    changed = grab_frame(copy, t, size) - src
    card = np.asarray(preview_card(name, size, s)).astype(np.float32)
    a = card[..., 3:] / 255
    want, here = a * (card[..., :3] - src), a[..., 0] > 0.2
    shown = float((changed[here] * want[here]).sum() / (want[here] ** 2).sum())
    return shown, float(np.abs(changed[~(a[..., 0] > 0)]).mean())


@pytest.mark.slow
def test_a_card_that_comes_and_goes_is_on_the_copy_only_when_it_shows(clip, tmp_path):
    """Shown for 3 s of every 6 s, fading over 1 s: the copy carries the previewed card in full at
    1.5 s and 7.5 s, half of it at 0.5 s, none at 4.5 s and 10.5 s; and the hidden mark still names
    whose copy it is."""
    s = Settings(
        header="Screener",
        card_x=0.5,
        card_y=0.3,
        card_both=False,
        card_size=150,
        card_opacity=80,
        card_show_s=3,
        card_every_s=6,
        card_fade_s=1,
        parallel=2,
    )
    names = ["Name One", "Name Two", "Name Three"]
    man = embed(clip, tmp_path / "out", names, "timed", s, tmp_path / "keys", key=bytes(range(32)))
    copy = next((tmp_path / "out").glob("timed_r002_*.mp4"))
    shown = {t: card_fit(copy, clip, t, s, "Name Two") for t in (0.5, 1.5, 4.5, 7.5, 10.5)}
    for t in (1.5, 7.5):
        assert 0.8 < shown[t][0] < 1.2, shown
    assert 0.3 < shown[0.5][0] < 0.7, shown
    for t in (4.5, 10.5):
        assert abs(shown[t][0]) < 0.1, shown
    assert all(beside < 4 for _, beside in shown.values()), shown
    other = card_fit(copy, clip, 1.5, s, "Name Three")[0]
    assert other < 0.6, f"its own card, not another recipient's ({other:.2f})"
    res = detect(man, copy, log=lambda *_: None)
    assert res.verdict == "exact copy" and res.accused == ["Name Two"]
    leak = tmp_path / "leak.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(copy),
            "-vf",
            "scale=480:-2",
            "-b:v",
            "500k",
            "-an",
            str(leak),
        ],
        check=True,
    )
    res = detect(man, leak, log=lambda *_: None)
    assert res.verdict == "match" and res.accused == ["Name Two"], (res.verdict, res.accused)


@pytest.mark.slow
def test_a_card_that_is_always_on_and_one_that_comes_and_goes_look_the_same_when_shown(clip, tmp_path):
    """Two ways lay the card on a copy (ffmpeg for one that is always on, the engine itself for one
    that comes and goes): what a viewer sees at full strength is the same card."""
    look = dict(footer="Do not share", card_x=0.3, card_y=0.6, card_size=120, card_opacity=60, parallel=1)
    always, timed = Settings(**look), Settings(**look, card_show_s=4, card_every_s=6, card_fade_s=0.5)
    key = bytes(range(32))
    embed(clip, tmp_path / "a", ["Name One"], "always", always, tmp_path / "ka", key=key)
    embed(clip, tmp_path / "t", ["Name One"], "timed", timed, tmp_path / "kt", key=key)
    a, t = next((tmp_path / "a").glob("*.mp4")), next((tmp_path / "t").glob("*.mp4"))
    for at in (2.0, 8.0):
        one, two = (
            grab_frame(a, at, (640, 360)).astype(np.float32),
            grab_frame(t, at, (640, 360)).astype(np.float32),
        )
        ink = np.asarray(preview_card("Name One", (640, 360), always))[..., 3] > 0
        on_card, beside = np.abs(one - two)[ink].mean(), np.abs(one - two)[~ink].mean()
        # Two encodes of a noisy picture differ by a few grey levels everywhere: the card adds no more.
        assert on_card < beside + 1.5 and beside < 5, (
            f"{at} s: {on_card:.1f} on the card, {beside:.1f} beside it"
        )


# ---- from the command line ----


def test_the_command_line_sets_the_card(monkeypatch, tmp_path, capsys):
    from sela_mark import cli

    got = []
    monkeypatch.setattr(
        cli, "embed", lambda source, out, names, job, s, keys, **kw: got.append(s) or tmp_path / "m"
    )
    base = [
        "embed",
        "film.mp4",
        "--names",
        "Name One",
        "--job",
        "j",
        "--out",
        str(tmp_path / "o"),
        "--keys",
        str(tmp_path / "k"),
    ]
    assert cli.main(base) == 0 and got[-1] == Settings(), "said nothing: the card as it comes"
    assert (
        cli.main(
            base
            + [
                "--card-position",
                "50",
                "20",
                "--card-one-side",
                "--card-size",
                "150",
                "--card-opacity",
                "80",
                "--card-show",
                "5",
                "30",
                "--card-fade",
                "1",
            ]
        )
        == 0
    )
    s = got[-1]
    assert (s.card_x, s.card_y, s.card_both, s.card_size, s.card_opacity) == (0.5, 0.2, False, 150, 80)
    assert (s.card_show_s, s.card_every_s, s.card_fade_s) == (5, 30, 1)
    with pytest.raises(SystemExit):
        cli.main(base + ["--card-show", "30", "5"])
    assert "card_every_s must be longer" in capsys.readouterr().err and len(got) == 2, (
        "refused before any work"
    )


# ---- found in review ----


def test_a_card_set_past_the_top_or_bottom_stays_on_the_picture_and_leaves_room_for_the_mark():
    """At 5% down and twice the size the header sat wholly above the picture, and its rectangle,
    ending above the top edge, kept the hidden mark out of nearly every row below it."""
    from sela_mark import pattern as pt

    for y in (0.05, 0.95):
        s = Settings(header="Screener", card_x=0.5, card_y=y, card_both=False, card_size=200)
        im, boxes = draw(NAME, SIZE, s)
        a = np.asarray(im)[..., 3]
        assert not a[0].any() and not a[-1].any(), f"{y}: no line is cut by the picture's edge"
        with_header, without = (
            box(a),
            box(alpha(Settings(card_x=0.5, card_y=y, card_both=False, card_size=200))),
        )
        assert with_header[3] - with_header[1] > without[3] - without[1], "the header is drawn too"
        assert all(0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 for x0, y0, x1, y1 in boxes), boxes
        keep = pt.keep_mask(*pt.grid_size(*SIZE), boxes)
        assert (keep > 0.5).mean() > 0.6, f"{y}: the mark keeps most of the picture"


def test_two_names_brought_to_the_middle_are_one():
    """With a second name opposite, anywhere within a twentieth of the middle left the two no room:
    even a short name was refused. There they are one name, in the middle."""
    middle = alpha(Settings(card_x=0.5, card_both=False))
    for x in (0.46, 0.49, 0.51, 0.54):
        assert np.array_equal(alpha(Settings(card_x=x, card_both=True)), middle), x
    for x in (0.44, 0.45, 0.55, 0.56):  # the same distance either side of the middle
        apart = alpha(Settings(card_x=x, card_both=True))
        assert apart[:, :640].any() and apart[:, 640:].any() and not np.array_equal(apart, middle), x
    assert np.array_equal(
        alpha(Settings(card_x=0.45, card_both=True)), alpha(Settings(card_x=0.55, card_both=True))
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(card_show_s=3, card_every_s=float("nan")),
        dict(card_show_s=float("inf"), card_every_s=9),
        dict(card_show_s=3, card_every_s=9, card_fade_s=float("nan")),
        dict(card_x=float("nan")),
        dict(card_size=10**400),
        dict(card_opacity="80"),
        dict(card_show_s=3, card_every_s=10**400),
    ],
)
def test_a_card_setting_that_is_no_number_is_refused(bad):
    with pytest.raises(ValueError, match="card"):
        card_level(0.0, Settings(**bad))
