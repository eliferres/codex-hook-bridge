"""What a Codex call is read into: the Claude Code tool calls it amounts to."""

from __future__ import annotations

from typing import Any, NamedTuple


class Untranslatable(Exception):
    """A call the bridge cannot read in time; the hook refuses it rather than run it unchecked."""


class Call(NamedTuple):
    """One Claude Code tool call; `derived` says how it was worked out, if it was not renamed."""

    tool: str
    tool_input: dict[str, Any]
    derived: str = ""
