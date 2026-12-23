"""Command line: `hook` (installed in Codex), `translate` (inspect), `parity` (audit)."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any, NoReturn, TextIO

from . import parity
from .dispatch import run_hook
from .display import PROG, notice, one_line
from .events import DEFAULT_BUDGET, time_allowed
from .jsontext import parse_json
from .settings import SettingsError, load_routes
from .timelimit import OutOfTime, time_limit
from .transcript import default_state_dir, mirror
from .translate import Untranslatable, translate
from .version import __version__

COMMANDS = ("hook", "translate", "parity")
COPY_TIME = 5.0  # seconds at most to bring the copy of the session log up to date
# The part of a tool's input that says most about it, where that is not a file_path.
TELLING_FIELDS = {
    "Bash": "command",
    "WebSearch": "query",
    "WebFetch": "url",
    "Agent": "subagent_type",
}


class UsageError(Exception):
    """Bad input on the command line or stdin."""


class _Parser(argparse.ArgumentParser):
    """A parser that raises where argparse would exit with 2, which Codex reads as a refusal."""

    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _write(stream: TextIO | None, text: str) -> None:
    """Write to a stream nobody may be reading: the exit code has to get out either way."""
    if stream is None or not text:  # Python has no stream object for one that started closed
        return
    encoding = stream.encoding or "utf-8"
    try:
        stream.write(text.encode(encoding, "backslashreplace").decode(encoding))
        stream.flush()
    except OSError:
        # Python flushes once more as it exits, and would turn a second failure into exit 120.
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())


def _complain(problem: str) -> None:
    _write(sys.stderr, notice(problem) + "\n")


def _read_payload() -> dict[str, Any]:
    # Python has no stream object for a stdin that started closed; read it as an empty one.
    raw = getattr(sys.stdin, "buffer", sys.stdin).read() if sys.stdin else ""
    text = raw if isinstance(raw, str) else raw.decode("utf-8-sig", "replace")
    try:
        payload = parse_json(text)
    except ValueError as error:
        raise UsageError(f"stdin is not JSON: {error}") from None
    if not isinstance(payload, dict):
        raise UsageError("stdin is not a JSON object")
    return payload


def _project_dir(args: argparse.Namespace) -> str:
    """Return the project whose settings apply: the folder the session, and so this, runs in.

    A payload's cwd may be another folder, the one its call runs in. Reading settings there would
    leave out the project's own guards, and run hooks nobody has agreed to.
    """
    if args.project_dir:
        return str(args.project_dir)
    try:
        return os.getcwd()
    except OSError:  # it has been deleted
        return ""


def cmd_hook(args: argparse.Namespace) -> int:
    """Answer one Codex hook call: payload on stdin, reply on stdout, stderr and the exit code."""
    started = time.monotonic()
    project = _project_dir(args)
    skipped: list[str] = []
    try:
        with time_limit(args.budget):
            payload = _read_payload()
            routes = load_routes(args.settings, project, skipped)
    except OutOfTime:
        raise UsageError("the payload or the settings took too long to arrive") from None
    event = payload["hook_event_name"] = str(payload.get("hook_event_name") or args.event or "")
    if not event:
        raise UsageError("the payload names no event; name it with --event")
    deadline = started + time_allowed(event, args.budget)
    copy_time = min(COPY_TIME, (deadline - time.monotonic()) / 5)  # the hooks need the rest
    transcript = mirror(payload, args.state_dir, copy_time)
    if transcript:
        payload["transcript_path"] = transcript
    answer = run_hook(
        payload,
        routes,
        budget=deadline - time.monotonic(),
        project_dir=project,
        # Named, never silent, but the guards in the other files still run.
        problems=[f"{problem}; that file's hooks did not run" for problem in skipped],
    )
    _write(sys.stdout, f"{answer.stdout}\n" if answer.stdout else "")
    _write(sys.stderr, answer.stderr)
    return answer.exit_code


def _summary(payload: dict[str, Any]) -> str:
    """Return one readable line for a translated payload."""
    name = str(payload.get("tool_name") or payload.get("hook_event_name") or "?")
    tool_input = payload.get("tool_input") or {}
    field = TELLING_FIELDS.get(name, "file_path")
    if isinstance(tool_input, dict) and (name in TELLING_FIELDS or field in tool_input):
        detail = str(tool_input.get(field) or "")
    else:
        detail = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
    tag = payload.get("codex_derived")
    return one_line(f"{name:<10} {detail}" + (f"  [{tag}]" if tag else ""))


def cmd_translate(args: argparse.Namespace) -> int:
    """Print the Claude Code payloads that a Codex payload on stdin becomes."""
    payloads = translate(_read_payload())
    if args.json:
        _write(sys.stdout, json.dumps(payloads, indent=2, ensure_ascii=False) + "\n")
    else:
        _write(sys.stdout, "".join(f"{_summary(payload)}\n" for payload in payloads))
    return 0


def cmd_parity(args: argparse.Namespace) -> int:
    """Report which hook routes a Codex session can reach."""
    routes = load_routes(args.settings, _project_dir(args))
    accepted = parity.load_accepted(args.accept) if args.accept else None
    findings = parity.check(routes, accepted, args.budget)
    report = parity.as_json(findings) if args.json else parity.render(findings)
    _write(sys.stdout, report + "\n")
    return 1 if parity.failed(findings) else 0


def seconds(text: str) -> float:
    """Read a --budget; argparse names this function in its message for text it cannot read."""
    value = float(text)
    if not 0 < value < math.inf:
        raise argparse.ArgumentTypeError(f"{text} is not a number of seconds above 0")
    return value


def _add_shared_options(command: argparse.ArgumentParser, budget_help: str) -> None:
    command.add_argument(
        "--settings",
        action="append",
        metavar="FILE",
        help="a Claude Code settings file to read hooks from (repeatable); default: the user, "
        "project and local settings files, merged",
    )
    command.add_argument(
        "--project-dir",
        metavar="DIR",
        help="project whose .claude/ settings apply; default: the current directory, which under "
        "Codex is the session's",
    )
    command.add_argument(
        "--budget", type=seconds, default=DEFAULT_BUDGET, metavar="SECONDS", help=budget_help
    )


def _add_hook_options(hook: argparse.ArgumentParser) -> None:
    _add_shared_options(
        hook,
        "time for all hooks of one call together (default 25; keep it under the timeout set on "
        "the Codex hook)",
    )
    hook.add_argument("--event", help="event name when the payload lacks hook_event_name")
    hook.add_argument(
        "--state-dir",
        default=default_state_dir(),
        metavar="DIR",
        help="where Claude-shaped copies of Codex session logs are kept "
        "(default: $XDG_STATE_HOME/codex-hook-bridge/transcripts)",
    )
    hook.set_defaults(run=cmd_hook)


def _add_parity_options(audit: argparse.ArgumentParser) -> None:
    _add_shared_options(
        audit,
        "the hook command's --budget; a hook whose timeout is longer is flagged (default 25)",
    )
    audit.add_argument(
        "--accept",
        metavar="FILE",
        help="JSON list of {event, matcher, command, reason} for routes you know Codex cannot "
        "reach",
    )
    audit.add_argument("--json", action="store_true", help="print the report as JSON")
    audit.set_defaults(run=cmd_parity)


def build_parser() -> argparse.ArgumentParser:
    """Return the parser for the three commands."""
    parser = _Parser(
        prog=PROG, description="Run Claude Code hooks under the Codex CLI without rewriting them."
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
    _add_hook_options(
        commands.add_parser(
            "hook", help="run as a Codex hook: payload on stdin, reply on stdout and exit code"
        )
    )
    inspect = commands.add_parser(
        "translate", help="print the Claude Code payloads a Codex payload on stdin becomes"
    )
    inspect.add_argument("--json", action="store_true", help="print the full payloads as JSON")
    inspect.set_defaults(run=cmd_translate)
    _add_parity_options(
        commands.add_parser(
            "parity", help="list every hook route and whether a Codex action can reach it"
        )
    )
    return parser


def _run(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if not args.command:
        raise UsageError(f"a command is required ({', '.join(COMMANDS)})")
    return int(args.run(args))


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return its exit code."""
    argv = sys.argv[1:] if argv is None else argv
    # An option may stand in front of the command by mistake, and that is a broken setup as well.
    in_hook = next((word for word in argv if word in COMMANDS), "") == "hook"
    try:
        return _run(argv)
    except (UsageError, SettingsError, Untranslatable, OSError) as error:
        problem = str(error)
    except KeyboardInterrupt:
        problem = "interrupted"
    except RecursionError:
        if in_hook:  # only a tool call can be nested this deep, and no hook could judge it
            _write(
                sys.stderr, notice("the call is nested too deep to read, so it is refused") + "\n"
            )
            return 2
        problem = "the payload is nested too deep to read"
    except Exception as error:  # never a traceback: under Codex one line is all that is read
        problem = f"internal error: {type(error).__name__}: {error}"
    _complain(problem)
    # To Codex, exit 2 means "refuse" (and on Stop, "keep going"), so a broken setup must not look
    # like a hook's decision. Exit 1 is a failed hook, which it reports and does not act on.
    return 1 if in_hook else 2
