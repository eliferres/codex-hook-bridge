"""The reader against real shells: every file a random script changes is one the bridge reports."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from unittest import mock

from payloads import codex
from random_scripts import Scripts, make_tree, run_script

from codex_hook_bridge.translate import translate

SEEDS = range(150)
SHELLS = [["bash"], *([["zsh", "-f"]] if shutil.which("zsh") else [])]


def reported(script: str, tree: str) -> set[str]:
    """The files that the bridge says a script writes."""
    with mock.patch.dict(os.environ, {"HOME": f"{tree}/home"}, clear=True):
        payloads = translate(codex("Bash", {"command": script}, cwd=tree))
    return {each["tool_input"].get("file_path", "") for each in payloads} - {""}


def is_among(path: str, files: set[str], tree: str) -> bool:
    """Whether a file is reported, by its own name or as part of a folder inside the tree."""
    folders = {file.rstrip("/") for file in files if not f"{tree}/".startswith(file)}
    return path in files or any(path.startswith(f"{folder}/") for folder in folders)


class TestAgainstRealShells(unittest.TestCase):
    def test_every_file_that_a_script_changes_is_reported(self) -> None:
        changed = 0
        for seed in SEEDS:
            script = Scripts(seed).script()
            with tempfile.TemporaryDirectory() as folder:
                base = os.path.realpath(folder)
                tree = make_tree(base)
                files = reported(script, tree)
                for shell in SHELLS:
                    outcome = run_script(shell, script, base)
                    unseen = {path for path in outcome.written if not is_among(path, files, tree)}
                    changed += len(outcome.written)
                    if outcome.is_plain:
                        with self.subTest(seed=seed, shell=shell[0], script=script):
                            self.assertEqual(unseen, set())
        self.assertGreater(changed, len(SEEDS))


if __name__ == "__main__":
    unittest.main()
