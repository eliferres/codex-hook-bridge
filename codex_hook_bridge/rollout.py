"""Turn the rows of a Codex session log into the rows of a Claude Code transcript.

Neither format is a stable interface, so a row with a field missing or of another type gives what
can still be read from it, and never an error.
"""

from __future__ import annotations

import shlex
from typing import Any, NamedTuple

from .jsontext import parse_json

Row = dict[str, Any]

# A user message made only of these parts is something a person typed. Any other part (instructions
# files, environment context, hook output) is the harness writing, which Claude Code marks isMeta.
PERSON_KINDS = ("user.text", "user.image", "unknown")
SHELL_TOOLS = ("exec_command", "shell", "local_shell")
OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output")


class Session(NamedTuple):
    """What reading a row takes from the rows before it."""

    root: str  # the session's id, which a subagent shares with the agent that started it
    sub: bool  # whether the log is a subagent's
    cwd: str = ""
    model: str = ""
    usage: Row | None = None  # the last token count


class Step(NamedTuple):
    """What one log row comes to."""

    session: Session  # as it is after the row
    row: Row | None = None  # its transcript row, if it has one
    counted: bool = False  # it held the token count of the response before it


def _object(value: object) -> Row:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _count(value: object) -> int:
    return max(int(value), 0) if isinstance(value, int) else 0


def _usage(value: object) -> Row:
    """Return a token count in Claude Code's terms.

    Codex counts the cached tokens in its input tokens; Claude Code counts them apart.
    """
    counts = _object(value)
    total = _count(counts.get("input_tokens"))
    cached = min(_count(counts.get("cached_input_tokens")), total)
    return {
        "input_tokens": total - cached,
        "cache_read_input_tokens": cached,
        "cache_creation_input_tokens": 0,
        "output_tokens": _count(counts.get("output_tokens")),
    }


def _texts(content: object, *kinds: str) -> list[str]:
    parts = [part for part in map(_object, _list(content)) if part.get("type") in kinds]
    return [part["text"] for part in parts if _text(part.get("text")).strip()]


def _message(kind: str, content: str | list[Row]) -> Row:
    return {"type": kind, "message": {"role": kind, "content": content}}


def _tool_result(item: Row) -> Row:
    call_id = _text(item.get("call_id"))
    output = item.get("output")
    text = _text(output) or "\n".join(_texts(output, "input_text", "output_text", "text"))
    row = _message("user", [{"type": "tool_result", "tool_use_id": call_id, "content": text}])
    row["toolUseResult"] = {"call_id": call_id}
    return row


def _user_message(item: Row, session: Session) -> Row | None:
    texts = _texts(item.get("content"), "input_text")
    if not texts:
        return None
    row = _message("user", "\n".join(texts))
    metadata = _object(item.get("internal_chat_message_metadata_passthrough"))
    kinds = _list(metadata.get("content_item_kinds"))
    if item["type"] == "agent_message":
        # In a subagent's log this is its brief or a follow-up, so a prompt. In the root's it is
        # what a subagent sent back, which the harness delivers.
        from_harness = not session.sub
    else:
        from_harness = not all(kind in PERSON_KINDS for kind in kinds)
    if from_harness:
        row["isMeta"] = True
    return row


def _assistant_message(content: list[Row], session: Session) -> Row | None:
    if not content:
        return None
    row = _message("assistant", content)
    row["message"]["model"] = session.model
    return row


def _tool_name(item: Row) -> str:
    """Return a tool's name as a hook payload gives it: an MCP server and its tool joined by __."""
    namespace, name = _text(item.get("namespace")), _text(item.get("name"))
    return f"{namespace}__{name}" if namespace.startswith("mcp__") else namespace + name


def _command(tool_input: Row) -> str:
    command = tool_input.get("cmd") or tool_input.get("command")
    if isinstance(command, list):
        return shlex.join(str(word) for word in command)
    return _text(command)


def _tool_use(item: Row) -> Row:
    raw = _text(item.get("arguments") if item["type"] == "function_call" else item.get("input"))
    tool_input = {"input": raw}
    if item["type"] == "function_call":
        try:
            arguments = parse_json(raw)
        except (ValueError, RecursionError):
            arguments = None
        tool_input = arguments if isinstance(arguments, dict) else tool_input
    name = _tool_name(item)
    if name in SHELL_TOOLS:  # as Bash, so that a hook looking for an earlier shell call finds it
        name, tool_input = "Bash", {**tool_input, "command": _command(tool_input)}
    return {"type": "tool_use", "id": _text(item.get("call_id")), "name": name, "input": tool_input}


def _item_row(item: Row, session: Session) -> Row | None:
    """Return the row of a response item; developer text, reasoning and the like have none."""
    kind, role = item.get("type"), item.get("role")
    if kind in OUTPUT_TYPES:
        return _tool_result(item)
    if kind == "agent_message" or (kind == "message" and role == "user"):
        return _user_message(item, session)
    if kind == "message" and role == "assistant":
        texts = _texts(item.get("content"), "output_text")
        return _assistant_message([{"type": "text", "text": text} for text in texts], session)
    if kind in ("function_call", "custom_tool_call"):
        return _assistant_message([_tool_use(item)], session)
    return None


def _token_count(kind: object, item: Row) -> object:
    if kind == "token_usage_record":
        return item.get("usage")
    if kind == "event_msg" and item.get("type") == "token_count":
        return _object(item.get("info")).get("last_token_usage")
    return None


def convert(entry: Row, session: Session) -> Step:
    """Read one row of a Codex log."""
    kind, item = entry.get("type"), _object(entry.get("payload"))
    if kind == "turn_context":
        cwd, model = _text(item.get("cwd")), _text(item.get("model"))
        return Step(session._replace(cwd=cwd or session.cwd, model=model or session.model))
    count = _token_count(kind, item)
    if isinstance(count, dict):
        return Step(session._replace(usage=_usage(count)), counted=True)
    row = _item_row(item, session) if kind == "response_item" else None
    if row is None:
        return Step(session)
    return Step(
        session,
        {
            "type": row["type"],
            "isSidechain": False,
            "sessionId": session.root,
            "cwd": session.cwd,
            "timestamp": entry.get("timestamp"),
            "uuid": _text(item.get("id")) or _text(item.get("call_id")),
            **row,
        },
    )
