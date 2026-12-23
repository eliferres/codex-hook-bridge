"""Read JSON that comes from outside: payloads, settings, session logs and hooks' answers."""

from __future__ import annotations

import json
from typing import Any

LONGEST_NUMBER = 1000  # digits


def _whole_number(digits: str) -> int | str:
    return int(digits) if len(digits) <= LONGEST_NUMBER else digits


def parse_json(text: str | bytes) -> Any:
    """Return what a JSON text holds. Not JSON is a ValueError; nested too deep, a RecursionError.

    A whole number of more digits than anyone counts in stays text. Python takes very long to
    convert one, and newer versions refuse the whole document over it.
    """
    return json.loads(text, parse_int=_whole_number)


def parse_first(text: str) -> Any:
    """Return what the JSON value that a text starts with holds, whatever follows it."""
    return json.JSONDecoder(parse_int=_whole_number).raw_decode(text)[0]
