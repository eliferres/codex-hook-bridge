"""The command line, run the way Codex runs it."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from typing import Any
from unittest import mock

from scratch import REFUSE, ScratchCase, say, settings
from session_log import meta

from codex_hook_bridge import __version__, cli
from codex_hook_bridge.translate import COMMAND_MAX

DEEP = "[" * 200_000 + "]" * 200_000


def call(command: str = "ls", **fields: object) -> dict[str, Any]:
    tool_input = {"command": command}
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": tool_input}
    return {**payload, **fields}


class HookCase(ScratchCase):
    def setUp(self) -> None:
        super().setUp()
        self.guard = self.write("guard.json", settings("PreToolUse", REFUSE, matcher="Bash"))

    def assert_refused(self, done: subprocess.CompletedProcess[str], why: str) -> None:
        self.assertEqual((done.returncode, done.stdout, done.stderr), (2, "", f"{why}\n"))

    def assert_failed(
        self, done: subprocess.CompletedProcess[str], why: str, code: int = 1
    ) -> None:
        """Fail unless the bridge gave up with one line of its own."""
        self.assertEqual((done.returncode, done.stdout), (code, ""), done.stderr)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertTrue(done.stderr.startswith("codex-hook-bridge: "), done.stderr)
        self.assertIn(why, done.stderr)


class TestCommandLine(HookCase):
    def test_version_prints_the_command_and_version(self) -> None:
        done = self.bridge("--version")
        self.assertEqual((done.returncode, done.stdout), (0, f"codex-hook-bridge {__version__}\n"))

    def test_no_command_is_a_usage_error(self) -> None:
        self.assert_failed(self.bridge(), "a command is required (hook, translate, parity)", 2)

    def test_a_bad_option_in_hook_mode_is_one_line_and_exit_1_not_a_refusal(self) -> None:
        for budget in ("abc", "0", "-5", "nan", "inf"):
            with self.subTest(budget=budget):
                done = self.bridge("hook", f"--budget={budget}", stdin={"hook_event_name": "Stop"})
                self.assert_failed(done, "--budget")

        done = self.bridge("--budget", "5", "hook", stdin={"hook_event_name": "Stop"})
        self.assert_failed(done, "invalid choice: '5'")

    def test_a_bad_option_elsewhere_is_one_line_and_exit_2(self) -> None:
        self.assert_failed(self.bridge("parity", "--bogus"), "--bogus", 2)
        self.assert_failed(self.bridge("parity", "--budget", "hook"), "--budget", 2)


class TestProject(HookCase):
    """The project is the folder the session started in, wherever a single call runs."""

    def setUp(self) -> None:
        super().setUp()
        self.project = self.folder / "project"
        self.write("project/.claude/settings.json", settings("PreToolUse", REFUSE))

    def test_its_hooks_judge_a_call_made_in_another_folder(self) -> None:
        for cwd in (str(self.folder / "elsewhere"), str(self.project / "src"), "/a\0b", None):
            with self.subTest(cwd=cwd):
                done = self.bridge("hook", stdin=call(cwd=cwd), cwd=self.project)
                self.assert_refused(done, "refused by guard")

    def test_settings_in_the_folder_of_a_call_are_not_read(self) -> None:
        elsewhere = self.write("elsewhere/.claude/settings.json", {"disableAllHooks": True})
        folder = os.path.dirname(os.path.dirname(elsewhere))
        done = self.bridge("hook", stdin=call(cwd=folder), cwd=self.project)
        self.assert_refused(done, "refused by guard")
        done = self.bridge("hook", stdin=call(cwd=str(self.project)))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_project_dir_names_another_and_is_what_hooks_see(self) -> None:
        self.write("project/.claude/guard.sh", "echo guarded >&2; exit 2")
        guard = settings("PreToolUse", 'sh "$CLAUDE_PROJECT_DIR/.claude/guard.sh"')
        self.write("project/.claude/settings.json", guard)
        payload = call(cwd=str(self.project / "src"))
        done = self.bridge("hook", "--project-dir", str(self.project), stdin=payload)
        self.assert_refused(done, "guarded")
        self.assert_refused(self.bridge("hook", stdin=payload, cwd=self.project), "guarded")

    def test_a_project_that_has_been_deleted_leaves_the_user_s_hooks(self) -> None:
        self.write("config/settings.json", settings("PreToolUse", REFUSE))
        gone = self.folder / "gone"
        gone.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(gone)
        gone.rmdir()
        env = {"CLAUDE_CONFIG_DIR": str(self.folder / "config")}
        stdin, err = io.StringIO(json.dumps(call())), io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch("sys.stdin", stdin), redirect_stderr(err):
            self.assertEqual(cli.main(["hook"]), 2)
        self.assertIn("refused by guard\n", err.getvalue())


class TestHook(HookCase):
    def test_a_refusal_is_exit_2_with_the_hook_s_reason(self) -> None:
        done = self.bridge("hook", "--settings", self.guard, stdin=call("rm -rf build"))
        self.assert_refused(done, "refused by guard")

    def test_an_answer_in_json_goes_to_stdout(self) -> None:
        answer = {"systemMessage": "ünï"}
        path = self.write("s.json", settings("Stop", say(answer)))
        done = self.bridge("hook", "--settings", path, stdin={"hook_event_name": "Stop"})
        self.assertEqual((done.returncode, json.loads(done.stdout), done.stderr), (0, answer, ""))

    def test_hooks_get_the_claude_shaped_copy_of_a_codex_session_log(self) -> None:
        log = self.write("rollout.jsonl", json.dumps(meta("sess-1")) + "\n")
        path = self.write("s.json", settings("Stop", self.recorder("seen")))
        state = self.folder / "logs"
        args = ("hook", "--settings", path, "--state-dir", str(state))
        for given, seen in ((log, str(state / "sess-1.jsonl")), ("/no/such/log", "/no/such/log")):
            with self.subTest(given=given):
                self.bridge(*args, stdin={"hook_event_name": "Stop", "transcript_path": given})
                self.assertEqual(self.recorded("seen")[-1]["transcript_path"], seen)

    def test_event_names_the_event_only_when_the_payload_does_not(self) -> None:
        path = self.write("s.json", settings("Stop", self.recorder("stop"), "exit 2"))
        for payload in ({}, {"hook_event_name": "Stop"}):
            with self.subTest(payload=payload):
                done = self.bridge("hook", "--settings", path, "--event", "Stop", stdin=payload)
                self.assertEqual(json.loads(done.stdout)["decision"], "block")
                self.assertEqual(self.recorded("stop")[-1]["hook_event_name"], "Stop")
        done = self.bridge("hook", "--settings", self.guard, "--event", "Stop", stdin=call())
        self.assert_refused(done, "refused by guard")

    def test_a_broken_settings_file_is_skipped_and_named_and_the_others_still_guard(self) -> None:
        broken = self.write("broken.json", "{oops")
        args = ("hook", "--settings", broken)
        done = self.bridge(*args, "--settings", self.guard, stdin=call())
        self.assertEqual(done.returncode, 2)
        self.assertIn("refused by guard\n", done.stderr)
        self.assertIn("broken.json is not valid JSON", done.stderr)
        alone = self.bridge(*args, stdin={"hook_event_name": "Stop"})
        self.assertEqual((alone.returncode, len(alone.stderr.splitlines())), (0, 1))
        self.assertIn("is not valid JSON", alone.stderr)
        self.assertIn("; that file's hooks did not run", alone.stderr)
        self.assertEqual(json.loads(alone.stdout), {"systemMessage": alone.stderr.rstrip("\n")})

    def test_odd_tool_inputs_pass_without_a_word(self) -> None:
        questions = {"questions": [{"question": "q", "options": 5}]}
        for tool, tool_input in (
            ("web_search", {"open": ["https://example.com"]}),
            ("web_search", {"search_query": "plain"}),
            ("request_user_input", questions),
        ):
            with self.subTest(tool_input=tool_input):
                payload = call(tool_name=tool, tool_input=tool_input)
                done = self.bridge("hook", "--settings", self.guard, stdin=payload)
                self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_a_guard_still_judges_a_payload_that_is_hard_to_read(self) -> None:
        plain = json.dumps(call())
        number = plain[:-1] + f', "n": {"1" * 5000}}}'
        for name, text in (
            ("a byte order mark", "\ufeff" + plain),
            ("half of a surrogate pair", json.dumps(call("echo \ud800"))),
            ("a number of thousands of digits", number),
            ("nested too deep", plain[:-1] + f', "deep": {DEEP}}}'),
        ):
            with self.subTest(name):
                done = self.bridge("hook", "--settings", self.guard, stdin=text)
                self.assertEqual(done.returncode, 2, done.stderr)

    def test_a_guard_still_judges_a_payload_that_is_not_utf_8(self) -> None:
        self.write("payload", json.dumps(call("echo ~")))
        shell = r"""tr '~' '\351' <payload | "$@" """
        done = self.bridge("hook", "--settings", self.guard, shell=shell)
        self.assert_refused(done, "refused by guard")

    def test_a_refusal_gets_out_when_nobody_can_read_the_reason(self) -> None:
        for closed in (">&-", "2>&-", ">&- 2>&-"):
            with self.subTest(closed=closed):
                args = ("hook", "--settings", self.guard)
                done = self.bridge(*args, stdin=call(), shell=f'exec "$@" {closed}')
                self.assertEqual(done.returncode, 2)

    def test_a_refusal_gets_out_when_the_reader_has_gone(self) -> None:
        reading, writing = os.pipe()
        os.close(reading)
        stdin = io.StringIO(json.dumps(call()))
        with open(writing, "w") as nobody, redirect_stderr(nobody), mock.patch("sys.stdin", stdin):
            self.assertEqual(cli.main(["hook", "--settings", self.guard]), 2)

    def test_a_reason_the_terminal_has_no_letters_for_is_escaped(self) -> None:
        path = self.write("s.json", settings("PreToolUse", "echo é >&2; exit 2"))
        shell = 'env PYTHONIOENCODING=ascii "$@"'
        done = self.bridge("hook", "--settings", path, stdin=call(), shell=shell)
        self.assert_refused(done, r"\xe9")


class TestItsOwnFailures(HookCase):
    """Exit 2 would read as a refusal, so a bridge that cannot do its work exits 1."""

    def test_a_payload_that_is_none(self) -> None:
        for text, why in (
            ("", "stdin is not JSON"),
            ("not json", "stdin is not JSON"),
            ("[1]", "stdin is not a JSON object"),
            ("{}", "the payload names no event; name it with --event"),
        ):
            with self.subTest(text=text):
                self.assert_failed(self.bridge("hook", "--settings", self.guard, stdin=text), why)
        closed = self.bridge("hook", "--settings", self.guard, shell='exec "$@" <&-')
        self.assert_failed(closed, "stdin is not JSON")

    def test_a_settings_file_that_is_not_there(self) -> None:
        done = self.bridge("hook", "--settings", "/no/such/file", stdin=call())
        self.assert_failed(done, "cannot read /no/such/file: no such file")

    def test_a_payload_that_never_ends(self) -> None:
        done = self.bridge("hook", "--budget", "0.3", shell='sleep 1 | "$@"')
        self.assert_failed(done, "the payload or the settings took too long to arrive")

    def test_anything_unexpected(self) -> None:
        for error, line in (
            (RuntimeError("boom"), "codex-hook-bridge: internal error: RuntimeError: boom\n"),
            (KeyboardInterrupt(), "codex-hook-bridge: interrupted\n"),
        ):
            stdin, stderr = io.StringIO('{"hook_event_name": "Stop"}'), io.StringIO()
            with self.subTest(line=line), redirect_stderr(stderr), mock.patch("sys.stdin", stdin):
                with mock.patch.object(cli, "run_hook", side_effect=error):
                    self.assertEqual(cli.main(["hook", "--settings", self.guard]), 1)
                self.assertEqual(stderr.getvalue(), line)

    def test_an_interrupt_leaves_no_hook_running_and_refuses_the_call(self) -> None:
        pid = self.folder / "pid"
        path = self.write("s.json", settings("PreToolUse", f"echo $$ >{pid}; kill $PPID; sleep 30"))
        done = self.bridge("hook", "--settings", path, stdin=call())
        self.assertEqual(done.returncode, 2)
        self.assertIn("the bridge was interrupted before 1 of 1 hook runs", done.stderr)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid.read_text()), 0)  # asks only whether it is there


class TestTranslate(HookCase):
    def test_it_prints_one_line_per_payload(self) -> None:
        payload = {"tool_name": "Bash", "cwd": "/work/app"}
        for command, lines in (
            ("echo hi > a.txt", ["echo hi > a.txt", "/work/app/a.txt  [shell-write]"]),
            ("echo a\necho \x1b[2K", [r"echo a\necho \x1b[2K"]),
            ("echo \ud800", [r"echo \ud800"]),
        ):
            with self.subTest(command=command):
                done = self.bridge(
                    "translate", stdin={**payload, "tool_input": {"command": command}}
                )
                tools = ("Bash", "Write")
                expected = [f"{tool:<10} {line}" for tool, line in zip(tools, lines)]
                self.assertEqual(done.stdout.splitlines(), expected)

    def test_a_payload_without_a_known_field_is_shown_as_json(self) -> None:
        for payload, line in (
            ({"tool_name": "mcp__a__b", "tool_input": {"é": 1}}, 'mcp__a__b  {"é": 1}'),
            ({"hook_event_name": "Stop"}, "Stop       {}"),
            ({"hook_event_name": "Stop", "tool_input": "x"}, 'Stop       "x"'),
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.bridge("translate", stdin=payload).stdout, f"{line}\n")

    def test_json_prints_the_full_payloads(self) -> None:
        payload = {"tool_name": "view_image", "cwd": "/w", "tool_input": {"path": "x.png"}}
        out = json.loads(self.bridge("translate", "--json", stdin=payload).stdout)
        self.assertEqual(out[0]["tool_input"], {"file_path": "/w/x.png"})

    def test_what_it_cannot_read_is_one_line_and_exit_2(self) -> None:
        self.assert_failed(self.bridge("translate", stdin="not json"), "stdin is not JSON", 2)
        long = self.bridge("translate", stdin=call("x" * (COMMAND_MAX + 1)))
        self.assert_failed(long, "characters long", 2)
        self.assertNotIn("internal error", long.stderr)
        deep = self.bridge("translate", stdin=f'{{"deep": {DEEP}}}')
        self.assert_failed(deep, "the payload is nested too deep to read", 2)


class TestAsAFunction(unittest.TestCase):
    def test_without_arguments_it_takes_the_process_s_own(self) -> None:
        stderr = io.StringIO()
        with mock.patch.object(sys, "argv", ["codex-hook-bridge"]), redirect_stderr(stderr):
            self.assertEqual(cli.main(), 2)
        self.assertIn("a command is required", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
