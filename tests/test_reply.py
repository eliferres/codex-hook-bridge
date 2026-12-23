"""What the hooks said, put in the shape Codex documents for each event."""

from __future__ import annotations

import json
import unittest
from typing import Any

from codex_hook_bridge.reply import Answer, reply
from codex_hook_bridge.verdict import Verdict

TOOL_AND_PROMPT_EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")
STOP_EVENTS = ("Stop", "SubagentStop")
EVENTS_WITH_NOTHING_TO_STOP = ("SessionStart", "SubagentStart", "PostCompact", "SessionEnd")


def as_json(**fields: Any) -> Answer:
    return Answer(json.dumps(fields), "", 0)


class TestRefusals(unittest.TestCase):
    def test_tool_and_prompt_events_exit_2_with_every_reason_on_stderr(self) -> None:
        verdicts = [Verdict(refusal="one"), Verdict(), Verdict(stop="halt"), Verdict(refusal="two")]
        for event in TOOL_AND_PROMPT_EVENTS:
            with self.subTest(event=event):
                self.assertEqual(reply(event, verdicts), Answer("", "one\n\ntwo\n\nhalt\n", 2))

    def test_a_stop_is_blocked_in_json(self) -> None:
        for event in STOP_EVENTS:
            with self.subTest(event=event):
                answer = reply(event, [Verdict(refusal="tests fail")])
                self.assertEqual(answer, as_json(decision="block", reason="tests fail"))

    def test_continue_false_at_a_stop_goes_through_as_itself(self) -> None:
        for event in STOP_EVENTS:
            with self.subTest(event=event):
                answer = reply(event, [Verdict(refusal="tests fail"), Verdict(stop="enough")])
                self.assertEqual(answer, as_json(**{"continue": False, "stopReason": "enough"}))

    def test_compaction_is_refused_with_continue_false(self) -> None:
        answer = reply("PreCompact", [Verdict(refusal="not now")])
        self.assertEqual(answer, as_json(**{"continue": False, "stopReason": "not now"}))

    def test_where_there_is_nothing_to_stop_a_refusal_is_a_warning(self) -> None:
        for event in EVENTS_WITH_NOTHING_TO_STOP:
            with self.subTest(event=event):
                answer = reply(event, [Verdict(refusal="no", message="hi"), Verdict(stop="halt")])
                self.assertEqual(answer, as_json(systemMessage="hi\n\nno\n\nhalt"))


class TestContext(unittest.TestCase):
    def test_context_goes_where_codex_takes_it(self) -> None:
        verdicts = [Verdict(context="one", message="hi"), Verdict(context="two")]
        for event in (*TOOL_AND_PROMPT_EVENTS, "SessionStart", "SubagentStart"):
            with self.subTest(event=event):
                specific = {"hookEventName": event, "additionalContext": "one\n\ntwo"}
                answer = as_json(hookSpecificOutput=specific, systemMessage="hi")
                self.assertEqual(reply(event, verdicts), answer)

    def test_elsewhere_it_is_shown_as_a_message(self) -> None:
        for event in ("Stop", "SubagentStop", "PreCompact", "PostCompact", "SessionEnd"):
            with self.subTest(event=event):
                answer = reply(event, [Verdict(context="context", message="hi")])
                self.assertEqual(answer, as_json(systemMessage="hi\n\ncontext"))

    def test_hooks_with_nothing_to_say_give_an_empty_answer(self) -> None:
        self.assertEqual(reply("PreToolUse", [Verdict(), Verdict()]), Answer("", "", 0))


class TestFailures(unittest.TestCase):
    def test_a_failure_is_a_line_on_stderr_beside_any_answer(self) -> None:
        failures = [Verdict(failure="a failed"), Verdict(failure="b failed")]
        self.assertEqual(reply("Stop", failures), Answer("", "a failed\nb failed\n", 0))
        refused = reply("PreToolUse", [*failures, Verdict(refusal="no")])
        self.assertEqual(refused, Answer("", "no\na failed\nb failed\n", 2))


if __name__ == "__main__":
    unittest.main()
