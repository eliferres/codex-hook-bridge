"""Tell whether a Codex session can reach a hook, and why not when it cannot."""

from __future__ import annotations

from typing import NamedTuple

from .events import EVENTS, TOOL_EVENTS
from .handlers import Handler
from .translate import CLAUDE_TOOLS, MATCH_ALL, matcher_error, matcher_fits

REACHED, UNREACHABLE, UNACCOUNTED = "reached", "unreachable", "unaccounted"

# Claude Code events with no Codex counterpart, and why.
CLAUDE_ONLY_EVENTS = {
    "Notification": "Codex fires no notification event",
    "PermissionRequest": "Codex has a PermissionRequest event, but the bridge does not carry "
    "approval decisions",
    "Interrupt": "Codex has an Interrupt event, but the bridge does not carry it",
    "PermissionDenied": "Codex fires no event after a denied permission",
    "PostToolUseFailure": "Codex has no separate failure event; a failed shell call still runs "
    "PostToolUse",
    "PostToolBatch": "Codex fires no event after a batch of tool calls",
    "Setup": "Codex has no setup run",
    "InstructionsLoaded": "Codex fires no event when it loads instruction files",
    "UserPromptExpansion": "Codex fires no event when a slash command expands",
    "PreSkillShellCommand": "Codex runs no commands when it loads a skill",
    "MessageDisplay": "Codex fires no event when a message is displayed",
    "StopFailure": "Codex fires no event when a turn fails",
    "TeammateIdle": "Codex has no agent teams",
    "TaskCreated": "Codex has no task list events",
    "TaskCompleted": "Codex has no task list events",
    "ConfigChange": "Codex fires no event when configuration changes",
    "CwdChanged": "Codex fires no event when the working directory changes",
    "DirectoryAdded": "Codex fires no event when a directory is added",
    "FileChanged": "Codex does not watch files for hooks",
    "WorktreeCreate": "Codex fires no worktree events",
    "WorktreeRemove": "Codex fires no worktree events",
    "PreModelSwitch": "Codex fires no event when the model changes",
    "PostModelSwitch": "Codex fires no event when the model changes",
    "Elicitation": "Codex fires no event for MCP elicitation",
    "ElicitationResult": "Codex fires no event for MCP elicitation",
}

# Claude Code tools that no Codex call is translated to, and why.
CLAUDE_ONLY_TOOLS = {
    "Glob": "Codex searches through its shell, so a search reaches Bash hooks instead",
    "Grep": "Codex searches through its shell, so a search reaches Bash hooks instead",
    "PowerShell": "Codex reports every shell call as Bash",
    "NotebookEdit": "Codex edits notebooks with apply_patch, which reaches Write and Edit hooks",
    "ExitPlanMode": "Codex plan mode is a setting, not a tool call a hook sees",
    "Skill": "Codex reads skills as files, or with tools that pass through under their own names",
    "TodoWrite": "Codex keeps its plan with update_plan, which passes through under its own name",
    "Workflow": "Codex has no workflow tool",
    "MultiEdit": "MultiEdit is no longer a Claude Code tool; each patch hunk arrives as an Edit",
}


class Reach(NamedTuple):
    """Whether a hook is reached, and the reason or the way."""

    status: str
    reason: str


def _tool_reach(matcher: str) -> Reach:
    if matcher in MATCH_ALL:
        return Reach(REACHED, "every Codex tool call")
    tools = [tool for tool in CLAUDE_TOOLS if matcher_fits(matcher, tool)]
    if tools:
        return Reach(REACHED, f"via {', '.join(tools)}")
    if "mcp__" in matcher:
        return Reach(
            REACHED,
            "MCP tools keep their names under Codex, when the same server is configured there",
        )
    reasons = [why for tool, why in CLAUDE_ONLY_TOOLS.items() if matcher_fits(matcher, tool)]
    if reasons:
        return Reach(UNREACHABLE, "; ".join(dict.fromkeys(reasons)))
    return Reach(UNACCOUNTED, "matches no tool a Codex call is translated to")


def reach(event: str, matcher: str, hook: Handler) -> Reach:
    """Tell whether anything Codex does arrives at a hook."""
    if event in CLAUDE_ONLY_EVENTS:
        return Reach(UNREACHABLE, CLAUDE_ONLY_EVENTS[event])
    if event not in EVENTS:
        return Reach(UNACCOUNTED, f"{event} is not a hook event this tool knows")
    if hook.kind != "command":
        return Reach(
            UNREACHABLE, f"the bridge runs command hooks only; {hook.kind} hooks are skipped"
        )
    if hook.problem:
        return Reach(UNACCOUNTED, f"{hook.problem}, so it never runs")
    error = matcher_error(matcher) if EVENTS[event].matched_on else ""
    if error:
        return Reach(
            UNACCOUNTED,
            f"matcher is not a regular expression Python can evaluate ({error}), "
            "so its hooks never run under the bridge",
        )
    return _tool_reach(matcher) if event in TOOL_EVENTS else Reach(REACHED, f"Codex fires {event}")
