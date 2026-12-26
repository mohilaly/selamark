"""About names the version the app runs (sela_mark.__version__, the one version)."""

import sela_mark


def test_about_shows_the_version(window):
    w = window()
    sheet = w._about()
    assert sheet.title.text() == f"Underprint {sela_mark.__version__}"
    sheet.dismiss()


def test_the_window_says_which_version_it_is(window, qapp):
    """The title bar said "selamark" and no version: which build was open could only be found
    under Help > About."""
    from PySide6.QtWidgets import QLabel

    from selamark_app.model import app_title

    w = window()
    assert app_title() == f"Underprint {sela_mark.__version__}" and w.windowTitle() == app_title()
    assert w.findChild(QLabel, "Wordmark").text() == app_title(), "and in the window itself, bottom left"


def test_no_old_name_is_shown():
    """Every string the app can show: none says "selamark" or "SELAMARK", the names before
    Underprint. What is not shown keeps it: the settings' and data folder's name, thread and temp-folder names, the repository, the
    fixed test key, an identifier, a release file's name ("selamark-{version}-win64-setup.exe", whose
    f-string holds "selamark-" by itself)."""
    import ast
    import re
    from pathlib import Path

    kept = re.compile(
        r"selamark_app|selamark-(?:encoders|pairs?|engine|film|grab|play|thumbs|update-check|logs|icons|"
        r"selftest|update-download|reference)(?![\w-])|^selamark-$|^selamark-\\d\+\\\.|mohilaly/selamark|example\.com/selamark|selamark fixed test key|"
        r"sa\.sela\.selamark|SELA\.selamark"
    )
    # "selamark" by itself is a name given to the system: the settings' name, a User-Agent.
    alone = {("app.py", 2), ("store.py", 1), ("selftest.py", 1), ("update.py", 1)}
    in_text = (
        r"(?<![\w/\\.])selamark(?![\w/\\]|\.(?:app|exe|py))"  # not part of a path, a file or an identifier
    )
    lower, capitals, bare = [], [], {}
    for path in sorted((Path(__file__).parents[2] / "selamark_app").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))
            and n.body
            and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant)
        }
        for n in ast.walk(tree):
            # In capitals: the variables' names, the old folders' name, the old app's name on a Mac.
            if (
                isinstance(n, ast.Constant)
                and isinstance(n.value, str)
                and re.search(r"SELAMARK(?!_)", n.value)
                and not (path.name == "model.py" and n.value == "SELAMARK")
                and "(?:Underprint|SELAMARK)" not in n.value
            ):
                capitals.append((path.name, n.lineno, n.value[:60]))
            if (
                not (isinstance(n, ast.Constant) and isinstance(n.value, str))
                or id(n) in docs
                or "selamark" not in n.value
            ):
                continue
            if n.value == "selamark":
                bare[path.name] = bare.get(path.name, 0) + 1
            elif re.search(in_text, kept.sub("", n.value)):
                lower.append((path.name, n.lineno, n.value[:60]))
    assert not lower and not capitals, f"an old name where a person reads it: {lower + capitals}"
    for shown in ("Open selamark-new", "selamark-powered", "Quit selamark?", "with selamark."):
        assert re.search(in_text, kept.sub("", shown)), f"the test would let {shown!r} through"
    for system in ("selamark-engine", "selamark_app/assets", "C:/Programs/selamark/x", "selamark.exe"):
        assert not re.search(in_text, kept.sub("", system)), system
    assert set(bare.items()) == alone, (
        f'a bare "selamark" is a name given to the system; a new one needs a look: {bare}'
    )
