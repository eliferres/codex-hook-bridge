"""demo/transcript.json is replayed for real, and demo/terminal.svg is checked against it.

So the README picture cannot drift from what the tool prints. Each recorded command runs with bash
inside a fresh copy of the checkout; its combined stdout and stderr and its exit status must equal
the record. UPDATE_DEMO_TRANSCRIPT=1 rewrites the transcript from that real run, which is the only
way it is ever regenerated.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict

from scratch import ROOT

TRANSCRIPT = ROOT / "demo" / "transcript.json"
PICTURE = ROOT / "demo" / "terminal.svg"
PLACEHOLDER = "/path/to/checkout"
NOT_COPIED = (".git", "__pycache__", "*.egg-info", "build", "dist", ".venv", ".*_cache")
SVG = "{http://www.w3.org/2000/svg}"
ELLIPSIS = "\u2026"


class Entry(TypedDict):
    """One recorded command, what it printed and its exit status."""

    cmd: str
    out: str
    status: int


def replay(entries: list[Entry]) -> Iterator[Entry]:
    """Run every command, in order, in one throwaway copy and yield what it really did."""
    with tempfile.TemporaryDirectory() as folder:
        checkout = Path(folder) / "codex-hook-bridge"
        shutil.copytree(ROOT, checkout, ignore=shutil.ignore_patterns(*NOT_COPIED))
        for entry in entries:
            done = subprocess.run(
                ["bash", "-c", entry["cmd"]],
                cwd=checkout,
                env={**os.environ, "XDG_STATE_HOME": f"{folder}/state"},
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )
            out = done.stdout
            for shown in (str(checkout.resolve()), str(checkout)):  # macOS: /var is /private/var
                out = out.replace(shown, PLACEHOLDER)
            yield {"cmd": entry["cmd"], "out": out.rstrip("\n"), "status": done.returncode}


def picture_rows() -> list[tuple[str, str]]:
    """Every terminal row in the picture, title bar aside, as (kind, text).

    A command row is a prompt tspan followed by the command, kind "cmd". A wrapped command goes on
    in rows of class "cmd", indented four spaces, kind "cont". The rest is output, kind "out".
    """
    rows = []
    for text in ET.parse(PICTURE).getroot().iter(f"{SVG}text"):
        if text.get("font-size"):
            continue
        spans = text.findall(f"{SVG}tspan")
        if spans:
            rows.append(("cmd", spans[-1].text or ""))
        elif text.get("class") == "cmd":
            rows.append(("cont", (text.text or "")[4:]))
        else:
            rows.append(("out", text.text or ""))
    return rows


class TestDemoTranscript(unittest.TestCase):
    recorded: list[Entry]
    replayed: list[Entry]

    @classmethod
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(TRANSCRIPT.read_text(encoding="utf-8"))
        cls.replayed = list(replay(cls.recorded))
        if os.environ.get("UPDATE_DEMO_TRANSCRIPT") == "1":
            text = json.dumps(cls.replayed, indent=2, ensure_ascii=False)
            TRANSCRIPT.write_text(f"{text}\n", encoding="utf-8")
            cls.recorded = cls.replayed

    def test_each_command_prints_exactly_what_was_recorded(self) -> None:
        self.assertEqual(len(self.replayed), len(self.recorded))
        for want, got in zip(self.recorded, self.replayed):
            with self.subTest(command=want["cmd"]):
                self.assertEqual(got, want)

    def test_the_transcript_holds_no_machine_path(self) -> None:
        temp = tempfile.gettempdir()
        for entry in self.recorded:
            for place in (str(Path.home()), temp, os.path.realpath(temp)):
                self.assertNotIn(place, entry["out"])

    def test_the_picture_draws_the_transcript_in_order_and_nothing_else(self) -> None:
        rows = picture_rows()
        self.assertTrue(rows, "the picture has no rows")
        for entry in self.recorded:
            if not rows:
                break  # the picture may end between two commands
            pieces = [rows.pop(0)]
            self.assertEqual(pieces[0][0], "cmd", f"a row should start {entry['cmd']!r}")
            while rows and rows[0][0] == "cont":
                pieces.append(rows.pop(0))
            # a wrapped row ends in " \"; the break took one space
            command = " ".join(text.removesuffix(" \\") for _, text in pieces)
            self.assertEqual(command, entry["cmd"])
            for line in filter(str.strip, entry["out"].splitlines()):
                self.assertTrue(rows, f"the picture stops inside {entry['cmd']!r}")
                self.assert_draws(rows.pop(0), line)
        self.assertEqual(rows, [], "the picture has rows the transcript does not hold")

    def assert_draws(self, row: tuple[str, str], line: str) -> None:
        """Fail unless a row is a printed line in full, or its front and one ellipsis."""
        kind, shown = row
        self.assertEqual(kind, "out", f"{shown!r} is drawn where {line!r} was printed")
        cut = shown.endswith(ELLIPSIS) and shown.count(ELLIPSIS) == 1
        self.assertTrue(
            shown == line or (cut and line.startswith(shown[:-1])), f"{shown!r}, {line!r}"
        )


if __name__ == "__main__":
    unittest.main()
