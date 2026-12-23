"""Text from outside, made safe to print on one line."""

from __future__ import annotations

import unittest

from codex_hook_bridge.display import notice, one_line


class TestOneLine(unittest.TestCase):
    def test_letters_of_any_alphabet_stay(self) -> None:
        self.assertEqual(one_line("rm -rf build, ünï 日本 😀"), "rm -rf build, ünï 日本 😀")

    def test_what_moves_the_cursor_or_hides_is_written_out(self) -> None:
        for text, shown in (
            ("a\nb\r\tc", r"a\nb\r\tc"),
            ("\x1b[2K\x07", r"\x1b[2K\x07"),
            ("a\u202eb\u200b", r"a\u202eb\u200b"),
            ("a\u2028b\0", r"a\u2028b\x00"),
            ("half \ud800", r"half \ud800"),
        ):
            with self.subTest(shown=shown):
                self.assertEqual(one_line(text), shown)

    def test_a_notice_names_the_tool(self) -> None:
        self.assertEqual(notice("a\nb"), r"codex-hook-bridge: a\nb")


if __name__ == "__main__":
    unittest.main()
