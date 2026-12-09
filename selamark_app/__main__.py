"""`python -m selamark_app`, and the frozen app's entry (packaging/launcher.py)."""

import multiprocessing
import sys


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        from pathlib import Path

        from selamark_app.selftest import run as selftest

        return selftest(Path(sys.argv[2]))
    from selamark_app.app import run

    return run()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
