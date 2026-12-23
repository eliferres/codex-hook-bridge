"""Which state the shell is in at each command of a script, as far as reading it can tell.

The walk follows a script the way the shell runs it and keeps every state the shell may
be in: a `cd` after && may not have run, a branch may not have been taken, a loop may
have gone round any number of times. A cd whose folder is only known when it runs keeps
every folder the command has been in. The likeliest state always comes first.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from .calls import Untranslatable
from .shell_changes import BUILTINS, ON_DISK, Changes
from .shell_expand import arguments, expansions
from .shell_files import STEP_CHARS, Files
from .shell_lexer import NESTED_MAX
from .shell_parse import parse
from .shell_programs import ASSIGNMENT, HANDING, Handed, Program, handed_scripts, program_of
from .shell_state import Shell, Shells, Ways, joined
from .shell_tree import (
    Command,
    Compound,
    Line,
    Pipeline,
    Redirect,
    Script,
    Simple,
    Word,
    effort_of,
    scripts_of,
)
from .shell_words import count_of, is_glob, is_known, plain, unknown

FOLDERS_MAX = 16  # folders the shell may be in after cds that may fail; more is refused
NEST_MAX = 16  # bash -c and eval inside one another; deeper is refused
STATES_MAX = 32  # states kept apart; past that, those in one folder count as one
CALL_DEPTH_MAX = 20  # scripts, groups and functions around a call; one deeper is not followed
ROUNDS_MAX = 100  # words a loop is followed through one by one
FED_MAX = 8  # commands of a pipeline whose output is followed into a later one

Fed = tuple[Command, ...]


@dataclass
class Placed:
    """A command that may write a file, and every state it may find the shell in."""

    command: Command
    program: Program
    fed: Fed  # the commands whose output it may be given, the nearest last
    shells: dict[Shell, None] = field(default_factory=dict)
    handed: Block = field(default_factory=dict)  # the commands of the scripts it is handed


Block = dict[int, Placed]  # by the identity of the command
Placing = Callable[[Command, Program], bool]


class _Function(NamedTuple):
    """A function, whether its definition has run for certain, and in which shell."""

    body: Script
    is_certain: bool
    process: int


@dataclass
class _Own:
    """What belongs to one shell alone, and is over when that shell ends."""

    exits: Shells = ()  # the states in which it leaves its script early
    traps: list[str] = field(default_factory=list)  # the scripts it runs at its end
    hidden: list[tuple[str, _Function | None]] = field(default_factory=list)  # what it redefined


@dataclass
class _Round:
    """Where one round of a loop is left early."""

    broken: Shells = ()
    continued: Shells = ()


def placed_commands(text: str, folder: str, files: Files, placing: Placing) -> Block:
    """Return the commands of a script that `placing` picks, each with the states it may run in."""
    walk = _Walk(text, folder, files, placing)
    walk.run()
    return walk.block


class _Walk:
    def __init__(self, text: str, folder: str, files: Files, placing: Placing) -> None:
        self.text = text
        self.folder = folder
        self.files = files
        self.placing = placing
        self.changes = Changes(text, folder)
        self.block: Block = {}
        self.programs: dict[int, Program] = {}
        self.parsed: dict[str, Script] = {}
        self.made: dict[tuple[int, Handed], Handed] = {}
        self.functions: dict[str, _Function] = {}
        self.uncalled: dict[str, tuple[Script, Shells]] = {}
        self.own = _Own()
        self.rounds: list[_Round] = []
        self.returned: list[Shells] = []
        self.depth = 0  # scripts, groups and functions inside one another
        self.nested = 0  # and how many of these were handed to a program
        self.chances = 0  # branches, loops and && around the command, any of which may skip it
        self.process = 0  # how many shells that a program started are around it

    def run(self) -> None:
        """Walk the whole script, then any function it defines and never calls."""
        start = Shell(self.folder, self.files, given=(unknown("0"),))
        self._apart(self._parse(self.text), self.changes.begun(start))
        for body, shells in list(self.uncalled.values()):
            self._script(body, shells)

    def _parse(self, text: str) -> Script:
        if text not in self.parsed:
            self.files.spend(len(text) // STEP_CHARS)
            self.parsed[text] = parse(text)
        return self.parsed[text]

    # Scripts, lines and pipelines.

    def _apart(self, script: Script, shells: Shells, fed: Fed = ()) -> Shells:
        """Run a script in a shell of its own, and its traps after it; return where it ends."""
        outer, self.own = self.own, _Own()
        ended = self._script(script, shells, fed).all
        ended = joined(ended, self.own.exits)
        for trap in self.own.traps:
            ended = joined(ended, self._script(self._parse(trap), ended).all)
        for name, function in reversed(self.own.hidden):
            del self.functions[name]
            self.functions.update({name: function} if function else {})
        self.own = outer
        return ended

    def _script(self, script: Script, shells: Shells, fed: Fed = ()) -> Ways:
        """Run the lines of a script one after another."""
        self.depth += 1
        if self.depth > NESTED_MAX:
            raise Untranslatable(
                f"this command nests groups, functions and scripts more than {NESTED_MAX} deep, "
                "which the bridge does not read"
            )
        ways = Ways(shells, ())
        for line in script:
            ways = self._line(line, ways.all, fed)
        self.depth -= 1
        return ways

    def _line(self, line: Line, shells: Shells, fed: Fed) -> Ways:
        if len(line.pipelines) == 1 and not line.background:
            return self._pipeline(line.pipelines[0], shells, fed)
        ways = before = Ways(shells, ())
        self.chances += 1
        for pipeline in line.pipelines:
            before = ways
            if pipeline.joined == "||":
                after = self._pipeline(pipeline, ways.failed, fed)
                ways = Ways(joined(ways.done, after.done), after.failed)
            else:
                after = self._pipeline(pipeline, ways.done, fed)
                ways = Ways(after.done, joined(after.failed, ways.failed))
        self.chances -= 1
        if line.background:  # it runs in a copy of the shell, which zsh makes at the last && or ||
            return Ways(_with_notes_of(ways.all, joined(shells, before.all)), ())
        return ways

    def _pipeline(self, pipeline: Pipeline, shells: Shells, fed: Fed) -> Ways:
        ways = Ways(shells, ())
        if not shells:
            return ways
        commands = pipeline.commands
        if len(commands) == 1 and not pipeline.prefixes:
            return self._command(commands[0], shells, fed)
        self.chances += len(commands) > 1  # a copy of the shell may run it
        for place, command in enumerate(commands):
            feeding = (*fed, *commands[max(place - FED_MAX, 0) : place])[-FED_MAX:]
            ways = self._command(command, shells, feeding)
            shells = _with_notes_of(ways.all, shells)
        self.chances -= len(commands) > 1
        if len(commands) > 1:  # bash runs each in a copy, zsh the last one in the shell itself
            after = joined(shells, ways.all)
            ways = Ways(after, after)
        if "time" in pipeline.prefixes and _may_time_a_copy(pipeline):
            ways = ways.or_none(shells)
        if "coproc" in pipeline.prefixes:
            ways = Ways(shells, ())
        return Ways(ways.failed, ways.done) if pipeline.prefixes.count("!") % 2 else ways

    def _command(self, command: Command, shells: Shells, fed: Fed) -> Ways:
        self.files.spend(len(shells) * effort_of(command))
        for script in scripts_of(command):
            shells = _with_notes_of(self._apart(script, shells), shells)
        if isinstance(command, Simple):
            ways = self._simple(command, shells, fed)
            if not command.redirects:
                return ways if len(ways.done) < 2 > len(ways.failed) else _all_limited(ways)
        else:
            if command.redirects:
                self._place(command, Program(""), shells, fed)
                fed = _with_input_of(command, fed)
            chance = command.kind not in ("{", "(")
            self.chances += chance
            ways = _COMPOUND[command.kind](self, command, shells, fed)
            self.chances -= chance
        if ways != (shells, shells):
            unsure = [shell for shell in shells if _may_not_open(command.redirects, shell)]
            ways = Ways(ways.done, joined(ways.failed, tuple(unsure)))  # it may not run at all
        return _all_limited(ways)

    def _place(self, command: Command, program: Program, shells: Shells, fed: Fed) -> Placed | None:
        if not self.placing(command, program):
            return None
        placed = self.block.setdefault(id(command), Placed(command, program, fed))
        placed.shells.update(dict.fromkeys(shells))
        return placed

    # Simple commands.

    def _simple(self, command: Simple, shells: Shells, fed: Fed) -> Ways:
        program = self.programs.get(id(command))
        if program is None:
            program = self.programs[id(command)] = program_of(command)
        placed = self._place(command, program, shells, fed)
        if not program.name:
            return Ways(self.changes.assigned(program.assignments, shells), ())
        if program.name not in _KNOWN and program.name not in self.functions:
            return Ways(shells, shells)
        function = self.functions.get(program.name) if program.by_name else None
        if function is None:
            return self._start(command, program, shells, fed, placed)
        called = self._call(program, function.body, shells, fed)
        if function.is_certain and function.process == self.process:
            return called
        ways = self._start(command, program, shells, fed, placed)
        return Ways(joined(called.done, ways.done), joined(called.failed, ways.failed))

    def _start(
        self, command: Simple, program: Program, shells: Shells, fed: Fed, placed: Placed | None
    ) -> Ways:
        """Run a command that is no function: it changes the shell, or hands on a script."""
        flow = _FLOW.get(program.name) if program.in_shell else None
        if flow:
            return flow(self, program, shells)
        change = BUILTINS.get(program.name) if program.in_shell else None
        if change is None and program.folder is None:
            change = ON_DISK.get(program.name)
        if change:
            ways = change(self.changes, program, shells)
        else:
            ways = self._hand_on(command, program, shells, fed, placed)
        return ways.or_none(shells) if program.maybe_apart else ways

    def _hand_on(
        self, command: Simple, program: Program, shells: Shells, fed: Fed, placed: Placed | None
    ) -> Ways:
        """Run every script a program is handed."""
        scripts = self._handed(command, program, shells, fed)
        fed = _with_input_of(command, fed)
        after = [
            self._hand(program, handed, users, () if handed.was_input else fed, placed)
            for handed, users in scripts.items()
        ]
        if any(handed.here for handed in scripts):
            done, failed = zip(*after)
            return Ways(joined(*done), joined(*failed))
        for ways in after:
            shells = _with_notes_of(ways.done, shells)
        return Ways(shells, shells)

    def _handed(
        self, command: Simple, program: Program, shells: Shells, fed: Fed
    ) -> dict[Handed, Shells]:
        """Return each script the program is handed, with the states that hand it."""
        users: dict[Handed, dict[Shell, None]] = {}
        for shell in shells:
            for handed in handed_scripts(program, (*fed, command), shell):
                # One made of words is kept the first time, so that its commands stay the same.
                same = self.made.setdefault((id(command), handed), handed)
                users.setdefault(same, {})[shell] = None
        return {handed: tuple(those) for handed, those in users.items()}

    def _hand(
        self, program: Program, handed: Handed, shells: Shells, fed: Fed, placed: Placed | None
    ) -> Ways:
        """Run a script that a program is handed. Only eval and source run one in this shell."""
        self.nested += 1
        if self.nested > NEST_MAX:
            raise Untranslatable(
                f"this command nests bash -c or eval more than {NEST_MAX} deep, "
                "which the bridge does not read"
            )
        script = handed.script or self._parse(handed.text)
        outer = self.block
        self.block = outer if placed is None else placed.handed
        if handed.here:
            ways = self._script(script, shells, fed)
        else:
            entered = self.changes.started(program, shells)
            if not handed.script:  # whose words were filled in before the program got them
                entered = self.changes.child(program, handed.given, entered)
            self.process += 1
            ways = Ways(self._apart(script, entered, fed), ())
            self.process -= 1
        self.block = outer
        self.nested -= 1
        return ways

    def _call(self, program: Program, body: Script, shells: Shells, fed: Fed) -> Ways:
        if self.depth > CALL_DEPTH_MAX:
            return Ways(shells, shells)
        self.uncalled.pop(program.name, None)
        entered = tuple(
            self.changes.call([program.name, *arguments(program.args, shell)], shell)
            for shell in shells
        )
        self.returned.append(())
        traps = len(self.own.traps)
        ways = self._script(body, entered, fed)
        done = joined(ways.done, self.returned.pop())
        for trap in self.own.traps[traps:]:  # zsh runs these as the function ends
            done = joined(done, self._script(self._parse(trap), joined(done, ways.failed)).all)
        return Ways(_back(done), _back(ways.failed))

    # Commands that leave a script, a loop or a function.

    def _exit(self, _: Program, shells: Shells) -> Ways:
        self.own.exits = joined(self.own.exits, shells)
        return Ways((), ())

    def _break(self, program: Program, shells: Shells) -> Ways:
        """Leave a round of a loop: nothing after a break or a continue in the body runs."""
        if not self.rounds:
            return Ways(shells, shells)
        depth = count_of(program.args[0].text) if program.args else 1
        left = self.rounds[-max(min(depth, len(self.rounds)), 1)]
        if program.name == "break":
            left.broken = joined(left.broken, shells)
        else:
            left.continued = joined(left.continued, shells)
        return Ways((), ())

    def _return(self, _: Program, shells: Shells) -> Ways:
        if not self.returned:
            return Ways(shells, shells)
        self.returned[-1] = joined(self.returned[-1], shells)
        return Ways((), ())

    def _trap(self, program: Program, shells: Shells) -> Ways:
        words = [word for word in program.args if word.text != "--"]
        if len(words) > 1 and shells:
            self.own.traps += map(plain, expansions(words[0], shells[0])[:1])
        return Ways(shells, ())

    # Commands that hold others.

    def _group(self, command: Compound, shells: Shells, fed: Fed) -> Ways:
        return self._script(command.parts[0][1], shells, fed)

    def _subshell(self, command: Compound, shells: Shells, fed: Fed) -> Ways:
        shells = _with_notes_of(self._apart(command.parts[0][1], shells, fed), shells)
        return Ways(shells, shells)

    def _test(self, _command: Compound, shells: Shells, _fed: Fed) -> Ways:
        return Ways(shells, shells)

    def _branch(self, command: Compound, shells: Shells, fed: Fed) -> Ways:
        """Run an if, each condition of which runs where the one before it failed."""
        untaken, tested = shells, Ways(shells, ())
        done: list[Shells] = []
        failed: list[Shells] = []
        for keyword, script in command.parts:
            if keyword in ("if", "elif"):
                tested = self._script(script, untaken, fed)
                untaken = tested.failed
                continue
            ways = self._script(script, tested.done if keyword == "then" else untaken, fed)
            untaken = () if keyword == "else" else untaken
            done.append(ways.done)
            failed.append(ways.failed)
        if len(command.parts) == 1:  # zsh's `if [[ a ]] { b }`: all of it was read as the test
            done.append(tested.done)
        return Ways(joined(*done, untaken), joined(*failed))

    def _clauses(self, command: Compound, shells: Shells, fed: Fed) -> Ways:
        """Run a case: any one clause runs, and with ;& the one after it too."""
        after: list[Shells] = []
        clause: Shells = ()
        for keyword, script in command.parts:
            entered = joined(shells, clause) if keyword == ";&" else shells
            clause = self._script(script, entered, fed).all
            after.append(clause)
        left = joined(*after, shells)
        return Ways(left, left)

    def _loop(self, command: Compound, shells: Shells, fed: Fed) -> Ways:
        """Run a loop: once for each word of a `for`, or until a round brings no new state."""
        name = command.words[0].text if command.kind == "for" and len(command.words) > 1 else ""
        done: list[Shells] = []
        unsure: list[Shell] = []
        for shell in shells:
            values = _loop_values(command, shell) if name else None
            if values is None:
                unsure.append(shell.assign(name, unknown(name)) if name else shell)
            else:
                done += self._each(command, name, values, shell, fed)
        if unsure:
            done.append(self._rounds(command, tuple(unsure), fed))
        after = joined(*done, *(() if _goes_round(command) else (shells,)))
        return Ways(after, after)

    def _each(
        self, command: Compound, name: str, values: Sequence[str], shell: Shell, fed: Fed
    ) -> list[Shells]:
        """Go one round for each value; return where the last ends and where any is left early."""
        shells: Shells = (shell,)
        broken: list[Shells] = []
        is_used = name in self.changes.names
        for turn, value in enumerate(values):
            if is_used:
                shells = joined(tuple(each.assign(name, value) for each in shells))
            before = shells
            self.rounds.append(_Round())
            ways = self._script(command.parts[-1][1], before, fed)
            left = self.rounds.pop()
            broken.append(left.broken)
            shells = joined(ways.all, left.continued)
            shells = _after_more(shells, before) if turn else shells
            if shells == before and not is_used:
                break  # so would every round after it
        return [shells, *broken]

    def _rounds(self, command: Compound, shells: Shells, fed: Fed) -> Shells:
        """Go round any number of times; return the states in which the loop may stop."""
        stopped: Shells = ()
        turn = 0
        while True:
            self.rounds.append(_Round())
            tested = Ways(shells, shells)
            for _, test in command.parts[:-1]:
                tested = self._script(test, shells, fed)
            if command.kind == "until":
                tested = Ways(tested.failed, tested.done)
            body = self._script(command.parts[-1][1], tested.done, fed)
            left = self.rounds.pop()
            stopped = joined(stopped, tested.failed, left.broken)
            after = joined(shells, body.all, left.continued)
            after = _after_more(after, shells) if turn else after
            # what still changes in the third round, as in `V=$V/x`, may do so for ever
            after = _limited(after, STATES_MAX if turn < 2 else 1)
            if after == shells:
                break
            shells = after
            turn += 1
        return joined(body.all, left.continued, stopped)

    def _define(self, command: Compound, shells: Shells, fed: Fed) -> Ways:
        body = command.parts[0][1]
        if not command.words:  # zsh runs a function with no name at once
            return self._script(body, shells, fed)
        for word in command.words:
            name = plain(word.text)
            self.own.hidden.append((name, self.functions.get(name)))
            is_certain = self.chances == 1  # this definition is a compound command itself
            self.functions[name] = _Function(body, is_certain, self.process)
            self.uncalled[name] = (body, shells)
        return Ways(shells, ())


def _all_limited(ways: Ways) -> Ways:
    return Ways(_limited(ways.done), _limited(ways.failed))


def _limited(shells: Shells, most: int = STATES_MAX) -> Shells:
    """Return the states; with more than `most`, those in one folder become one."""
    if len(shells) < 2:
        return shells
    if len({shell.folder for shell in shells}) > FOLDERS_MAX:
        raise Untranslatable(
            "this command's cds into folders that may not exist leave more than "
            f"{FOLDERS_MAX} folders it could be in, which the bridge does not follow"
        )
    if len(shells) <= most:
        return shells
    merged: dict[str, Shell] = {}
    for shell in shells:
        one = merged.setdefault(shell.folder, shell)
        merged[shell.folder] = one._replace(
            variables=tuple(pair for pair in one.variables if pair in shell.variables),
            folders=tuple(pair for pair in one.folders if pair in shell.folders),
        )
    return tuple(merged.values())


def _after_more(shells: Shells, before: Shells) -> Shells:
    """Return the states after a second or later round of a loop.

    `while a; do cd b; done` goes on into b/b only when that is there: just the first round
    may end in a folder that nothing shows to be there.
    """
    known = {shell.folder for shell in before}
    return tuple(
        shell for shell in shells if shell.folder in known or shell.has_folder(shell.folder)
    )


def _with_notes_of(ended: Shells, shells: Shells) -> Shells:
    """Note in this shell the folders that another one, which has ended, made or removed."""
    noted = dict.fromkeys(note for shell in ended for note in shell.folders)
    for folder, there in noted:
        if there and not all((folder, there) in shell.folders for shell in ended):
            continue  # it may not have made that one
        shells = tuple(
            shell if (folder, there) in shell.folders else shell.note(folder, there=there)
            for shell in shells
        )
    return shells


def _back(shells: Shells) -> Shells:
    """Return the states once a function is over, with the arguments its caller had."""
    return joined(tuple(shell._replace(given=shell.given[1:]) for shell in shells))


def _may_time_a_copy(pipeline: Pipeline) -> bool:
    """Tell whether a shell times a copy: zsh for `time V=x`, bash for `! time cd x`."""
    words = pipeline.commands[0].words if pipeline.commands else ()
    assigns = bool(words) and all(ASSIGNMENT.match(word.text) for word in words)
    return assigns or len(pipeline.prefixes) > 1


def _with_input_of(command: Command, fed: Fed) -> Fed:
    """Return what feeds the commands inside another: its own heredoc or file, if it has one."""
    given = tuple(redirect for redirect in command.redirects if not redirect.writes)
    return (Simple((Word("cat"),), given),) if given else fed


def _may_not_open(redirects: Sequence[Redirect], shell: Shell) -> bool:
    """Tell whether a file may not open: then the command before the redirect does not run."""
    return any(not _opens(redirect, shell) for redirect in redirects)


def _opens(redirect: Redirect, shell: Shell) -> bool:
    """Tell whether the file of a redirect is sure to open, if it has one."""
    if redirect.heredoc or redirect.operator == "<<<" or redirect.operator.endswith("&"):
        return True
    names = expansions(redirect.target, shell)
    if len(names) != 1 or not is_known(names[0]):  # bash opens no more than one
        return False
    path = os.path.join(shell.folder, plain(names[0]))
    if shell.has_folder(path) or not shell.has_folder(os.path.dirname(path)):
        return False
    return redirect.writes or os.path.isfile(path)


def _goes_round(command: Compound) -> bool:
    """Tell whether a loop is sure to go round: zsh leaves out one over an unmatched wildcard."""
    return not any(is_glob(word.text) for word in command.words[1:])


def _loop_values(command: Compound, shell: Shell) -> list[str] | None:
    """Return the values a `for` gives its variable, or None where not all of them are shown."""
    values = [text for word in command.words[1:] for text in expansions(word, shell)]
    return values if len(values) <= ROUNDS_MAX and all(map(is_known, values)) else None


_FLOW: dict[str, Callable[[_Walk, Program, Shells], Ways]] = {
    ":": lambda _walk, _program, shells: Ways(shells, ()),
    "break": _Walk._break,
    "continue": _Walk._break,
    "exit": _Walk._exit,
    "false": lambda _walk, _program, shells: Ways((), shells),
    "return": _Walk._return,
    "trap": _Walk._trap,
    "true": lambda _walk, _program, shells: Ways(shells, ()),
}
_KNOWN = {*_FLOW, *ON_DISK, *BUILTINS, *HANDING}
_COMPOUND: dict[str, Callable[[_Walk, Compound, Shells, Fed], Ways]] = {
    "(": _Walk._subshell,
    "((": _Walk._test,
    "[[": _Walk._test,
    "case": _Walk._clauses,
    "for": _Walk._loop,
    "function": _Walk._define,
    "if": _Walk._branch,
    "repeat": _Walk._loop,
    "select": _Walk._loop,
    "until": _Walk._loop,
    "while": _Walk._loop,
    "{": _Walk._group,
}
