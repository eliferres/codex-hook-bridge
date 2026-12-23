"""Claude Code's rule for which tool names a matcher selects."""

from __future__ import annotations

import unittest

from codex_hook_bridge.translate import matcher_error, matcher_fits


class TestMatchers(unittest.TestCase):
    def test_empty_star_and_absent_match_everything(self) -> None:
        for matcher in ("", "*", None):
            with self.subTest(matcher=matcher):
                self.assertTrue(matcher_fits(matcher, "Bash"))
                self.assertEqual(matcher_error(matcher), "")

    def test_plain_names_are_exact_lists_split_on_bars_or_commas(self) -> None:
        for matcher, value, fits in (
            ("Edit|Write", "Write", True),
            ("Edit, Write", "Write", True),
            ("Edit", "NotebookEdit", False),
            ("code-reviewer", "code-reviewer", True),
            ("Edit\n", "Edit", True),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual(matcher_fits(matcher, value), fits)
                self.assertEqual(matcher_error(matcher), "")

    def test_anything_else_is_an_unanchored_regular_expression(self) -> None:
        for matcher, value, fits in (
            ("Edit.*", "NotebookEdit", True),
            ("^Edit$", "NotebookEdit", False),
            ("mcp__github__.*", "mcp__github__create_issue", True),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual(matcher_fits(matcher, value), fits)
                self.assertEqual(matcher_error(matcher), "")

    def test_a_broken_regular_expression_matches_nothing_and_says_why(self) -> None:
        for matcher in ("Bash(", "(?<tool>Bash)", "a{99999999999999}", "(" * 5000 + ")" * 5000):
            with self.subTest(matcher=matcher[:20]):
                self.assertFalse(matcher_fits(matcher, "Bash"))
                self.assertNotEqual(matcher_error(matcher), "")


if __name__ == "__main__":
    unittest.main()
