"""Read the hook routes out of Claude Code settings files.

Claude Code merges hooks across its settings files rather than letting one file replace another: the
user file, the project's shared file and the project's local file each add their routes. The same
reading applies here, with the same default locations. Claude Code also runs hooks from managed
policy settings, plugins, and skill or subagent frontmatter; those are not read here.
"""

from __future__ import annotations

import os
import stat
from typing import Any, NamedTuple

from .jsontext import parse_json

MAX_FILE = 16 * 1024 * 1024  # bytes; no settings file comes near it, and /dev/zero never ends


class SettingsError(Exception):
    """A settings file that exists but cannot be read as Claude Code settings."""


class MissingFileError(SettingsError):
    """There is no file at the path."""


class Route(NamedTuple):
    """A hook handler and what has to happen for it to run."""

    event: str  # PreToolUse, Stop, ...
    matcher: str  # "" when the matcher group has none
    handler: dict[str, Any]  # the handler as the file has it ({"type": "command", ...})
    source: str  # the settings file it came from


class _FileSettings(NamedTuple):
    routes: list[Route]
    hooks_off: bool | None  # None when the file does not set disableAllHooks


def default_files(project_dir: str) -> list[str]:
    """List the settings files Claude Code reads hooks from, lowest precedence first.

    The user file lives in $CLAUDE_CONFIG_DIR when that is set, as it does for Claude Code, else in
    ~/.claude.
    """
    home = os.path.join(os.path.expanduser("~"), ".claude")
    project = os.path.join(project_dir, ".claude")
    return [
        os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or home, "settings.json"),
        os.path.join(project, "settings.json"),
        os.path.join(project, "settings.local.json"),
    ]


def _open_at_once(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NONBLOCK)


def _read_bytes(path: str, pipe_allowed: bool) -> bytes:
    with open(path, "rb", opener=None if pipe_allowed else _open_at_once) as file:
        mode = os.fstat(file.fileno()).st_mode
        if not (stat.S_ISREG(mode) or (pipe_allowed and stat.S_ISFIFO(mode))):
            raise SettingsError(f"cannot read {path}: it is not a regular file")
        data = file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise SettingsError(f"cannot read {path}: it is larger than {MAX_FILE // 1024**2} MB")
    return data


def read_json(path: str, *, pipe_allowed: bool) -> Any:
    """Return the JSON in a file; a SettingsError gives any problem in one line.

    A file the user named may be a pipe, as in `--settings <(...)`. One found in a project may not:
    a project could keep the bridge waiting on it until Codex gives up and lets the call through.
    """
    try:
        return parse_json(_read_bytes(path, pipe_allowed))
    except (FileNotFoundError, NotADirectoryError):
        raise MissingFileError(f"cannot read {path}: no such file") from None
    except OSError as error:
        raise SettingsError(f"cannot read {path}: {error.strerror or error}") from None
    except ValueError as error:  # bytes that are not text included
        raise SettingsError(f"{path} is not valid JSON: {error}") from None
    except RecursionError:
        raise SettingsError(f"{path} is nested too deep to read") from None


def _group_routes(path: str, event: str, position: int, group: object) -> list[Route]:
    """List the routes of one matcher group.

    A malformed entry fails its whole file, never just itself: an entry dropped without a word is a
    guard that silently allows.
    """
    where = f"{path}: hooks.{event}[{position}]"
    if not isinstance(group, dict):
        raise SettingsError(f"{where} is not an object")
    matcher = group.get("matcher") or ""
    if not isinstance(matcher, str):
        raise SettingsError(f"{where}.matcher is not a string")
    handlers = group.get("hooks") or []
    if not isinstance(handlers, list):
        raise SettingsError(f"{where}.hooks is not a list")
    if not all(isinstance(handler, dict) for handler in handlers):
        raise SettingsError(f"{where}.hooks has an entry that is not an object")
    return [Route(event, matcher, handler, path) for handler in handlers]


def _read_settings(path: str, named_by_user: bool) -> _FileSettings:
    data = read_json(path, pipe_allowed=named_by_user)
    if not isinstance(data, dict):
        raise SettingsError(f"{path} is not a JSON object")
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        raise SettingsError(f'{path}: "hooks" is not an object')
    routes: list[Route] = []
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            raise SettingsError(f"{path}: hooks.{event} is not a list")
        for position, group in enumerate(groups):
            routes += _group_routes(path, event, position, group)
    hooks_off = data.get("disableAllHooks")
    return _FileSettings(routes, hooks_off if isinstance(hooks_off, bool) else None)


def _read_or_skip(path: str, named_by_user: bool, skipped: list[str] | None) -> _FileSettings:
    """Read a settings file that may be left out, as `load_routes` describes."""
    try:
        return _read_settings(path, named_by_user)
    except MissingFileError:
        if named_by_user:
            raise
    except SettingsError as error:
        if skipped is None:
            raise
        skipped.append(str(error))
    return _FileSettings([], None)


def load_routes(
    explicit: list[str] | None = None,
    project_dir: str = ".",
    skipped: list[str] | None = None,
) -> list[Route]:
    """Return every hook route across the settings files, in file order then file position.

    Explicit files must exist. Default files are read when present and passed over when absent, as
    Claude Code does. A file that exists but cannot be read as settings raises, unless `skipped` is
    given: then, as in Claude Code, that file alone is left out and the reason appended to
    `skipped`, and every other file's hooks still load. `disableAllHooks` takes its value from the
    highest-precedence file that sets it; true switches every route off.
    """
    routes: list[Route] = []
    hooks_off = False
    for path in explicit or default_files(project_dir):
        settings = _read_or_skip(path, bool(explicit), skipped)
        routes += settings.routes
        if settings.hooks_off is not None:
            hooks_off = settings.hooks_off  # later files take precedence, as in Claude Code
    return [] if hooks_off else routes
