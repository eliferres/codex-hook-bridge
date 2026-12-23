"""Reads shell text into the tree of `shell_tree`, the way bash and zsh read it.

It never gives up on the grammar. A script the shell would reject may still run its
first lines, and zsh takes forms that bash does not, so where the text does not fit, the
reader steps over one mark and reads on.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .shell_lexer import NO_ARGUMENTS, RUN, SPECIAL, WordReader
from .shell_tree import (
    Command,
    Compound,
    Heredoc,
    Line,
    Pipeline,
    Redirect,
    Script,
    Simple,
    Word,
    script_of,
)
from .shell_words import ALL_ARGUMENTS, brace_expansions, clean, plain

_PLAIN_WORDS = re.compile(rf"(?:[ \t]+(?!#)[^{SPECIAL}}}]+)+(?=[ \t\n;&|)]|\Z)")
_PLAIN_WORD = re.compile(r"[^ \t]+")
_PLAIN = r"[^\s;&|<>()'\"\\$`{}#]+"
_PLAIN_LINE = re.compile(rf"[ \t\n]*({_PLAIN})(?:[ \t]+{_PLAIN})*[ \t]*(?:;(?![;&|])|\n|(?=\))|\Z)")
_STRAY = re.compile(rf"\(+|\)+|[^{SPECIAL}]+|.", re.DOTALL)
_REDIRECT = re.compile(
    r"(?:[0-9]+|\{[A-Za-z_][A-Za-z0-9_]*\})?"
    r"(<<<|<<-?|<>|<&|<(?!\()|&>>?[|!]?|>>?&[|!]?|>>?[|!]?(?!\())"
)
# In command position these end the script being read; the command they belong to
# takes them from there.
_CLOSERS = {"then", "elif", "else", "fi", "do", "done", "esac", "}"}
_PREFIXES = {"!", "time", "coproc"}
_PREFIX_STARTS = ("!", "t", "c")
_PIPES = ("|", "|&")
_JOINS = ("&&", "||")
_ENDS = (";", "&", "&!", "&|")
_CLAUSE_ENDS = (";;", ";&", ";;&", ";|")


def parse(text: str) -> Script:
    """Return the script a piece of shell text holds."""
    return _Reader(clean(text), 0).lines_until("")


class _Reader(WordReader):
    def __init__(self, text: str, depth: int) -> None:
        super().__init__(text, depth)
        self.braces = 0

    # Scripts, lines and pipelines.

    def lines_until(self, closer: str) -> Script:
        """Read the lines up to `closer`, or to the end, past whatever closes nothing."""
        lines: list[Line] = []
        while True:
            lines += self._script()
            if closer and self.text.startswith(closer, self.at):
                self.at += 1
                return tuple(lines)
            if self.at >= len(self.text) or (closer and self._take((closer,))):
                return tuple(lines)
            stray = _STRAY.match(self.text, self.at)
            self.at = stray.end() if stray else len(self.text)

    def _script(self) -> Script:
        """Read the lines before a closing word, a bracket or a ;; that ends them."""
        self._enter()
        lines: list[Line] = []
        while True:
            lines += self._plain_lines()
            self._newlines()
            pipelines = self._pipelines()
            if not pipelines:
                break
            end = self._take(_ENDS)
            lines.append(Line(pipelines, end.startswith("&")))
            if not end and self.next:  # an operator that ends this script
                break
        self.depth -= 1
        return tuple(lines)

    def _plain_lines(self) -> Iterator[Line]:
        """Read the lines from here that hold nothing but plain words, as most lines do."""
        while not self.pending:
            line = _PLAIN_LINE.match(self.text, self.at)
            if line is None or line.group(1) in _RESERVED:
                return
            self.at = line.end()
            words = tuple(map(Word, line.group().rstrip(";").split()))
            yield Line((Pipeline("", (), (Simple(words),)),), background=False)

    def _pipelines(self) -> tuple[Pipeline, ...]:
        pipelines: list[Pipeline] = []
        joined = ""
        while True:
            pipeline = self._pipeline(joined)
            if pipeline is None:
                break
            pipelines.append(pipeline)
            joined = self._take(_JOINS)
            if not joined:
                break
            self._newlines()
        return tuple(pipelines)

    def _pipeline(self, joined: str) -> Pipeline | None:
        prefixes = self._prefixes()
        command = self._command()
        if command is None:
            return Pipeline(joined, prefixes, ()) if prefixes else None
        if not self._take(_PIPES):
            return Pipeline(joined, prefixes, (command,))
        commands = [command]
        while command:
            self._newlines()
            command = self._command()
            commands += [command] if command else []
            if not self._take(_PIPES):
                break
        return Pipeline(joined, prefixes, tuple(commands))

    def _prefixes(self) -> tuple[str, ...]:
        prefixes: list[str] = []
        while self.text[self.at : self.at + 1] in _PREFIX_STARTS:
            prefix = self._take_word(_PREFIXES)
            if not prefix:
                break
            prefixes.append(prefix)
            while prefix == "time" and self._take_word({"-p", "--"}):
                pass
            self._blanks()
        return tuple(prefixes)

    # Commands.

    def _command(self) -> Command | None:
        """Read the command that starts here; None at a word or operator that starts none."""
        redirects = self._redirects()
        if self.text.startswith("(", self.at):
            return self._parenthesis(redirects)
        start = self.at
        word = self._first_word()
        if word is None or (word.bare and word.text in _CLOSERS):
            self.at = start
            return Simple((), redirects) if redirects else None
        if word.bare and word.text in _OPENERS:
            return self._ended(_OPENERS[word.text](self, word.text), redirects)
        if NO_ARGUMENTS.match(self.text, self.at):
            return self._function((word,), redirects)
        if not _opens_glued_group(word):
            return self._simple(word, redirects)
        self.at = start + 1
        return self._ended(self._group(), redirects)

    def _simple(self, first: Word, redirects: tuple[Redirect, ...]) -> Simple:
        words, found = [first], list(redirects)
        closes = False
        while not closes:
            run = _PLAIN_WORDS.match(self.text, self.at)
            if run:
                self.at = run.end()
                words += map(Word, _PLAIN_WORD.findall(run.group()))
            self._blanks()
            if self.text[self.at : self.at + 1] in "\n;|)":  # or nothing, at the end
                break
            redirect = self._redirect()
            word = redirect.target if redirect else self._word()
            if word is None:
                break
            closes = self._closes_group(word.text)
            if closes:
                self.at -= 1
                word = word._replace(text=word.text[:-1])
            if redirect:
                found.append(redirect._replace(target=word))
            elif word.text or not closes:
                words.append(word)
        return Simple(tuple(words), tuple(found))

    def _closes_group(self, text: str) -> bool:
        """Tell whether a word ends a group, as any } that closes nothing else does in zsh."""
        return self.braces > 0 and text.endswith("}") and text.count("{") < text.count("}")

    def _ended(self, command: Compound, redirects: tuple[Redirect, ...]) -> Compound:
        return command._replace(redirects=redirects + self._redirects())

    def _parenthesis(self, redirects: tuple[Redirect, ...]) -> Command | None:
        if NO_ARGUMENTS.match(self.text, self.at):
            return self._function((), redirects)
        if self.last[")"] < self.at:
            return None
        end = self._arithmetic_end()
        if end:
            return self._ended(Compound("((", words=(self._arithmetic(end),)), redirects)
        self.at += 1
        return self._ended(Compound("(", (("(", self.lines_until(")")),)), redirects)

    def _group(self, opener: str = "{") -> Compound:
        return Compound(opener, ((opener, self._braced()),))

    def _braced(self) -> Script:
        self.braces += 1
        body = self._script()
        self.braces -= 1
        self._take_word({"}"})
        return body

    def _if(self, opener: str) -> Compound:
        parts = [(opener, self._script())]
        while True:
            keyword = self._take_word({"then", "elif", "else"})
            if not keyword:
                break
            parts.append((keyword, self._script()))
        self._take_word({"fi"})
        return Compound(opener, tuple(parts))

    def _while(self, opener: str) -> Compound:
        return self._loop(opener, ((opener, self._script()),), ())

    def _for(self, opener: str) -> Compound:
        """Read `for x in a b`, zsh's `for x (a b)`, or `for ((...))`: the name, then the words."""
        self._blanks()
        end = self._arithmetic_end()
        if end:
            return self._loop(opener, (), (self._arithmetic(end),))
        name = self._word()
        words = [name] if name else []
        self._newlines()
        if self.text.startswith("(", self.at):
            words += self._bracketed()
        elif self._take_word({"in"}):
            while name:
                self._blanks()
                name = self._word()
                words += [name] if name else []
        else:
            words.append(Word(ALL_ARGUMENTS, bare=False))
        return self._loop(opener, (), tuple(words))

    def _repeat(self, opener: str) -> Compound:
        self._blanks()
        count = self._word()
        return self._loop(opener, (), (count,) if count else ())

    def _loop(
        self, kind: str, parts: tuple[tuple[str, Script], ...], words: tuple[Word, ...]
    ) -> Compound:
        self._take((";",))
        self._newlines()
        opener = self._take_word({"do", "{"})
        if opener == "{":
            body = self._braced()
        elif opener:
            body = self._script()
            self._take_word({"done"})
        else:  # zsh: the next command is the body
            pipeline = self._pipeline("")
            body = (Line((pipeline,), False),) if pipeline else ()
        return Compound(kind, (*parts, ("do", body)), words)

    def _case(self, opener: str) -> Compound:
        self._blanks()
        words = [self._word() or Word("")]
        self._newlines()
        parts: list[tuple[str, Script]] = []
        end = ";;"
        more = bool(self._take_word({"in"}))
        while more:
            self._newlines()
            if self.at >= len(self.text) or self._take_word({"esac"}):
                break
            words += self._patterns()
            parts.append((")" if end == ";;" else ";&", self._script()))
            end = self._take(_CLAUSE_ENDS)
            more = bool(end) or self._at_word({"esac"})
        return Compound(opener, tuple(parts), tuple(words))

    def _patterns(self) -> list[Word]:
        """Read the patterns of one clause of a case, and step over the ) after them."""
        self.at += self.text.startswith("(", self.at)
        patterns: list[Word] = []
        while True:
            self._newlines()
            word = self._word()
            if word:
                patterns.append(word)
            elif not self._take(("|", "||")):
                self._take((")",))
                return patterns

    def _test(self, opener: str) -> Compound:
        """Read `[[ ... ]]`, where < > && || and brackets compare and group."""
        words: list[Word] = []
        while True:
            self._newlines()
            if self.at >= len(self.text) or self._take_word({"]]"}):
                return Compound(opener, words=tuple(words))
            word = None if self.text[self.at] == "(" else self._word()
            if word:
                words.append(word)
            else:
                self.at += 1

    def _function_keyword(self, _: str) -> Compound:
        names: list[Word] = []
        while not self._at_word({"{"}) and not self.text.startswith("(", self.at):
            name = self._word()
            if name is None:
                break
            names.append(name)
        return self._function(tuple(names), ())

    def _function(self, names: tuple[Word, ...], redirects: tuple[Redirect, ...]) -> Compound:
        """Read a definition, whose body is the command that follows; the names may be none."""
        brackets = NO_ARGUMENTS.match(self.text, self.at)
        self.at = brackets.end() if brackets else self.at
        self._newlines()
        self._enter()
        body = self._command()
        self.depth -= 1
        lines = script_of(body) if body else ()
        return Compound("function", (("function", lines),), names, redirects)

    # Redirects and heredocs.

    def _redirects(self) -> tuple[Redirect, ...]:
        found: list[Redirect] = []
        while True:
            self._blanks()
            redirect = self._redirect()
            if redirect is None:
                return tuple(found)
            found.append(redirect)

    def _redirect(self) -> Redirect | None:
        match = _REDIRECT.match(self.text, self.at)
        if match is None:
            return None
        self.at = match.end()
        operator = match.group(1)
        self._blanks()
        start = self.at
        target = self._word() or Word("")
        if operator not in ("<<", "<<-"):
            return Redirect(operator, target)
        written = self.text[start : self.at]
        quoted = any(mark in written for mark in "'\"\\")
        delimiter = plain(target.text) if quoted else written
        heredoc = Heredoc(delimiter, not quoted, operator == "<<-")
        self.pending.append(heredoc)
        return Redirect(operator, target, heredoc)

    # Reserved words.

    def _take_word(self, words: set[str]) -> str:
        """Step over one of these words, if it is the next thing, and return it."""
        self._blanks()
        run = RUN.match(self.text, self.at)
        if run is None or run.group() not in words:
            return ""
        self.at = run.end()
        return run.group()

    def _at_word(self, words: set[str]) -> bool:
        self._blanks()
        run = RUN.match(self.text, self.at)
        return run is not None and run.group() in words


_OPENERS = {
    "{": _Reader._group,
    "[[": _Reader._test,
    "case": _Reader._case,
    "for": _Reader._for,
    "function": _Reader._function_keyword,
    "if": _Reader._if,
    "repeat": _Reader._repeat,
    "select": _Reader._for,
    "until": _Reader._while,
    "while": _Reader._while,
}
_RESERVED = {*_OPENERS, *_CLOSERS, *_PREFIXES}


def _opens_glued_group(word: Word) -> bool:
    """Tell whether zsh reads a group here, as in `{cp a b}`: {} is a word, {a,b} a brace list."""
    text = word.text
    return text.startswith("{") and text[:2] != "{}" and brace_expansions(text) == (text,)
