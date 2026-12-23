"""What a simple command runs: the program behind its spelling, and the script it is handed.

`/bin/cp`, `c''p`, `sudo -u bob cp` and `X=1 cp` all run cp. `sh -c`, eval, `find -exec`,
xargs and a heredoc fed to bash all run another command written in their arguments, on
their input or in a file that is a `<(...)`.
"""

from __future__ import annotations

import itertools
import re
import shlex
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple

from .shell_expand import arguments, expansions, given_to, in_process
from .shell_state import Shell
from .shell_tree import STEP_WORDS, Command, Script, Simple, Word, script_of
from .shell_words import (
    CUT,
    EXPANSION,
    PROCESS,
    UNKNOWN_OUTPUT,
    as_value,
    brace_expansions,
    is_known,
    plain,
    quote,
)

ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^]]*\])?\+?=")
_SHELL_OPTION_WITH_VALUE = re.compile(r"[-+][A-Za-z]*[oO]|--(?:rcfile|init-file)")
_STANDARD_INPUT = ("-", "/dev/stdin", "/dev/fd/0")
_FIND_RUNS = ("-exec", "-execdir", "-ok", "-okdir")
_FIND_FLAGS = re.compile(r"-[EHLPXdsx]+|-O[0-9]")
_REPLACED = re.compile(r"(?:^|\s)-([IJ])\s*(\S+)")


class _Wrapper(NamedTuple):
    """How to step over a program that runs the command after it."""

    values: str = ""  # its one-letter options that take a value
    long_values: tuple[str, ...] = ()
    operands: int = 0  # how many words of its own come before the command
    in_shell: bool = False  # the command still runs in this shell, so its cd moves it
    folders: tuple[str, ...] = ()  # its options for the folder the command starts in


_WRAPPERS = {
    "arch": _Wrapper("de"),
    "builtin": _Wrapper(in_shell=True),
    "busybox": _Wrapper(),
    "caffeinate": _Wrapper("tw"),
    "command": _Wrapper(in_shell=True),
    "doas": _Wrapper("Cu"),
    "env": _Wrapper("CPSu", ("--chdir", "--split-string", "--unset"), folders=("-C", "--chdir")),
    "exec": _Wrapper("a"),
    "ionice": _Wrapper("cn", ("--class", "--classdata")),
    "nice": _Wrapper("n", ("--adjustment",)),
    "nocorrect": _Wrapper(in_shell=True),
    "noglob": _Wrapper(in_shell=True),
    "nohup": _Wrapper(),
    "setsid": _Wrapper(),
    "stdbuf": _Wrapper("eio", ("--error", "--input", "--output")),
    "sudo": _Wrapper(
        "CDRTUghprtu",
        ("--chdir", "--group", "--host", "--prompt", "--user"),
        folders=("-D", "--chdir"),
    ),
    "time": _Wrapper("fo", ("--format", "--output"), in_shell=True),
    "timeout": _Wrapper("ks", ("--kill-after", "--signal"), operands=1),
}
_XARGS = _Wrapper(
    "EIJLPRSadns", ("--arg-file", "--delimiter", "--max-args", "--max-chars", "--max-procs")
)
_KEEP_FUNCTIONS = ("nocorrect", "noglob")  # behind any other wrapper no function is run
# zsh runs no builtin that follows command, bash none that follows a time in mid-pipeline,
# and it does not know the other two.
_DIFFER = ("command", "nocorrect", "noglob", "time")
_FILLED_IN = "$"  # stands for a name that only the state of the shell tells, as in `$CP a b`


class Program(NamedTuple):
    """The program a simple command runs, by the one name all its spellings share.

    A command that only assigns variables or opens files runs none: its name is "".
    """

    name: str
    args: tuple[Word, ...] = ()
    assignments: tuple[Word, ...] = ()
    in_shell: bool = True  # not named by its path, nor started by a program such as env
    by_name: bool = True  # a function of that name would run in its place
    maybe_apart: bool = False  # it acts on this shell in only one of bash and zsh
    folder: Word | None = None  # where `env -C` starts it


def program_of(command: Simple) -> Program:
    """Return the program a simple command runs."""
    return _program(command.words)


def _program(words: tuple[Word, ...]) -> Program:
    assignments = tuple(itertools.takewhile(_assigns, words))
    words = _spelled_out(words[len(assignments) :])
    if not words:
        return Program("", (), assignments)
    text = words[0].text
    name = text[text.rfind("/") + 1 :]
    name = _FILLED_IN if EXPANSION.search(name) else plain(name)
    wrapper = _WRAPPERS.get(name)
    if wrapper is None:
        maybe_apart = name in ("source", ".") and _is_process(words[1:2])
        return Program(name, words[1:], assignments, "/" not in text, maybe_apart=maybe_apart)
    own = _own_words(words, wrapper)
    inner = _program(words[own:])
    return inner._replace(
        assignments=assignments + inner.assignments,
        in_shell=inner.in_shell and wrapper.in_shell,
        by_name=inner.by_name and name in _KEEP_FUNCTIONS,
        maybe_apart=inner.maybe_apart or name in _DIFFER,
        folder=inner.folder or _start_folder(words[1:own], wrapper),
    )


def _spelled_out(words: tuple[Word, ...]) -> tuple[Word, ...]:
    """Write out a brace list that stands for the name of a program: `{cp,a,b}` runs cp a b."""
    if not words or "{" not in words[0].text:
        return words
    spelled = [words[0]._replace(text=text) for text in brace_expansions(words[0].text)]
    return (*(spelled or [Word("")]), *words[1:])


def _assigns(word: Word) -> bool:
    return "=" in word.text and ASSIGNMENT.match(word.text) is not None


def _is_process(words: Sequence[Word]) -> bool:
    """Tell whether one of the words is a `<(...)`, which bash 3 cannot source."""
    return any(PROCESS.fullmatch(word.text) for word in words)


def _own_words(words: Sequence[Word], wrapper: _Wrapper) -> int:
    """Count the words that are the wrapper's own, before those of the command it runs."""
    place = 1
    while place < len(words):
        text = plain(words[place].text)
        if text[:1] != "-" or text == "--":
            place += text == "--"
            break
        place += 2 if _takes_next(text, wrapper) else 1
    return place + wrapper.operands


def _start_folder(own: Sequence[Word], wrapper: _Wrapper) -> Word | None:
    """Return the folder that `env -C DIR` or `sudo --chdir=DIR` names."""
    for word, following in itertools.zip_longest(own, own[1:]):
        for option in wrapper.folders:
            if word.text == option:
                return following
            if word.text.startswith(option):
                return word._replace(text=word.text[len(option) :].lstrip("="))
    return None


def _takes_next(option: str, wrapper: _Wrapper) -> bool:
    """Tell whether an option's value is the next word: `-u bob` and `-iu bob`, not `-ubob`."""
    if option.startswith("--"):
        return option in wrapper.long_values
    first = next((place for place, char in enumerate(option) if char in wrapper.values), 0)
    return first > 0 and first == len(option) - 1


# Scripts that a program is handed.


class Handed(NamedTuple):
    """A script a program is handed: its text, or the script itself when it is made of words."""

    text: str = ""
    script: Script = ()
    given: tuple[str, ...] = ()  # what $0, $1 and so on stand for in it
    here: bool = False  # it runs in this shell, so its cd moves it
    was_input: bool = False  # it was on the input, so nothing there is left for it to read


Hand = Callable[[Program, Sequence[Command], Shell], "list[Handed]"]


def handed_scripts(program: Program, commands: Sequence[Command], shell: Shell) -> list[Handed]:
    """Return every script a program runs from its arguments or its input.

    Its command is the last of `commands`; the others pipe their output into it.
    """
    hand = _HANDS.get(program.name)
    return hand(program, commands, shell) if hand else []


def _to_shell(program: Program, commands: Sequence[Command], shell: Shell) -> list[Handed]:
    """Read `bash -c SCRIPT`, `bash FILE`, or a script on the input: `bash` and `bash -s`."""
    args = arguments(program.args, shell)
    letters, place = "", 0
    while place < len(args) and args[place][:1] in ("-", "+") and args[place] != "-":
        option = args[place]
        place += 2 if _SHELL_OPTION_WITH_VALUE.fullmatch(option) else 1
        letters += "" if option.startswith("--") else option[1:]
    operands = args[place:]
    if "c" in letters:
        return [Handed(plain(operands[0]), given=tuple(operands[1:]))] if operands else []
    if operands and "s" not in letters:
        return _from_file(operands, program, commands, shell)
    return _from_input([program.name, *operands], commands, shell)


def _to_source(program: Program, commands: Sequence[Command], shell: Shell) -> list[Handed]:
    args = arguments(program.args, shell)
    found = _from_file(args, program, commands, shell) if args else []
    return [handed._replace(here=program.in_shell) for handed in found]


def _from_file(
    given: Sequence[str], program: Program, commands: Sequence[Command], shell: Shell
) -> list[Handed]:
    """Return the script in the file named first, where the command shows what is in it."""
    if given[0] in _STANDARD_INPUT:
        return _from_input(given, commands, shell)
    named = (word for word in program.args if as_value(word.text) == given[0])
    scripts = [in_process(word, shell) for word in named]
    return [Handed(plain(text), given=tuple(given)) for text in scripts[:1] if text is not None]


def _from_input(given: Sequence[str], commands: Sequence[Command], shell: Shell) -> list[Handed]:
    text = given_to(commands, shell)
    return [] if text is None else [Handed(plain(text), given=tuple(given), was_input=True)]


def _to_eval(program: Program, _: Sequence[Command], shell: Shell) -> list[Handed]:
    text = plain(" ".join(arguments(program.args, shell)))
    return [Handed(text, here=program.in_shell)]


def _to_itself(program: Program, commands: Sequence[Command], shell: Shell) -> list[Handed]:
    """Read the command again with its name filled in, where that is known."""
    before = len(commands[-1].words) - len(program.args) - 1
    if not all(map(is_known, arguments(commands[-1].words[before : before + 1], shell))):
        return []
    words: list[Word] = []
    for word in commands[-1].words:
        if PROCESS.fullmatch(word.text):  # it stays as it is, as its script is part of it
            words.append(word)
        else:
            words += (Word(text, bare=False) for text in expansions(word, shell))
    return [Handed(script=script_of(Simple(tuple(words))), here=program.in_shell)]


def _to_find(program: Program, _: Sequence[Command], shell: Shell) -> list[Handed]:
    """Read the command after each -exec, up to its ; or +, with {} as a file under each start."""
    args = list(itertools.dropwhile(lambda word: _FIND_FLAGS.fullmatch(word.text), program.args))
    starts = itertools.takewhile(lambda word: word.text[:1] not in ("-", "(", "!"), args)
    names = [f"{start}/{UNKNOWN_OUTPUT}" for start in arguments(starts, shell) or ["."]]
    return _for_each(names, _found_commands(args), "{}", shell)


def _found_commands(args: Iterable[Word]) -> list[list[Word]]:
    """Return the words of each command that find runs."""
    commands: list[list[Word]] = []
    is_inside = False
    for word in args:
        if is_inside and plain(word.text) in (";", "+"):
            is_inside = False
        elif is_inside:
            commands[-1].append(word)
        elif word.text in _FIND_RUNS:
            is_inside = True
            commands.append([])
    return commands


def _to_xargs(program: Program, commands: Sequence[Command], shell: Shell) -> list[Handed]:
    """Read the command after xargs and its options, with the words on the input after it."""
    given = given_to(commands, shell)
    text = UNKNOWN_OUTPUT if given is None else as_value(given).replace(CUT, " ")
    words = (Word("xargs"), *program.args)
    own = _own_words(words, _XARGS)
    replaced = _REPLACED.search(" ".join(plain(word.text) for word in words[1:own]))
    if replaced is None:
        added = tuple(Word(name, bare=False) for name in _names_on(text))
        return [Handed(script=script_of(Simple((*words[own:], *added))), was_input=True)]
    letter, sign = replaced.groups()
    names = _names_on(text) if letter == "J" else _lines_on(text)
    return [
        handed._replace(was_input=True) for handed in _for_each(names, [words[own:]], sign, shell)
    ]


def _lines_on(text: str) -> list[str]:
    """Return the names `xargs -I` finds in a text: one on each line."""
    lines = map(_names_on, text.split("\n"))
    return [" ".join(names) for names in lines if names]


def _names_on(text: str) -> list[str]:
    """Return the names xargs finds in a text; none where a quote in it does not close."""
    if not any(mark in text for mark in "'\"\\"):
        return text.split()
    try:
        return shlex.split(text)
    except ValueError:
        return []


def _for_each(
    names: Sequence[str], commands: Sequence[Sequence[Word]], sign: str, shell: Shell
) -> list[Handed]:
    """Return each command once for each name, which goes where the sign for it stands."""
    shell.files.spend(len(names) * sum(map(len, commands)) // STEP_WORDS)
    return [
        Handed(script=script_of(Simple(_with(words, sign, name))))
        for words in commands
        for name in names
    ]


def _with(words: Sequence[Word], sign: str, name: str) -> tuple[Word, ...]:
    """Put a name in the place of the sign that stands for it in some words, quoted or not."""
    named = [word.text.replace(sign, name).replace(quote(sign), name) for word in words]
    return tuple(
        word if text == word.text else word._replace(text=text, bare=False)
        for word, text in zip(words, named)
    )


_HANDS: dict[str, Hand] = {
    _FILLED_IN: _to_itself,
    ".": _to_source,
    "eval": _to_eval,
    "find": _to_find,
    "source": _to_source,
    "xargs": _to_xargs,
    **dict.fromkeys(("bash", "dash", "ksh", "sh", "zsh"), _to_shell),
}
HANDING = frozenset(_HANDS)  # the programs that run a script they are handed
