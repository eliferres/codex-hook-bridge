"""Claude Code's rule for which hooks a tool name or a session source selects."""

from __future__ import annotations

import re

MATCH_ALL = ("", "*", None)
_LIST_OF_NAMES = re.compile(r"[A-Za-z0-9_\- ,|]+\n?")


def matcher_error(matcher: str | None) -> str:
    r"""Return why Python's `re` cannot evaluate this matcher, or "" when it can.

    Some patterns JavaScript accepts (named groups as `(?<name>...)`, `\p{...}`) fail
    here, and their hooks would otherwise never run without a word.
    """
    if matcher is None or matcher in MATCH_ALL or _LIST_OF_NAMES.fullmatch(matcher):
        return ""
    try:
        re.compile(matcher)
    except (re.error, OverflowError, RecursionError) as error:  # too large, or nested too deep
        return str(error)
    return ""


def matcher_fits(matcher: str | None, value: str) -> bool:
    """Tell whether a matcher selects a value: a tool name, a session source, an agent type.

    Empty, "*" or absent matches everything. A matcher of only letters, digits, `_`, `-`,
    spaces, commas and bars is an exact name or a list of exact names split on `|` or `,`.
    Anything else is a regular expression searched anywhere in the value, so `^` and `$` do
    the anchoring. It is evaluated with Python's `re` in place of JavaScript's RegExp, and
    the two differ on some patterns.
    """
    if matcher is None or matcher in MATCH_ALL:
        return True
    if _LIST_OF_NAMES.fullmatch(matcher):
        return value in [name.strip() for name in re.split(r"[|,]", matcher)]
    return not matcher_error(matcher) and re.search(matcher, value) is not None
