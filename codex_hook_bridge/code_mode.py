"""Code mode: a JavaScript cell that calls Codex's tools and writes files.

The script's acts, not the script, are what a hook can judge, so each call it makes to
run a command, type into a shell, apply a patch or write a file is read out of it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .calls import Call
from .patches import BEGIN, patch_calls
from .paths import absolute
from .shell import shell_calls

UNRESOLVED = "<unresolved path in script>"

# `tools.exec_command(`, however it is reached: `tools["exec_command"](`, `exec_command?.(`.
_CALLED = r"""\b{name}["'`\]]*\s*(?:\?\.)?\s*\("""
_SHELL = re.compile(_CALLED.format(name="(exec_command|write_stdin)"))
_PATCH = re.compile(_CALLED.format(name="apply_patch"))
_TYPED = {"exec_command": "cmd", "write_stdin": "chars"}  # the field that holds shell text
_FILE_WRITE = re.compile(
    r"(?:writeFileSync|writeFile|appendFileSync|appendFile|createWriteStream)\s*\("
)
_STRING = r"""'(?:[^'\\\n]|\\\r\n|\\.)*'|"(?:[^"\\\n]|\\\r\n|\\.)*"|`(?:[^`\\]|\\.)*`"""
_LITERAL = re.compile(rf"(String\.raw\s*)?({_STRING})", re.DOTALL)
_TOKEN = re.compile(rf"//[^\n]*|/\*.*?(?:\*/|\Z)|{_STRING}|[()\[\]{{}},]", re.DOTALL)
_DEEPER = {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}
_FIELD = re.compile(r"""\s*["']?(\w+)["']?\s*:(.*)""", re.DOTALL)
_ESCAPE = re.compile(
    r"\\(?:x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|u\{([0-9A-Fa-f]{1,6})\}|(\r\n|.))", re.DOTALL
)
_NAMED = {**dict(zip("bfnrtv0", "\b\f\n\r\t\v\0")), "\n": "", "\r\n": ""}


def code_mode_calls(code: str, cwd: str) -> list[Call]:
    """Return the calls a script makes: its shell commands, then its patches and file writes."""
    return [*_shell_calls(code, cwd), *_patch_calls(code, cwd), *_file_writes(code, cwd)]


def _shell_calls(code: str, cwd: str) -> Iterator[Call]:
    """Read each shell command, and each text typed into a running one.

    A command that is no string literal is passed as written, so a shell hook still reads it.
    """
    for match in _SHELL.finditer(code):
        given = (_arguments(code, match.end()) or [""])[0]
        fields = _fields(given)
        command = _string(fields.get(_TYPED[match.group(1)], ""))
        folder = _string(fields.get("workdir", ""))
        inside = absolute(folder, cwd) if folder else cwd
        yield from shell_calls(given if command is None else command, inside)


def _patch_calls(code: str, cwd: str) -> Iterator[Call]:
    for match in _PATCH.finditer(code):
        body = "\n".join(_strings(" ".join(_arguments(code, match.end()))))
        if BEGIN in body:
            yield from patch_calls(body, cwd)


def _file_writes(code: str, cwd: str) -> Iterator[Call]:
    """Read each file write; a path or content that is no string gets a stand-in."""
    for match in _FILE_WRITE.finditer(code):
        path, content, *_ = [*map(_string, _arguments(code, match.end())), None, None]
        written = {
            "file_path": absolute(path, cwd) if path else UNRESOLVED,
            "content": code if content is None else content,
        }
        yield Call("Write", written, "code-write")


def _arguments(code: str, start: int) -> list[str]:
    """Split the arguments of the call whose ( ends at `start`, leaving out comments."""
    found: list[list[str]] = [[]]
    depth, at, end = 0, start, len(code)
    for match in _TOKEN.finditer(code, start):
        token = match.group()
        depth += _DEEPER.get(token, 0)
        if depth < 0:
            end = match.start()
            break
        is_next = token == "," and depth == 0
        if is_next or token.startswith(("//", "/*")):
            found[-1].append(code[at : match.start()])
            at = match.end()
        if is_next:
            found.append([])
    found[-1].append(code[at:end])
    return list(filter(None, ("".join(pieces).strip() for pieces in found)))


def _fields(literal: str) -> dict[str, str]:
    """Return the fields of an object literal, each value as it is written."""
    if not literal.startswith("{"):
        return {}
    matches = map(_FIELD.fullmatch, _arguments(literal, 1))
    return {match.group(1): match.group(2).strip() for match in matches if match}


def _string(value: str) -> str | None:
    """Return what a string literal holds, or None for any other expression."""
    match = _LITERAL.fullmatch(value)
    return None if match is None else _held(match)


def _strings(code: str) -> list[str]:
    return [_held(match) for match in _LITERAL.finditer(code)]


def _held(literal: re.Match[str]) -> str:
    inner = literal.group(2)[1:-1]
    if literal.group(1):
        return inner
    text = _ESCAPE.sub(_escaped, inner)
    # a character past U+FFFF is written as two halves
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _escaped(match: re.Match[str]) -> str:
    *numbers, single = match.groups()
    if single:
        return _NAMED.get(single, single)
    return chr(min(int(next(filter(None, numbers)), 16), 0x10FFFF))
