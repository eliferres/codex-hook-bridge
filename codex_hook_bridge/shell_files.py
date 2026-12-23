"""What a command finds on the disk: the files a wildcard matches, the text of a copied one.

One command shares one `Files`, which also counts the work that reading the command takes.
"""

from __future__ import annotations

import contextlib
import fnmatch
import os
import re

from .calls import Untranslatable
from .shell_words import glob_pattern, is_glob, plain

STEPS_MIN = 50_000  # steps any command may take, and a long one gets more: one to read
STEP_CHARS = 4  # this many characters, and two to follow what they say
STEP_LOOKS = 10  # one step compares this many files with a wildcard
WILDCARD_LOOKS = 50  # and reading the wildcard takes as long as this many
SOURCE_MAX = 200_000  # characters of a copied file that are shown as what the copy writes


class Files:
    """The files one command can name. Each folder and each file on disk is looked at once."""

    def __init__(self, command: str = "") -> None:
        self._steps_left = STEPS_MIN + 3 * len(command) // STEP_CHARS
        self._matches: dict[str, list[str]] = {}
        self._names: dict[str, list[str]] = {}
        self._texts: dict[str, str | None] = {}

    def spend(self, steps: int) -> None:
        """Count some of the work a command takes, and refuse one that takes too much."""
        self._steps_left -= steps
        if self._steps_left < 0:
            raise Untranslatable(
                "the loops, functions, wildcards and lists of this command come to more work than "
                "the bridge does for one call; split it into smaller commands"
            )

    def matching(self, path: str) -> list[str]:
        """Return the files that an absolute path with live wildcards matches, in order."""
        if path not in self._matches:
            found = ["/"]
            *parts, last = path.split("/")[1:]
            for part in parts:
                look = self._folders_in if part == "**" else self._matching_in
                found = [each for folder in found for each in look(folder, part)]
            matches = (each for folder in found for each in self._matching_in(folder, last))
            self._matches[path] = sorted(matches)
        return self._matches[path]

    def _folders_in(self, folder: str, _: str) -> list[str]:
        """Return a folder and all those inside it, which is what zsh takes `**/` for."""
        found = [folder]
        for each in found:  # which grows on the way
            inside = self._matching_in(each, "*")
            found += [path for path in inside if os.path.isdir(path) and not os.path.islink(path)]
        return found

    def _matching_in(self, folder: str, part: str) -> list[str]:
        """Return the files in a folder that one part of a path names."""
        if not is_glob(part):
            path = os.path.join(folder, plain(part))
            return [path] if os.path.lexists(path) else []
        if folder not in self._names:
            self._names[folder] = _names_in(folder)
        names = self._names[folder]
        self.spend((WILDCARD_LOOKS + len(part) + len(names)) // STEP_LOOKS)
        found: list[str] = []
        with contextlib.suppress(re.error):  # Python 3.9 takes no [z-a], which matches nothing
            matches = re.compile(fnmatch.translate(glob_pattern(part))).match
            found = [name for name in names if name[0] != "." or part[0] == "."]
            found = [os.path.join(folder, name) for name in found if matches(name)]
        return found

    def text_of(self, path: str) -> str | None:
        """Return the text of a file, or None for one that is large, gone or no file."""
        if path not in self._texts:
            self._texts[path] = None
            with contextlib.suppress(OSError):
                if os.path.isfile(path) and os.path.getsize(path) <= SOURCE_MAX:
                    with open(path, encoding="utf-8", errors="replace") as file:
                        self._texts[path] = file.read()
        return self._texts[path]


def _names_in(folder: str) -> list[str]:
    try:
        return sorted(os.listdir(folder))
    except OSError:
        return []
