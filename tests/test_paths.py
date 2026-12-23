"""The path a hook gets for a file, and the one the file really has."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from payloads import CWD, names, read
from scratch import ScratchCase

from codex_hook_bridge.paths import absolute, tidied


def adding(path: str) -> dict[str, str]:
    """The input of a patch that adds a file at this path."""
    return {"command": f"*** Begin Patch\n*** Add File: {path}\n+x\n*** End Patch"}


class TestAsText(unittest.TestCase):
    def test_a_path_is_made_absolute_against_the_folder_of_the_call(self) -> None:
        with mock.patch.dict(os.environ, {"HOME": "/home/u"}):
            for path, expected in {
                "a/b.txt": f"{CWD}/a/b.txt",
                " './a b' ": f"{CWD}/a b",
                "~/notes": "/home/u/notes",
                "file:///etc/hosts": "/etc/hosts",
                "": CWD,
            }.items():
                with self.subTest(path=path):
                    self.assertEqual(absolute(path, CWD), expected)

    def test_dots_are_taken_out(self) -> None:
        for path, expected in {
            "/a/./b": "/a/b",
            "/a/x/../b": "/a/b",
            "/a/x/..": "/a",
            "/a/x/../": "/a",
            "/a/..b": "/a/..b",
            "/../..": "/",
        }.items():
            with self.subTest(path=path):
                self.assertEqual(tidied(path), expected)

    def test_absolute_paths_with_dot_dot_are_normalized_like_relative_ones(self) -> None:
        out = read("apply_patch", adding("/work/app/src/../.env"))
        self.assertEqual(names(out), [("Write", "/work/app/.env")])
        out = read("Bash", {"command": "echo x > /work/app/./a/../b.txt"})
        self.assertEqual(out[1]["tool_input"]["file_path"], "/work/app/b.txt")


class TestLinks(ScratchCase):
    """Calls made in app, where `link` leads to secret/sub."""

    def setUp(self) -> None:
        super().setUp()
        self.secret = self.folder / "secret"
        self.app = self.folder / "app"
        (self.secret / "sub").mkdir(parents=True)
        self.app.mkdir()
        (self.app / "link").symlink_to(self.secret / "sub")

    def add(self, path: str) -> list[tuple[str, str]]:
        """(path under the test's folder, how it was derived) of each payload for a new file."""
        out = read("apply_patch", adding(path), cwd=str(self.app))
        self.assertEqual({each["tool_input"]["content"] for each in out}, {"x"})
        paths = [each["tool_input"]["file_path"].removeprefix(f"{self.folder}/") for each in out]
        return list(zip(paths, [each.get("codex_derived", "") for each in out]))

    def test_dot_dot_after_a_symlink_names_the_file_it_really_writes(self) -> None:
        self.assertEqual(self.add("link/../k"), [("secret/k", "")])

    def test_a_path_through_a_symlink_is_sent_as_written_and_as_its_real_path(self) -> None:
        self.assertEqual(self.add("link/k"), [("app/link/k", ""), ("secret/sub/k", "real-path")])

    def test_a_file_that_is_itself_a_link_is_also_sent_as_the_one_it_leads_to(self) -> None:
        (self.app / "notes").symlink_to(self.secret / "k")
        self.assertEqual(self.add("notes"), [("app/notes", ""), ("secret/k", "real-path")])

    def test_a_path_with_no_symlink_in_the_way_is_sent_once(self) -> None:
        self.assertEqual(self.add("k"), [("app/k", "")])

    def test_a_link_made_after_the_last_call_is_followed(self) -> None:
        self.assertEqual(self.add("later/k"), [("app/later/k", "")])
        (self.app / "later").symlink_to(self.secret)
        self.assertEqual(self.add("later/k"), [("app/later/k", ""), ("secret/k", "real-path")])

    def test_dot_dot_with_no_symlink_in_the_way_keeps_the_path_as_written(self) -> None:
        way = self.folder / "way"  # the folder of the call is itself behind a link
        way.symlink_to(self.app)
        (self.app / "a").mkdir()
        out = read("apply_patch", adding("a/../k"), cwd=str(way))
        self.assertEqual(names(out), [("Write", str(way / "k"))])

    def test_a_name_no_file_can_have_is_no_error(self) -> None:
        self.assertEqual(len(self.add("a\0/../b")), 1)


if __name__ == "__main__":
    unittest.main()
