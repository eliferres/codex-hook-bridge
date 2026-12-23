"""Code mode: the commands, patches and file writes read out of a script."""

from __future__ import annotations

import unittest

from payloads import names, read

from codex_hook_bridge.code_mode import UNRESOLVED
from codex_hook_bridge.translate import COMMAND_MAX, Untranslatable

ADD_FILE = r"*** Begin Patch\n*** Add File: x.txt\n+hi\n*** End Patch"


def commands(script: str) -> list[str]:
    """The shell commands a script runs."""
    return [text for tool, text in names(read("exec", {"code": script})) if tool == "Bash"]


class TestScripts(unittest.TestCase):
    def test_code_mode_nested_shell_and_patch_calls_are_judged_as_themselves(self) -> None:
        script = (
            'await tools.exec_command({cmd: "rm -rf build"});\n'
            f'await tools.apply_patch("{ADD_FILE}");'
        )
        out = read("exec", {"code": script})
        self.assertEqual(names(out), [("Bash", "rm -rf build"), ("Write", "/work/app/x.txt")])

    def test_a_script_is_read_wherever_codex_puts_it(self) -> None:
        script = "tools.exec_command({cmd: 'ls'})"
        for given in ({"code": script}, {"input": script}, {"command": script}, script):
            with self.subTest(given=given):
                self.assertEqual(names(read("exec", given)), [("Bash", "ls")])

    def test_a_script_that_calls_nothing_passes_through_as_itself(self) -> None:
        for given in ({"code": "text('hi')"}, {}):
            with self.subTest(given=given):
                (payload,) = read("exec", given)
                self.assertEqual((payload["tool_name"], payload["tool_input"]), ("exec", given))

    def test_a_script_too_long_to_read_in_time_is_refused_not_passed(self) -> None:
        with self.assertRaisesRegex(Untranslatable, "script is 1000001 characters long"):
            read("exec", {"code": "x" * (COMMAND_MAX + 1)})


class TestCommands(unittest.TestCase):
    def test_a_command_is_read_however_its_tool_is_reached(self) -> None:
        for script in (
            'tools.exec_command({cmd: "ls -l"})',
            "tools['exec_command']({'cmd': 'ls -l'})",
            'tools?.exec_command?.({"cmd":`ls -l`, yield_time_ms: 1000})',
            "const {exec_command} = tools; exec_command ( { cmd : 'ls -l' } )",
            "tools.exec_command(/* now, (quickly */ {cmd: 'ls -l', // , {\n tty: [1, 2]})",
            "tools.write_stdin({session_id: 3, chars: 'ls -l'})",
        ):
            with self.subTest(script=script):
                self.assertEqual(commands(script), ["ls -l"])

    def test_a_command_writes_in_the_folder_its_call_names(self) -> None:
        for folder, expected in (("sub", "/work/app/sub/a"), ("/other", "/other/a")):
            with self.subTest(folder=folder):
                script = f"tools.exec_command({{cmd: 'echo x > a', workdir: '{folder}'}})"
                self.assertEqual(names(read("exec", {"code": script}))[1:], [("Write", expected)])

    def test_a_command_that_is_no_string_is_passed_as_the_code_that_makes_it(self) -> None:
        for given in ("{cmd: command}", "{cmd: 'rm ' + name}", "options", "{...options}"):
            with self.subTest(given=given):
                self.assertEqual(commands(f"tools.exec_command({given})"), [given])
        self.assertEqual(commands("tools.exec_command()"), [""])

    def test_a_script_cut_off_in_a_call_is_read_up_to_there(self) -> None:
        self.assertEqual(commands("tools.exec_command({cmd: 'ls'"), ["ls"])

    def test_a_string_holds_what_javascript_says_it_does(self) -> None:
        for literal, text in {
            r"'a\tb\\n\0'": "a\tb\\n\0",
            r"'it\'s \q'": "it's q",
            r"'\x41\u0042\u{43}'": "ABC",
            r"'\ud83d\ude00 \u{1F600}'": "\U0001f600 \U0001f600",
            r"'\ud83d'": "\ufffd",
            "'a \\\nb \\\r\nc'": "a b c",
            "`a\nb`": "a\nb",
            r"String.raw`a\nb`": r"a\nb",
        }.items():
            with self.subTest(literal=literal):
                self.assertEqual(commands(f"tools.exec_command({{cmd: {literal}}})"), [text])


class TestPatches(unittest.TestCase):
    def test_a_patch_may_be_put_together_from_strings(self) -> None:
        lines = ADD_FILE.split(r"\n")
        for argument in (
            f"`{ADD_FILE}`",
            "\n+ ".join(rf"'{line}\n'" for line in lines),
            f"[{', '.join(map(repr, lines))}].join('\\n')",
        ):
            with self.subTest(argument=argument):
                out = read("exec", {"code": f"tools.apply_patch({argument})"})
                self.assertEqual(names(out), [("Write", "/work/app/x.txt")])

    def test_a_patch_held_in_a_variable_is_not_read(self) -> None:
        out = read("exec", {"code": "tools.apply_patch(patch)"})
        self.assertEqual([each["tool_name"] for each in out], ["exec"])


class TestFileWrites(unittest.TestCase):
    def test_a_code_mode_file_write_is_a_write(self) -> None:
        for call in ("fs.writeFileSync", "appendFile", "fs.promises.writeFile"):
            with self.subTest(call=call):
                out = read("exec", {"code": f"{call}('out.json', '{{}}')"})
                self.assertEqual(names(out), [("Write", "/work/app/out.json")])
                self.assertEqual(out[0]["tool_input"]["content"], "{}")
                self.assertEqual(out[0]["codex_derived"], "code-write")

    def test_what_is_not_written_as_a_string_gets_a_stand_in(self) -> None:
        script = "fs.writeFile(path.join(home, 'notes'), data)"
        out = read("exec", {"code": script})
        self.assertEqual(
            [each["tool_input"] for each in out], [{"file_path": UNRESOLVED, "content": script}]
        )


if __name__ == "__main__":
    unittest.main()
