"""What a shell command is made of, once it has been read.

A script is a tuple of lines, a line is pipelines joined by && and ||, a pipeline is
commands joined by |, and a command is simple (words and redirects) or compound (a
group, a branch, a loop, a function). Whatever a word runs when the shell expands it,
`$(...)` or `<(...)`, is a script of its own inside that word.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple, Union

STEP_WORDS = 2  # words of a command that take one step more, in the count that `Files` keeps
STEP_TEXT = 64  # and characters

Script = tuple["Line", ...]
Command = Union["Simple", "Compound"]


class Word(NamedTuple):
    """One word: its text as `shell_words` marks it, and the scripts it runs."""

    text: str
    scripts: tuple[Script, ...] = ()
    bare: bool = True  # written with no quote and nothing to fill in


ARRAY = Word("(")  # the name of the command that stands for the words of an array


class Heredoc:
    """A heredoc's body, read once the line that opened it has ended."""

    def __init__(self, delimiter: str, expands: bool, strips_tabs: bool) -> None:
        self.delimiter = delimiter
        self.expands = expands  # an unquoted delimiter: the shell fills the body in
        self.strips_tabs = strips_tabs
        self.body = ""
        self.word = Word("")  # the body as one quoted word


class Redirect(NamedTuple):
    """`operator target`, with the body when it opens a heredoc."""

    operator: str
    target: Word
    heredoc: Heredoc | None = None

    @property
    def writes(self) -> bool:
        """Whether it writes a file: `>&2` and `2>&-` only copy or close a handle."""
        if ">" not in self.operator:
            return False
        return not (
            self.operator.endswith("&") and self.target.text.strip("0123456789") in ("", "-")
        )


class Simple(NamedTuple):
    """A command as written, words first, whatever order its redirects came in."""

    words: tuple[Word, ...]
    redirects: tuple[Redirect, ...] = ()


class Compound(NamedTuple):
    """A command that holds others: `kind` is the word that opens it.

    Each part is the word it follows (then, do...) and its script; a clause of a case
    follows its `)`, or `;&` when the clause before runs on into it.
    """

    kind: str
    parts: tuple[tuple[str, Script], ...] = ()
    words: tuple[Word, ...] = ()
    redirects: tuple[Redirect, ...] = ()


class Pipeline(NamedTuple):
    """Commands joined by |, after the && or || and any !, time or coproc before them."""

    joined: str
    prefixes: tuple[str, ...]
    commands: tuple[Command, ...]


class Line(NamedTuple):
    """Pipelines up to a newline or a ; or, for a list sent to the background, an &."""

    pipelines: tuple[Pipeline, ...]
    background: bool


def effort_of(command: Command) -> int:
    """Return the steps it takes to go through a command's own words and heredocs once."""
    size = sum(len(word.text) for word in command.words)
    for redirect in command.redirects:
        size += len(redirect.target.text)
        size += len(redirect.heredoc.body) if redirect.heredoc else 0
    return 1 + len(command.words) // STEP_WORDS + size // STEP_TEXT


def script_of(command: Command) -> Script:
    """Return the script that is one command."""
    return (Line((Pipeline("", (), (command,)),), background=False),)


def scripts_of(command: Command) -> Iterator[Script]:
    """Yield every script the command's own words, redirects and heredoc bodies run."""
    for word in command.words:
        yield from word.scripts
    for redirect in command.redirects:
        yield from redirect.target.scripts
        if redirect.heredoc:
            yield from redirect.heredoc.word.scripts
