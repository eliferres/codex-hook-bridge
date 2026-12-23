"""An apply_patch body read into the calls it performs, file by file.

Add is a Write with the new content. Update is one Edit per hunk, since current Claude
Code has no MultiEdit tool. Delete is `rm` and a rename is `mv`, both as Bash, because
Claude Code has no delete or rename tool and its hooks see those acts as shell commands.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .calls import Call
from .paths import absolute

BEGIN = "*** Begin Patch"
_END = "*** End Patch"
_END_OF_FILE = "*** End of File"
_MOVE = "*** Move to: "
_HEADERS = {"*** Add File: ": "add", "*** Delete File: ": "delete", "*** Update File: ": "update"}
# Other lines may stand before the first header, but no other Begin marker.
_START = re.compile(
    r"\*\*\* Begin Patch[^\n]*(?:\n(?![^\S\n]*\*\*\* |[^\n]*\*\*\* Begin Patch)[^\n]*)*"
    r"\n(?P<margin>[^\S\n]*)(?=\*\*\* )"
)
_LINE_END = re.compile(r"\r{0,2}\n")


@dataclass
class _Hunk:
    """One place an update changes. Context lines belong to both sides, as in an Edit."""

    old: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)
    closed: bool = field(default=False, compare=False)

    def close(self) -> None:
        """Take no more lines once the file ends, so a blank one after that is not in it."""
        self.closed = bool(self.old or self.new)

    def read(self, line: str) -> None:
        """Take a line by its first character; one that starts any other way is not in a hunk."""
        if self.closed:
            return
        if line[:1] in ("-", " ", ""):
            self.old.append(line[1:])
        if line[:1] in ("+", " ", ""):
            self.new.append(line[1:])


@dataclass
class _Section:
    """What a patch does to one file."""

    act: str  # add, update or delete
    path: str
    moved_to: str = ""
    hunks: list[_Hunk] = field(default_factory=lambda: [_Hunk()])

    def read(self, line: str) -> None:
        """Take one line that follows the header."""
        marker = line.rstrip()
        if self.act == "add":
            if line.startswith("+"):
                self.hunks[0].read(line)
        elif marker.startswith(_MOVE) and self.hunks == [_Hunk()]:
            self.moved_to = marker[len(_MOVE) :]
        elif marker == "@@" or marker.startswith("@@ "):
            self.hunks.append(_Hunk())
        elif marker == _END_OF_FILE:
            self.hunks[-1].close()
        else:
            self.hunks[-1].read(line)


def patches_in(script: str) -> list[str]:
    """Return every patch in a script, without the indentation that the script gives it.

    That is the space before the begin marker, or before the first header where code stands in
    front of the marker. The end marker is the first one with the same indentation. Any other
    may be a line of the file that an update changes, as it is to Codex, so it counts only when
    the line after it cannot belong to a patch.
    """
    found = []
    start = _START.search(script)
    while start:
        before = script[script.rfind("\n", 0, start.start()) + 1 : start.start()]
        margin = re.escape(start["margin"] if before.strip() else before)
        more = rf".*\n\s*^{margin}[-+@*\t ]"
        ends = rf"^(?:{margin}\*\*\* End Patch|[^\S\n]*\*\*\* End Patch(?!{more}))"
        end = re.compile(ends, re.MULTILINE).search(script, start.start("margin"))
        stop = end.end() if end else len(script)
        found.append(re.sub(f"^{margin}", "", script[start.start() : stop], flags=re.MULTILINE))
        start = _START.search(script, stop)
    return found


def patch_calls(body: str, folder: str) -> list[Call]:
    """Return the Claude Code calls a patch performs, its paths resolved in a folder."""
    return [call for section in _sections(body) for call in _section_calls(section, folder)]


def _sections(body: str) -> list[_Section]:
    r"""Split a body into its files, reading each line the way Codex's own parser does.

    A header may have space around it, except inside an update, where an indented one is a
    line of context; the end marker may be indented there too, but only as the last line. A
    line ends at \n, and up to two \r before it are dropped: str.splitlines() would also
    split on a lone \r and read another file name.
    """
    sections: list[_Section] = []
    lines = _LINE_END.split(body.strip())
    if lines[-1].strip() == _END:
        lines.pop()
    for line in lines:
        in_update = bool(sections) and sections[-1].act == "update"
        text = line.rstrip() if in_update else line.strip()
        header = next((start for start in _HEADERS if text.startswith(start)), "")
        if header:
            sections.append(_Section(_HEADERS[header], text[len(header) :]))
        elif sections and text not in (BEGIN, _END):
            sections[-1].read(line)
    return sections


def _section_calls(section: _Section, folder: str) -> list[Call]:
    path = absolute(section.path, folder)
    if section.act == "delete":
        return [Call("Bash", {"command": f"rm -- {_in_quotes(path)}"}, "patch-delete")]
    if section.act == "add":
        content = "\n".join(section.hunks[0].new)
        return [Call("Write", {"file_path": path, "content": content})]
    calls = []
    if section.moved_to:
        target = absolute(section.moved_to, folder)
        command = f"mv -- {_in_quotes(path)} {_in_quotes(target)}"
        calls.append(Call("Bash", {"command": command}, "patch-move"))
        path = target
    for hunk in section.hunks:
        if hunk.old or hunk.new:
            old, new = "\n".join(hunk.old), "\n".join(hunk.new)
            edit = {"file_path": path, "old_string": old, "new_string": new}
            calls.append(Call("Edit", edit))
    if section.hunks == [_Hunk()] * len(section.hunks):
        # a bare rename still writes the file it moves to
        calls.append(Call("Write", {"file_path": path, "content": ""}, "patch-empty"))
    return calls


def _in_quotes(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"
