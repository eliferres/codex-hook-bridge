"""The states a shell may be in where a command runs: its folder, its variables, its arguments."""

from __future__ import annotations

import itertools
import os
from typing import NamedTuple

from .paths import can_enter, resolved
from .shell_files import Files
from .shell_words import CUT, quote

VARIABLES_MAX = 64  # variables followed at once; the one set first is forgotten first
FOLDERS_NOTED_MAX = 32  # folders made or removed; past that, no folder is taken to be there


class Shell(NamedTuple):
    """One state the shell may be in. Texts are marked the way `shell_words` does it."""

    folder: str
    files: Files  # the disk, the same one in every state
    previous: str | None = None
    pushed: tuple[str, ...] = ()  # what pushd has put aside, newest first
    variables: tuple[tuple[str, str | None], ...] = ()  # None for one that is surely not set
    folders: tuple[tuple[str, bool], ...] = ()  # made or removed by the command, newest last
    given: tuple[str, ...] = ("",)  # $0, $1 and so on with a CUT between them, by call, last first

    def value(self, name: str) -> str | None:
        """Return what a variable holds, or None when the command does not show it."""
        if name == "@" or name.isdecimal():
            return self._argument(name)
        if name in ("PWD", "OLDPWD"):
            return quote((self.folder if name == "PWD" else self.previous) or "")
        assigned = dict(self.variables)
        if name in assigned:
            return assigned[name] or ""
        folder = os.environ.get(name) if name in ("HOME", "TMPDIR") else None
        return quote(folder) if folder else None

    def _argument(self, name: str) -> str:
        if name == "@":
            return self.given[0].partition(CUT)[2]
        own = self.given[0].split(CUT, int(name) + 1)
        return own[int(name)] if int(name) < len(own) else ""

    def is_unset(self, name: str) -> bool:
        """Tell whether nothing sets a variable, neither the command nor what started the bridge."""
        for known, value in self.variables:
            if known == name:
                return value is None
        return not (name in os.environ or name in ("PWD", "OLDPWD") or name.isdecimal())

    def assign(self, name: str, value: str | None) -> Shell:
        """Return the state after `name=value` or, with None, after `unset name`."""
        kept = [pair for pair in self.variables if pair[0] != name]
        return self._replace(variables=(*kept[-VARIABLES_MAX + 1 :], (name, value)))

    def move(self, folder: str) -> Shell:
        """Return the state after a cd that worked."""
        return self._replace(folder=folder, previous=self.folder)

    def note(self, folder: str, *, there: bool) -> Shell:
        """Return the state after a folder was made or removed."""
        noted = (*(pair for pair in self.folders if pair[0] != folder), (folder, there))
        return self._replace(folders=noted if len(noted) <= FOLDERS_NOTED_MAX else (("/", False),))

    def has_folder(self, path: str) -> bool:
        """Tell whether a folder is there for certain: on disk now, or made by the command."""
        for noted, there in reversed(self.folders):
            if there and _is_under(noted, path):
                return True
            if not there and (_is_under(path, noted) or _is_under(resolved(path), resolved(noted))):
                return False
        return can_enter(path)


def _is_under(path: str, folder: str) -> bool:
    return f"{path}/".startswith(folder.rstrip("/") + "/")


Shells = tuple[Shell, ...]  # the likeliest state first


class Ways(NamedTuple):
    """The states a command may leave: where it succeeded, and where it failed."""

    done: Shells
    failed: Shells

    @property
    def all(self) -> Shells:
        """Every state it may leave."""
        return self.done if self.failed is self.done else joined(self.done, self.failed)

    def or_none(self, shells: Shells) -> Ways:
        """Add the states the shell was in before, for a command that may not have touched it."""
        return Ways(joined(self.done, shells), joined(self.failed, shells))


def joined(*many: Shells) -> Shells:
    """Return the states of several sets, each once, in the order they come."""
    kept = [shells for shells in many if shells]
    if not kept:
        return ()
    if all(shells is kept[0] for shells in kept) and (len(kept) > 1 or len(kept[0]) == 1):
        return kept[0]
    return tuple(dict.fromkeys(itertools.chain.from_iterable(kept)))
