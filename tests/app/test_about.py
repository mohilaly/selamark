"""About names the version the app runs (sela_mark.__version__, the one version)."""
import sela_mark


def test_about_shows_the_version(window):
    w = window()
    sheet = w._about()
    assert sheet.title.text() == f"selamark {sela_mark.__version__}"
    sheet.dismiss()
