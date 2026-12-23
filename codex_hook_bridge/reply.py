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


def _refuse(event: str, reason: str) -> Answer:
    if event in STOP_EVENTS:  # Codex wants JSON here, and reads "block" as "keep going with this"
        return Answer(json.dumps({"decision": "block", "reason": reason}), "", 0)
    if event == "PreCompact":
        return Answer(json.dumps({"continue": False, "stopReason": reason}), "", 0)
    return Answer("", f"{reason}\n", 2)


def _proceed(event: str, context: str, message: str) -> Answer:
    fields: dict[str, Any] = {}
    if context and EVENTS[event].takes_context:
        fields["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": context}
    else:
        message = _joined([message, context])
    if message:
        fields["systemMessage"] = message
    return Answer(json.dumps(fields) if fields else "", "", 0)


def _decide(event: str, verdicts: Sequence[Verdict]) -> Answer:
    stop = _joined([verdict.stop for verdict in verdicts])
    refusal = _joined([verdict.refusal for verdict in verdicts])
    if stop and event in STOP_EVENTS:
        # Passed on as it is: a "block" here would ask for the opposite, to keep going.
        return Answer(json.dumps({"continue": False, "stopReason": stop}), "", 0)
    reason = _joined([refusal, stop])
    if reason and EVENTS[event].can_refuse:
        return _refuse(event, reason)
    context = _joined([verdict.context for verdict in verdicts])
    message = _joined([verdict.message for verdict in verdicts])
    return _proceed(event, context, _joined([message, reason]))  # a refusal of nothing is a warning


def reply(event: str, verdicts: Sequence[Verdict]) -> Answer:
    """Return one answer for what all the hooks of a call had to say."""
    answer = _decide(event, verdicts)
    failures = "".join(f"{verdict.failure}\n" for verdict in verdicts if verdict.failure)
    return answer._replace(stderr=answer.stderr + failures)
