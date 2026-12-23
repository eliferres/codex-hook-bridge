"""`python3 -m codex_hook_bridge`, which Codex starts in the project's own folder."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

from scratch import ScratchCase

from codex_hook_bridge.__main__ import leave_the_project_off_the_path


class TestImportPath(ScratchCase):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())

    def test_a_json_py_of_the_project_is_not_run(self) -> None:
        self.write("json.py", "raise SystemExit('ran the file of the project')")
        done = self.bridge("translate", stdin="{}")
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_only_the_current_folder_is_taken_off(self) -> None:
        os.chdir(self.folder)
        for path, left in (([str(self.folder), "/lib"], ["/lib"]), (["/lib"], ["/lib"])):
            with self.subTest(path=path), mock.patch.object(sys, "path", path):
                leave_the_project_off_the_path()
                self.assertEqual(sys.path, left)

    def test_a_folder_that_has_been_deleted_is_no_error(self) -> None:
        gone = self.folder / "gone"
        gone.mkdir()
        os.chdir(gone)
        gone.rmdir()
        with mock.patch.object(sys, "path", ["/lib"]):
            leave_the_project_off_the_path()
            self.assertEqual(sys.path, ["/lib"])


if __name__ == "__main__":
    unittest.main()
