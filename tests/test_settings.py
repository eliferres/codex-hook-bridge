"""Hook routes read and merged from Claude Code settings files."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from scratch import ScratchCase, settings

from codex_hook_bridge import settings as settings_module
from codex_hook_bridge.settings import SettingsError, default_files, load_routes


class SettingsCase(ScratchCase):
    def setUp(self) -> None:
        super().setUp()
        self.project = str(self.folder / "project")
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.folder / "config")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def commands(self, skipped: list[str] | None = None) -> list[str]:
        """The command of every route the default files give."""
        return [route.handler["command"] for route in load_routes(None, self.project, skipped)]

    def assert_error(self, path: str, message: str) -> None:
        with self.assertRaises(SettingsError) as caught:
            load_routes([path])
        self.assertIn(message, str(caught.exception))
        self.assertEqual(len(str(caught.exception).splitlines()), 1)


class TestMerging(SettingsCase):
    def test_user_project_and_local_files_all_add_routes(self) -> None:
        user = self.write("config/settings.json", settings("PreToolUse", "user.sh", matcher="Bash"))
        self.write("project/.claude/settings.json", settings("PreToolUse", "shared.sh"))
        self.write("project/.claude/settings.local.json", settings("Stop", "local.sh"))
        routes = load_routes(None, self.project)
        found = [(route.event, route.matcher, route.handler["command"]) for route in routes]
        self.assertEqual(
            found,
            [
                ("PreToolUse", "Bash", "user.sh"),
                ("PreToolUse", "", "shared.sh"),
                ("Stop", "", "local.sh"),
            ],
        )
        self.assertEqual(routes[0].source, user)

    def test_missing_default_files_are_passed_over(self) -> None:
        self.assertEqual(self.commands(), [])
        self.write("project", "a file where a folder should be")
        self.assertEqual(self.commands(), [])

    def test_the_user_file_follows_claude_config_dir(self) -> None:
        self.assertEqual(default_files("/p")[0], str(self.folder / "config" / "settings.json"))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "", "HOME": "/home/me"}):
            self.assertEqual(
                default_files("/p"),
                [
                    "/home/me/.claude/settings.json",
                    "/p/.claude/settings.json",
                    "/p/.claude/settings.local.json",
                ],
            )

    def test_the_last_file_that_sets_disable_all_hooks_decides(self) -> None:
        user = settings("PreToolUse", "user.sh")
        self.write("config/settings.json", {**user, "disableAllHooks": True})
        self.assertEqual(self.commands(), [])
        self.write("project/.claude/settings.json", {"disableAllHooks": False})
        self.assertEqual(self.commands(), ["user.sh"])
        self.write("project/.claude/settings.local.json", {"disableAllHooks": "true"})
        self.assertEqual(self.commands(), ["user.sh"])
        self.write("project/.claude/settings.local.json", {"disableAllHooks": True})
        self.assertEqual(self.commands(), [])


class TestExplicitFiles(SettingsCase):
    def test_only_the_named_files_are_read(self) -> None:
        self.write("config/settings.json", settings("PreToolUse", "user.sh"))
        one = self.write("one.json", settings("PreToolUse", "one.sh"))
        two = self.write("two.json", {"hooks": {"Stop": [{"hooks": [{"command": "two.sh"}]}]}})
        routes = load_routes([one, two])
        self.assertEqual([route.handler["command"] for route in routes], ["one.sh", "two.sh"])
        self.assertEqual(routes[1].matcher, "")

    def test_one_that_is_missing_is_an_error_even_when_skipping(self) -> None:
        self.assert_error("/no/such/nope.json", "cannot read /no/such/nope.json: no such file")
        with self.assertRaises(SettingsError):
            load_routes(["/no/such/nope.json"], skipped=[])

    def test_one_may_be_a_pipe(self) -> None:
        reading, writing = os.pipe()
        os.write(writing, json.dumps(settings("Stop", "piped.sh")).encode())
        os.close(writing)
        self.addCleanup(os.close, reading)
        self.assertEqual(load_routes([f"/dev/fd/{reading}"])[0].handler["command"], "piped.sh")


class TestBrokenFiles(SettingsCase):
    def test_a_file_that_is_not_json_is_an_error(self) -> None:
        self.assert_error(self.write("bad.json", "{not json"), "bad.json is not valid JSON")
        path = self.folder / "bytes.json"
        path.write_bytes(b'{"a": "\xff"}')
        self.assert_error(str(path), "bytes.json is not valid JSON")

    def test_a_file_that_cannot_be_read_is_an_error(self) -> None:
        self.assert_error(str(self.folder), "Is a directory")
        self.assert_error("/dev/null", "it is not a regular file")
        with mock.patch.object(settings_module, "MAX_FILE", 1024 * 1024):
            self.assert_error(self.write("big.json", " " * 1024 * 1024 + "{}"), "larger than 1 MB")

    def test_a_malformed_hooks_value_is_an_error_not_silence(self) -> None:
        group = "hooks.PreToolUse[0]"
        for content, message in (
            ("[1]", "is not a JSON object"),
            ({"hooks": "exit 2"}, '"hooks" is not an object'),
            ({"hooks": {"PreToolUse": {"hooks": []}}}, "hooks.PreToolUse is not a list"),
            ({"hooks": {"PreToolUse": ["exit 2"]}}, f"{group} is not an object"),
            ({"hooks": {"PreToolUse": [{"matcher": 5}]}}, f"{group}.matcher is not a string"),
            ({"hooks": {"PreToolUse": [{"hooks": "x"}]}}, f"{group}.hooks is not a list"),
            ({"hooks": {"PreToolUse": [{"hooks": ["x"]}]}}, "has an entry that is not an object"),
        ):
            with self.subTest(content=content):
                self.assert_error(self.write("m.json", content), message)

    def test_when_asked_a_broken_file_is_skipped_and_named_and_the_rest_still_load(self) -> None:
        self.write("config/settings.json", settings("PreToolUse", "user.sh"))
        self.write("project/.claude/settings.json", "{not json")
        broken = {"hooks": {"PreToolUse": [{"hooks": "exit 2"}]}, "disableAllHooks": True}
        self.write("project/.claude/settings.local.json", broken)
        skipped: list[str] = []
        self.assertEqual(self.commands(skipped), ["user.sh"])
        self.assertEqual(len(skipped), 2)
        self.assertIn("settings.json is not valid JSON", skipped[0])
        self.assertIn("local.json: hooks.PreToolUse[0].hooks is not a list", skipped[1])

    def test_nothing_in_a_project_keeps_the_user_file_from_being_read(self) -> None:
        self.write("config/settings.json", settings("PreToolUse", "user.sh"))
        folder = self.folder / "project" / ".claude"
        folder.mkdir(parents=True)
        shared, local = folder / "settings.json", folder / "settings.local.json"
        os.mkfifo(shared)
        local.symlink_to("/dev/zero")
        skipped: list[str] = []
        self.assertEqual(self.commands(skipped), ["user.sh"])
        self.assertEqual(
            skipped,
            [f"cannot read {path}: it is not a regular file" for path in (shared, local)],
        )

    def test_a_file_nested_too_deep_to_read_is_skipped_and_named(self) -> None:
        self.write("config/settings.json", settings("PreToolUse", "user.sh"))
        self.write("project/.claude/settings.json", '{"a": ' + "[" * 200_000 + "]" * 200_000 + "}")
        skipped: list[str] = []
        self.assertEqual(self.commands(skipped), ["user.sh"])
        self.assertIn("settings.json is nested too deep to read", skipped[0])

    @unittest.skipIf(os.geteuid() == 0, "root may read everything")
    def test_a_file_in_a_folder_that_is_closed_to_us_is_named(self) -> None:
        self.write("config/settings.json", settings("PreToolUse", "user.sh"))
        folder = self.folder / "config"
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)
        skipped: list[str] = []
        self.assertEqual(self.commands(skipped), [])
        self.assertIn("Permission denied", skipped[0])

    def test_a_byte_order_mark_is_no_obstacle(self) -> None:
        self.write("config/settings.json", "\ufeff" + json.dumps(settings("Stop", "user.sh")))
        self.assertEqual(self.commands(), ["user.sh"])


if __name__ == "__main__":
    unittest.main()
