"""One hook's exit code, stdout and stderr read the way Claude Code reads them."""

from __future__ import annotations

import json
import unittest
from typing import Any

from codex_hook_bridge.handlers import Handler, read_handler
from codex_hook_bridge.runner import Ending
from codex_hook_bridge.verdict import ASK_NOTE, Verdict, read_verdict

HOOK = read_handler({"command": "guard.sh"})
STRICT = read_handler({"command": "guard.sh", "onFailure": "block"})
DEEP = "[" * 200_000 + "]" * 200_000


def said(
    answer: object = "", event: str = "PreToolUse", hook: Handler = HOOK, **ending: Any
) -> Verdict:
    """What a hook said that printed an answer: text as it is, anything else as JSON."""
    stdout = answer if isinstance(answer, str) else json.dumps(answer)
    return read_verdict(event, hook, Ending(stdout=stdout, **ending))


def failed(what: str) -> Verdict:
    return Verdict(failure=f"codex-hook-bridge: guard.sh {what}; the call was not blocked")


class TestExitCodes(unittest.TestCase):
    def test_exit_0_without_output_says_nothing(self) -> None:
        self.assertEqual(said(stderr="just a note"), Verdict())

    def test_exit_2_refuses_with_stderr_then_stdout_then_a_reason_of_its_own(self) -> None:
        self.assertEqual(said("out", exit_code=2, stderr=" why\n"), Verdict(refusal="why"))
        self.assertEqual(said("out\n", exit_code=2, stderr="\n"), Verdict(refusal="out"))
        self.assertEqual(said(exit_code=2, stderr=" \n"), Verdict(refusal="blocked by hook"))

    def test_exit_2_takes_the_reason_from_json_that_refuses(self) -> None:
        answer = {"decision": "block", "reason": "in JSON"}
        self.assertEqual(said(answer, exit_code=2, stderr="why"), Verdict(refusal="in JSON"))
        answer = {"decision": "approve", "reason": "in JSON"}
        self.assertEqual(said(answer, exit_code=2, stderr="why"), Verdict(refusal="why"))

    def test_exit_2_refuses_whatever_was_printed(self) -> None:
        for event in ("PreToolUse", "Stop"):
            for text, cut in (
                (f'{{"n": {DEEP}}}', False),
                (f'{{"n": {DEEP}}}\nok', False),
                ("{", True),
            ):
                with self.subTest(event=event, end=text[-3:]):
                    verdict = said(text, event, exit_code=2, stderr="why", cut=cut)
                    self.assertEqual(verdict, Verdict(refusal="why"))

    def test_another_exit_code_is_a_failure_named_with_the_last_line_of_stderr(self) -> None:
        self.assertEqual(said(exit_code=1, stderr="a\nbroke\n"), failed("exited 1: broke"))
        self.assertEqual(said("words", exit_code=-9), failed("exited -9"))

    def test_a_command_the_shell_cannot_run_could_not_start(self) -> None:
        self.assertEqual(
            said(exit_code=127, stderr="not found"), failed("could not start: not found")
        )
        self.assertEqual(said(exit_code=126), failed("could not start"))

    def test_json_decides_whatever_the_exit_code(self) -> None:
        self.assertEqual(
            said({"decision": "block", "reason": "no"}, exit_code=1), Verdict(refusal="no")
        )
        self.assertEqual(said({"systemMessage": "hi"}, exit_code=1), Verdict(message="hi"))

    def test_a_timeout_and_a_failed_start_stop_nothing(self) -> None:
        late = "codex-hook-bridge: guard.sh timed out; treated as a non-blocking error"
        self.assertEqual(said(problem="timed out"), Verdict(failure=late))
        self.assertEqual(said(problem="could not start: x"), failed("could not start: x"))

    def test_output_left_open_is_named_when_there_is_nothing_else_to_say(self) -> None:
        self.assertIn("holds its output open", said("words", left_open=True).failure)
        self.assertIn("holds its output open", said(hook=STRICT, left_open=True).failure)
        self.assertEqual(said(exit_code=2, stderr="why", left_open=True), Verdict(refusal="why"))
        self.assertEqual(said(exit_code=1, left_open=True), failed("exited 1"))


class TestDecisions(unittest.TestCase):
    def test_each_way_to_refuse_in_json(self) -> None:
        specific = {"permissionDecision": "deny", "permissionDecisionReason": "why"}
        cases = [
            ({"hookSpecificOutput": specific}, "why"),
            ({"hookSpecificOutput": {"permissionDecision": "Deny"}, "reason": "outer"}, "outer"),
            ({"hookSpecificOutput": {"permissionDecision": "deny"}}, "deny"),
            ({"hookSpecificOutput": {**specific, "permissionDecisionReason": " \n"}}, "deny"),
            ({"hookSpecificOutput": {**specific, "permissionDecision": "ask"}}, f"{ASK_NOTE}why"),
            ({"decision": "BLOCK", "reason": "why"}, "why"),
            ({"decision": "block"}, "blocked by hook"),
            ({"decision": "block", "reason": ["a", 1]}, "['a', 1]"),
        ]
        for answer, reason in cases:
            with self.subTest(answer=answer):
                self.assertEqual(said(answer), Verdict(refusal=reason))

    def test_continue_false_stops_whatever_else_it_decided(self) -> None:
        answer = {"continue": False, "stopReason": "enough", "decision": "block", "reason": "no"}
        self.assertEqual(said(answer), Verdict(stop="enough"))
        self.assertEqual(said(answer, exit_code=2, stderr="why"), Verdict(stop="enough"))
        self.assertEqual(said({"continue": False, "reason": "no"}), Verdict(stop="no"))
        self.assertEqual(said({"continue": False}), Verdict(stop="stopped by hook"))

    def test_what_is_not_a_decision_decides_nothing(self) -> None:
        for answer in (
            {"continue": "false", "decision": "approve", "hookSpecificOutput": [1]},
            {"decision": {"a": 1}, "hookSpecificOutput": {"permissionDecision": ["deny"]}},
            {"hookSpecificOutput": {"permissionDecision": "allow"}},
            {"hookSpecificOutput": {"permissionDecision": "defer"}},
        ):
            with self.subTest(answer=answer):
                self.assertEqual(said(answer), Verdict())

    def test_context_and_a_message_come_with_whatever_else_was_said(self) -> None:
        specific = {"additionalContext": "context", "permissionDecision": "deny"}
        answer = {"systemMessage": "message", "hookSpecificOutput": specific}
        self.assertEqual(said(answer), Verdict("", "deny", "context", "message"))


class TestOutput(unittest.TestCase):
    def test_plain_text_is_context_where_claude_code_reads_it(self) -> None:
        for text in ("words\n", "[1, 2]", '"quoted"', "null", '{"reason": "none"}\ndone'):
            with self.subTest(text=text):
                self.assertEqual(said(text, "SessionStart"), Verdict(context=text.strip()))
                self.assertEqual(said(text, "UserPromptSubmit"), Verdict(context=text.strip()))
                self.assertEqual(said(text), Verdict())
        self.assertEqual(said("words", "SessionStart", exit_code=1), failed("exited 1"))

    def test_json_lines_without_an_answer_are_plain_text(self) -> None:
        log = '{"level": "info"}\n{"level": "warn"}'
        self.assertEqual(said(log, "SessionStart"), Verdict(context=log))

    def test_a_refusal_holds_whatever_is_printed_after_it(self) -> None:
        deny = json.dumps({"decision": "block", "reason": "no"})
        for more in ("ok", "\nok", '\n{"ok": true}', f"\n{deny}"):
            with self.subTest(more=more):
                self.assertEqual(said(deny + more), Verdict(refusal="no"))
                self.assertEqual(said(deny + more, event="Stop", cut=True), Verdict(refusal="no"))
        self.assertEqual(said('{"continue": false}\nok'), Verdict(stop="stopped by hook"))

    def test_any_other_json_with_text_after_it_is_plain_text(self) -> None:
        note = '{"systemMessage": "hi"}\nok'
        self.assertEqual(said(note), Verdict())
        self.assertEqual(said(note, event="SessionStart"), Verdict(context=note))
        refusal = '{"decision": "block"}\nok'  # and a session cannot be refused
        self.assertEqual(said(refusal, event="SessionStart"), Verdict(context=refusal))

    def test_json_that_does_not_parse_is_named_and_is_not_context(self) -> None:
        for text in ('{"decision": "block",}', '{"level": 1}\n{"decision": "block"}'):
            with self.subTest(text=text):
                verdict = said(text, "SessionStart")
                self.assertIn("guard.sh printed JSON that does not parse", verdict.failure)
                self.assertEqual(verdict[:-1], ("", "", "", ""))

    def test_a_number_of_thousands_of_digits_does_not_hide_a_refusal(self) -> None:
        text = f'{{"decision": "block", "reason": "no", "n": {"1" * 5000}}}'
        self.assertEqual(said(text), Verdict(refusal="no"))

    def test_json_too_large_or_too_deep_to_read_counts_as_a_refusal(self) -> None:
        for name, verdict in (
            ("cut", said('{"decision": "block", "reason": "', cut=True)),
            ("deep", said(f'{{"decision": "block", "reason": {DEEP}}}')),
        ):
            with self.subTest(name):
                self.assertIn("guard.sh printed more JSON, or JSON nested deeper", verdict.refusal)
                self.assertIn("it may have refused the call", verdict.refusal)

    def test_plain_text_may_be_as_long_as_it_likes(self) -> None:
        self.assertEqual(said("words", cut=True), Verdict())


class TestAtAStop(unittest.TestCase):
    """At a stop a refusal keeps the session going, so only a hook's own word counts as one."""

    def test_a_script_that_is_missing_does_not_refuse(self) -> None:
        python = "python3: can't open file '/x.py': [Errno 2] No such file or directory"
        for event in ("Stop", "SubagentStop"):
            with self.subTest(event=event):
                verdict = said("\n", event, exit_code=2, stderr=python)
                self.assertEqual(verdict, failed(f"could not start: {python}"))
        self.assertEqual(said("x", "Stop", exit_code=2, stderr=python), Verdict(refusal=python))
        self.assertEqual(said(exit_code=2, stderr=python), Verdict(refusal=python))

    def test_output_that_cannot_be_read_does_not_refuse(self) -> None:
        self.assertEqual(said('{"a": ', "Stop", cut=True).refusal, "")

    def test_a_failure_does_not_refuse_whatever_the_handler_asks(self) -> None:
        self.assertEqual(said("", "Stop", STRICT, exit_code=1), failed("exited 1"))


class TestOnFailureBlock(unittest.TestCase):
    def test_any_failure_refuses(self) -> None:
        for what, verdict in (
            ("timed out", said("", hook=STRICT, problem="timed out")),
            ("exited 1", said("", hook=STRICT, exit_code=1)),
            ("exited 1", said({"systemMessage": "fine"}, hook=STRICT, exit_code=1)),
            ("printed JSON that does not parse", said("{,}", hook=STRICT)),
        ):
            with self.subTest(what):
                self.assertTrue(verdict.refusal.startswith(f"codex-hook-bridge: guard.sh {what}"))
                self.assertTrue(
                    verdict.refusal.endswith('refused because its onFailure is "block"')
                )

    def test_a_hook_that_does_its_work_is_taken_at_its_word(self) -> None:
        self.assertEqual(said("", hook=STRICT), Verdict())
        self.assertEqual(said("", hook=STRICT, exit_code=2, stderr="no"), Verdict(refusal="no"))
        verdict = said({"decision": "block", "reason": "no"}, hook=STRICT, exit_code=1)
        self.assertEqual(verdict, Verdict(refusal="no"))


if __name__ == "__main__":
    unittest.main()
