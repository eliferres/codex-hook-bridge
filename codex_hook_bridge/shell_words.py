"""Shell words as text, with the characters a quote made literal kept apart.

`cp '*' b` and `cp * b` hold the same characters and do different things. Once its
quotes are gone, a word has to remember which of its special characters were quoted,
so `quote` stores each of those as a Unicode noncharacter, which no text may hold, and
a live one keeps its own code. Every later step can then use plain string operations.

What the shell fills in stands in the text as one of these:

    ${name} ${(0)}     a variable, or the output of the word's first script
    $"name" $"(0)"     the same inside double quotes, where the shell splits nothing
    ${name:-1}         a variable or, while that is empty, what the second script stands for
    /dev/fd/(0)        <(...) or >(...), a file that holds what the first script prints or reads
    $                  before anything else: a part only known when the command runs
"""

from __future__ import annotations

import functools
import re
from typing import NamedTuple

from .calls import Untranslatable

NAMES_MAX = 1024  # names that wildcards and brace lists may add to what a command writes
BRACES_MAX = 64  # braces that open in one word

SPECIAL = "{},*?[]~$()"
CUT = "\ufdef"  # between the words that one value holds
_QUOTED = {ord(char): 0xFDD0 + place for place, char in enumerate(SPECIAL)}
_PLAIN: dict[int, int | str] = {ord(CUT): " ", **{quoted: char for char, quoted in _QUOTED.items()}}
_NEVER_TEXT = dict.fromkeys([0, *range(0xD800, 0xE000), *range(0xFDD0, 0xFDF0)], "\ufffd")
_LIVE_WILDCARDS = {_QUOTED[ord(char)]: char for char in "*?["}
_ALL_BUT_UNKNOWN = {char: quoted for char, quoted in _QUOTED.items() if chr(char) != "$"}
_IN_PATTERN = {
    quoted: f"[{chr(char)}]" if chr(char) in "*?[" else chr(char)
    for char, quoted in _QUOTED.items()
}
_BLANK = re.compile(r"[ \t\n]+")
_COUNT = re.compile(r"[0-9]{1,9}")

EXPANSION = re.compile(r"\$([{\"])(\(?)(\w+|@)\)?(?:(:?)-(\d+))?[}\"]")
PROCESS = re.compile(r"/dev/fd/\((\d+)\)")
ALL_ARGUMENTS = '$"@"'
UNKNOWN_OUTPUT = "$" + "(...)".translate(_QUOTED)  # stands for what a command prints

_BRACE = re.compile(r"\$?\{|\}|,")
_NUMBERS = re.compile(r"(-?[0-9]{1,18})\.\.(-?[0-9]{1,18})(?:\.\.(-?[0-9]{1,18}))?")
_LETTERS = re.compile(r"([A-Za-z])\.\.([A-Za-z])(?:\.\.(-?[0-9]{1,18}))?")

_ANSI_C_ESCAPE = re.compile(
    r"\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})|c(.)|(.))",
    re.DOTALL,
)
_ANSI_C_NAMED = dict(zip("abeEfnrtv\\'\"?", "\a\b\x1b\x1b\f\n\r\t\v\\'\"?"))


class TooManyNames(Untranslatable):
    """A command writes more files than the bridge can have judged in time."""

    def __init__(self) -> None:
        super().__init__(
            f"this command may name more files at once than the {NAMES_MAX:,} the bridge follows; "
            "split it into smaller commands"
        )


# Quoted and live characters.


def clean(text: str) -> str:
    """Return a command's text without what no shell can be given, or `quote` uses."""
    return text.translate(_NEVER_TEXT)


def quote(text: str) -> str:
    """Return text whose special characters are only characters."""
    return text.translate(_QUOTED)


def plain(text: str) -> str:
    """Return the characters of a word, quoted or not."""
    return text.translate(_PLAIN)


def ansi_c(text: str) -> str:
    """Return what the inside of a $'...' string stands for, up to the null that would end it."""
    return quote(clean(_ANSI_C_ESCAPE.sub(_ansi_c_character, text).partition("\0")[0]))


def _ansi_c_character(match: re.Match[str]) -> str:
    *numbers, control, single = match.groups()
    if control:
        return chr(ord(control.upper()) & 0x1F)
    if single:
        return _ANSI_C_NAMED.get(single, match.group())
    digits = next(number for number in numbers if number)
    return chr(min(int(digits, 8 if numbers[3] else 16), 0x10FFFF))


# Values and what is left to fill in.


def is_known(text: str) -> bool:
    """Tell whether nothing in the text is left for the shell to fill in."""
    return "$" not in text


def unknown(name: str) -> str:
    """Return what stands for a variable whose value the command does not show."""
    return "$" + name


def as_value(text: str) -> str:
    """Return a word as a variable's value, where each wildcard and brace is a character."""
    return text.translate(_ALL_BUT_UNKNOWN)


def cut_at_blanks(value: str) -> str:
    """Return a value as an unquoted $name gives it in bash: cut at blanks, wildcards live."""
    return _BLANK.sub(CUT, value.translate(_LIVE_WILDCARDS))


def pieces(text: str) -> list[str]:
    """Return the words a text falls into where a value in it is cut."""
    return [piece for piece in text.split(CUT) if piece] if CUT in text else [text]


def count_of(text: str) -> int:
    """Return the number that a `shift` or a `break` is given, or 1 when it is given none."""
    return int(text) if _COUNT.fullmatch(text) else 1


# Wildcards and brace lists.


def is_glob(text: str) -> bool:
    """Tell whether the shell would match the word against the files on disk."""
    return "*" in text or "?" in text or "[" in text


def glob_pattern(text: str) -> str:
    """Return the pattern `fnmatch` takes for a word: a quoted wildcard is a character in it."""
    return text.replace("[^", "[!").translate(_IN_PATTERN)


@functools.lru_cache(maxsize=1024)
def brace_expansions(word: str) -> tuple[str, ...]:
    """Return the words the shell makes of one: a{b,c}d is abd and acd, {1..3} is 1, 2 and 3.

    Lists nest, and a word that comes out empty drops out. With too many words, the
    first ones come back, one more than NAMES_MAX.
    """
    if "{" not in word or "}" not in word:
        return (word,)
    if word.count("{") - word.count("${") > BRACES_MAX:
        raise TooManyNames
    if _first_list(word) is None:
        return (word,)
    return tuple(expanded for expanded in _expanded(word) if expanded)


def _expanded(word: str) -> list[str]:
    found = _first_list(word)
    if found is None:
        return [word]
    tails = _expanded(word[found.end + 1 :])
    words: list[str] = []
    for choice in _choices(word, found):
        for middle in _expanded(choice):
            words += [word[: found.start] + middle + tail for tail in tails]
            if len(words) > NAMES_MAX:
                return words[: NAMES_MAX + 1]
    return words


class _BraceList(NamedTuple):
    start: int
    commas: list[int]
    end: int = 0


def _first_list(word: str) -> _BraceList | None:
    """Return the leftmost brace list or range, or None. `${x}`, `{}` and `{word}` are none."""
    found: list[_BraceList] = []
    opened: list[_BraceList] = []
    for match in _BRACE.finditer(word):
        sign, place = match.group(), match.start()
        if sign in ("{", "${"):
            opened.append(_BraceList(place, []))
        elif opened and sign == ",":
            opened[-1].commas.append(place)
        elif opened:
            start, commas, _ = opened.pop()
            if word[start] == "{" and (commas or _is_range(word[start + 1 : place])):
                found.append(_BraceList(start, commas, place))
    return min(found, default=None)


def _choices(word: str, found: _BraceList) -> list[str]:
    if not found.commas:
        return _range(word[found.start + 1 : found.end])
    cuts = [found.start, *found.commas, found.end]
    return [word[cut + 1 : following] for cut, following in zip(cuts, cuts[1:])]


def _is_range(inner: str) -> bool:
    return bool(_NUMBERS.fullmatch(inner) or _LETTERS.fullmatch(inner))


def _range(inner: str) -> list[str]:
    """Return the values of 1..5, 05..1..2 (zero-padded, every second one) or a..e."""
    first, last, step = [*inner.split(".."), "1"][:3]
    letters = first.isalpha()
    start, stop = (ord(first), ord(last)) if letters else (int(first), int(last))
    stride = max(abs(int(step)), 1)
    values = range(start, stop + 1, stride) if start <= stop else range(start, stop - 1, -stride)
    if letters:
        return [quote(chr(value)) for value in values]
    padded = any(re.match(r"-?0[0-9]", end) for end in (first, last))
    width = max(len(first), len(last)) if padded else 0
    return [str(value).zfill(width) for value in values[: NAMES_MAX + 1]]
