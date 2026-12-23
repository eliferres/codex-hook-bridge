"""Read one hook's answer the way Claude Code reads it."""

from __future__ import annotations

from contextlib import suppress
from typing import Any, NamedTuple

from .display import notice
from .events import EVENTS, STOP_EVENTS
from .handlers import Handler
from .jsontext import parse_first, parse_json
from .runner import TIMED_OUT, Ending

ASK_NOTE = (
    "[the hook asked for approval; Codex hooks have no approval prompt, so the call is refused] "
)
NO_REASON = "blocked by hook"
UNREADABLE = "printed more JSON, or JSON nested deeper, than the bridge can read"
LEFT_OPEN = (
    "left a program running that holds its output open, so the call waited for more of it; "
    "redirect what that program prints"
)
NOT_STARTED = (126, 127)  # a shell's own exit codes for a command it could not run or find
MISSING_SCRIPT = ("no such file", "can't open")
# A JSON object without any of these is a line of a log, not an answer.
ANSWER_FIELDS = {
    "continue",
    "stopReason",
    "suppressOutput",
    "systemMessage",
    "decision",
    "reason",
    "hookSpecificOutput",
}


class Verdict(NamedTuple):
    """What one hook had to say: for each thing it can say, the text, or "" when it did not."""

    stop: str = ""  # continue: false, which ends the turn whatever else it decided
    refusal: str = ""
    context: str = ""  # for the model
    message: str = ""  # for the user
    failure: str = ""  # its run failed, and that stops nothing


def _first_text(*candidates: object) -> str:
    """Return the first candidate that is not blank; Codex ignores a refusal without a reason."""
    return next((str(text) for text in candidates if text and str(text).strip()), "")


def _is_log(text: str) -> bool:
    """Say whether text is JSON lines with no answer among them."""
    try:
        rows = [parse_json(line) for line in text.split("\n")]
    except ValueError:
        return False
    return not any(isinstance(row, dict) and ANSWER_FIELDS & row.keys() for row in rows)


def _decision(fields: dict[str, Any], specific: dict[str, Any]) -> str:
    """Return why a hook's JSON refuses, or "" when it does not."""
    permission = str(specific.get("permissionDecision") or "").lower()
    if permission in ("deny", "ask"):
        note = ASK_NOTE if permission == "ask" else ""
        reason = specific.get("permissionDecisionReason")
        return note + _first_text(reason, fields.get("reason"), permission)
    if str(fields.get("decision") or "").lower() == "block":
        return _first_text(fields.get("reason"), NO_REASON)
    return ""


def _spoken(fields: dict[str, Any]) -> Verdict:
    """Return what a hook's JSON says."""
    specific = fields.get("hookSpecificOutput")
    if not isinstance(specific, dict):
        specific = {}
    stops = fields.get("continue") is False
    return Verdict(
        stop=_first_text(fields.get("stopReason"), fields.get("reason"), "stopped by hook")
        if stops
        else "",
        refusal="" if stops else _decision(fields, specific),
        context=_first_text(specific.get("additionalContext")),
        message=_first_text(fields.get("systemMessage")),
    )


def _refusal_in_front(event: str, text: str) -> dict[str, Any]:
    """Return the JSON object that a text starts with if it stops or refuses, or else {}.

    A program that the hook left running may print after it, and that takes no refusal back.
    """
    with suppress(ValueError):
        fields: dict[str, Any] = parse_first(text)
        said = _spoken(fields)
        if said.stop or (said.refusal and EVENTS[event].can_refuse):
            return fields
    return {}


def _parse(event: str, ending: Ending) -> tuple[dict[str, Any], str, str]:
    """Sort a hook's stdout into its JSON fields, its plain text and what is wrong with it."""
    text = ending.stdout.strip()
    if not text.startswith("{"):
        return {}, text, ""
    try:
        return parse_json(text), "", ""
    except ValueError as error:
        problem = f"printed JSON that does not parse ({error})"
    refusal = _refusal_in_front(event, text)
    if refusal:
        return refusal, "", ""
    if ending.cut:
        return {}, "", UNREADABLE
    if not text.endswith("}") or _is_log(text):
        return {}, text, ""
    return {}, "", problem


def _script_missing(event: str, ending: Ending) -> bool:
    """Say whether an exit 2 comes from a script that is not there, as Python's does.

    Taken for a refusal, a wrong path in the settings would send the agent back to work at every
    stop. Claude Code makes the same exception, for the same events.
    """
    silent = event in STOP_EVENTS and not ending.stdout.strip()
    return silent and any(sign in ending.stderr.lower() for sign in MISSING_SCRIPT)


def _exit_failure(event: str, ending: Ending) -> str:
    """Return what an exit code says went wrong, or "" for a hook that did its work."""
    code = ending.exit_code
    if code == 0 or (code == 2 and not _script_missing(event, ending)):
        return ""
    what = "could not start" if code in (2, *NOT_STARTED) else f"exited {code}"
    detail = next(reversed(ending.stderr.strip().splitlines()), "")
    return f"{what}: {detail}" if detail else what


def _read(event: str, ending: Ending) -> tuple[Verdict, str]:
    """Return what a hook said and, if its run failed, what went wrong."""
    if ending.problem:
        return Verdict(), ending.problem
    fields, plain, garbled = _parse(event, ending)
    said = _spoken(fields)
    failure = _exit_failure(event, ending)
    if ending.exit_code == 2 and not failure and not said.stop:
        reason = said.refusal or _first_text(ending.stderr, ending.stdout, NO_REASON).strip()
        said = said._replace(refusal=reason)
    elif ending.exit_code == 0 and EVENTS[event].reads_plain_text:
        said = said._replace(context=said.context or plain)
    return said, garbled or failure


def _why_failure_refuses(event: str, hook: Handler, failure: str) -> str:
    """Return why a failed run refuses the call, or "" when it does not, as is usual."""
    # At a stop a refusal would only keep the session going; elsewhere there may be none to give.
    if event in STOP_EVENTS or not EVENTS[event].can_refuse:
        return ""
    if failure == UNREADABLE:
        return "it may have refused the call"
    return 'refused because its onFailure is "block"' if failure and hook.must_pass else ""


def read_verdict(event: str, hook: Handler, ending: Ending) -> Verdict:
    """Return what a hook said, given how its run ended."""
    try:
        said, failure = _read(event, ending)
    except RecursionError:  # what it printed is lost, but not its exit code
        said, failure = _read(event, ending._replace(stdout=""))[0], UNREADABLE
    why = _why_failure_refuses(event, hook, failure)
    if why and not (said.stop or said.refusal):
        return said._replace(refusal=notice(f"{hook.name} {failure}; {why}"))
    if any(said):  # what it said decides, whatever its exit code
        return said
    if not failure:
        return Verdict(failure=notice(f"{hook.name} {LEFT_OPEN}")) if ending.left_open else said
    timed_out = failure == TIMED_OUT
    tail = "treated as a non-blocking error" if timed_out else "the call was not blocked"
    return Verdict(failure=notice(f"{hook.name} {failure}; {tail}"))
