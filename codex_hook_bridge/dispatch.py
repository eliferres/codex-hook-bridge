"""Put a Codex call before the Claude Code hooks it matches, and answer Codex for them."""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Iterator, Sequence
from typing import Any, NamedTuple

from .display import notice
from .events import DEFAULT_BUDGET, EVENTS, STOP_EVENTS, TOOL_EVENTS, time_allowed
from .handlers import Handler, read_handler
from .reply import Answer, reply
from .runner import Ending, HookRunner, Job
from .settings import Route
from .timelimit import OutOfTime, time_limit
from .translate import Untranslatable, matcher_error, matcher_fits, translate
from .verdict import Verdict, read_verdict

DEFAULT_TIMEOUT = 600.0  # seconds, Claude Code's own for a command hook


class _Unjudged(Exception):
    """The call could not be put before its hooks."""


class _Run(NamedTuple):
    """One hook to run over one Claude Code payload."""

    hook: Handler
    payload: dict[str, Any]


def _unjudged(event: str, reason: str) -> Verdict:
    """Refuse a call no hook could judge: let through, it would be a call no guard has checked."""
    if event in STOP_EVENTS:  # there a refusal would only keep the session going
        return Verdict(failure=notice(reason))
    return Verdict(refusal=notice(reason))


def _matcher_problems(event: str, routes: Sequence[Route]) -> list[Verdict]:
    """List the matchers Python cannot evaluate; nothing fits them, so their hooks do not run."""
    if not EVENTS[event].matched_on:
        return []
    problems = []
    for matcher in dict.fromkeys(route.matcher for route in routes):
        error = matcher_error(matcher)
        if error:
            what = f"matcher {matcher!r} is not a regular expression Python can evaluate ({error})"
            problems.append(Verdict(failure=notice(f"{what}; its hooks did not run")))
    return problems


def _named_hook(route: Route) -> Handler:
    hook = read_handler(route.handler)
    return hook if hook.name else hook._replace(name=f"a hook in {route.source}")


def _hooks_for(
    event: str, call: dict[str, Any], hooks: Sequence[tuple[str, Handler]]
) -> list[Handler]:
    """Return the command hooks whose matcher fits a call, each one once."""
    field = EVENTS[event].matched_on
    value = str(call.get(field) or "")
    fitting = [hook for matcher, hook in hooks if not field or matcher_fits(matcher, value)]
    return [hook for hook in dict.fromkeys(fitting) if hook.kind == "command"]


def _matching_runs(event: str, payload: dict[str, Any], routes: Sequence[Route]) -> list[_Run]:
    """Pair every hook with each payload it matches.

    A tool call is translated first, and each payload that gives meets the hooks for its own tool
    name, so every file a patch touches is judged. The same handler never runs twice on one
    payload, which is how Claude Code treats a handler defined in two settings files.
    """
    hooks = [(route.matcher, _named_hook(route)) for route in routes]
    calls = translate(payload) if event in TOOL_EVENTS else [payload]
    return [_Run(hook, call) for call in calls for hook in _hooks_for(event, call, hooks)]


def _plan(
    event: str, payload: dict[str, Any], routes: Sequence[Route], seconds: float
) -> tuple[list[_Run], list[Verdict]]:
    """Work out which hooks to run, and what is wrong with the matchers of the others."""
    try:
        with time_limit(seconds):
            return _matching_runs(event, payload, routes), _matcher_problems(event, routes)
    except Untranslatable as error:
        raise _Unjudged(str(error)) from None
    except OutOfTime:
        raise _Unjudged("the call takes longer to read than its hooks have to run") from None
    except Exception as error:  # whatever went wrong, the call must not pass unread
        what = f"{type(error).__name__}: {error}"
        raise _Unjudged(f"the call could not be read ({what})") from error


def _call_folder(payload: dict[str, Any]) -> str:
    """Return the payload's cwd, or "" when no environment variable could hold it."""
    folder = str(payload.get("cwd") or "")
    try:
        return "" if b"\0" in os.fsencode(folder) else folder
    except UnicodeEncodeError:
        return ""


def _environment(project: str) -> dict[str, str]:
    """Return the environment of a hook: the bridge's own and two variables more.

    CLAUDE_PROJECT_DIR is the project folder, as in Claude Code. CODEX_HOOK_BRIDGE lets a hook know
    that it runs under Codex.
    """
    env = {**os.environ, "CODEX_HOOK_BRIDGE": "1"}
    if project:
        env["CLAUDE_PROJECT_DIR"] = project
    return env


def _jobs(runs: Sequence[_Run], project: str) -> Iterator[Job]:
    """Prepare each run when its turn comes; the payloads of a large call fill memory at once."""
    shell = shutil.which("bash") or "/bin/sh"
    for hook, payload in runs:
        if hook.args is None:
            argv = [shell, "-c", hook.command]
        else:  # no shell to expand Claude Code's placeholder for the project folder
            words = (hook.command, *hook.args)
            argv = [word.replace("${CLAUDE_PROJECT_DIR}", project) for word in words]
        text = json.dumps(payload, ensure_ascii=False)
        # Half of a surrogate pair is not UTF-8; backslashreplace writes it as JSON's own escape.
        yield Job(argv, text.encode("utf-8", "backslashreplace"), hook.timeout or DEFAULT_TIMEOUT)


def _judge(event: str, runs: Sequence[_Run], deadline: float, project: str) -> list[Verdict]:
    """Run the hooks, and return what each one had to say."""
    broken = [run.hook for run in runs if run.hook.problem]
    runs = [run for run in runs if not run.hook.problem]
    runner = HookRunner(_environment(project), deadline)
    try:
        endings = runner.run(_jobs(runs, project))
    except RecursionError:
        raise _Unjudged("the call is nested too deep to hand to its hooks") from None
    verdicts = [read_verdict(event, runs[place].hook, endings[place]) for place in sorted(endings)]
    verdicts += [
        read_verdict(event, hook, Ending(problem=f"could not start: {hook.problem}"))
        for hook in broken
    ]
    missing = len(runs) - len(endings)
    if missing:
        why = "the bridge was interrupted" if runner.interrupted else "the call's time ran out"
        reason = f"{why} before {missing} of {len(runs)} hook runs could answer"
        verdicts.append(_unjudged(event, reason))
    return verdicts


def run_hook(
    payload: dict[str, Any],
    routes: Sequence[Route],
    budget: float = DEFAULT_BUDGET,
    project_dir: str = "",
    problems: Sequence[str] = (),
) -> Answer:
    """Run every hook a Codex payload matches, inside `budget` seconds, and return the reply.

    Hooks see `project_dir` as their project, or without one the payload's cwd. The reply also
    names the `problems` that were found on the way here. For the main thread only.
    """
    event = str(payload.get("hook_event_name") or "")
    routes = [route for route in routes if route.event == event]
    failures = [Verdict(failure=notice(problem)) for problem in problems]
    if event not in EVENTS or not routes:
        return reply(event, failures)
    deadline = time.monotonic() + time_allowed(event, budget)
    try:
        runs, unfit = _plan(event, payload, routes, deadline - time.monotonic())
        verdicts = _judge(event, runs, deadline, project_dir or _call_folder(payload)) + unfit
    except _Unjudged as error:
        verdicts = [_unjudged(event, str(error))]
    return reply(event, verdicts + failures)
