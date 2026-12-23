"""Whole sessions: a guard on one folder, and calls that try to write there by every road."""

from __future__ import annotations

import os
import shlex
import sys
import unittest
from typing import Any

from scratch import ScratchCase, settings

from codex_hook_bridge.translate import translate

GUARD = """
import json, sys
path = json.load(sys.stdin)["tool_input"].get("file_path", "")
sys.exit(2 if path.startswith(sys.argv[1]) else 0)
"""


def patch(*files: str) -> str:
    """A shell command that adds files with apply_patch."""
    added = "".join(f"*** Add File: {name}\n+x\n" for name in files)
    return f"apply_patch <<'EOF'\n*** Begin Patch\n{added}*** End Patch\nEOF"


class GuardedCase(ScratchCase):
    def exit_code(self, tool: str, tool_input: dict[str, Any], guarded: str) -> int:
        """What the bridge answers a call made in app/ when a guard refuses writes to a folder."""
        guard = shlex.join([sys.executable, self.write("guard.py", GUARD), guarded])
        path = self.write("s.json", settings("PreToolUse", guard, matcher="Write|Edit"))
        payload = {
            "hook_event_name": "PreToolUse",
            "cwd": str(self.folder / "app"),
            "tool_name": tool,
            "tool_input": tool_input,
        }
        return self.bridge("hook", "--settings", path, stdin=payload).returncode


class TestLinkedFolders(GuardedCase):
    def test_a_write_through_a_link_meets_a_guard_on_the_real_folder(self) -> None:
        (self.folder / "secret" / "sub").mkdir(parents=True)
        (self.folder / "app").mkdir()
        (self.folder / "app" / "link").symlink_to(self.folder / "secret" / "sub")
        tool_input = {"command": patch("link/k")}
        self.assertEqual(self.exit_code("apply_patch", tool_input, f"{self.folder}/secret/"), 2)

    def test_a_guard_on_the_written_path_still_matches_when_a_system_folder_is_a_link(self) -> None:
        # on macOS /etc is a link to /private/etc; the written path must still be sent
        self.assertEqual(self.exit_code("Bash", {"command": "echo x > /etc/hosts"}, "/etc/"), 2)


class TestGuardedSession(GuardedCase):
    """A session folder app/ with a guard on app/secret/, driven as Codex sends a shell call."""

    def setUp(self) -> None:
        super().setUp()
        self.app = self.folder / "app"
        for name in ("app/secret", "app/src", "elsewhere/inner"):
            (self.folder / name).mkdir(parents=True)
        (self.app / "l2").symlink_to(self.folder / "elsewhere" / "inner")

    def run_tool(self, tool: str, tool_input: dict[str, Any]) -> int:
        return self.exit_code(tool, tool_input, f"{self.app}/secret/")

    def run_script(self, script: str) -> int:
        if "apply_patch" in script:  # a patch is read from the command text itself
            return self.run_tool("exec_command", {"cmd": script})
        return self.run_tool("shell", {"command": ["bash", "-lc", script]})

    def assert_refused(self, *scripts: str) -> None:
        for script in scripts:
            with self.subTest(script=script):
                self.assertEqual(self.run_script(script), 2)

    def written(self, script: str) -> list[str]:
        """The files a script writes, as hooks see them, relative to the scratch folder."""
        payload = {"tool_name": "Bash", "cwd": str(self.app), "tool_input": {"command": script}}
        paths = [found["tool_input"]["file_path"] for found in translate(payload)[1:]]
        return [os.path.relpath(path, self.folder) for path in paths]

    def test_a_cd_to_a_folder_known_only_when_it_runs_keeps_every_folder_seen(self) -> None:
        self.assert_refused(
            'cd "$(git rev-parse --show-toplevel)" && echo x > secret/k',
            "cd $(git rev-parse --show-toplevel) && echo x > secret/k",
            'cd "$PWD" && echo x > secret/k',
            'cd src && cd "$OLDPWD" && echo x > secret/k',
            "cd /tmp && cd - && echo x > secret/k",
            "cd `pwd` && echo x > secret/k",
        )

    def test_a_cd_in_a_background_job_or_a_pipeline_leaves_the_shell_where_it_was(self) -> None:
        self.assert_refused(
            "cd /tmp & echo x > secret/k",
            "cd /tmp | true; echo x > secret/k",
            "true | cd /tmp; echo x > secret/k",
            "cd /tmp && true & echo x > secret/k",
            f"cd /tmp & {patch('secret/k')}",
            f"cd /tmp | true; {patch('secret/k')}",
        )

    def test_a_cd_through_a_link_climbs_back_by_name_as_bash_does_unless_dash_p(self) -> None:
        self.assert_refused("cd l2/.. && echo x > secret/k", "cd -L l2/.. && echo x > secret/k")
        self.assertEqual(self.written("cd -P l2/.. && echo x > k")[0], "elsewhere/k")

    def test_a_folder_made_earlier_in_the_command_is_entered_for_certain(self) -> None:
        builds = "".join(f"mkdir -p d{n}; cd d{n}; make; cd ..; " for n in range(9))
        self.assertEqual(self.run_script(f"{builds}echo done"), 0)
        script = "mkdir -p out; cd out; echo x > f; cd ..; echo y > g"
        self.assertEqual(self.run_script(script), 0)
        self.assertEqual(self.written(script), ["app/out/f", "app/g"])
        self.assertEqual(self.written("mkdir -m 755 -p a/b; cd a; cd b; echo x > f"), ["app/a/b/f"])

    def test_ordinary_commands_pass(self) -> None:
        script = "\n".join(
            [
                "set -e",
                "cd src",
                "echo a > a.txt",
                "ls -la",
                "cd ..",
                "git status",
                "cd src && make",
                "cd ..",
                "mkdir -p build",
                "cd build",
                "cmake ..",
                "cd ..",
                'for f in src/*.py; do python3 -m py_compile "$f"; done',
                "cd src",
                "sed -i.bak 's/a/b/' a.txt",
                "cd ..",
                "npm run lint | tee lint.log",
                "git diff --stat",
                "cd src; echo done > status.txt; cd ..",
                "echo ok",
            ]
        )
        for command in (
            "npm test",
            "git status && git diff",
            "cd src && echo x > out.txt",
            "curl -s https://example.com/api | jq .",
            "tar -czf out.tgz src",
            patch("src/a.py", "README.md"),
            script,
        ):
            with self.subTest(command=command):
                self.assertEqual(self.run_script(command), 0)

    def test_a_patch_inside_a_bash_script_follows_the_cd_before_it_there(self) -> None:
        for script, code in ((f"cd secret && {patch('k')}", 2), (patch("k"), 0)):
            argv = ["bash", "-lc", script]
            for tool, tool_input in (
                ("shell", {"command": argv}),
                ("local_shell", {"action": {"type": "exec", "command": argv}}),
                ("exec_command", {"cmd": f"bash -lc {shlex.quote(script)}"}),
            ):
                with self.subTest(tool=tool, code=code):
                    self.assertEqual(self.run_tool(tool, tool_input), code)

    def test_a_shift_inside_arithmetic_is_not_a_heredoc(self) -> None:
        self.assert_refused(
            "echo $((1<<2))\necho x > secret/k\n2",
            "((n = 1<<2))\necho x > secret/k\n2",
            'echo "$((1<<2))"\necho x > secret/k\n2',
        )

    def test_pushd_and_popd_are_followed_like_cd(self) -> None:
        self.assert_refused(
            "cd src && pushd .. && echo x > secret/k",
            "pushd secret && pushd /tmp && popd && echo x > k",
            "cd secret && pushd /tmp && pushd && echo x > k",
            "cd secret && pushd /tmp && pushd +1 && echo x > k",
            "cd /tmp && popd && echo x > secret/k",
        )
        self.assertEqual(self.run_script("pushd src && popd && echo x > out.txt"), 0)
        script = "pushd src && echo a > a.txt && popd && echo b > b.txt"
        self.assertEqual(self.written(script), ["app/src/a.txt", "app/b.txt"])


if __name__ == "__main__":
    unittest.main()
