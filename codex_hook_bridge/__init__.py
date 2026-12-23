"""codex-hook-bridge: run your Claude Code hooks under the Codex CLI without rewriting them.

Codex runs it as a hook. It turns the Codex action into the Claude Code tool calls it amounts to,
runs the hooks from your Claude Code settings over them, and answers in the shape Codex expects.
"""

from __future__ import annotations

from .version import __version__

__all__ = ["__version__", "main"]


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return its exit code."""
    from .cli import main as run  # noqa: PLC0415 - __main__ must clean the import path first

    return run(argv)
