"""Shell commands read in a small tree of files, and what a test asks about them."""

from __future__ import annotations

import os
from typing import Any
from unittest import mock

from payloads import codex
from scratch import ScratchCase

from codex_hook_bridge.translate import translate

FILES = (
    *("a.txt", "b.txt", "d1/one.txt", "d1/deep/two.txt", "d2/one.txt"),
    *("home/x", "one-way/x", "other-way/x", ".hidden"),
)
NOT_SET = ("NAME", "OLDPWD", "V", "W")


class ShellCase(ScratchCase):
    """A test whose commands start in `work`, where link is d1/deep and file-link is d1/one.txt."""

    def setUp(self) -> None:
        super().setUp()
        self.work = str(self.folder / "top" / "work")
        for name in FILES:
            self.write(f"top/work/{name}", f"{name} as it was\n")
        os.symlink("d1/deep", f"{self.work}/link")
        os.symlink("d1/one.txt", f"{self.work}/file-link")
        environment = mock.patch.dict(os.environ, {"HOME": f"{self.work}/home"})
        environment.start()
        self.addCleanup(environment.stop)
        for name in NOT_SET:
            os.environ.pop(name, None)

    def calls(self, command: str) -> list[dict[str, Any]]:
        """What a command comes to, apart from itself and from the copies with a real path."""
        payloads = translate(codex("Bash", {"command": command}, cwd=self.work))
        return [each for each in payloads[1:] if each.get("codex_derived") != "real-path"]

    def files(self, command: str) -> list[str]:
        """The files a command writes, each once, by their path from `work`."""
        inputs = [each["tool_input"] for each in self.calls(command)]
        paths = [each["file_path"] for each in inputs if "file_path" in each]
        return list(dict.fromkeys(map(self._short, paths)))

    def _short(self, path: str) -> str:
        if path.startswith(f"{self.work}/"):
            return path[len(self.work) + 1 :]
        return os.path.relpath(path, self.work) if path.startswith(str(self.folder)) else path

    def check(self, expected: dict[str, list[str]]) -> None:
        """Check the files that each command writes."""
        for command, files in expected.items():
            with self.subTest(command=command):
                self.assertEqual(self.files(command), files)
