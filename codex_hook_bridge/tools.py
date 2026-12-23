"""What each Codex tool becomes, by the name Codex gives it."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from typing import Any

from .calls import Call, Untranslatable
from .code_mode import code_mode_calls
from .patches import BEGIN, patch_calls
from .paths import absolute
from .shell import shell_calls

# The longest shell command read, in characters. Reading takes time in proportion to the
# length, and the hooks' time budget runs from the moment the bridge starts; a command too
# long to read in time is refused, never let through unread.
COMMAND_MAX = 1_000_000

_CONNECTOR = "mcp__codex_apps__"
_APPS = ("google_drive", "gmail", "slack", "github", "figma", "docusign", "sites")

Input = dict[str, Any]


def calls_of(tool: str, tool_input: Input, cwd: str) -> list[Call]:
    """Return the Claude Code calls one Codex tool call amounts to.

    MCP tools keep their names, and a tool not known here passes through as itself.
    """
    if tool.startswith(_CONNECTOR):
        return [Call(_connector_name(tool), tool_input)]
    translated = _TOOLS.get(tool)
    return translated(tool, tool_input, cwd) if translated else [Call(tool, tool_input)]


def _read_command(command: str, cwd: str) -> list[Call]:
    if len(command) > COMMAND_MAX:
        raise Untranslatable(
            f"this command is {len(command)} characters long; the bridge reads up to "
            f"{COMMAND_MAX} in its time budget, so it was refused unread. "
            "Split it into shorter commands."
        )
    if command.lstrip().startswith(BEGIN):
        return patch_calls(command, cwd)
    return shell_calls(command, cwd)


def _shell(tool: str, tool_input: Input, cwd: str) -> list[Call]:
    command = _command(tool_input)
    if command:
        return _read_command(command, cwd)
    # A patch under a key not read here passes through as itself, so a hook that matches
    # every tool still judges it.
    return [Call(tool if tool == "apply_patch" else "Bash", tool_input)]


def _typed(_: str, tool_input: Input, cwd: str) -> list[Call]:
    """Read what is typed into a running shell as a command like any other."""
    text = _text(tool_input.get("chars"))
    return _read_command(text, cwd) if text else []


def _command(tool_input: Input) -> str:
    """Return the command text of a shell call; local_shell may nest it in `action`.

    An argv list is joined with shell quoting, so `["bash", "-lc", "a && b"]` reads as one
    script, not as two commands.
    """
    action = tool_input.get("action")
    for source in (tool_input, action if isinstance(action, dict) else {}):
        for key in ("command", "cmd", "script"):
            value = source.get(key)
            if isinstance(value, list):
                value = shlex.join(map(str, value))
            if isinstance(value, str) and value:
                return value
    return ""


def _code(tool: str, tool_input: Input, cwd: str) -> list[Call]:
    code = _text(tool_input.get("code") or tool_input.get("input") or _command(tool_input))
    if len(code) > COMMAND_MAX:
        raise Untranslatable(
            f"this script is {len(code)} characters long; the bridge reads up to {COMMAND_MAX} "
            "in its time budget, so it was refused unread. Split it into shorter scripts."
        )
    return code_mode_calls(code, cwd) or [Call(tool, tool_input)]


def _image(_: str, tool_input: Input, cwd: str) -> list[Call]:
    return [Call("Read", {"file_path": absolute(tool_input.get("path") or "", cwd)})]


def _search(_: str, tool_input: Input, __: str) -> list[Call]:
    asked = _items(tool_input.get("search_query")) + _items(tool_input.get("image_query"))
    queries = [str(item["q"]) for item in asked if isinstance(item, dict) and item.get("q")]
    pages = [page for page in map(_page, _items(tool_input.get("open"))) if page]
    searches = [Call("WebSearch", {"query": " | ".join(queries)})] if queries or not pages else []
    return searches + [Call("WebFetch", {"url": page, "prompt": ""}) for page in pages]


def _page(opened: dict[str, Any] | str) -> str:
    """Return the address of a page to open, or "" for the number of a search result."""
    page = opened if isinstance(opened, str) else str(opened.get("ref_id") or "")
    return page if page.startswith("http") else ""


def _questions(_: str, tool_input: Input, __: str) -> list[Call]:
    questions = [
        {
            "question": str(item.get("question") or item.get("title") or ""),
            "header": str(item.get("header") or item.get("id") or "")[:12],
            "options": [_option(option) for option in _items(item.get("options"))],
        }
        for item in _items(tool_input.get("questions"))
        if isinstance(item, dict)
    ]
    return [Call("AskUserQuestion", {"questions": questions})]


def _option(option: dict[str, Any] | str) -> dict[str, str]:
    if isinstance(option, str):
        return {"label": option, "description": ""}
    return {key: str(option.get(key, "")) for key in ("label", "description")}


def _agent(_: str, tool_input: Input, __: str) -> list[Call]:
    agent = {
        "subagent_type": str(tool_input.get("agent_type") or "general-purpose"),
        "model": str(tool_input.get("model") or ""),
        "prompt": _text(tool_input.get("message") or tool_input.get("prompt")),
        "description": str(tool_input.get("task_name") or ""),
    }
    return [Call("Agent", agent)]


def _message(_: str, tool_input: Input, __: str) -> list[Call]:
    message = _text(tool_input.get("message"))
    return [Call("SendMessage", {"to": str(tool_input.get("target") or ""), "message": message})]


def _text(value: object) -> str:
    """Return a message or brief as text, out of whatever Codex wrapped it in."""
    if isinstance(value, list):
        return "\n".join(map(_text, value))
    if isinstance(value, dict):
        return _text(value.get("text") or value.get("content") or value.get("message"))
    return "" if value is None else str(value)


def _items(value: object) -> list[dict[str, Any] | str]:
    """Return the dicts and strings in `value`; anything else is dropped, never raised on."""
    items = value if isinstance(value, list) else [value]
    return [item for item in items if isinstance(item, (dict, str))]


def _connector_name(tool: str) -> str:
    """Write a connector's tool in the `mcp__codex_apps__<app>__<leaf>` form.

    Codex writes that form in hook payloads and `mcp__codex_apps__<app>_<leaf>` in session
    logs. One form keeps one matcher working, and it is the one Claude Code gives MCP tools.
    """
    rest = tool[len(_CONNECTOR) :]
    app = next((app for app in _APPS if rest.startswith(f"{app}_")), "")
    if "__" in rest or not app:
        return tool
    return f"{_CONNECTOR}{app}__{rest[len(app) + 1 :]}"


_TOOLS: dict[str, Callable[[str, Input, str], list[Call]]] = {
    **dict.fromkeys(("Bash", "exec_command", "shell", "local_shell", "apply_patch"), _shell),
    "write_stdin": _typed,
    "exec": _code,
    "view_image": _image,
    **dict.fromkeys(("web_search", "webrun", "web__run"), _search),
    **dict.fromkeys(("request_user_input", "request_user_input_async"), _questions),
    **dict.fromkeys(("spawn_agent", "collaborationspawn_agent"), _agent),
    **dict.fromkeys(("send_message", "followup_task"), _message),
    **dict.fromkeys(("collaborationsend_message", "collaborationfollowup_task"), _message),
}
