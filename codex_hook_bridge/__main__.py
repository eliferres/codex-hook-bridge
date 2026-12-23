"""Entry point for `python3 -m codex_hook_bridge`."""

import os
import sys

from . import main


def leave_the_project_off_the_path() -> None:
    """Stop Python from importing the project's own files.

    `python3 -m` looks for modules in the current folder first, and Codex starts hooks in the
    project. A json.py there would run in place of the standard library's.
    """
    try:
        here = os.getcwd()
    except OSError:  # the folder has been deleted, so nothing can be imported from it
        return
    if sys.path[0] == here:
        del sys.path[0]


if __name__ == "__main__":
    leave_the_project_off_the_path()
    sys.exit(main())
