"""Codex calls to translate, and what they become in a form that is easy to compare."""

from __future__ import annotations

from typing import Any

from codex_hook_bridge.translate import translate

CWD = "/work/app"


def codex(tool: str, tool_input: object, **extra: object) -> dict[str, Any]:
    """The payload Codex sends before a tool runs."""
    payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": CWD}
    return {**payload, "tool_name": tool, "tool_input": tool_input, **extra}


def read(tool: str, tool_input: object, **extra: object) -> list[dict[str, Any]]:
    """The Claude Code payloads one Codex call becomes."""
    return translate(codex(tool, tool_input, **extra))


def names(payloads: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(tool, path or command) of each payload as written.

    The copy with the real path, sent when a linked folder is on the way (macOS's /tmp and
    /var are links), is left out here and tested on its own.
    """
    return [
        (
            each["tool_name"],
            each["tool_input"].get("file_path") or each["tool_input"].get("command"),
        )
        for each in payloads
        if each.get("codex_derived") != "real-path"
    ]


def written(command: str, **extra: object) -> list[str]:
    """The files a shell command writes, as paths under CWD when they are there."""
    files = names(read("Bash", {"command": command}, **extra))[1:]
    return [path.removeprefix(f"{CWD}/") for _, path in files]
