"""What a hook handler in a settings file asks for, read once for every command."""

from __future__ import annotations

import math
from typing import Any, NamedTuple


class Handler(NamedTuple):
    """A handler, as far as the bridge reads it.

    Two handlers that are equal here would run the same way, so one run stands for both.
    """

    kind: str  # command, http, prompt, ...
    name: str  # what messages and reports call it
    command: str
    args: tuple[str, ...] | None  # when set, the command is a program that gets these, no shell
    timeout: float | None  # seconds, or None when it sets none
    must_pass: bool  # its onFailure is "block": a run that fails refuses the call
    problem: str  # why a command handler cannot run, or ""


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _seconds(value: object) -> float | None:
    """Return a timeout in seconds, or None when it is not a length of time."""
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    except OverflowError:  # a whole number too large for a float
        return math.inf
    return seconds if seconds > 0 else None


def read_handler(raw: dict[str, Any]) -> Handler:
    """Return what a handler asks for."""
    kind = _text(raw.get("type")) or "command"
    command, args = _text(raw.get("command")), raw.get("args")
    words: tuple[str, ...] | None = None
    problem = "" if command.strip() else "it has no command"
    if isinstance(args, list) and all(isinstance(word, str) for word in args):
        words = tuple(args)
    elif args is not None:
        problem = "its args are not a list of strings"
    if kind == "command":
        name = " ".join((command, *(words or ())))
    else:
        name = f"{kind} hook {_text(raw.get('url')) or _text(raw.get('tool'))}".rstrip()
    return Handler(
        kind=kind,
        name=name,
        command=command,
        args=words,
        timeout=_seconds(raw.get("timeout")),
        must_pass=raw.get("onFailure") == "block",
        problem=problem,
    )
