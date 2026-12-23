"""What the words of a command stand for in one state of the shell.

A word is filled in from what the command itself shows: the folder, the variables it
sets, the output of an echo or a pwd. Whatever else it holds stays in the text behind
a live $, as `$NAME` or `$(...)`, so that a file can still be named as far as it is known.
"""

from __future__ import annotations

import itertools
import os
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Optional

from .shell_state import Shell
from .shell_tree import ARRAY, Command, Compound, Redirect, Script, Simple, Word, effort_of
from .shell_words import (
    ALL_ARGUMENTS,
    CUT,
    EXPANSION,
    NAMES_MAX,
    PROCESS,
    UNKNOWN_OUTPUT,
    as_value,
    brace_expansions,
    cut_at_blanks,
    is_glob,
    is_known,
    pieces,
    plain,
    quote,
    unknown,
)

VALUE_MAX = 2048  # characters that values may add to a word; with more, it stays as written
FILLED_MAX = 64  # expansions in one word; with more, it stays as written

_TILDE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*=)?~([+-]?|[A-Za-z_][A-Za-z0-9_.-]*)(?=/|\Z)")
_TILDE_NAMES = {"": "HOME", "+": "PWD", "-": "OLDPWD"}
_TO_FILL = re.compile(r"[{~*?\[]")
_ECHO_OPTION = re.compile(r"-[neEr]+")
_CONVERSION = re.compile(r"%(?:%|[-+ 0#]*[0-9]*(?:\.[0-9]+)?[a-zA-Z])")

Reader = Callable[[str], Optional[str]]  # gives the text of a file, or None


def filled(word: Word, shell: Shell, *, splits: bool = False) -> str:
    """Return the word with its ~ and whatever is known of its expansions written out.

    With `splits`, an unquoted value is cut at its blanks, for `pieces` to take apart.
    """
    text = _home(word.text, shell) if "~" in word.text else word.text
    if word.bare or "$" not in text:
        return text
    if text.count("$") <= FILLED_MAX:
        whole = EXPANSION.sub(lambda match: _value(match, word, shell, splits), text)
        if len(whole) <= len(text) + VALUE_MAX:
            return whole
    return EXPANSION.sub(_as_written, text)


def _value(match: re.Match[str], word: Word, shell: Shell, splits: bool) -> str:
    opener, is_script, name, colon, default = match.groups()
    value = output_of(word.scripts[int(name)], shell) if is_script else shell.value(name)
    if default and (shell.is_unset(name) or (colon and value == "")):
        value = output_of(word.scripts[int(default)], shell)
    if value is None:
        return _as_written(match)
    return cut_at_blanks(value) if splits and opener == "{" else value


def _as_written(match: re.Match[str]) -> str:
    return UNKNOWN_OUTPUT if match.group(2) else unknown(match.group(3))


def _home(text: str, shell: Shell) -> str:
    """Write out a leading ~, or one after a name and =, where bash takes it too."""
    match = _TILDE.match(text)
    if match is None:
        return text
    assigned, who = match.groups()
    name = _TILDE_NAMES.get(who)
    home = (shell.value(name) or unknown(name)) if name else quote(os.path.expanduser(f"~{who}"))
    return (assigned or "") + home + text[match.end() :]


def value_of(word: Word, shell: Shell) -> str | None:
    """Return what a variable holds after `name=word`, or None for a text too long to follow."""
    if len(word.text) > VALUE_MAX:
        return None
    value = as_value(filled(word, shell))
    return value if len(value) <= VALUE_MAX else None


# The arguments that words become.


def expansions(word: Word, shell: Shell, *, splits: bool = True) -> list[str]:
    """Return the words the shell makes of one: brace lists, ~, variables, wildcards.

    bash cuts an unquoted $name at its blanks and matches it against files. zsh takes it
    whole: that is the reading without `splits`. In what comes back only a $ is still live.
    """
    if word.bare and not _TO_FILL.search(word.text):
        return [word.text]
    found: list[str] = []
    for text in brace_expansions(word.text):
        whole = filled(word._replace(text=text), shell, splits=splits)
        if whole or ("${" not in text and text != ALL_ARGUMENTS):  # neither leaves an empty word
            found += [name for piece in pieces(whole) for name in _on_disk(piece, shell)]
    if len(found) > 1:
        del found[NAMES_MAX + 1 :]
        shell.files.spend(len(found))
    return found


def _on_disk(text: str, shell: Shell) -> list[str]:
    """Return the files a word's wildcards match, named the way the word is, or the word itself."""
    if not is_glob(text) or not is_known(text):
        return [as_value(text)]
    path = os.path.join(quote(shell.folder), text)
    cut = len(path) - len(text)
    return [quote(match[cut:]) for match in shell.files.matching(path)] or [as_value(text)]


def arguments(words: Iterable[Word], shell: Shell) -> list[str]:
    """Return the arguments some words become in bash."""
    return [text for word in words for text in expansions(word, shell)]


def readings(words: Sequence[Word], shell: Shell) -> list[list[str]]:
    """Return the arguments some words become, once for each way bash and zsh may read them."""
    usual = arguments(words, shell)
    others = []
    if any("${" in word.text for word in words):
        others.append([text for word in words for text in expansions(word, shell, splits=False)])
    if any("**/" in word.text for word in words):  # every folder below in zsh, but */ in bash
        flat = (word._replace(text=word.text.replace("**/", "*/")) for word in words)
        others.append(arguments(flat, shell))
    return [usual, *(other for other in others if other != usual)]


# What a command prints or is given, where the command line itself shows it.


def output_of(script: Script, shell: Shell) -> str | None:
    """Return what `$(script)` stands for: one pwd, or an echo or the like shown in full."""
    commands = _only_pipeline(script)
    if not commands:
        return None if script else ""
    first, *others = commands[-1].words or [Word("")]
    if first.text == "pwd":
        return quote(shell.folder)
    if first == ARRAY:
        return "".join(text + CUT for text in arguments(others, shell))
    text = printed_by(commands, shell)
    if text is None or not is_known(text):
        return None
    return quote(plain(text).rstrip("\n"))


def _only_pipeline(script: Script) -> tuple[Command, ...]:
    """Return the commands of a script that is one pipeline and writes no file, or none."""
    pipelines = [pipeline for line in script for pipeline in line.pipelines]
    commands = pipelines[0].commands if len(pipelines) == 1 else ()
    writes = any(redirect.writes for command in commands for redirect in command.redirects)
    return () if writes else commands


def _unread(_: str) -> None:
    """Read no file, for a caller that does not look into them."""


def printed_by(commands: Sequence[Command], shell: Shell, read: Reader = _unread) -> str | None:
    """Return what the last of some piped commands prints, or None where that is not shown."""
    command = commands[-1]
    shell.files.spend(effort_of(command))
    if isinstance(command, Compound):
        before = commands[:-1]
        return _whole(printed_by((*before, *each), shell, read) for each in _inside(command))
    name = command.words[0].text if command.words else ""
    if name in ("echo", "print", "printf"):
        return _echoed(command, shell)
    if name == "cat" and _files(command):
        return _whole(text for word in _files(command) for text in _in_file(word, shell, read))
    return given_to(commands, shell, read) if name in ("cat", "tee") else None


def _inside(command: Compound) -> Iterator[tuple[Command, ...]]:
    """Yield the commands of each pipeline that a compound command holds."""
    for _, script in command.parts:
        for line in script:
            yield from (pipeline.commands for pipeline in line.pipelines if pipeline.commands)


def _files(command: Simple) -> list[Word]:
    return [word for word in command.words[1:] if word.text[:1] != "-"]


def _whole(texts: Iterable[str | None]) -> str | None:
    """Return some texts one after another, or None when one of them is not shown."""
    every = list(texts)
    known = [text for text in every if text is not None]
    return "\n".join(known) if len(known) == len(every) else None


def in_process(word: Word, shell: Shell) -> str | None:
    """Return what a `<(...)` prints, or None for any other word and where that is not shown."""
    match = PROCESS.fullmatch(word.text)
    return output_of(word.scripts[int(match.group(1))], shell) if match else None


def _in_file(word: Word, shell: Shell, read: Reader) -> list[str | None]:
    """Return the text of each file a word names, None for one that is not shown."""
    if PROCESS.fullmatch(word.text):
        return [in_process(word, shell)]
    return [read(name) for name in expansions(word, shell)]


def given_to(commands: Sequence[Command], shell: Shell, read: Reader = _unread) -> str | None:
    """Return the text on the input of the last of some piped commands, or None if not shown."""
    given = [text for each in commands[-1].redirects for text in _input_of(each, shell, read)]
    if not given:
        return printed_by(commands[:-1], shell, read) if len(commands) > 1 else None
    known = [text for text in given if text is not None]
    return "\n".join(known) if known else None


def _input_of(redirect: Redirect, shell: Shell, read: Reader) -> list[str | None]:
    """Return the texts one redirect puts on the input: none at all if it is for output."""
    if redirect.heredoc or redirect.operator == "<<<":
        return [filled(redirect.heredoc.word if redirect.heredoc else redirect.target, shell)]
    return _in_file(redirect.target, shell, read) if redirect.operator == "<" else []


def _echoed(command: Simple, shell: Shell) -> str | None:
    """Return what an echo or a printf prints, with an escaped n as a new line, as in zsh."""
    texts = arguments(command.words[1:], shell)
    if command.words[0].text == "printf":
        text = _formatted(texts)
    else:
        text = " ".join(itertools.dropwhile(_ECHO_OPTION.fullmatch, texts))
    return None if text is None else text.replace("\\n", "\n")


def _formatted(texts: Sequence[str]) -> str | None:
    """Return what printf makes of a format, used again until every value is printed.

    None for a long format used many times, whose text could be far longer than the command.
    """
    template, *values = texts or [""]
    slots = sum(slot != "%%" for slot in _CONVERSION.findall(template))
    rounds = max(-(-len(values) // slots), 1) if slots else 1
    if rounds > 1 and len(template) > FILLED_MAX:
        return None
    waiting = iter(values)
    return _CONVERSION.sub(
        lambda slot: "%" if slot.group() == "%%" else next(waiting, ""), template * rounds
    )
