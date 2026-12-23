"""The commands that change what comes after them: cd and its kin, assignments, mkdir and rm."""

from __future__ import annotations

import itertools
import os
import re
from collections.abc import Callable, Iterator, Sequence

from .calls import Untranslatable
from .paths import is_file
from .shell_expand import VALUE_MAX, arguments, value_of
from .shell_programs import ASSIGNMENT, Program
from .shell_state import Shell, Shells, Ways, joined
from .shell_tree import Word
from .shell_words import CUT, NAMES_MAX, TooManyNames, count_of, is_known, plain, unknown

FOLDER_MAX = 4096  # a cd into a longer path is not followed, and the command is refused
PUSHED_MAX = 64  # folders pushd has put aside

_REFERENCE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*|[0-9@*])")
_CD_OPTION = re.compile(r"-[LPeqs@]+")
_STACK_PLACE = re.compile(r"[-+][0-9]+")
_CLIMBS = re.compile(r"(.*[^/.][^/]*)/+\.\.(?:/|\Z)", re.DOTALL)  # out of a folder it names


class Changes:
    """What each of these commands leaves, for the variables a command uses at all."""

    def __init__(self, text: str, folder: str) -> None:
        self.names = set(_REFERENCE.findall(text))
        # `for x; do` goes through the arguments and does not name them
        self.counts_arguments = "for" in text or not all(map(str.isidentifier, self.names))
        self.seen = {folder: None}  # every folder the command may have been in
        self.exported = {name for name in self.names if name in os.environ}

    # Folders.

    def cd(self, program: Program, shells: Shells) -> Ways:
        """Follow a cd, which succeeds for certain only into a folder that is there."""
        done: list[Shell] = []
        failed: list[Shell] = []
        for shell in shells:
            for folder, is_sure in _destinations(arguments(program.args, shell), shell):
                if not is_sure:
                    failed.append(shell)
                if folder is None:
                    done += self._lost(shell)
                elif len(folder) > FOLDER_MAX:
                    raise Untranslatable(
                        f"a cd in this command leads to a folder path over {FOLDER_MAX} "
                        "characters long, which the bridge does not follow"
                    )
                elif is_sure or not is_file(folder):
                    self.seen[folder] = None
                    done.append(shell.move(folder))
        return Ways(joined(tuple(done)), joined(tuple(failed)))

    def _lost(self, shell: Shell) -> list[Shell]:
        """Return the states after a move to any one of the folders the command has been in."""
        return [shell.move(folder) for folder in dict.fromkeys([shell.folder, *self.seen])]

    def pushd(self, program: Program, shells: Shells) -> Ways:
        """Follow `pushd DIR`, a cd that remembers. Without a folder it swaps the last two."""
        done: list[Shell] = []
        failed: list[Shell] = []
        for shell in shells:
            texts = arguments(program.args, shell)
            if texts and texts[0].startswith(("+", "-n", "-0", "-1")):  # a place in the stack
                done += self._lost(shell)
                failed.append(shell)
            elif texts or not shell.pushed:
                ways = self.cd(program, (shell,))
                pushed = (shell.folder, *shell.pushed)[:PUSHED_MAX]
                done += (each._replace(pushed=pushed) for each in ways.done)
                # bash takes no option such as -P, and does not go home without a folder
                failed += ways.failed if texts and texts[0][:1] != "-" else [shell]
            else:
                pushed = (shell.folder, *shell.pushed[1:])
                done.append(shell.move(shell.pushed[0])._replace(pushed=pushed))
        return Ways(joined(tuple(done)), joined(tuple(failed)))

    def popd(self, program: Program, shells: Shells) -> Ways:
        """Follow a popd back; with a place in the stack, or an empty one, it may go anywhere."""
        done: list[Shell] = []
        failed: list[Shell] = []
        for shell in shells:
            if program.args or not shell.pushed:
                done += self._lost(shell._replace(pushed=()))
                failed.append(shell)
            else:
                done.append(shell.move(shell.pushed[0])._replace(pushed=shell.pushed[1:]))
        return Ways(joined(tuple(done)), tuple(failed))

    def mkdir(self, program: Program, shells: Shells) -> Ways:
        """Note the folders that are there after it, so that a cd into one cannot fail."""
        after = []
        for shell in shells:
            letters, paths = _options_and_paths(program, shell)
            for path in paths:
                parent = "p" in letters or shell.has_folder(os.path.dirname(path))
                if parent and not is_file(path):
                    shell = shell.note(path, there=True)  # noqa: PLW2901  one state, step by step
            after.append(shell)
        return Ways(tuple(after), tuple(after))

    def remove(self, program: Program, shells: Shells) -> Ways:
        """Note the folders an rm or mv takes away: a later cd there may fail."""
        after = []
        for shell in shells:
            _, paths = _options_and_paths(program, shell)
            for path in paths:
                if shell.has_folder(path):
                    shell = shell.note(path, there=False)  # noqa: PLW2901  one state, step by step
            after.append(shell)
        return Ways(tuple(after), shells)

    # Variables and arguments.

    def assigned(self, words: Sequence[Word], shells: Shells) -> Shells:
        """Return the states after the assignments among some words."""
        for word in words:
            match = ASSIGNMENT.match(word.text)
            if match is None or match.group(1) not in self.names:
                continue
            name = match.group(1)
            added = word._replace(text=word.text[match.end() :])
            shells = tuple(
                shell.assign(name, _assigned_text(shell, match, added)) for shell in shells
            )
        return joined(shells)

    def declare(self, program: Program, shells: Shells) -> Ways:
        """Follow `export name=value` and the like."""
        if program.name == "export" or any(word.text == "-x" for word in program.args):
            self.exported.update(re.split(r"\+?=", word.text)[0] for word in program.args)
        may_fail = program.name == "local"  # outside a function, in bash
        return Ways(self.assigned(program.args, shells), shells if may_fail else ())

    def forget(self, program: Program, shells: Shells) -> Ways:
        """Take away what an unset names; after a read it holds what cannot be known here."""
        for word in program.args:
            if word.text in self.names:
                value = None if program.name == "unset" else unknown(word.text)
                shells = tuple(shell.assign(word.text, value) for shell in shells)
        return Ways(shells, shells)

    def call(self, texts: Sequence[str], shell: Shell) -> Shell:
        """Return the state inside a function or a script given these as $0, $1 and so on."""
        if self.counts_arguments and len(texts) > NAMES_MAX:
            raise TooManyNames
        given = CUT.join(texts) if self.counts_arguments else ""
        return shell._replace(given=(given, *shell.given))

    def shift(self, program: Program, shells: Shells) -> Ways:
        """Drop the first argument, or the first few, where there are that many."""
        places = count_of(program.args[0].text) if program.args else 1
        done: list[Shell] = []
        failed: list[Shell] = []
        for shell in shells:
            name, *own = shell.given[0].split(CUT)
            if len(own) >= places:
                left = CUT.join([name, *own[places:]])
                done.append(shell._replace(given=(left, *shell.given[1:])))
            else:
                failed.append(shell)
        return Ways(tuple(done) if self.counts_arguments else shells, tuple(failed))

    def set(self, program: Program, shells: Shells) -> Ways:
        """Follow `set -- a b`, which gives the shell new arguments; options change nothing here."""
        if not program.args or program.args[0].text != "--":
            return Ways(shells, shells)
        after = []
        for shell in shells:
            name = shell.given[0].partition(CUT)[0]
            texts = [name, *arguments(program.args[1:], shell)]
            after.append(self.call(texts, shell._replace(given=shell.given[1:])))
        return Ways(joined(tuple(after)), ())

    # Other shells.

    def begun(self, shell: Shell) -> Shells:
        """Return the states of a new shell: only zsh has an $OLDPWD, its folder, from the start."""
        if "OLDPWD" not in self.names:
            return (shell,)
        previous = dict.fromkeys((shell.previous, None, shell.folder))
        return tuple(shell._replace(previous=each) for each in previous)

    def started(self, program: Program, shells: Shells) -> Shells:
        """Return the states a program starts in: in another folder with `env -C`."""
        if program.folder is None:
            return shells
        return self.cd(Program("cd", (program.folder,)), shells).done

    def child(self, program: Program, given: Sequence[str], shells: Shells) -> Shells:
        """Return the states of a script that a program runs: with exported variables only."""
        names = {word.text.partition("=")[0] for word in program.assignments} | self.exported
        entered: list[Shells] = []
        for shell in self.assigned(program.assignments, shells):
            kept = tuple((name, text if name in names else None) for name, text in shell.variables)
            entered.append(self.begun(self.call(given, shell)._replace(variables=kept)))
        return joined(*entered)


def _assigned_text(shell: Shell, match: re.Match[str], added: Word) -> str:
    """Return what a variable holds after `name=added` or `name+=added`."""
    name, sign = match.group(1), match.group()[match.end(1) :]
    text = value_of(added, shell)
    before = "" if sign == "=" or shell.is_unset(name) else shell.value(name)
    if text is None or before is None or sign not in ("=", "+="):  # not name[0]=x
        return unknown(name)
    return before + text if len(before) <= VALUE_MAX else unknown(name)


def _destinations(texts: Sequence[str], shell: Shell) -> Iterator[tuple[str | None, bool]]:
    """Yield each folder a cd may lead to, and whether it is sure to work.

    None stands for a folder that is only known as the command runs.
    """
    options, operands = _options_apart(texts)
    text = operands[0] if operands else shell.value("HOME")
    if text == "-":
        yield shell.previous or shell.folder, shell.previous is not None
    elif text is None or not is_known(text) or _STACK_PLACE.fullmatch(text):
        yield None, False
    else:
        folder, is_there = _entered(plain(text), options, shell)
        yield folder, is_there and len(operands) < 2
    if len(operands) == 2 and plain(operands[0]) in shell.folder:
        # zsh puts the second in the place of the first in the path it is in
        yield shell.folder.replace(plain(operands[0]), plain(operands[1]), 1), False


def _options_apart(texts: Sequence[str]) -> tuple[str, Sequence[str]]:
    """Return the options of a cd as one text, and what comes after them."""
    options = list(itertools.takewhile(_CD_OPTION.fullmatch, texts))
    others = texts[len(options) :]
    return "".join(options), others[1:] if others[:1] == ["--"] else others


def _entered(name: str, options: str, shell: Shell) -> tuple[str, bool]:
    """Return the folder a cd to `name` leads to, and whether it is there."""
    path = os.path.join(shell.folder, name)
    follows_links = options.rfind("P") > options.rfind("L")
    folder = os.path.realpath(path) if follows_links else os.path.normpath(path)
    climbs = _CLIMBS.match(name)  # `cd link/..` fails when the link is gone
    through = os.path.join(shell.folder, climbs.group(1)) if climbs else folder
    return folder, shell.has_folder(folder) and shell.has_folder(through)


def _options_and_paths(program: Program, shell: Shell) -> tuple[str, list[str]]:
    """Return the letters of a command's options, and the files or folders it names."""
    letters, paths = "", []
    skipped = False
    for text in arguments(program.args, shell):
        if skipped:
            skipped = False
        elif text.startswith("-") and len(text) > 1:
            letters += "p" if text == "--parents" else text.strip("-")
            skipped = program.name == "mkdir" and text.endswith("m")
        elif is_known(text):
            paths.append(os.path.normpath(os.path.join(shell.folder, plain(text))))
    return letters, paths


Change = Callable[[Changes, Program, Shells], Ways]

# These change the shell only when no program such as sudo or env starts them.
BUILTINS: dict[str, Change] = {
    "cd": Changes.cd,
    "chdir": Changes.cd,
    "popd": Changes.popd,
    "pushd": Changes.pushd,
    "set": Changes.set,
    "shift": Changes.shift,
    **dict.fromkeys(("declare", "export", "local", "readonly", "typeset"), Changes.declare),
    **dict.fromkeys(("getopts", "mapfile", "read", "readarray", "unset", "vared"), Changes.forget),
}
ON_DISK: dict[str, Change] = {
    "mkdir": Changes.mkdir,
    "mv": Changes.remove,
    "rm": Changes.remove,
    "rmdir": Changes.remove,
}
