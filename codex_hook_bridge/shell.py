"""A shell command read into the calls it amounts to.

On Codex the shell is also a file-writing tool, so besides the Bash call itself each file
the command writes is a Write, and each patch it applies is read file by file.
"""

from __future__ import annotations

import functools
import itertools
import os
import re
from collections.abc import Iterable, Iterator, Sequence

from .calls import Call
from .patches import BEGIN, patch_calls, patches_in
from .paths import tidied
from .shell_changes import BUILTINS
from .shell_expand import filled, given_to, printed_by, readings
from .shell_files import Files
from .shell_programs import HANDING, Program
from .shell_state import Shell
from .shell_tree import Command, Word
from .shell_walk import Block, Placed, placed_commands
from .shell_words import NAMES_MAX, TooManyNames, is_glob, is_known, plain, quote
from .shell_writes import WRITERS, Target

_NO_FILE = re.compile(r"/dev/(?:null|zero|full|u?random|tty|std(?:in|out|err)|(?:fd|tcp|udp)/.*)")
_QUOTED = re.compile(r"""\\.|'([^']*)'|"((?:[^"\\]|\\.)*)\"""", re.DOTALL)
_READ = {*WRITERS, *HANDING}
JOINED_MAX = 3_000_000  # characters of the files a command joins that are shown as what it writes
_PATCHERS = ("apply_patch", "applypatch")
# These only pass a patch on, as text, to the command that applies it.
_PASS_ON = {"", "cat", "echo", "print", "printf", "tee", *BUILTINS, *HANDING}

Written = tuple[Target, Placed, Shell]  # a file, the command that writes it, and in which state
Used = tuple[str, str]  # a patch, and the folder it is applied in


def shell_calls(command: str, folder: str) -> list[Call]:
    """Return the Bash call itself, a Write for each file it writes, and what its patches do."""
    reading = _Reading(command, folder)
    return [Call("Bash", {"command": command}), *reading.writes(), *reading.patches()]


def shell_targets(command: str, cwd: str) -> list[tuple[str, str]]:
    """Return (Write or Edit, absolute path) for every file a shell command writes."""
    return [(call.tool, call.tool_input["file_path"]) for call in _Reading(command, cwd).writes()]


class _Reading:
    """One command, walked once for the files it writes and the patches it applies."""

    def __init__(self, command: str, folder: str) -> None:
        self.command = command
        self.folder = folder
        self.patched = BEGIN in command
        self.files = Files(command)
        self.block = placed_commands(command, folder, self.files, self._matters)
        self.shown: dict[tuple[int, Shell], str] = {}
        self.joined = 0  # characters read so far from the files it joins

    def _matters(self, command: Command, program: Program) -> bool:
        return self.patched or bool(command.redirects) or program.name in _READ

    # Files.

    def writes(self) -> list[Call]:
        """Return one call per file, with the text the command shows going into it."""
        files: dict[tuple[str, str], dict[str, None]] = {}
        for target, placed, shell in self._written(self.block):
            path = _path(target.name, shell.folder)
            if path and (target.fills or not shell.has_folder(path)):
                texts = files.setdefault((target.tool, path), {})
                texts[self._content(target, placed, shell)] = None
        return [_file_call(tool, path, "\n".join(texts)) for (tool, path), texts in files.items()]

    def _written(self, block: Block) -> Iterator[Written]:
        """Yield the files of every redirect first, then those the programs write."""
        for placed in block.values():
            yield from self._by_redirects(placed)
        for placed in block.values():
            if placed.program.name in WRITERS:
                yield from self._by_program(placed)
            yield from self._written(placed.handed)

    def _by_redirects(self, placed: Placed) -> Iterator[Written]:
        targets = [each.target for each in placed.command.redirects if each.writes]
        for target, shell in itertools.product(targets, placed.shells):
            for names in self._names((target,), shell):
                yield from ((Target(name), placed, shell) for name in names)
            if is_glob(target.text):  # sh takes the wildcards as characters
                yield Target(filled(target, shell)), placed, shell

    def _by_program(self, placed: Placed) -> Iterator[Written]:
        name = placed.program.name
        for outside in placed.shells:
            shell = _started(placed.program, outside)
            for args in self._names(placed.program.args, outside):
                yield from ((target, placed, shell) for target in WRITERS[name](name, args, shell))

    def _names(self, words: Sequence[Word], shell: Shell) -> list[list[str]]:
        """Return what words become, as long as that names no more files than can be judged."""
        texts = readings(words, shell)
        if max(map(len, texts)) - len(words) >= NAMES_MAX:  # `expansions` gives no more
            raise TooManyNames
        return texts

    def _content(self, target: Target, placed: Placed, shell: Shell) -> str:
        """Return the text that goes into a file; if that is not shown, all the command shows."""
        if target.source:
            copied = self._text_of(shell.folder, target.source)
            return self.everything if copied is None else copied
        read = functools.partial(self._read, shell.folder)
        key = (id(placed), shell)
        if key not in self.shown:
            commands = (*placed.fed, placed.command)
            text = printed_by(commands, shell, read) or given_to(commands, shell, read) or "$"
            self.shown[key] = plain(text) if is_known(text) else self.everything
        return self.shown[key]

    def _text_of(self, folder: str, name: str) -> str | None:
        return self.files.text_of(os.path.join(folder, plain(name)))

    def _read(self, folder: str, name: str) -> str | None:
        """Return the text of a file as a quoted word would hold it, or None when not shown."""
        text = self._text_of(folder, name) if self.joined <= JOINED_MAX else None
        self.joined += len(text or "")
        return None if text is None or self.joined > JOINED_MAX else quote(text)

    @functools.cached_property
    def everything(self) -> str:
        """Every heredoc the command holds or, without one, every quoted text."""
        bodies = [
            redirect.heredoc.body
            for placed in _all(self.block)
            for redirect in placed.command.redirects
            if redirect.heredoc
        ]
        quoted = (single or double for single, double in _QUOTED.findall(self.command))
        return "\n".join(bodies or filter(None, quoted)).replace("\\n", "\n")

    # Patches.

    def patches(self) -> list[Call]:
        """Return the calls of every patch, read in each folder it may be applied in."""
        used = self._used() if self.patched else ()
        return [call for body, folder in used for call in patch_calls(body, folder)]

    def _used(self) -> Iterable[Used]:
        """Return each patch with each folder it may be applied in."""
        taken: dict[Used, None] = {}
        passed: dict[Used, None] = {}
        hidden: dict[str, None] = {}  # folders where one is applied that is not shown
        for placed in _all(self.block):
            for shell in placed.shells:
                given = _patches_of(placed, shell)
                if placed.program.name in _PASS_ON:
                    passed.update(given)
                elif given:
                    taken.update(given)
                elif placed.program.name in _PATCHERS:
                    hidden[shell.folder] = None
        taken.update(_in_each(dict.fromkeys(body for body, _ in (*taken, *passed)), hidden))
        return taken or passed or [(body, self.folder) for body in patches_in(self.command)]


def _in_each(bodies: dict[str, None], folders: dict[str, None]) -> dict[Used, None]:
    if len(bodies) * len(folders) > NAMES_MAX:
        raise TooManyNames
    return dict.fromkeys(itertools.product(bodies, folders))


def _file_call(tool: str, path: str, content: str) -> Call:
    if tool == "Write":
        return Call(tool, {"file_path": path, "content": content}, "shell-write")
    # what a restore puts back is in git, not in the command
    return Call(tool, {"file_path": path, "old_string": "", "new_string": ""}, "shell-edit")


def _started(program: Program, shell: Shell) -> Shell:
    """Return the state a program runs in, which `env -C` moves to another folder."""
    if program.folder is None:
        return shell
    return shell._replace(folder=os.path.join(shell.folder, plain(filled(program.folder, shell))))


def _all(block: Block) -> Iterator[Placed]:
    for placed in block.values():
        yield placed
        yield from _all(placed.handed)


def _path(name: str, folder: str) -> str:
    """Return the absolute path of a file, or "" for what is no file, such as /dev/null."""
    text = plain(name)
    path = tidied(os.path.join(folder, text)) if text else ""
    if not path or _NO_FILE.fullmatch(path):
        return ""
    return f"{path}/" if text.endswith("/") and path != "/" else path


def _patches_of(placed: Placed, shell: Shell) -> dict[Used, None]:
    """Return every patch a command is given, in its arguments or on its input."""
    given = [filled(word, shell) for word in placed.command.words]
    given.append(given_to((*placed.fed, placed.command), shell) or "")
    texts = [text for text in map(plain, given) if BEGIN in text]
    if placed.program.name not in _PATCHERS:  # those take each text for one patch
        texts = [body for text in texts for body in patches_in(text)]
    return {(body, shell.folder): None for body in texts}
