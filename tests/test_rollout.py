"""Rows of a Codex session log, read one at a time as rows of a Claude Code transcript."""

from __future__ import annotations

import json
import unittest

from session_log import WHEN, Row, assistant, brief, call, meta, output, row, usage, user

from codex_hook_bridge.rollout import Session, convert


def read(*entries: Row, sub: bool = False) -> list[Row]:
    """The transcript rows of a log's rows, in a session called root-1."""
    session, rows = Session("root-1", sub, cwd="/work/app"), []
    for entry in entries:
        step = convert(entry, session)
        session = step.session
        if step.row:
            rows.append(step.row)
    return rows


class TestRows(unittest.TestCase):
    def test_a_row_names_its_session_its_folder_and_its_time(self) -> None:
        moved = row("turn_context", {"cwd": "/work/lib", "model": "m2"})
        first, second, third = read(
            user("One."), moved, row("turn_context", {}), *[assistant("A.")] * 2
        )
        self.assertEqual(
            first,
            {
                "type": "user",
                "isSidechain": False,
                "sessionId": "root-1",
                "cwd": "/work/app",
                "timestamp": WHEN,
                "uuid": "u1",
                "message": {"role": "user", "content": "One."},
            },
        )
        self.assertEqual((second["cwd"], second["message"]["model"]), ("/work/lib", "m2"))
        self.assertEqual(second, third)

    def test_what_has_no_place_in_a_transcript_gives_no_row(self) -> None:
        developer = {"type": "message", "role": "developer", "content": [{"type": "input_text"}]}
        picture = {"type": "message", "role": "user", "content": [{"type": "input_image"}]}
        entries = (
            row("response_item", developer),
            row("response_item", picture),
            row("response_item", {"type": "reasoning", "encrypted_content": "x"}),
            row("event_msg", {"type": "agent_reasoning", "text": "x"}),
            row("compacted", {}),
            assistant(" ", ""),
            user("\n"),
        )
        self.assertEqual(read(*entries), [])

    def test_text_a_person_did_not_type_is_marked_as_the_harness_writing(self) -> None:
        for entry, sub, from_harness in (
            (user("a"), False, False),
            (user("a", "user.text", "user.image", "unknown"), False, False),
            (user("a", "user.text", "hook.output"), False, True),
            (user("a", "agents_md.instructions"), False, True),
            (brief("a"), False, True),
            (brief("a"), True, False),
        ):
            with self.subTest(entry=entry, sub=sub):
                self.assertEqual(read(entry, sub=sub)[0].get("isMeta", False), from_harness)


class TestToolCalls(unittest.TestCase):
    def used(self, entry: Row) -> tuple[str, Row]:
        """The name and the input of the tool call a row becomes."""
        content = read(entry)[0]["message"]["content"][0]
        self.assertEqual((content["type"], content["id"]), ("tool_use", "c1"))
        return content["name"], content["input"]

    def test_a_tool_has_the_name_a_hook_payload_gives_it(self) -> None:
        for name, namespace, known_as in (
            ("update_plan", "", "update_plan"),
            ("search", "mcp__docs", "mcp__docs__search"),
            ("open", "browser.", "browser.open"),
        ):
            with self.subTest(name=name):
                entry = call(name, {"a": 1}, namespace=namespace)
                self.assertEqual(self.used(entry), (known_as, {"a": 1}))

    def test_a_shell_call_is_bash_with_its_command_as_text(self) -> None:
        argv = ["bash", "-lc", "echo hi"]
        for name, arguments, command in (
            ("exec_command", {"cmd": "ls -la"}, "ls -la"),
            ("shell", {"command": argv}, "bash -lc 'echo hi'"),
            ("local_shell", {"command": "ls"}, "ls"),
            ("shell", {"command": 5}, ""),
        ):
            with self.subTest(arguments=arguments):
                known_as, tool_input = self.used(call(name, arguments))
                self.assertEqual((known_as, tool_input["command"]), ("Bash", command))

    def test_arguments_that_are_no_json_object_are_kept_as_text(self) -> None:
        for raw in ("not json", "[1]", "", "[" * 200_000):
            with self.subTest(raw=raw[:10]):
                self.assertEqual(self.used(call("search", raw)), ("search", {"input": raw}))
        item = {"type": "custom_tool_call", "name": "apply_patch", "input": "{}", "call_id": "c1"}
        self.assertEqual(self.used(row("response_item", item)), ("apply_patch", {"input": "{}"}))

    def test_a_result_is_the_text_of_its_parts(self) -> None:
        parts = [{"type": "input_text", "text": "a"}, {"type": "input_image"}, "b"]
        for result, text in (("exit 0", "exit 0"), ([*parts, *parts], "a\na"), (None, "")):
            with self.subTest(result=result):
                entry = read(output("c1", result))[0]
                block = {"type": "tool_result", "tool_use_id": "c1", "content": text}
                self.assertEqual(entry["message"]["content"], [block])
                self.assertEqual((entry["uuid"], entry["toolUseResult"]), ("c1", {"call_id": "c1"}))


class TestTokenCounts(unittest.TestCase):
    def test_cached_tokens_are_counted_apart(self) -> None:
        for counts, fresh, cached, written in (
            ({"input_tokens": 9, "cached_input_tokens": 7, "output_tokens": 3}, 2, 7, 3),
            ({"input_tokens": 5, "cached_input_tokens": 8}, 0, 5, 0),
            ({"input_tokens": -5, "output_tokens": "3"}, 0, 0, 0),
        ):
            info = {"type": "token_count", "info": {"last_token_usage": counts}}
            entries = (row("token_usage_record", {"usage": counts}), row("event_msg", info))
            for entry in entries:
                with self.subTest(entry=entry):
                    step = convert(entry, Session("root-1", False))
                    self.assertTrue(step.counted)
                    self.assertEqual(
                        step.session.usage,
                        {
                            "input_tokens": fresh,
                            "cache_read_input_tokens": cached,
                            "cache_creation_input_tokens": 0,
                            "output_tokens": written,
                        },
                    )

    def test_a_count_that_holds_none_is_not_one(self) -> None:
        entry = row("event_msg", {"type": "token_count", "info": None})
        self.assertFalse(convert(entry, Session("root-1", False)).counted)


class TestOddRows(unittest.TestCase):
    def test_a_field_missing_or_of_another_type_is_never_an_error(self) -> None:
        info = {"type": "token_count", "info": {"last_token_usage": {}}}
        turn = row("turn_context", {"cwd": "/a", "model": "m"})
        rows = (
            meta("s"),
            user("a"),
            brief("b"),
            assistant("c"),
            call("shell", {}),
            output("c1", ""),
        )
        session = Session("root-1", False)
        odd: list[object] = [None, True, 5, 1.5, "text", [], [None, 5, [], {}], {}, {"type": 5}]
        for entry in (*rows, usage(1), turn, row("event_msg", info)):
            for value in odd:
                changed = [{**entry["payload"], field: value} for field in entry["payload"]]
                for payload in (value, *changed):
                    with self.subTest(payload=payload):
                        found = convert({**entry, "payload": payload}, session).row
                        kinds = (None, "user", "assistant")
                        self.assertIn(found and json.loads(json.dumps(found))["type"], kinds)


if __name__ == "__main__":
    unittest.main()
