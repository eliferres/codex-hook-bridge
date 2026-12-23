"""A Codex call goes to the hooks it matches, and their verdicts come back as one answer."""

from __future__ import annotations

import json
import math
import os
import signal
import time
import unittest
from contextlib import suppress
from typing import Any
from unittest import mock

from scratch import REFUSE, ScratchCase, say

from codex_hook_bridge import dispatch, runner
from codex_hook_bridge.dispatch import run_hook
from codex_hook_bridge.reply import Answer
from codex_hook_bridge.settings import Route
from codex_hook_bridge.translate import COMMAND_MAX

PATCH = "*** Begin Patch\n*** Add File: a.txt\n+a\n*** Add File: docs/b.txt\n+b\n*** End Patch"
PROCEED = Answer("", "", 0)
DEEP = "[" * 50_000 + "]" * 50_000  # more would not fit in a command on Linux


def route(event: str, matcher: str, command: str, **fields: Any) -> Route:
    return Route(event, matcher, {"type": "command", "command": command, **fields}, "s.json")


def guard(command: str = REFUSE, **fields: Any) -> Route:
    return route("PreToolUse", "", command, **fields)


def call(tool: str = "Bash", **tool_input: Any) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "cwd": "/work/app",
        "tool_name": tool,
        "tool_input": tool_input or {"command": "ls"},
    }


def nested(depth: int) -> Any:
    value: list[Any] = []
    for _ in range(depth):
        value = [value]
    return value


class AnswerCase(ScratchCase):
    def assert_refused(self, answer: Answer, why: str) -> None:
        """Fail unless the call is refused with one line."""
        self.assertEqual((answer.stdout, answer.exit_code), ("", 2))
        self.assertEqual(len(answer.stderr.splitlines()), 1)
        self.assertIn(why, answer.stderr)

    def assert_goes_ahead(self, answer: Answer, what: str) -> None:
        """Fail unless the call goes ahead and one line tells the user what went wrong."""
        line = answer.stderr.rstrip("\n")
        self.assertEqual(answer, Answer(json.dumps({"systemMessage": line}), f"{line}\n", 0))
        self.assertNotIn("\n", line)
        self.assertIn(what, line)


class TestWhichHooksRun(ScratchCase):
    def test_a_shell_call_reaches_bash_hooks_in_the_shape_of_claude_code(self) -> None:
        answer = run_hook(
            call("exec_command", cmd="ls"), [route("PreToolUse", "Bash", self.recorder("bash"))]
        )
        self.assertEqual(answer, PROCEED)
        payload = self.recorded("bash")[0]
        self.assertEqual((payload["tool_name"], payload["tool_input"]), ("Bash", {"command": "ls"}))
        self.assertEqual(payload["session_id"], "s1")

    def test_a_hook_whose_matcher_does_not_fit_does_not_run(self) -> None:
        self.assertEqual(run_hook(call(), [route("PreToolUse", "Write|Edit", REFUSE)]), PROCEED)

    def test_every_file_of_a_patch_is_judged_by_each_hook_that_fits(self) -> None:
        for matcher in ("Write", "*", ""):
            with self.subTest(matcher=matcher):
                name = f"files{matcher.strip('*')}{len(matcher)}"
                hook = route("PreToolUse", matcher, self.recorder(name))
                run_hook(call("apply_patch", command=PATCH), [hook])
                # they run side by side, so they write in no fixed order
                files = sorted(p["tool_input"]["file_path"] for p in self.recorded(name))
                self.assertEqual(files, ["/work/app/a.txt", "/work/app/docs/b.txt"])

    def test_the_same_handler_from_two_files_runs_once(self) -> None:
        twin = guard(self.recorder("twin"))
        run_hook(call(), [twin, twin._replace(source="other.json"), twin._replace(matcher="Bash")])
        self.assertEqual(len(self.recorded("twin")), 1)

    def test_a_lifecycle_matcher_is_tested_against_the_field_of_its_event(self) -> None:
        for event, field, value in (
            ("SessionStart", "source", "startup"),
            ("SessionEnd", "reason", "logout"),
            ("PreCompact", "trigger", "auto"),
            ("PostCompact", "trigger", "auto"),
            ("SubagentStart", "agent_type", "explorer"),
            ("SubagentStop", "agent_type", "explorer"),
        ):
            with self.subTest(event=event):
                routes = [
                    route(event, "other", say({"systemMessage": "other"})),
                    route(event, f"{value}|x", say({"systemMessage": "fits"})),
                ]
                answer = run_hook({"hook_event_name": event, field: value}, routes)
                self.assertEqual(json.loads(answer.stdout), {"systemMessage": "fits"})

    def test_stops_and_prompts_take_no_matcher(self) -> None:
        for event in ("Stop", "UserPromptSubmit"):
            with self.subTest(event=event):
                hook = route(event, "(no pattern", say({"systemMessage": "ran"}))
                answer = run_hook({"hook_event_name": event}, [hook])
                self.assertEqual(answer, Answer('{"systemMessage": "ran"}', "", 0))

    def test_handlers_that_are_no_commands_are_skipped(self) -> None:
        handler = {"type": "http", "url": "https://example.com", "command": REFUSE}
        self.assertEqual(run_hook(call(), [Route("PreToolUse", "", handler, "s")]), PROCEED)

    def test_a_handler_whose_type_is_null_is_a_command(self) -> None:
        self.assertEqual(run_hook(call(), [guard(type=None)]).exit_code, 2)

    def test_an_event_the_bridge_does_not_carry_does_nothing(self) -> None:
        hook = route("Interrupt", "", REFUSE)
        self.assertEqual(run_hook({"hook_event_name": "Interrupt"}, [hook]), PROCEED)


class TestVerdicts(AnswerCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.folder / "pid"
        self.addCleanup(self.stop_child)

    def stop_child(self) -> None:
        with suppress(FileNotFoundError, ProcessLookupError):
            os.kill(int(self.pid.read_text()), signal.SIGKILL)

    def test_one_refusal_among_several_hooks_refuses_the_call(self) -> None:
        context = {"hookSpecificOutput": {"additionalContext": "context"}}
        routes = [guard(say(context)), guard(), guard(r"printf '\377'")]
        self.assertEqual(run_hook(call(), routes), Answer("", "refused by guard\n", 2))

    def test_a_refusal_counts_however_it_is_given(self) -> None:
        specific = {"permissionDecision": "deny", "permissionDecisionReason": "refused by guard"}
        deny = json.dumps({"hookSpecificOutput": specific})
        for name, hook in (
            ("without a reason", guard("exit 2")),
            ("through a child", guard(f"exec > >(tee -a {self.folder}/log); {say(deny)}")),
            ("after the hook has ended", guard(f"(sleep 0.3; {say(deny)}) &")),
            ("before what a child prints", guard(f"(sleep 0.3; echo ok) & {say(deny)}")),
            ("after a byte order mark", guard(say(f"\ufeff{deny}"))),
            ("beside a very long number", guard(say(f'{deny[:-1]}, "n": {"1" * 5000}}}'))),
            ("beside JSON nested too deep", guard(say(f'{deny[:-1]}, "n": {DEEP}}}'))),
            ("with a timeout below zero", guard(timeout=-5)),
            ("as a program with arguments", guard("sh", args=["-c", REFUSE])),
            ("by failing where that refuses", guard("exit 1", onFailure="block")),
        ):
            with self.subTest(name):
                answer = run_hook(call(), [hook], budget=5)
                self.assertEqual(answer.exit_code, 2, answer.stderr)
                self.assertTrue(answer.stderr.strip())

    def test_a_child_that_keeps_the_output_open_cannot_hold_a_refusal_back(self) -> None:
        with mock.patch.object(runner, "LINGER", 0.2):
            for child in ("sleep 3", "yes"):
                with self.subTest(child=child):
                    hook = guard(f"{child} & echo $! >{self.pid}; {REFUSE}")
                    answer = run_hook(call(), [hook], budget=5)
                    self.stop_child()
                    self.assertEqual(answer, Answer("", "refused by guard\n", 2))

    def test_a_hook_that_leaves_a_child_with_its_output_open_is_named(self) -> None:
        with mock.patch.object(runner, "LINGER", 0.2):
            answer = run_hook(call(), [guard("sleep 3 &")])
        self.assert_goes_ahead(answer, "sleep 3 & left a program running that holds its output")

    def test_a_refusal_survives_whatever_the_hook_beside_it_does(self) -> None:
        for name, hook in (
            ("crashes", guard("kill -9 $$")),
            ("hangs", guard("sleep 20", timeout=0.2)),
            ("writes without end", guard("yes", timeout=0.2)),
            ("cannot be started", guard("a\0b")),
            ("has a timeout too long for a clock", guard("true", timeout=10**400)),
            ("has a timeout that is no number", guard("true", timeout=math.nan)),
            ("prints JSON nested too deep", guard(say(f'{{"n": {DEEP}}}'))),
            ("prints JSON that is no answer", guard(say({"continue": [], "decision": 5}))),
        ):
            with self.subTest(name):
                answer = run_hook(call(), [hook, guard()], budget=5)
                self.assertEqual(answer.exit_code, 2, answer.stderr)
                self.assertIn("refused by guard\n", answer.stderr)

    def test_a_missing_script_does_not_keep_the_session_from_ending(self) -> None:
        answer = run_hook({"hook_event_name": "Stop"}, [route("Stop", "", "python3 /no/such.py")])
        self.assert_goes_ahead(answer, "python3 /no/such.py could not start")

    def test_a_crash_stops_nothing_and_is_named(self) -> None:
        answer = run_hook(call(), [guard("echo something broke >&2; exit 1")])
        self.assert_goes_ahead(answer, "exited 1: something broke; the call was not blocked")

    def test_a_command_that_cannot_start_is_named(self) -> None:
        answer = run_hook(call(), [guard("/no/such/hook.sh")])
        self.assert_goes_ahead(answer, "/no/such/hook.sh could not start")

    def test_a_handler_with_nothing_to_run_is_named(self) -> None:
        handler = {"type": "command", "comand": REFUSE}
        answer = run_hook(call(), [Route("PreToolUse", "", handler, "/s.json")])
        self.assert_goes_ahead(answer, "a hook in /s.json could not start: it has no command")
        self.assertEqual(run_hook(call(), [guard("", onFailure="block")]).exit_code, 2)

    def test_a_name_in_a_message_cannot_draw_lines_of_its_own(self) -> None:
        answer = run_hook(call(), [guard("exit 1 #\n\x1b[2K")])
        self.assert_goes_ahead(answer, r"exit 1 #\n\x1b[2K exited 1")

    def test_a_hook_past_its_timeout_does_not_hold_the_call(self) -> None:
        started = time.monotonic()
        answer = run_hook(call(), [guard("sleep 20", timeout=0.3)])
        self.assertLess(time.monotonic() - started, 5)
        self.assert_goes_ahead(answer, "sleep 20 timed out; treated as a non-blocking error")

    def test_many_slow_hooks_do_not_starve_a_fast_guard_of_its_turn(self) -> None:
        slow = [guard(f"sleep 2{n:02}") for n in range(20)]
        answer = run_hook(call(), [*slow, guard()], budget=1)
        self.assertEqual(answer.exit_code, 2)
        self.assertIn("refused by guard", answer.stderr)

    def test_a_matcher_python_cannot_evaluate_is_named_once(self) -> None:
        hook = route("PreToolUse", "(?<tool>Bash)", REFUSE)
        answer = run_hook(call(), [hook, hook._replace(source="other.json")])
        what = "matcher '(?<tool>Bash)' is not a regular expression Python can evaluate"
        self.assert_goes_ahead(answer, what)


class TestCallsNoHookCouldJudge(AnswerCase):
    """Let through, each of these would be a call no guard has checked."""

    def test_a_command_too_long_to_read_is_refused_when_any_hook_is_set_for_its_event(self) -> None:
        payload = call(command="x" * (COMMAND_MAX + 1))
        answer = run_hook(payload, [route("PreToolUse", "Write", REFUSE)])
        self.assert_refused(answer, "characters long")
        self.assertEqual(run_hook(payload, [route("Stop", "", REFUSE)]), PROCEED)

    def test_a_call_that_takes_too_long_to_read_is_refused(self) -> None:
        with mock.patch.object(dispatch, "translate", side_effect=lambda _: time.sleep(20)):
            answer = run_hook(call(), [guard("true")], budget=0.2)
        self.assert_refused(answer, "takes longer to read than its hooks have to run")

    def test_a_call_that_breaks_its_reader_is_refused(self) -> None:
        with mock.patch.object(dispatch, "translate", side_effect=KeyError("odd")):
            self.assert_refused(run_hook(call(), [guard("true")]), "could not be read (KeyError")

    def test_a_call_nested_too_deep_to_hand_over_is_refused(self) -> None:
        payload = call("mcp__server__tool", deep=nested(1_000_000))
        with mock.patch.object(dispatch, "translate", return_value=[payload]):
            self.assert_refused(run_hook(payload, [guard("true")]), "nested too deep")

    def test_a_call_with_more_hook_runs_than_time_is_refused(self) -> None:
        with mock.patch.object(runner, "MAX_RUNNING", 1):
            answer = run_hook(call(), [guard("sleep 20"), guard("true")], budget=0.5)
        self.assertEqual(answer.exit_code, 2)
        reason = "the call's time ran out before 1 of 2 hook runs could answer"
        self.assertTrue(answer.stderr.startswith(f"codex-hook-bridge: {reason}\n"), answer.stderr)

    def test_an_interrupted_call_is_refused(self) -> None:
        answer = run_hook(call(), [guard("sleep 0.3; kill -TERM $PPID; sleep 20")])
        self.assert_refused(answer, "interrupted before 1 of 1 hook runs could answer")

    def test_a_stop_is_never_refused_by_the_bridge_itself(self) -> None:
        payload = {"hook_event_name": "Stop"}
        answer = run_hook(payload, [route("Stop", "", "sleep 0.3; kill -TERM $PPID; sleep 20")])
        self.assert_goes_ahead(answer, "interrupted before 1 of 1")


class TestWhatHooksGet(ScratchCase):
    def context(self, command: str, payload: dict[str, Any], project: str = "") -> str:
        """Run a hook that prints one value, at an event where Codex gets to see it."""
        payload = {"hook_event_name": "SessionStart", **payload}
        answer = run_hook(payload, [route("SessionStart", "", command)], project_dir=project)
        return str(json.loads(answer.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_the_project_folder_and_a_mark_of_the_bridge_are_in_the_environment(self) -> None:
        both = 'echo "$CLAUDE_PROJECT_DIR|$CODEX_HOOK_BRIDGE"'
        self.assertEqual(self.context(both, {"cwd": "/work/app"}), "/work/app|1")
        self.assertEqual(self.context(both, {"cwd": "/work/app"}, project="/work"), "/work|1")

    def test_a_cwd_no_environment_can_hold_is_left_out(self) -> None:
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
            for cwd in ("/a\0b", "/a\ud800b", None):
                with self.subTest(cwd=cwd):
                    answer = self.context('echo "${CLAUDE_PROJECT_DIR-unset}"', {"cwd": cwd})
                    self.assertEqual(answer, "unset")

    def test_a_handler_with_args_runs_without_a_shell(self) -> None:
        script = self.write("a hook/say.sh", "printf '%s|' \"$@\"")
        script = script.replace(str(self.folder), "${CLAUDE_PROJECT_DIR}")
        handler = {"command": "/bin/sh", "args": [script, "two words", "$HOME"]}
        answer = run_hook(
            {"hook_event_name": "SessionStart"},
            [Route("SessionStart", "", handler, "s.json")],
            project_dir=str(self.folder),
        )
        self.assertIn("two words|$HOME|", answer.stdout)

    def test_half_of_a_surrogate_pair_reaches_the_hook_as_it_was(self) -> None:
        run_hook(call(command="echo \ud800 é"), [guard(self.recorder("odd"))])
        self.assertEqual(self.recorded("odd")[0]["tool_input"]["command"], "echo \ud800 é")


if __name__ == "__main__":
    unittest.main()
