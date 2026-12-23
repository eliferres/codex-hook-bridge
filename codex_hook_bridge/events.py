"""The hook events Codex and Claude Code share, and what a hook's answer can do on each."""

from __future__ import annotations

from typing import NamedTuple

DEFAULT_BUDGET = 25.0  # seconds for all hooks of one call, inside Codex's 30-second hook timeout
SESSION_END_BUDGET = 2.5  # Codex allows SessionEnd hooks three seconds at most


class Event(NamedTuple):
    """How one event is bridged."""

    matched_on: str = ""  # the payload field a matcher is tested against; "" takes no matcher
    can_refuse: bool = False  # elsewhere Claude Code shows an exit-2 message and carries on
    takes_context: bool = False  # Codex accepts hookSpecificOutput.additionalContext here
    reads_plain_text: bool = False  # Claude Code gives a hook's plain stdout to the model here


EVENTS = {
    "PreToolUse": Event("tool_name", can_refuse=True, takes_context=True),
    "PostToolUse": Event("tool_name", can_refuse=True, takes_context=True),
    "SessionStart": Event("source", takes_context=True, reads_plain_text=True),
    "SessionEnd": Event("reason"),
    "PreCompact": Event("trigger", can_refuse=True),
    "PostCompact": Event("trigger"),
    "SubagentStart": Event("agent_type", takes_context=True),
    "SubagentStop": Event("agent_type", can_refuse=True),
    "UserPromptSubmit": Event(can_refuse=True, takes_context=True, reads_plain_text=True),
    "Stop": Event(can_refuse=True),
}
TOOL_EVENTS = ("PreToolUse", "PostToolUse")
# To refuse one of these is to send the agent back to work, so only a hook may do it: a refusal of
# the bridge's own would come back at every stop and never let the session end.
STOP_EVENTS = ("Stop", "SubagentStop")


def time_allowed(event: str, budget: float) -> float:
    """Return the seconds all hooks of one call have together."""
    return min(budget, SESSION_END_BUDGET) if event == "SessionEnd" else budget
