"""Account for every Claude Code hook route: does a Codex session reach it, and if not, who says so.

Every route in the settings gets one status:

  reached      a Codex call or event arrives at it through the bridge
  unreachable  it cannot be reached, for a reason this tool knows (an event Codex never fires, a
               Claude Code tool with no Codex twin, a handler type the bridge does not run)
  over-budget  it is reached, but its timeout is longer than the bridge's time budget, so a run
               that long is stopped and the call proceeds
  accepted     it cannot be reached, or is over budget, and the accept file says why
  unaccounted  none of the above: nobody has said what happens to it

An accept file entry that a Codex call can in fact reach, or that names a route no longer in the
settings, is reported too, so the file cannot quietly go stale.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from typing import NamedTuple, TypedDict

from .display import one_line
from .events import DEFAULT_BUDGET, time_allowed
from .handlers import Handler, read_handler
from .reach import REACHED, UNACCOUNTED, UNREACHABLE, Reach, reach
from .settings import Route, SettingsError, read_json

OVER_BUDGET, ACCEPTED, STALE, GONE = "over-budget", "accepted", "stale-acceptance", "gone"
STATUSES = (REACHED, UNREACHABLE, ACCEPTED, OVER_BUDGET, UNACCOUNTED, STALE, GONE)
FAILING = (OVER_BUDGET, UNACCOUNTED, STALE, GONE)
# Hooks Claude Code also runs that the bridge does not read.
NOT_READ = ["managed policy settings", "plugin hooks", "skill and subagent frontmatter hooks"]


class Finding(NamedTuple):
    """One route of the settings or the accept file, and what became of it."""

    status: str
    event: str
    matcher: str
    command: str
    reason: str
    source: str


class Acceptance(TypedDict):
    """An entry of the accept file: a route, and why it need not be reached."""

    event: str
    matcher: str | None
    command: str
    reason: str


class _Key(NamedTuple):
    """What tells one route from another, in the settings and in the accept file."""

    event: str
    matcher: str
    command: str


def _over_budget(event: str, hook: Handler, budget: float) -> str:
    """Return why a hook's own timeout outlasts the bridge's budget, or "".

    A hook with no timeout is not flagged: it has the budget to finish in, like any other, and only
    one that says it needs longer is cut short.
    """
    allowed = time_allowed(event, budget)
    if hook.timeout is None or hook.timeout <= allowed:
        return ""
    return (
        f"its timeout is {hook.timeout:g}s but the bridge gives all hooks of one call "
        f"{allowed:g}s; a run that long is stopped and the call proceeds as if the hook had "
        "allowed it"
    )


def _is_entry(entry: object) -> bool:
    """Say whether an accept file entry has the fields it needs, each of the right type."""
    if not isinstance(entry, dict) or not isinstance(entry.get("matcher"), (str, type(None))):
        return False
    texts = [entry.get(field) for field in ("event", "command", "reason")]
    return all(isinstance(text, str) for text in texts) and bool(str(entry["reason"]).strip())


def load_accepted(path: str) -> list[Acceptance]:
    """Read the accept file, a JSON list of {event, matcher, command, reason}."""
    entries = read_json(path, pipe_allowed=True)
    if not isinstance(entries, list) or not all(_is_entry(entry) for entry in entries):
        raise SettingsError(
            f"{path} must be a JSON list of objects with event, matcher, command and reason"
        )
    for key, times in Counter(_entry_key(entry) for entry in entries).items():
        if times > 1:
            raise SettingsError(f"{path} accepts {_title(key)} {times} times")
    return entries


def _entry_key(entry: Acceptance) -> _Key:
    return _Key(entry["event"], entry.get("matcher") or "", entry["command"])


def _title(route: _Key | Finding) -> str:
    matcher = f" [{route.matcher}]" if route.matcher else ""
    return f"{route.event}{matcher}: {route.command}"


def _found(event: str, matcher: str, hook: Handler, budget: float) -> Reach:
    found = reach(event, matcher, hook)
    late = _over_budget(event, hook, budget) if found.status == REACHED else ""
    return Reach(OVER_BUDGET, late) if late else found


def check(
    routes: Sequence[Route],
    accepted: Sequence[Acceptance] | None = None,
    budget: float = DEFAULT_BUDGET,
) -> list[Finding]:
    """Return one finding per route, in settings order, then one per acceptance that is gone.

    `budget` is the hook command's --budget.
    """
    reasons = {_entry_key(entry): entry["reason"] for entry in accepted or []}
    findings = []
    present = set()
    for route in routes:
        hook = read_handler(route.handler)
        key = _Key(route.event, route.matcher, hook.name)
        status, reason = _found(route.event, route.matcher, hook, budget)
        if key in reasons and status == REACHED:
            status = STALE
            reason = f"accepted as unreachable, but Codex reaches it ({reason})"
        elif key in reasons:
            status, reason = ACCEPTED, reasons[key]
        present.add(key)
        findings.append(Finding(status, *key, reason, route.source))
    gone = "in the accept file but not in the settings"
    return findings + [Finding(GONE, *key, gone, "") for key in reasons if key not in present]


def failed(findings: Sequence[Finding]) -> bool:
    """Say whether any route is unaccounted or over budget, or the accept file has drifted."""
    return any(finding.status in FAILING for finding in findings)


def render(findings: Sequence[Finding]) -> str:
    """Return the report for people: two lines per route, then a count."""
    lines = []
    for finding in findings:
        label = finding.status.upper() if finding.status in FAILING else finding.status
        lines += [f"{label:<12} {_title(finding)}", f"{'':<12} {finding.reason}"]
    counts = Counter(finding.status for finding in findings)
    summary = ", ".join(f"{counts[status]} {status}" for status in STATUSES if counts[status])
    total = len(findings) - counts[GONE]
    lines.append(
        f"{total} route{'' if total == 1 else 's'}: {summary or 'none'} "
        "(managed-policy and plugin hooks are not read)"
    )
    # A command is any text the settings hold; it must not be able to draw lines of its own.
    return "\n".join(one_line(line) for line in lines)


def as_json(findings: Sequence[Finding]) -> str:
    """Return the report as JSON."""
    report = {
        "routes": [finding._asdict() for finding in findings],
        "ok": not failed(findings),
        "not_read": NOT_READ,
    }
    return json.dumps(report, indent=2)
