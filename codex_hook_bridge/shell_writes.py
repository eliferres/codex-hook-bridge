"""The files a program that is not a shell writes, read from its arguments.

Each writer yields the names as the command gives them, marked as `shell_words` does. A
name that is only known when the command runs is yielded too, as far as it is known.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import NamedTuple

from .shell_state import Shell
from .shell_words import is_known, plain, quote


class Target(NamedTuple):
    """A file a program writes, or a folder it may fill with files of other names."""

    name: str
    source: str = ""  # for a copy, the file its text comes from
    tool: str = "Write"
    fills: bool = False


class _Syntax(NamedTuple):
    """Which options of a program take a value, so that the value is not read as a file."""

    letters: str = ""  # the value is the rest of the word, or else the next word
    names: tuple[str, ...] = ()  # the value follows a =, or is the next word
    attached: str = ""  # letters whose value can only be the rest of the word


_COPY = _Syntax("t", ("--suffix", "--target-directory"))
_SED = _Syntax("ef", ("--expression", "--file"), attached="i")
_RSYNC_VALUES = [
    "address", "backup-dir", "block-size", "bwlimit", "checksum-choice", "chmod", "chown",
    "compare-dest", "compress-choice", "compress-level", "contimeout", "copy-as", "copy-dest",
    "debug", "exclude", "exclude-from", "files-from", "filter", "groupmap", "iconv", "include",
    "include-from", "info", "link-dest", "log-file", "log-file-format", "max-alloc", "max-delete",
    "max-size", "min-size", "modify-window", "only-write-batch", "out-format", "partial-dir",
    "password-file", "port", "read-batch", "remote-option", "rsh", "rsync-path", "skip-compress",
    "sockopts", "stop-after", "stop-at", "suffix", "temp-dir", "timeout", "usermap", "write-batch",
]  # fmt: skip
_SYNTAX = {
    "cp": _COPY,
    "curl": _Syntax(
        "AbcCdDeEFHKmoPQrtTuUwxXyYz",
        ("--cookie-jar", "--dump-header", "--output", "--output-dir"),
    ),
    "git restore": _Syntax("sU", ("--source",)),
    "gsed": _SED,
    "install": _Syntax("BMfghlmot", ("--group", "--mode", "--owner", *_COPY.names)),
    "ln": _COPY,
    "mv": _COPY,
    "patch": _Syntax("BDFVYdgioprxz", ("--directory", "--input", "--output", "--reject-file")),
    "perl": _Syntax("eEI", attached="CDFMVimx"),
    "rsync": _Syntax("BMTef", tuple(f"--{name}" for name in _RSYNC_VALUES)),
    "ruby": _Syntax("CEIer", attached="FKTWix"),
    "sed": _SED,
    "shred": _Syntax("ns", ("--iterations", "--size")),
    "sort": _Syntax("STkot", ("--field-separator", "--key", "--output")),
    "tar": _Syntax("CTXbfg", ("--directory", "--file")),
    "touch": _Syntax("Adrt", ("--date", "--reference", "--time")),
    "truncate": _Syntax("rs", ("--reference", "--size")),
    "unzip": _Syntax("Pd"),
    "wget": _Syntax(
        "ABDIOPQRTUXaeilnotw",
        ("--append-output", "--directory-prefix", "--output-document", "--output-file"),
    ),
}
_SCRIPTS = {"perl": ("-e", "-E"), "ruby": ("-e",)}  # the options that hold a script to run
_SED_SCRIPTS = ("-e", "-f", "--expression", "--file")
_GIT_VALUES = ("-C", "-c", "--config-env", "--git-dir", "--namespace", "--work-tree")
_SUFFIX = re.compile(r"(?:[.~_][\w.~-]*)?")
_ELSEWHERE = re.compile(r"[^/]*:")  # rsync's name for a folder on another machine
_PAGE = re.compile(r"(?:\w+://[^/?#\s]*|[^/?#\s]+(?<!:))(?:/[^/?#]*)*/([^/?#]+)(\?[^#]*)?")


class _Options(NamedTuple):
    """A program's arguments apart: each option with its value, or "", and the operands."""

    given: list[tuple[str, str]]
    operands: list[str]

    def has(self, *names: str) -> bool:
        return any(name in names for name, _ in self.given)

    def values(self, *names: str) -> list[str]:
        """Return the values of some options, without a - for the standard output."""
        return [value for name, value in self.given if name in names and value not in ("", "-")]


def _options(name: str, args: Iterable[str]) -> _Options:
    """Read arguments however they are spelled: `-o F`, `-oF`, `-sSo F`, `--output=F`."""
    syntax = _SYNTAX.get(name, _Syntax())
    options = _Options([], [])
    waiting = iter(args)
    for arg in waiting:
        if arg == "--":
            options.operands.extend(waiting)
        elif arg.startswith("--"):
            option, equals, value = arg.partition("=")
            takes_next = option in syntax.names and not equals
            options.given.append((option, next(waiting, "") if takes_next else value))
        elif arg.startswith("-") and len(arg) > 1:
            options.given.extend(_cluster(arg, syntax, waiting))
        else:
            options.operands.append(arg)
    return options


def _cluster(arg: str, syntax: _Syntax, waiting: Iterator[str]) -> Iterator[tuple[str, str]]:
    """Yield the one-letter options in a word, the last of them with the value it takes."""
    for end, letter in enumerate(arg[1:], 2):
        if letter in syntax.letters:
            yield f"-{letter}", arg[end:] or next(waiting, "")
            return
        if letter in syntax.attached:
            yield f"-{letter}", arg[end:]
            return
        yield f"-{letter}", ""


def _operands(name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    yield from map(Target, _options(name, args).operands)


def _sorted(name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    yield from map(Target, _options(name, args).values("-o", "--output"))


def _patched(name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    """Yield the file patch is given, or the one it writes instead; a second one is the patch."""
    options = _options(name, args)
    folder = "".join(options.values("-d", "--directory")[-1:])
    for file in options.values("-o", "--output") or options.operands[:1]:
        yield Target(os.path.join(folder, file))


def _disk_dump(_name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    yield from (Target(arg[3:]) for arg in args if arg.startswith("of="))


def _in_place(name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    """Yield the files sed, perl and ruby change with -i, and the copy -i.bak leaves of each."""
    options = _options(name, args)
    if not options.has("-i", "--in-place"):
        return
    suffix = "".join(options.values("-i", "--in-place")[-1:])
    names = options.operands
    if name == "sed" and not suffix and names and _SUFFIX.fullmatch(names[0]):
        suffix, *names = names  # macOS takes the suffix as a word of its own, '' for none
    has_script = options.has(*_SCRIPTS.get(name, _SED_SCRIPTS))
    for file in names if has_script else names[1:]:
        yield Target(file)
        if suffix:
            yield Target(file + suffix, source=file)


def _copied(name: str, args: Sequence[str], shell: Shell) -> Iterator[Target]:
    """Yield where cp and the like put each file. In a folder, each keeps its own name."""
    options = _options(name, args)
    folder = "".join(options.values("-t", "--target-directory")[-1:])
    if folder:
        yield from _inside(folder, options.operands, name)
    elif len(options.operands) > 1:
        *sources, last = options.operands
        last = last or "."
        is_folder = shell.has_folder(os.path.normpath(os.path.join(shell.folder, plain(last))))
        if not is_folder:
            yield Target(last, sources[0], fills=True)
        if is_folder or last.endswith("/") or not is_known(last):
            yield from _inside(last, sources, name)


def _inside(folder: str, sources: Sequence[str], name: str) -> Iterator[Target]:
    """Yield where files land in a folder. `src/` may stand for what the folder src holds."""
    for source in sources:
        if source.endswith("/") or name == "ditto":
            yield Target(folder, source, fills=True)
        yield Target(os.path.join(folder, os.path.basename(source.rstrip("/"))), source, fills=True)


def _installed(name: str, args: Sequence[str], shell: Shell) -> Iterator[Target]:
    """Yield where install puts each file; with -d it only makes folders."""
    if not _options(name, args).has("-d", "--directory"):
        yield from _copied(name, args, shell)


def _linked(name: str, args: Sequence[str], shell: Shell) -> Iterator[Target]:
    """Yield the links ln makes: for one name alone, a link of that name in this folder."""
    alone = len(_options(name, args).operands) == 1
    yield from _copied(name, ["-t.", *args] if alone else args, shell)


def _synced(name: str, args: Sequence[str], shell: Shell) -> Iterator[Target]:
    """Yield where rsync puts files, unless that is on another machine."""
    if not _ELSEWHERE.match(plain("".join(_options(name, args).operands[-1:]))):
        yield from _copied(name, args, shell)


def _fetched(name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    """Yield the files that curl and wget name, and a page saved under its own name."""
    options = _options(name, args)
    if name == "curl":
        folder = "".join(options.values("--output-dir")[-1:])
        files = options.values("-o", "--output")
        yield from (Target(os.path.join(folder, file)) for file in files)
        yield from map(Target, options.values("-D", "--dump-header", "-c", "--cookie-jar"))
        own_name = options.has("-O", "--remote-name", "--remote-name-all")
    else:
        folder = "".join(options.values("-P", "--directory-prefix")[-1:])
        yield from map(Target, options.values("-O", "--output-document"))
        yield from map(Target, options.values("-o", "--output-file", "-a", "--append-output"))
        own_name = not options.has("-O", "--output-document")
    for address in options.operands if own_name else ():
        file = _page_name(name, plain(address))
        if file:
            yield Target(os.path.join(folder, quote(file)))


def _page_name(name: str, address: str) -> str:
    """Return the name a page is saved under: the end of its address, for wget with its query."""
    match = _PAGE.match(address)
    if match is None:
        return "index.html" if name == "wget" and "://" in address else ""
    return match.group(1) + (match.group(2) or "" if name == "wget" else "")


def _unpacked(name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    """Yield the folder an archive's files land in, or the archive tar makes.

    The folder comes with and without a slash, so that a guard written either way matches.
    """
    if name == "tar" and args and args[0][:1] != "-":
        args = _dashed(args)
    options = _options(name, args)
    if name == "tar" and not options.has("-x", "--extract", "--get"):
        if options.has("-c", "-r", "-u", "--create", "--append", "--update"):
            yield from map(Target, options.values("-f", "--file"))
        return
    for folder in options.values("-C", "--directory", "-d"):
        yield Target(folder.rstrip("/") or "/", fills=True)
        yield Target(folder.rstrip("/") + "/", fills=True)


def _dashed(args: Sequence[str]) -> list[str]:
    """Spell tar's oldest form, `xfC a.tar out`, as `-x -fa.tar -Cout`."""
    waiting = iter(args[1:])
    takes_value = _SYNTAX["tar"].letters
    spelled = [f"-{each}{next(waiting, '') if each in takes_value else ''}" for each in args[0]]
    return [*spelled, *waiting]


def _restored(_name: str, args: Sequence[str], _: Shell) -> Iterator[Target]:
    """Yield the files `git restore` and `git checkout --` put back.

    A restore is both a Write and an Edit, so that a guard on either tool sees it.
    """
    folder, (subcommand, *rest) = _git_command(args)
    if subcommand == "checkout" and "--" in rest:
        for file in rest[rest.index("--") + 1 :]:
            yield Target(os.path.join(folder, file), fills=True)
    elif subcommand == "restore":
        options = _options("git restore", rest)
        if options.has("-S", "--staged") and not options.has("-W", "--worktree"):
            return  # it only changes what the next commit will hold
        for path in (os.path.join(folder, file) for file in options.operands):
            yield Target(path, fills=True)
            yield Target(path, tool="Edit", fills=True)


def _git_command(args: Sequence[str]) -> tuple[str, list[str]]:
    """Return the folder git is told to start in, and its subcommand with all after it."""
    folder, place = "", 0
    while place < len(args) and args[place].startswith("-"):
        if args[place] == "-C":
            folder = os.path.join(folder, *args[place + 1 : place + 2])
        place += 2 if args[place] in _GIT_VALUES else 1
    return folder, [*args[place:]] or [""]


WRITERS: dict[str, Callable[[str, Sequence[str], Shell], Iterator[Target]]] = {
    "cp": _copied,
    "curl": _fetched,
    "dd": _disk_dump,
    "ditto": _copied,
    "git": _restored,
    "gsed": _in_place,
    "install": _installed,
    "ln": _linked,
    "mv": _copied,
    "patch": _patched,
    "perl": _in_place,
    "rsync": _synced,
    "ruby": _in_place,
    "sed": _in_place,
    "shred": _operands,
    "sort": _sorted,
    "sponge": _operands,
    "tar": _unpacked,
    "tee": _operands,
    "touch": _operands,
    "truncate": _operands,
    "unzip": _unpacked,
    "wget": _fetched,
}
