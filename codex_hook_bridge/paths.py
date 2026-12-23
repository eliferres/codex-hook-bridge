"""Paths as hooks get them: absolute, tidied, and once more as the file they really reach."""

from __future__ import annotations

import functools
import os


def absolute(path: object, folder: str) -> str:
    """Make a path absolute against a folder, taking off quotes and `file://` around it."""
    text = os.path.expanduser(str(path).strip().strip("'\"")).removeprefix("file://")
    return tidied(os.path.join(folder, text))


def tidied(path: str) -> str:
    """Take the . and .. parts out of an absolute path, as text: /a/b/../c is /a/c.

    A `..` after a link climbs out of the folder the link leads to, not out of the one it
    sits in, so the tidied text can name a different file. Then, and only then, the real
    path is used: a path that needs no resolving stays as written, so a hook comparing it
    with the session folder still matches when that folder sits behind a link.
    """
    lexical = os.path.normpath(path)
    if "/.." not in path:
        return lexical
    head, tail = os.path.split(path)
    if tail in ("", ".", ".."):
        head, tail = path, ""
    real = resolved(head)
    if real == resolved(os.path.dirname(lexical) if tail else lexical):
        return lexical
    return os.path.join(real, tail)


# What is on disk is looked up once for each call translated.


def forget_disk() -> None:
    """Look everything up again: it may have changed since the last call."""
    for look_up in (resolved, can_enter, is_file):
        look_up.cache_clear()


@functools.lru_cache(maxsize=4096)
def can_enter(path: str) -> bool:
    """Tell whether a cd into a folder works."""
    return os.path.isdir(path) and os.access(path, os.X_OK)


@functools.lru_cache(maxsize=4096)
def is_file(path: str) -> bool:
    """Tell whether a path is a file, so that no cd or mkdir there works."""
    return os.path.isfile(path)


@functools.lru_cache(maxsize=4096)
def resolved(path: str) -> str:
    """Follow every link in a path."""
    try:
        return os.path.realpath(path)
    except ValueError:  # a null or half a character: no file has that name
        return path


def real_path(path: str) -> str:
    """Return where `path` really lands when a link is on its way, or "" when that is `path`.

    Both are sent: the real one so that a guard on the link's target sees the write, the
    written one so that a guard on the path as written (`/etc/` where /etc is a link, as on
    macOS) still does.
    """
    if not os.path.isabs(path):
        return ""  # a placeholder such as <unresolved path in script>
    head, tail = os.path.split(path)
    real = os.path.join(resolved(head), tail)
    if tail and os.path.islink(real):
        real = resolved(real)
    return real if real != path else ""
