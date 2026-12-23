"""Reads the words of shell text: their quotes, what fills them in, and the heredocs below.

A quote or bracket that never closes is an ordinary character here, so that nothing after
it is hidden. The scripts inside a word are read by `shell_parse`, which builds on this.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Container

from .calls import Untranslatable
from .shell_tree import ARRAY, Heredoc, Script, Simple, Word, script_of
from .shell_words import UNKNOWN_OUTPUT, ansi_c, quote

NESTED_MAX = 40  # brackets, quotes and compound commands inside one another; deeper is refused
UNCLOSED_MAX = 8  # times that the reader goes back, for quotes that never close

# What no unquoted word holds, apart from a quote, a backslash or an expansion inside it.
SPECIAL = r" \t\n;&|<>()'\"\\$`"
RUN = re.compile(rf"[^{SPECIAL}]+")
NO_ARGUMENTS = re.compile(r"[ \t]*\([ \t]*\)")
_BLANKS = re.compile(r"(?:[ \t]|\\\n)*(?:#[^\n]*)?")
_GAP = re.compile(r"(?:[ \t\n]|\\\n|#[^\n]*)*")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@*]")
_SPECIAL_NAME = re.compile(r"[#?!$-]")
_BARE_PARAMETER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*|[0-9]{1,9}|[@*])(?:\[[@*]\])?\}")
_DEFAULTED = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*|[0-9]{1,9})(:?)[-=]")
_SUBSCRIPT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\[[^]\n]*\](?=\+?=)")
_OPERATOR = re.compile(r"&&|\|\||;;&|;;|;&|;\||\|&|\||&[|!]?|;|\)")
_BACKTICKS = re.compile(r"`([^`\\]*(?:\\.[^`\\]*)*)`", re.DOTALL)
_ANSI_C = re.compile(r"\$'([^'\\]*(?:\\.[^'\\]*)*)'", re.DOTALL)
_IN_BRACKETS = re.compile(r"'[^']*'|\"[^\"\\]*(?:\\.[^\"\\]*)*\"|\\.|[()]", re.DOTALL)

# What a run of plain text stops at inside "...", a heredoc body and ${...}, by
# the character that ends each, and what a backslash there still escapes.
_LITERAL = {
    '"': re.compile(r'[^"\\$`]+'),
    "": re.compile(r"[^\\$`]+"),
    "}": re.compile(r"[^}\\$`\"']+"),
}
_ESCAPABLE = {'"': '"\\$`\n', "": "\\$`\n"}
_UNQUOTED, _QUOTED = "{}", '""'  # what surrounds an expansion's name; see `shell_words`


class WordReader(ABC):
    """One pass over the text, from `at` on; `pending` heredocs wait for their line to end."""

    def __init__(self, text: str, depth: int) -> None:
        self.text = text
        self.at = 0
        self.last = {mark: text.rfind(mark) for mark in ')"}'}  # where each stands last
        self.depth = depth
        self.unclosed = 0
        self.substitutions = 0
        self.pending: list[Heredoc] = []
        self.next_at = -1  # where `next` was last looked up
        self.next = ""  # the operator there

    @abstractmethod
    def lines_until(self, closer: str) -> Script:
        """Read the lines up to `closer`, or to the end of the text."""

    def _inner(self, text: str) -> WordReader:
        """Return a reader for text that stands apart: what is in backticks, or a heredoc body."""
        return type(self)(text, self.depth + 1)

    def _enter(self) -> None:
        self.depth += 1
        if self.depth > NESTED_MAX:
            raise Untranslatable(
                f"this command nests brackets and quotes more than {NESTED_MAX} deep, "
                "which the bridge does not read"
            )

    # Between the words.

    def _blanks(self) -> None:
        """Step over blanks and a comment, which starts only where a word would."""
        blanks = _BLANKS.match(self.text, self.at)
        self.at = blanks.end() if blanks else self.at

    def _newlines(self) -> None:
        """Step over blanks, comments and ends of lines, and read the heredocs they start."""
        while self.pending:
            self._blanks()
            if not self.text.startswith("\n", self.at):
                return
            self.at += 1
            self._bodies()
        gap = _GAP.match(self.text, self.at)
        self.at = gap.end() if gap else self.at

    def _bodies(self) -> None:
        """Read the bodies of the heredocs opened on the line that just ended."""
        pending, self.pending = self.pending, []
        for heredoc in pending:
            body = heredoc.body = self._body(heredoc)
            has_marks = heredoc.expands and any(mark in body for mark in "$`\\")
            heredoc.word = self._whole(body) if has_marks else Word(quote(body))

    def _body(self, heredoc: Heredoc) -> str:
        """Return the body that starts here, and step over the line that ends it."""
        tabs = "\t*" if heredoc.strips_tabs else ""
        glued = r"|(?=\))" if self.substitutions else ""  # bash ends `$(cat <<X` at `X)`
        last = rf"^{tabs}{re.escape(heredoc.delimiter)}(?:$\n?{glued})"
        end = re.compile(last, re.MULTILINE).search(self.text, self.at)
        body = self.text[self.at : end.start() if end else len(self.text)].removesuffix("\n")
        self.at = end.end() if end else len(self.text)
        return re.sub(r"^\t+", "", body, flags=re.MULTILINE) if heredoc.strips_tabs else body

    def _whole(self, text: str) -> Word:
        """Read a text of its own as one word in which only $, ` and a backslash are special."""
        scripts: list[Script] = []
        literal = self._inner(text).literal("", scripts)
        return Word(literal or "", tuple(scripts), bare=False)

    def _take(self, operators: Container[str]) -> str:
        """Step over one of these operators, if it is the next thing, and return it."""
        if self.next_at != self.at:
            self._blanks()
            match = _OPERATOR.match(self.text, self.at)
            self.next_at, self.next = self.at, match.group() if match else ""
        if self.next not in operators:
            return ""
        self.at += len(self.next)
        return self.next

    # Words.

    def _word(self) -> Word | None:
        """Read the word that starts here; None at an operator, a blank or the end."""
        start = self.at
        parts: list[str] = []
        scripts: list[Script] = []
        bare = True
        while True:
            run = RUN.match(self.text, self.at)
            if run:
                self.at = run.end()
                parts.append(run.group())
            reader = _PIECES.get(self.text[self.at : self.at + 1])
            piece = reader(self, scripts) if reader else None
            if piece is None:
                break
            parts.append(piece)
            bare = False
        return Word("".join(parts), tuple(scripts), bare) if self.at > start else None

    def _first_word(self) -> Word | None:
        """Read the first word of a command, where bash takes `a[1 << 2]=x` for one."""
        subscript = _SUBSCRIPT.match(self.text, self.at)
        if subscript is None or RUN.fullmatch(subscript.group()):
            return self._word()
        name = self._whole(subscript.group())
        self.at = subscript.end()
        rest = self._word() or Word("")
        return Word(name.text + rest.text, (*rest.scripts, *name.scripts), bare=False)

    def _bracketed(self) -> list[Word]:
        """Read the words in a pair of round brackets, whatever separates them."""
        self._enter()
        self.at += 1
        words: list[Word] = []
        while True:
            self._newlines()
            word = self._word()
            if word:
                words.append(word)
            elif self.at >= len(self.text) or self._take((")",)):
                self.depth -= 1
                return words
            else:
                self.at += 1

    # The pieces of a word, each by the mark it opens with.

    def _mark(self) -> str:
        """Take the character here as text: a mark that opens nothing."""
        self.at += 1
        return quote(self.text[self.at - 1])

    def _single(self, _: list[Script]) -> str:
        end = self.text.find("'", self.at + 1)
        if end < 0:
            return self._mark()
        text = self.text[self.at + 1 : end]
        self.at = end + 1
        return quote(text)

    def _double(self, scripts: list[Script]) -> str:
        text = self._enclosed('"', '"', scripts)
        return self._mark() if text is None else text

    def _backslash(self, _: list[Script]) -> str:
        escaped = self.text[self.at + 1 : self.at + 2]
        self.at += 1 + len(escaped)
        return "" if escaped == "\n" else quote(escaped)

    def _dollar(self, scripts: list[Script]) -> str:
        """Read what an unquoted $ starts: an expansion, or a $'...' or $"..." string."""
        if self.text.startswith("$'", self.at):
            return self._ansi_c()
        if self.text.startswith('$"', self.at):
            self.at += 1
            return self._double(scripts)
        return self._expansion(scripts, _UNQUOTED)

    def _ansi_c(self) -> str:
        match = _ANSI_C.match(self.text, self.at)
        if match is None:
            return self._mark()
        self.at = match.end()
        return ansi_c(match.group(1))

    def _backtick(self, scripts: list[Script], marks: str = _UNQUOTED) -> str:
        match = _BACKTICKS.match(self.text, self.at)
        if match is None:
            return self._mark()
        self.at = match.end()
        escaped = r"\\([\\$`\"])" if marks == _QUOTED else r"\\([\\$`])"
        text = match.group(1)
        text = re.sub(escaped, r"\1", text) if "\\" in text else text
        scripts.append(self._inner(text).lines_until(""))
        return f"${marks[0]}({len(scripts) - 1}){marks[1]}"

    def _bracket(self, scripts: list[Script]) -> str | None:
        """Read a ( inside a word: an array after a =, or a zsh pattern. `f()` ends the word."""
        array = self.text[self.at - 1 : self.at] == "="
        if not array and NO_ARGUMENTS.match(self.text, self.at):
            return None
        if self.last[")"] < self.at:
            return self._mark()
        words = self._bracketed()
        if array:
            scripts.append(script_of(Simple((ARRAY, *words))))
            return f'$"({len(scripts) - 1})"'
        for word in words:
            scripts += word.scripts
        return "*"

    def _process(self, scripts: list[Script]) -> str | None:
        """Read `<(...)`, which the shell names /dev/fd/63; any other < or > ends the word."""
        if not self.text.startswith("(", self.at + 1):
            return None
        if self.last[")"] < self.at:
            return self._mark()
        return f"/dev/fd/({self._nested(scripts)})"

    def _nested(self, scripts: list[Script]) -> int:
        """Read the script between the brackets one place on; return its place in the list."""
        self.at += 2
        self.substitutions += 1
        scripts.append(self.lines_until(")"))
        self.substitutions -= 1
        return len(scripts) - 1

    # Expansions.

    def _expansion(self, scripts: list[Script], marks: str) -> str:
        """Read what follows a $: `$(...)`, `$((...))`, `${...}`, a name, or nothing special."""
        if self.text.startswith("$(", self.at):
            return self._output(scripts, marks)
        if self.text.startswith("${", self.at):
            return self._parameter(scripts, marks)
        name = _NAME.match(self.text, self.at + 1)
        if name:
            self.at = name.end()
            return f"${marks[0]}{name.group().replace('*', '@')}{marks[1]}"
        if _SPECIAL_NAME.match(self.text, self.at + 1):
            self.at += 2
            return "$" + quote(self.text[self.at - 1])
        return self._mark()

    def _output(self, scripts: list[Script], marks: str) -> str:
        """Read `$(...)`, or `$((...))`, which stands for a number."""
        if self.last[")"] < self.at:
            return self._mark()
        self.at += 1
        end = self._arithmetic_end()
        if end:
            scripts += self._arithmetic(end).scripts
            return UNKNOWN_OUTPUT
        self.at -= 1
        return f"${marks[0]}({self._nested(scripts)}){marks[1]}"

    def _parameter(self, scripts: list[Script], marks: str) -> str:
        """Read `${name}`, `${name:-text}`, or a longer `${...}`, which stays as it was written."""
        bare = _BARE_PARAMETER.match(self.text, self.at)
        if bare:
            self.at = bare.end()
            return f"${marks[0]}{bare.group(1).replace('*', '@')}{marks[1]}"
        start, inner = self.at, list[Script]()
        default = _DEFAULTED.match(self.text, start)
        opener = default.group() if default else "${"
        text = self._enclosed(opener, "}", inner, quoted=marks == _QUOTED)
        if text is None:
            return self._mark()
        scripts += inner
        if default is None:
            return "$" + quote(self.text[start + 1 : self.at])
        if marks == _UNQUOTED and self.text.startswith("~", default.end()):
            text = f"~{text[1:]}"  # the shell writes this one out, too
        # it stands for what an echo of it prints
        scripts.append(script_of(Simple((Word("echo"), Word(text, tuple(inner), bare=False)))))
        return f"${marks[0]}{default.group(1)}{default.group(2)}-{len(scripts) - 1}{marks[1]}"

    def _enclosed(
        self, opener: str, stop: str, scripts: list[Script], quoted: bool = True
    ) -> str | None:
        """Read the text from after `opener` to `stop`; read nothing, and give None, without one."""
        start, count, waiting = self.at, len(scripts), len(self.pending)
        if self.last[stop] <= start:
            return None
        self._enter()
        self.at += len(opener)
        text = self.literal(stop, scripts, quoted)
        self.depth -= 1
        if text is None:
            self.unclosed += 1
            if self.unclosed > UNCLOSED_MAX:
                raise Untranslatable(
                    "this command holds too many quotes that never close, "
                    "which the bridge does not read past"
                )
            self.at = start
            del scripts[count:], self.pending[waiting:]
        return text

    def literal(self, stop: str, scripts: list[Script], quoted: bool = True) -> str | None:
        """Read the text up to `stop`, in which only $, ` and the odd backslash are special.

        `stop` is the closing `"` of a string, the } of a ${...}, or nothing for a
        heredoc body or arithmetic. Quotes work only inside a ${...}, and ' only
        in one that is not itself quoted. None if `stop` never comes.
        """
        parts: list[str] = []
        while True:
            run = _LITERAL[stop].match(self.text, self.at)
            if run:
                self.at = run.end()
                parts.append(quote(run.group()))
            char = self.text[self.at : self.at + 1]
            if char == stop:
                self.at += len(stop)
                return "".join(parts)
            if not char:
                return None
            parts.append(self._special(char, stop, scripts, quoted))

    def _special(self, char: str, stop: str, scripts: list[Script], quoted: bool) -> str:
        if char == "$":
            return self._expansion(scripts, _QUOTED)
        if char == "`":
            return self._backtick(scripts, _QUOTED if stop == '"' else _UNQUOTED)
        if char == "\\":
            escaped = self.text[self.at + 1 : self.at + 2]
            if escaped in _ESCAPABLE.get(stop, escaped):
                return self._backslash(scripts)
        elif char == '"':
            return self._double(scripts)
        elif not quoted:
            return self._single(scripts)
        return self._mark()

    # Arithmetic.

    def _arithmetic_end(self) -> int:
        """Return the place after the )) that closes the (( here, or 0 where there is none.

        `((a); (b))` opens two brackets and is no arithmetic: the one that closes the
        inner one is not followed at once by another.
        """
        if not self.text.startswith("((", self.at):
            return 0
        still_open = 1
        for match in _IN_BRACKETS.finditer(self.text, self.at + 2):
            still_open += {"(": 1, ")": -1}.get(match.group(), 0)
            if not still_open:
                return match.end() + 1 if self.text.startswith(")", match.end()) else 0
        return 0

    def _arithmetic(self, end: int) -> Word:
        inside = self._whole(self.text[self.at + 2 : end - 2])
        self.at = end
        return inside._replace(text=UNKNOWN_OUTPUT)


_PIECES = {
    "'": WordReader._single,
    '"': WordReader._double,
    "\\": WordReader._backslash,
    "$": WordReader._dollar,
    "`": WordReader._backtick,
    "(": WordReader._bracket,
    "<": WordReader._process,
    ">": WordReader._process,
}
