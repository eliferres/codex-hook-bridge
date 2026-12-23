"""What a handler in a settings file asks for, whatever types its fields have."""

from __future__ import annotations

import math
import unittest

from codex_hook_bridge.handlers import Handler, read_handler


class TestReadHandler(unittest.TestCase):
    def test_an_ordinary_command(self) -> None:
        handler = read_handler({"type": "command", "command": "a.sh", "timeout": 5})
        self.assertEqual(handler, Handler("command", "a.sh", "a.sh", None, 5.0, False, ""))

    def test_a_command_is_what_a_handler_is_by_default(self) -> None:
        for kind in (None, "", 5):
            with self.subTest(kind=kind):
                self.assertEqual(read_handler({"type": kind, "command": "a.sh"}).kind, "command")

    def test_args_are_a_program_s_own_and_part_of_its_name(self) -> None:
        handler = read_handler({"command": "node", "args": ["a.js", "b"]})
        self.assertEqual((handler.args, handler.name), (("a.js", "b"), "node a.js b"))
        self.assertEqual(read_handler({"command": "node", "args": []}).args, ())

    def test_what_cannot_run_says_why(self) -> None:
        for raw, problem in (
            ({}, "it has no command"),
            ({"command": " "}, "it has no command"),
            ({"command": ["a.sh"]}, "it has no command"),
            ({"command": "node", "args": "a.js"}, "its args are not a list of strings"),
            ({"command": "node", "args": ["a.js", 5]}, "its args are not a list of strings"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(read_handler(raw).problem, problem)

    def test_a_timeout_that_is_no_length_of_time_counts_as_none(self) -> None:
        for value, seconds in (
            (5, 5.0),
            ("2.5", 2.5),
            (10**400, math.inf),
            (0, None),
            (-5, None),
            (math.nan, None),
            (True, None),
            ("soon", None),
            ([5], None),
            (None, None),
        ):
            with self.subTest(value=value):
                self.assertEqual(read_handler({"command": "x", "timeout": value}).timeout, seconds)

    def test_other_kinds_are_named_by_what_they_call(self) -> None:
        for raw, name in (
            ({"type": "http", "url": "https://example.com"}, "http hook https://example.com"),
            ({"type": "mcp_tool", "tool": "check"}, "mcp_tool hook check"),
            ({"type": "prompt", "prompt": "is this safe?"}, "prompt hook"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(read_handler(raw).name, name)

    def test_only_on_failure_block_must_pass(self) -> None:
        self.assertTrue(read_handler({"command": "x", "onFailure": "block"}).must_pass)
        self.assertFalse(read_handler({"command": "x", "onFailure": "continue"}).must_pass)


if __name__ == "__main__":
    unittest.main()
