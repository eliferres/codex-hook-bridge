"""What the tests share: a folder of their own, hook commands, and the bridge run as Codex does."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "tests" / "fixtures" / "hook.py"
REFUSE = "echo refused by guard >&2; exit 2"


def say(answer: object) -> str:
    """A hook command that prints an answer: text as it is, anything else as JSON."""
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return f"printf %s {shlex.quote(text)}"


def settings(event: str, *handlers: str | dict[str, Any], matcher: str = "") -> dict[str, Any]:
    """The content of a settings file with one matcher group; a text is a command to run."""
    hooks = [{"type": "command", "command": h} if isinstance(h, str) else h for h in handlers]
    return {"hooks": {event: [{"matcher": matcher, "hooks": hooks}]}}


class ScratchCase(unittest.TestCase):
    """A test with a folder of its own, which holds the only settings and state it can meet."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name).resolve()

    def write(self, name: str, content: object) -> str:
        """Write a file in the folder, text as it is and anything else as JSON; return its path."""
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else json.dumps(content)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def recorder(self, name: str) -> str:
        """A hook command that writes down each payload it gets, for `recorded` to return."""
        words = [sys.executable, str(HOOK), str(self.folder / f"{name}.jsonl")]
        return shlex.join(words)

    def recorded(self, name: str) -> list[dict[str, Any]]:
        path = self.folder / f"{name}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def bridge(
        self, *args: str, stdin: object = "", cwd: Path | None = None, shell: str = 'exec "$@"'
    ) -> subprocess.CompletedProcess[str]:
        """Run the command line in a process of its own, as Codex does.

        Stdin is text, or a payload to send as JSON. The shell line starts the bridge, as "$@".
        """
        command = [sys.executable, "-m", "codex_hook_bridge", *args]
        own = {
            "PYTHONPATH": str(ROOT),
            "CLAUDE_CONFIG_DIR": str(self.folder / "config"),
            "XDG_STATE_HOME": str(self.folder / "state"),
        }
        return subprocess.run(
            ["/bin/sh", "-c", shell, "sh", *command],
            input=stdin if isinstance(stdin, str) else json.dumps(stdin),
            cwd=cwd or self.folder,
            env={**os.environ, **own},
            capture_output=True,
            text=True,
            check=False,
        )
