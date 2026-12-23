"""Turn one Codex hook payload into the Claude Code tool payloads it amounts to.

Claude Code hooks read a payload whose `tool_name` is one of Claude Code's own tools
(Bash, Write, Edit, Read, ...). Codex describes the same acts in its own shapes: a shell
call, an apply_patch body, a code-mode script, a subagent spawn. `translate()` returns the
list of Claude-shaped payloads one Codex call performs, so every matching Claude Code hook
can judge it.

One Codex call can become several payloads. A patch that touches three files is three
Write or Edit payloads. A shell command that writes a file is a Bash payload plus a Write
payload for that file, so a hook that protects a path on Write also sees `sed -i` and `>`
aimed at it.

Every translated payload keeps the Codex payload's other keys (session_id, cwd,
transcript_path, hook_event_name, ...) and adds two of its own: `codex_tool_name`, the name
Codex used, and, on payloads derived rather than renamed, `codex_derived`, saying how it
was derived.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

from .calls import Call, Untranslatable
from .matchers import MATCH_ALL, matcher_error, matcher_fits
from .paths import absolute, forget_disk, real_path
from .shell import shell_targets
from .shell_words import clean
from .tools import COMMAND_MAX, calls_of

__all__ = [
    "CLAUDE_TOOLS",
    "COMMAND_MAX",
    "MATCH_ALL",
    "Untranslatable",
    "matcher_error",
    "matcher_fits",
    "shell_targets",
    "translate",
]

# Every Claude Code tool name a translation can produce. Parity uses this set to decide
# whether a hook's matcher can ever be reached from Codex.
CLAUDE_TOOLS = (
    "Bash",
    "Write",
    "Edit",
    "Read",
    "WebSearch",
    "WebFetch",
    "AskUserQuestion",
    "Agent",
    "SendMessage",
)


def translate(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the Claude-shaped payloads one Codex hook payload amounts to.

    Keys other than tool_name and tool_input carry over unchanged. A payload with no tool
    (SessionStart, Stop, ...) comes back as the only element. Raises Untranslatable for a
    call that cannot be read in time.
    """
    if not isinstance(payload, dict):
        return []
    tool = str(payload.get("tool_name") or "")
    if not tool:
        return [payload]
    tool_input = _input(payload)
    forget_disk()
    try:
        calls = calls_of(tool, tool_input, _folder(payload, tool_input))
    except RecursionError:
        raise Untranslatable(
            "this command nests deeper than the bridge can read, so it was refused unread"
        ) from None
    kept = {key: value for key, value in payload.items() if key not in ("tool_name", "tool_input")}
    return [each for call in calls for each in _payloads(kept, tool, call)]


def _payloads(kept: dict[str, Any], tool: str, call: Call) -> Iterator[dict[str, Any]]:
    """Make the payload of one call, and one more when its file is really somewhere else."""
    payload = {**kept, "tool_name": call.tool, "tool_input": call.tool_input}
    payload["codex_tool_name"] = tool
    if call.derived:
        payload["codex_derived"] = call.derived
    yield payload
    real = real_path(str(call.tool_input.get("file_path") or ""))
    if real:
        at_real = {**call.tool_input, "file_path": real}
        yield {**payload, "tool_input": at_real, "codex_derived": "real-path"}


def _input(payload: dict[str, Any]) -> dict[str, Any]:
    """Return what the tool is given; a text or a list that comes by itself is a command."""
    given = payload.get("tool_input")
    if isinstance(given, (str, list)):
        return {"command": given}
    return given if isinstance(given, dict) else {}


def _folder(payload: dict[str, Any], tool_input: dict[str, Any]) -> str:
    """Return the folder the call runs in: the payload's, unless the call names its own."""
    try:
        session = os.path.abspath(clean(str(payload.get("cwd") or "")))
    except FileNotFoundError:  # no cwd in the payload, and the bridge's own folder is gone
        session = os.sep
    action = tool_input.get("action")
    named = action.get("working_directory") if isinstance(action, dict) else None
    folder = named or tool_input.get("workdir") or tool_input.get("cwd")
    return absolute(clean(str(folder)), session) if folder else session
