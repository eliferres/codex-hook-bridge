"""apply_patch bodies, read into one call for each thing they do to a file."""

from __future__ import annotations

import itertools
import textwrap
import time
import unittest

from payloads import CWD, names, read


def patch(*lines: str) -> str:
    """A patch with these lines between its two markers."""
    return "\n".join(["*** Begin Patch", *lines, "*** End Patch"])


ADD_ENV = patch("*** Add File: .env", "+K=1")
PATCH = patch(
    "*** Update File: src/app.py",
    "@@",
    " x = 1",
    "-y = 2",
    "+y = 3",
    "*** Add File: .env",
    "+TOKEN=abc",
    "+DEBUG=1",
    "*** Delete File: old.txt",
)


class TestWhatAPatchDoes(unittest.TestCase):
    def test_one_payload_per_file_in_the_order_the_patch_names_them(self) -> None:
        self.assertEqual(
            names(read("apply_patch", {"command": PATCH})),
            [
                ("Edit", "/work/app/src/app.py"),
                ("Write", "/work/app/.env"),
                ("Bash", "rm -- '/work/app/old.txt'"),
            ],
        )

    def test_an_update_hunk_is_an_edit_with_context_on_both_sides(self) -> None:
        edit = read("apply_patch", {"command": PATCH})[0]["tool_input"]
        self.assertEqual(edit["old_string"], "x = 1\ny = 2")
        self.assertEqual(edit["new_string"], "x = 1\ny = 3")

    def test_an_added_file_carries_its_content(self) -> None:
        write = read("apply_patch", {"command": PATCH})[1]["tool_input"]
        self.assertEqual(write["content"], "TOKEN=abc\nDEBUG=1")

    def test_two_hunks_in_one_file_are_two_edits_because_multiedit_is_gone(self) -> None:
        body = patch("*** Update File: a.py", "@@", "-a", "+b", "@@ def f():", "-c", "+d")
        out = read("apply_patch", {"command": body})
        self.assertEqual(
            [(each["tool_name"], each["tool_input"]) for each in out],
            [
                ("Edit", {"file_path": f"{CWD}/a.py", "old_string": "a", "new_string": "b"}),
                ("Edit", {"file_path": f"{CWD}/a.py", "old_string": "c", "new_string": "d"}),
            ],
        )

    def test_a_move_is_mv_then_the_edit_lands_on_the_new_path(self) -> None:
        body = patch("*** Update File: a.py", "*** Move to: b.py", "@@", "-x", "+y")
        out = read("apply_patch", {"command": body})
        self.assertEqual(
            names(out),
            [("Bash", "mv -- '/work/app/a.py' '/work/app/b.py'"), ("Edit", "/work/app/b.py")],
        )
        self.assertEqual(out[0]["codex_derived"], "patch-move")

    def test_a_move_that_changes_nothing_still_writes_the_new_path(self) -> None:
        body = patch("*** Update File: a.py", "*** Move to: b.py", "@@")
        out = read("apply_patch", {"command": body})
        self.assertEqual(names(out)[1:], [("Write", "/work/app/b.py")])
        self.assertEqual(out[1]["codex_derived"], "patch-empty")

    def test_a_quote_in_a_file_name_cannot_end_the_word_it_is_in(self) -> None:
        out = read("apply_patch", {"command": patch("*** Delete File: it's; ls")})
        self.assertEqual(names(out), [("Bash", "rm -- '/work/app/it'\\''s; ls'")])


class TestReadAsCodexReadsIt(unittest.TestCase):
    """Each case was compared with Codex's own parser."""

    def test_indented_file_headers_are_read_because_codex_trims_each_line(self) -> None:
        body = patch(
            " *** Add File: .env",
            "+K=1",
            "\t*** Add File: b/.env",
            "+K=2",
            "  *** Update File: a.py",
            "@@",
            "-x",
            "+y",
        )
        self.assertEqual(
            names(read("apply_patch", {"command": body})),
            [
                ("Write", "/work/app/.env"),
                ("Write", "/work/app/b/.env"),
                ("Edit", "/work/app/a.py"),
            ],
        )

    def test_an_indented_header_inside_an_update_section_is_context_as_in_codex(self) -> None:
        body = patch("*** Update File: a.py", "@@", "-x", "+y", " *** Add File: .env")
        out = read("apply_patch", {"command": body})
        self.assertEqual(names(out), [("Edit", "/work/app/a.py")])
        self.assertEqual(out[0]["tool_input"]["new_string"], "y\n*** Add File: .env")

    def test_lines_split_on_newline_only_as_codex_does(self) -> None:
        body = "*** Begin Patch\r\n*** Add File: x\r/../.env\r\n+A\rB\u2028C\r\n*** End Patch\r\n"
        out = read("apply_patch", {"command": body})
        self.assertEqual(names(out), [("Write", "/work/app/.env")])
        self.assertEqual(out[0]["tool_input"]["content"], "A\rB\u2028C")

    def test_which_lines_belong_to_a_hunk(self) -> None:
        cases = {
            "the first @@ may be missing": (["-a", "+b"], ("a", "b")),
            "a blank line is context": (["@@", "-a", "", "+b"], ("a\n", "\nb")),
            "not after the end of the file": (["-a", "+b", "*** End of File", ""], ("a", "b")),
            "which nothing before it can end": (["*** End of File", "-a", "+b"], ("a", "b")),
            "two carriage returns are dropped": (["-a\r\r", "+b\r\r"], ("a", "b")),
            "a line of no kind is left out": (["-a", "junk", "+b"], ("a", "b")),
        }
        for case, (lines, sides) in cases.items():
            with self.subTest(case=case):
                out = read("apply_patch", {"command": patch("*** Update File: a.py", *lines)})
                given = [each["tool_input"] for each in out]
                self.assertEqual([(g["old_string"], g["new_string"]) for g in given], [sides])

    def test_the_last_line_ends_the_patch_even_when_it_is_indented(self) -> None:
        body = "*** Begin Patch\n*** Update File: a.py\n-a\n+b\n *** End Patch"
        edit = read("apply_patch", {"command": body})[0]["tool_input"]
        self.assertEqual((edit["old_string"], edit["new_string"]), ("a", "b"))

    def test_an_environment_is_no_file(self) -> None:
        body = patch("*** Environment ID: remote", "*** Add File: .env", "+K=1")
        out = read("apply_patch", {"command": body})
        self.assertEqual(names(out), [("Write", "/work/app/.env")])

    def test_a_patch_still_wrapped_in_its_heredoc_is_read(self) -> None:
        for command in (f"<<'EOF'\n{ADD_ENV}\nEOF", ["apply_patch", f"<<'EOF'\n{ADD_ENV}\nEOF\n"]):
            with self.subTest(command=command):
                out = read("apply_patch", {"command": command})
                self.assertEqual(names(out)[1:], [("Write", "/work/app/.env")])

    def test_a_patch_cut_off_before_its_end_is_read_up_to_there(self) -> None:
        out = read("apply_patch", {"command": ADD_ENV.removesuffix("\n*** End Patch")})
        self.assertEqual(names(out), [("Write", "/work/app/.env")])


class TestThroughTheShell(unittest.TestCase):
    def test_a_patch_sent_through_the_shell_is_split_the_same_way(self) -> None:
        out = read("Bash", {"command": f"apply_patch <<'EOF'\n{PATCH}\nEOF"})
        self.assertEqual(out[0]["tool_name"], "Bash")
        self.assertIn(("Edit", "/work/app/src/app.py"), names(out))
        self.assertIn(("Write", "/work/app/.env"), names(out))

    def test_a_shell_patch_ends_only_on_a_line_that_is_the_end_marker(self) -> None:
        body = patch("*** Add File: notes.txt", "+see *** End Patch", "*** Add File: .env", "+K=1")
        out = read("Bash", {"command": f"apply_patch <<'EOF'\n{body}\nEOF"})
        self.assertIn(("Write", "/work/app/.env"), names(out))

    def test_an_indented_end_marker_in_an_update_is_a_line_of_the_file(self) -> None:
        update = ("*** Update File: notes.md", "@@", " *** End Patch", "-old", "+new")
        body = patch(*update, "*** Add File: b.txt", "+b")
        for command in (f"apply_patch <<'E' && git add -A\n{body}\nE", f"apply_patch '{body}'"):
            with self.subTest(command=command):
                edit, write = read("Bash", {"command": command})[1:]
                self.assertEqual(edit["tool_input"]["old_string"], "*** End Patch\nold")
                self.assertEqual(write["tool_input"]["file_path"], f"{CWD}/b.txt")

    def test_the_last_end_marker_counts_when_all_are_indented(self) -> None:
        lines = ("*** Begin Patch", "*** Update File: a", "@@", " *** End Patch", "-x", "+y")
        body = "\n".join([*lines, " *** End Patch"])
        command = f"apply_patch \"$(cat <<'E'\n{body}\nE\n)\""
        edit = read("Bash", {"command": command})[1]["tool_input"]
        self.assertEqual(edit["new_string"], "*** End Patch\ny")

    def test_a_begin_marker_among_the_lines_is_a_line_of_the_file(self) -> None:
        lines = ("*** Begin Patch", "*** Add File: a", "+Starts with `*** Begin Patch`", "+K=1")
        body = "\n".join([*lines, " *** End Patch"])
        write = read("Bash", {"command": f"apply_patch <<'E'\n{body}\nE"})[1]["tool_input"]
        self.assertEqual(write["content"], "Starts with `*** Begin Patch`\nK=1")

    def test_a_cd_before_a_shell_patch_moves_where_its_paths_resolve(self) -> None:
        out = read("Bash", {"command": f"cd sub && apply_patch <<'EOF'\n{ADD_ENV}\nEOF"})
        self.assertIn(("Write", "/work/app/sub/.env"), names(out))
        self.assertNotIn(("Write", "/work/app/.env"), names(out))

    def test_a_quoted_cd_or_one_in_a_closed_subshell_does_not_move_a_shell_patch(self) -> None:
        body = patch("*** Add File: k", "+x")
        for prefix in ("echo 'a;cd /nowhere' ; ", "(cd /nowhere) && "):
            with self.subTest(prefix=prefix):
                command = f"{prefix}apply_patch <<'EOF'\n{body}\nEOF"
                out = read("Bash", {"command": command}, cwd="/work/secret")
                self.assertIn(("Write", "/work/secret/k"), names(out))
                self.assertNotIn(("Write", "/nowhere/k"), names(out))

    def test_a_cd_inside_the_subshell_that_runs_the_patch_still_applies(self) -> None:
        body = patch("*** Add File: k", "+x")
        out = read("Bash", {"command": f"(cd sub && apply_patch <<'EOF')\n{body}\nEOF"})
        self.assertIn(("Write", "/work/app/sub/k"), names(out))

    def test_every_patch_in_a_shell_command_is_read(self) -> None:
        first = f"apply_patch <<'EOF'\n{patch('*** Add File: a.txt', '+a')}\nEOF"
        out = read("Bash", {"command": f"{first}\ncd deep && apply_patch <<'EOF'\n{ADD_ENV}\nEOF"})
        self.assertIn(("Write", "/work/app/a.txt"), names(out))
        self.assertIn(("Write", "/work/app/deep/.env"), names(out))


class TestInAScript(unittest.TestCase):
    """A script may hold several patches, each with an indentation of its own."""

    UPDATE = patch("*** Update File: a", "@@", " *** End Patch", "-x", "*** Add File: b", "+b")
    ADD = patch("*** Add File: c", "+c", "+*** Begin Patch")

    def assert_both_are_read(self, script: str) -> None:
        """Compare with what the two patches become when they are handed over directly."""
        want = [*read("apply_patch", {"command": self.UPDATE})]
        want += read("apply_patch", {"command": self.ADD})
        got = read("Bash", {"command": f"python3 - <<'PY'\n{script}\nPY"})[1:]
        self.assertEqual(
            [each["tool_input"] for each in got], [each["tool_input"] for each in want]
        )

    def test_an_indented_patch_is_read_like_one_at_the_margin(self) -> None:
        for one, two in itertools.product(("", "    ", "\t"), repeat=2):
            update, add = textwrap.indent(self.UPDATE, one), textwrap.indent(self.ADD, two)
            with self.subTest(one=one, two=two):
                self.assert_both_are_read(f'both("""\n{update}\n""", """\n{add}\n""")')
                self.assert_both_are_read(f'both("""{update.lstrip()}""", """{add.lstrip()}""")')

    def test_an_end_marker_further_in_counts_where_no_line_of_a_patch_follows(self) -> None:
        update = self.UPDATE.replace("+b\n", "+b\n ")
        add = textwrap.indent(self.ADD, "    ")
        self.assert_both_are_read(f'apply("""{update}""")\n\napply("""\n{add}\n""")')

    def test_a_first_header_further_in_does_not_set_the_indentation(self) -> None:
        update = self.UPDATE.replace("*** Update", " *** Update")
        self.assert_both_are_read(f'both("""\n{update}\n""", """\n{self.ADD}\n""")')

    def test_text_between_a_begin_marker_and_the_first_header_hides_nothing(self) -> None:
        for text in ('\\n" + """\\', "\n{more}", "\n# one\n\n# two"):
            update, add = (
                each.replace("Begin Patch", f"Begin Patch{text}", 1)
                for each in (self.UPDATE, self.ADD)
            )
            with self.subTest(text=text):
                self.assert_both_are_read(f'both("""\n{update}\n""", """\n{add}\n""")')

    def test_a_begin_marker_with_another_one_before_a_header_starts_no_patch(self) -> None:
        both = textwrap.indent(f"{self.UPDATE}\n{self.ADD}", "  ")
        self.assert_both_are_read(f'# all after a *** Begin Patch\napply("""\n{both}\n""")')

    def test_a_script_of_very_many_patches_is_read_in_time(self) -> None:
        many = textwrap.indent(patch("*** Delete File: a") + "\n", " ") * 15_000
        started = time.monotonic()
        out = read("Bash", {"command": f"python3 - <<'PY'\n{many}PY"})
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(names(out)[1:], [("Bash", f"rm -- '{CWD}/a'")])


class TestUnderAnotherKey(unittest.TestCase):
    def test_a_patch_under_a_key_not_read_passes_through_so_match_all_hooks_see_it(self) -> None:
        for key in ("input", "patch"):
            with self.subTest(key=key):
                out = read("apply_patch", {key: PATCH})
                self.assertEqual(
                    [(each["tool_name"], each["tool_input"]) for each in out],
                    [("apply_patch", {key: PATCH})],
                )


if __name__ == "__main__":
    unittest.main()
