"""Text from a payload, a hook or a settings file, made safe to print on one line."""

from __future__ import annotations

PROG = "codex-hook-bridge"


def one_line(text: str) -> str:
    """Return text with each control or invisible character written as its escape."""
    if text.isprintable():
        return text
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def notice(text: str) -> str:
    """Return a line that the bridge itself has to say."""
    return f"{PROG}: {one_line(text)}"
