"""Rows of a Codex session log, for the tests that read one."""

from __future__ import annotations

import json
from typing import Any

Row = dict[str, Any]
WHEN = "2026-01-01T10:00:00.000Z"


def row(kind: str, payload: object) -> Row:
    return {"timestamp": WHEN, "type": kind, "payload": payload}


def meta(own: str, root: str = "", parent: str = "") -> Row:
    ids = {"id": own, "session_id": root or own, "cwd": "/work/app"}
    return row("session_meta", {**ids, "parent_thread_id": parent} if parent else ids)


def user(text: str, *kinds: str) -> Row:
    """A user message; the kinds say what its parts are, text a person typed by default."""
    message = {
        "type": "message",
        "role": "user",
        "id": "u1",
        "content": [{"type": "input_text", "text": text}],
        "internal_chat_message_metadata_passthrough": {
            "content_item_kinds": list(kinds or ("user.text",))
        },
    }
    return row("response_item", message)


def assistant(*texts: str) -> Row:
    content = [{"type": "output_text", "text": text} for text in texts]
    message = {"type": "message", "role": "assistant", "id": "m1", "content": content}
    return row("response_item", message)


def brief(text: str) -> Row:
    """A message one agent sends another."""
    content = [{"type": "input_text", "text": text}]
    return row("response_item", {"type": "agent_message", "content": content})


def call(name: str, arguments: object, call_id: str = "c1", **fields: str) -> Row:
    """A function call; arguments that are not text are sent as JSON, as Codex does."""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    item = {"type": "function_call", "name": name, "arguments": raw, "call_id": call_id}
    return row("response_item", {**item, **fields})


def output(call_id: str, result: object) -> Row:
    item = {"type": "function_call_output", "call_id": call_id, "output": result}
    return row("response_item", item)


def usage(total: int, cached: int = 0) -> Row:
    counts = {"input_tokens": total, "cached_input_tokens": cached, "output_tokens": 100}
    return row("token_usage_record", {"usage": counts})
