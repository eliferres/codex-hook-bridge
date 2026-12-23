"""Codex payloads in, Claude Code payloads out."""

from __future__ import annotations

import os
import time
import unittest
from unittest import mock

from payloads import CWD, names, read, written
from scratch import ScratchCase

from codex_hook_bridge.translate import COMMAND_MAX, Untranslatable, shell_targets, translate

PATCH = "apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: k\n+x\n*** End Patch\nEOF"


class TestPayloads(unittest.TestCase):
    def test_every_payload_keeps_the_session_fields_and_names_the_codex_tool(self) -> None:
        out = read("Bash", {"command": "echo x > a; echo y > b"})
        self.assertEqual(len(out), 3)
        for each in out:
            self.assertEqual(each["session_id"], "s1")
            self.assertEqual(each["cwd"], CWD)
            self.assertEqual(each["codex_tool_name"], "Bash")

    def test_a_payload_without_a_tool_is_returned_as_is(self) -> None:
        payload = {"hook_event_name": "Stop", "session_id": "s1"}
        self.assertEqual(translate(payload), [payload])

    def test_json_that_is_no_payload_becomes_nothing(self) -> None:
        for given in ([1], "text", None):
            with self.subTest(given=given):
                self.assertEqual(translate(given), [])  # type: ignore[arg-type]

    def test_a_command_may_come_without_a_key(self) -> None:
        for given in ("echo x > .env", ["bash", "-lc", "echo x > .env"]):
            with self.subTest(given=given):
                self.assertEqual(names(read("Bash", given))[1:], [("Write", "/work/app/.env")])

    def test_a_shell_call_with_nothing_to_run_is_still_a_bash_call(self) -> None:
        for given in ({}, None, 3, {"command": ""}, {"command": 7}):
            with self.subTest(given=given):
                (payload,) = read("Bash", given)
                self.assertEqual(payload["tool_name"], "Bash")
                self.assertEqual(payload["tool_input"], given if isinstance(given, dict) else {})

    def test_what_is_typed_into_a_running_shell_is_a_command(self) -> None:
        out = read("write_stdin", {"session_id": 3, "chars": "echo x > .env\n"})
        self.assertEqual(names(out), [("Bash", "echo x > .env\n"), ("Write", "/work/app/.env")])
        self.assertEqual(read("write_stdin", {"session_id": 3, "chars": ""}), [])

    def test_a_call_nested_deeper_than_can_be_read_is_refused_not_passed(self) -> None:
        message: list[object] = []
        for _ in range(100_000):
            message = [message]
        with self.assertRaises(Untranslatable):
            read("send_message", {"message": message})


class TestShellCalls(unittest.TestCase):
    def test_every_codex_shell_name_becomes_bash(self) -> None:
        for tool in ("Bash", "exec_command", "shell", "local_shell"):
            with self.subTest(tool=tool):
                key = "cmd" if tool == "exec_command" else "command"
                self.assertEqual(names(read(tool, {key: "ls"})), [("Bash", "ls")])

    def test_an_argv_command_is_joined_with_shell_quoting_wherever_it_sits(self) -> None:
        argv = ["bash", "-lc", "cd /secret && echo x > .env"]
        joined = ("Bash", "bash -lc 'cd /secret && echo x > .env'")
        for given in ({"command": argv}, {"action": {"type": "exec", "command": argv}}):
            with self.subTest(given=given):
                out = read("local_shell", given)
                self.assertEqual(names(out), [joined, ("Write", "/secret/.env")])

    def test_a_command_runs_in_the_folder_its_call_names(self) -> None:
        argv = ["bash", "-lc", "echo x > .env"]
        for folder, path in (("/secret", "/secret/.env"), ("sub", "/work/app/sub/.env")):
            for given in (
                {"action": {"type": "exec", "working_directory": folder, "command": argv}},
                {"command": argv, "workdir": folder},
                {"command": argv, "cwd": folder},
            ):
                with self.subTest(given=given):
                    self.assertEqual(names(read("local_shell", given))[1:], [("Write", path)])

    def test_a_payload_with_no_folder_is_read_in_the_one_the_bridge_is_in(self) -> None:
        gone = mock.Mock(side_effect=FileNotFoundError)
        for here, path in ((mock.Mock(return_value="/here"), "/here/a"), (gone, "/a")):
            with self.subTest(path=path), mock.patch("os.getcwd", here):
                self.assertEqual(written("echo x > a", cwd=None), [path])


class TestShellWrites(ScratchCase):
    def test_a_plain_command_is_one_bash_payload(self) -> None:
        out = read("Bash", {"command": "ls -la"})
        self.assertEqual(names(out), [("Bash", "ls -la")])
        self.assertNotIn("codex_derived", out[0])

    def test_a_redirect_is_also_a_write_to_its_target(self) -> None:
        command = "echo hi > notes.md"
        out = read("Bash", {"command": command})
        self.assertEqual(names(out), [("Bash", command), ("Write", "/work/app/notes.md")])
        self.assertEqual(out[1]["codex_derived"], "shell-write")

    def test_a_redirect_inside_quotes_or_a_heredoc_body_is_not_a_write(self) -> None:
        self.assertEqual(written('git commit -m "a > b"'), [])
        self.assertEqual(written("python3 - <<'EOF'\nprint(1 > 0)\nEOF"), [])

    def test_known_writers_name_their_targets(self) -> None:
        cases = {
            "sed -i '' 's/a/b/' conf.py": ["conf.py"],
            "sed -e s/a/b/ conf.py": [],
            "perl -pi -e 's/a/b/' a.txt b.txt": ["a.txt", "b.txt"],
            "cp src.txt dest.txt": ["dest.txt"],
            "mv -t outdir a b": ["outdir/a", "outdir/b"],
            "cp --target-directory=out src/x.txt": ["out/x.txt"],
            "bash -lc 'echo x > lc.txt'": ["lc.txt"],
            "sh -ec 'tee ec.txt'": ["ec.txt"],
            "timeout 10 cp a.txt b.txt": ["b.txt"],
            "sudo -u git cp a .env": [".env"],
            "timeout -s KILL 10 tee t.txt": ["t.txt"],
            "env -u HOME X=1 cp a envd.txt": ["envd.txt"],
            "sudo -u root nice -n 5 tee nested.txt": ["nested.txt"],
            "(cd sub && echo x > paren.txt)": ["sub/paren.txt"],
            "(sed -i s/a/b/ sub.txt)": ["sub.txt"],
            "tee -a log.txt": ["log.txt"],
            "curl -o page.html https://example.com": ["page.html"],
            "dd if=/dev/zero of=disk.img bs=1": ["disk.img"],
            "git checkout -- a.py b.py": ["a.py", "b.py"],
            "sudo tee /etc/hosts": ["/etc/hosts"],
            "bash -c 'echo x > inner.txt'": ["inner.txt"],
            "echo x 2>/dev/null >&2": [],
            "touch a.txt; ls > list.txt": ["list.txt", "a.txt"],
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(written(command), expected)
                files = [path.removeprefix(f"{CWD}/") for _, path in shell_targets(command, CWD)]
                self.assertEqual(files, expected)

    def test_a_cd_moves_where_a_shell_write_lands(self) -> None:
        cases = {
            "cd /secret && echo x > .env": ["/secret/.env"],
            "cd sub; cp a.txt b.txt": ["sub/b.txt", "b.txt"],  # sub may not exist
            "bash -c 'cd /secret && tee .env'": ["/secret/.env"],
            "(cd sub && echo x > p.txt); echo y > q.txt": ["sub/p.txt", "q.txt"],
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(written(command), expected)

    def test_a_cd_that_may_fail_reports_both_folders_unless_and_and_follows(self) -> None:
        for sep in (" ; ", "\n"):
            with self.subTest(sep=sep):
                files = written(f"cd /nowhere{sep}echo x > f.txt{sep}{PATCH}")
                self.assertEqual(sorted(files), ["/nowhere/f.txt", "/nowhere/k", "f.txt", "k"])
        for command, expected in {
            # after && the next command runs only if the cd worked, after || only if it did not
            "cd /nowhere && echo x > f.txt": ["/nowhere/f.txt"],
            "cd /nowhere || echo x > f.txt": ["f.txt"],
            # a cd sent to the background, or in a pipeline, runs in a subshell and moves nothing
            "cd /nowhere & echo x > f.txt": ["f.txt"],
            "cd /nowhere | true; echo x > f.txt": ["f.txt"],
            # a folder that exists is entered
            f"cd {self.folder} ; echo x > f.txt": [str(self.folder / "f.txt")],
        }.items():
            with self.subTest(command=command):
                self.assertEqual(written(command), expected)

    def test_a_cd_inside_a_substitution_leaves_the_rest_of_the_command_where_it_was(self) -> None:
        for inner in ("$(cd /x && pwd)", "`cd /x && pwd`", '"$(cd /x)"', "`cd /x`"):
            with self.subTest(inner=inner):
                self.assertEqual(written(f"d={inner} && echo y > f.txt"), ["f.txt"])

    def test_a_cd_to_home_is_expanded_however_it_is_spelled(self) -> None:
        for cd in (
            "cd $HOME/proj",
            "cd ${HOME}/proj",
            'cd "$HOME/proj"',
            "cd ~/proj",
            "cd && cd proj",
            "cd -L $HOME/proj",
            "cd -- $HOME/proj",
        ):
            with self.subTest(cd=cd), mock.patch.dict(os.environ, {"HOME": "/home/u"}):
                files = written(f"{cd} && echo x > .env && {PATCH}")
                self.assertEqual(files, ["/home/u/proj/.env", "/home/u/proj/k"])

    def test_more_writers_and_shell_forms_are_read(self) -> None:
        cases = {
            "curl -oattached.html https://x": ["attached.html"],
            "curl -sSo cluster.html https://x": ["cluster.html"],
            "curl --output long.html https://x": ["long.html"],
            "curl -d data -s https://x": [],
            "wget -qO quiet.html https://x": ["quiet.html"],
            # with no -O the page is saved too, beside the log
            "wget -o wget.log https://x": ["wget.log", "index.html"],
            "wget -qa append.log https://x": ["append.log", "index.html"],
            "wget --output-file=of.log https://x": ["of.log", "index.html"],
            "curl -D headers.txt https://x": ["headers.txt"],
            "curl -sc jar.txt https://x": ["jar.txt"],
            "curl --cookie-jar jar2.txt https://x": ["jar2.txt"],
            "curl -sO https://x/files/report.pdf?v=1": ["report.pdf"],
            "curl --remote-name https://x/a/b.tar.gz": ["b.tar.gz"],
            "wget -qO- https://x": [],
            "unzip -ddir a.zip": ["dir", "dir/"],
            "unzip -qd qdir a.zip": ["qdir", "qdir/"],
            "tar -xf a.tar -C out/": ["out", "out/"],
            "bash -c -- 'echo x > dashdash.txt'": ["dashdash.txt"],
            "ksh -c 'echo x > ksh.txt'": ["ksh.txt"],
            "eval 'echo x > eval.txt'": ["eval.txt"],
            "for f in a; do cp a do.txt; done": ["do.txt"],
            "! cp a bang.txt": ["bang.txt"],
            "if true; then cp a then.txt; fi": ["then.txt"],
            "echo $(cp a subst.txt)": ["subst.txt"],
            'echo "$(cp a quoted-subst.txt)"': ["quoted-subst.txt"],
            "echo `cp a backquote.txt`": ["backquote.txt"],
            "stdbuf -oL cp a stdbuf.txt": ["stdbuf.txt"],
            "stdbuf -o L tee stdbuf2.txt": ["stdbuf2.txt"],
            "git -C sub checkout -- c.py": ["sub/c.py"],
            "for d in a; do cd /secret; done; echo x > .env": ["/secret/.env", ".env"],
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(written(command), expected)

    def test_a_restore_reaches_write_and_edit_hooks_with_no_content_known(self) -> None:
        for command, path in {
            "git restore .env": "/work/app/.env",
            "git restore --source HEAD~1 -- a.py": "/work/app/a.py",
            "git -C sub restore .env": "/work/app/sub/.env",
            "git -C /secret -C sub -c core.x=1 restore a": "/secret/sub/a",
        }.items():
            with self.subTest(command=command):
                _, write, edit = read("Bash", {"command": command})
                self.assertEqual(names([write, edit]), [("Write", path), ("Edit", path)])
                self.assertEqual(write["codex_derived"], "shell-write")
                self.assertEqual(edit["codex_derived"], "shell-edit")
                nothing_known = {"file_path": path, "old_string": "", "new_string": ""}
                self.assertEqual(edit["tool_input"], nothing_known)

    def test_commands_nested_past_any_real_use_are_refused_not_passed(self) -> None:
        with self.assertRaises(Untranslatable):
            read("Bash", {"command": f"{'eval ' * 100}echo x > .env"})

    def test_a_heredoc_write_carries_its_body(self) -> None:
        out = read("Bash", {"command": "cat > a.txt <<'EOF'\nhello\nEOF"})
        self.assertEqual(out[1]["tool_input"], {"file_path": f"{CWD}/a.txt", "content": "hello"})

    def test_a_copy_carries_the_source_file_text(self) -> None:
        self.write("src.txt", "copied text")
        out = read("Bash", {"command": "cp src.txt dest.txt"}, cwd=str(self.folder))
        self.assertEqual(out[1]["tool_input"]["content"], "copied text")


class TestLongCommands(unittest.TestCase):
    def test_the_longest_command_read_is_read_in_seconds_whatever_its_shape(self) -> None:
        # each of these took minutes once, when a scan restarted at every marker or quote
        units = {
            "unterminated heredoc": "cat <<EOF x\n",
            "heredoc marker in quotes": "echo '<<EOF'\n",
            "escaped quotes": "\\'",
            "one long word": "a",
            "one line of redirects": " > a",
            "nested parentheses": "(",
            "many shell patches": f"{PATCH}\n",
        }
        for name, unit in units.items():
            with self.subTest(shape=name):
                command = unit * (COMMAND_MAX // len(unit))
                started = time.monotonic()
                read("Bash", {"command": command})
                # a few seconds at most here; the margin keeps a slow CI runner from failing
                self.assertLess(time.monotonic() - started, 20.0)

    def test_a_command_too_long_to_read_in_time_is_refused_not_passed(self) -> None:
        with self.assertRaises(Untranslatable):
            read("Bash", {"command": "x" * (COMMAND_MAX + 1)})

    def test_cds_that_may_fail_leaving_too_many_folders_are_refused_not_passed(self) -> None:
        with self.assertRaises(Untranslatable):
            read("Bash", {"command": f"{'cd a ; cd .. ; ' * 20}echo x > .env"})

    def test_a_cd_chain_too_deep_to_follow_is_refused_not_passed(self) -> None:
        with self.assertRaises(Untranslatable):
            read("Bash", {"command": f"{'cd a && ' * 3000}echo x > .env"})


if __name__ == "__main__":
    unittest.main()
