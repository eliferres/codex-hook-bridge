"""Write the bridge's reply in the shape Codex documents for each event."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, NamedTuple

from .events import EVENTS, STOP_EVENTS
from .verdict import Verdict


class Answer(NamedTuple):
    """What the bridge hands back to Codex."""

    stdout: str
    stderr: str
    exit_code: int


def _joined(texts: Sequence[str]) -> str:
    return "\n\n".join(text for text in texts if text)


def _refusal(event: str, reason: str) -> tuple[str, dict[str, Any]]:
    if event in STOP_EVENTS:  # Codex wants JSON here, and reads "block" as "keep going with this"
        return "", {"decision": "block", "reason": reason}
    if event == "PreCompact":
        return "", {"continue": False, "stopReason": reason}
    return reason, {}


def _go_ahead(event: str, context: str, message: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if context and EVENTS[event].takes_context:
        fields["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": context}
    else:
        message = _joined([message, context])
    if message:
        fields["systemMessage"] = message
    return fields


def _decide(event: str, verdicts: Sequence[Verdict]) -> tuple[str, dict[str, Any]]:
    """Return the reason to exit 2 with, or "" and the fields of an answer in JSON."""
    said = Verdict(*map(_joined, zip(*verdicts)))  # each thing the hooks said, put together
    halt = {"continue": False, "stopReason": said.stop} if said.stop else {}
    if halt and event in STOP_EVENTS:
        # Passed on as it is: a "block" here would ask for the opposite, to keep going.
        return "", halt
    reason = _joined([said.refusal, said.stop])
    if reason and EVENTS[event].can_refuse:
        return _refusal(event, reason)
    if halt and event == "SessionStart":  # no tool or prompt to refuse, but a turn to end
        return "", {**_go_ahead(event, said.context, _joined([said.message, said.refusal])), **halt}
    # A refusal where there is nothing to refuse is a warning.
    return "", _go_ahead(event, said.context, _joined([said.message, reason]))


def reply(event: str, verdicts: Sequence[Verdict]) -> Answer:
    """Return one answer for what all the hooks of a call had to say.

    What went wrong is always on stderr. Codex shows that for a refusal only, so when the call goes
    ahead it is in the message to the user as well.
    """
    reason, fields = _decide(event, verdicts)
    failures = "\n".join(verdict.failure for verdict in verdicts if verdict.failure)
    stderr = "".join(f"{text}\n" for text in (reason, failures) if text)
    if reason:
        return Answer("", stderr, 2)
    if failures:
        fields["systemMessage"] = _joined([fields.get("systemMessage", ""), failures])
    return Answer(json.dumps(fields) if fields else "", stderr, 0)
