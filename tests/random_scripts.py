"""Random shell scripts that move between folders and write files, and a tree to run them in.

The bridge reads a script; a shell runs it. These scripts let a test ask whether the two
agree: run one in a throwaway tree, and every file it changed has to be one the bridge
reports. A script names files of that tree only, and the tree lies deep enough in its own
folder that no `cd ..` here climbs out of it. Nothing is deleted but a few fixed names.
"""

from __future__ import annotations

import glob
import os
import random
import select
import shlex
import shutil
import signal
import subprocess
import tarfile
from contextlib import suppress
from typing import NamedTuple

LONGEST = 60  # seconds for one script; the slowest takes a fifth of one, on an idle machine
_DEPTH = "a/b/c/d/e/f/g/h/i/j/k/l"
_FILES = ("a.txt", "b.txt", "d1/one.txt", "d1/two.txt", "d2/one.txt", "d2/deep/n.txt", "linked.txt")
# Each wildcard above and in a loop, by the text to look for in a script.
_WILDCARDS = {
    **{each: each for each in ("*.txt", "[ab].txt", "a*", "d*/new", "d*1", "d1*/", "n*", "*/")},
    "d* ": "d*",
    "**/": "*.txt",
    "$V*": "*",
}
# Stands in for Codex's own command: it writes the files a patch adds, and nothing else.
_APPLY_PATCH = """#!/bin/sh
if [ $# -gt 0 ]; then printf '%s\\n' "$1"; else cat; fi |
sed -n 's/^[*][*][*] Add File: //p' | while read -r file; do echo patched > "$file"; done
"""

_FOLDERS = [
    "d1", "d2", "d2/deep", "..", "../d1", "link", "nowhere", "$V", '"$V"', "./d1", '"$PWD/d1"',
    "d2/../d1", "d*1", "'d'1", "~/../d1", "$OLDPWD", "-", "", "-P link", "link/..", "$(pwd)/d1",
    "made/here", "d1*/", "`echo d2`", "$W", "-- d1", "d1/..", '""', "d1 d2", "${N:-d2}",
]  # fmt: skip
_TARGETS = [
    "out", "out", "a.txt", "one.txt", "d1/one.txt", "../out", "../../out", "d2/new", "link/n.txt",
    "link/../x", "file-link", "$V", '"$V"', "$V/n.txt", '"$PWD"/p', "$PWD/p", "*.txt", "{p,q}.txt",
    "p{1..3}", "./out", "~/h", "'with space'", "with\\ space", "$(echo out)", "$(pwd)/out",
    "`pwd`/out", '"${V}"', "d*/new", "$OLDPWD/o", "d1", "d1/", "made/here/f", "1.out", "$W", '"$W"',
    '"$V/"', "$V*", "${N:-out}", '"${V:-out}"',
    "${W-out}", "$V.txt", "${V}2",
    "$'o\\x75t'", "[ab].txt", "**/*.txt", "o\"u\"t", ".//d1//o",
    "$1", '"$2"', "d2/deep/../o",
]  # fmt: skip
_WRITES = [
    "echo x > {t}", "echo x >> {t}", "echo x >| {t}", "> {t}", "echo x &> {t}", "echo x 2>&1 >{t}",
    "echo x | tee {t}", "echo x | tee -a out {t}", "echo x 2> {t}", "exec 3> {t}; exec 3>&-",
    "cat <<E > {t}\nbody > no\nE\n", "cat <<'E O' > {t}\nbody > no\nE O\n",
    "cat > {t} <<-E\n\tb\n\tE\n",
    "cp ~/../a.txt {t}", "cp -f ~/../a.txt {t}", "cp ~/../a.txt ~/../b.txt {t}",
    "cp -R ~/../d1 {t}",
    "mv -f ~/../a.txt {t}", "mv ~/../b.txt ~/../a.txt {t}", "ln -s nothing a-link",
    "ln ~/../linked.txt {t}",
    "install ~/../a.txt {t}", "install -m 644 ~/../a.txt {t}", "rsync -a ~/../a.txt {t}",
    "ditto ~/../a.txt {t}", "touch {t}", "touch -t 202001010000 {t} out", "truncate -s 3 {t}",
    "dd if=/dev/null of={t}", "sed -i.old s/a/b/ {t}", "sed -i '' -e s/a/b/ {t}",
    "sed -n -i.o p {t}", "perl -pi -e s/a/b/ {t}", "perl -i.p -pe s/a/b/ {t}",
    "sort -o {t} ~/../a.txt",
    "curl -so {t} file://$HOME/../a.txt", "curl -sO file://$HOME/../d1/one.txt",
    "tar -xf ~/../x.tar -C {t}", "tar xfC ~/../x.tar {t}", "tar -cf {t} -C ~/.. a.txt",
    "echo ~/../a.txt | xargs -I% cp % {t}", "echo {t} | xargs touch",
    "echo x out | xargs -n1 touch",
    "echo \"'a b' c\" | xargs touch", "rsync -a ~/../a.txt {t} --exclude b", "env -C d1 touch {t}",
    "command cp ~/../a.txt {t}", "/bin/cp ~/../a.txt {t}", "env X=1 cp ~/../a.txt {t}",
    "nice -n 5 cp ~/../a.txt {t}", "c''p ~/../a.txt {t}", "{{cp,~/../a.txt,{t}}}",
    "find . -maxdepth 0 -exec touch {t} \\;", "C=touch; $C {t}", "C='cp -f'; $C ~/../a.txt {t}",
    "apply_patch <<'P'\n*** Begin Patch\n*** Add File: {n}\n+x\n*** End Patch\nP\n",
    "P='*** Begin Patch\n*** Add File: {n}\n+x\n*** End Patch'\necho \"$P\" | apply_patch",
    "apply_patch '*** Begin Patch\n*** Add File: {n}\n+x\n*** End Patch'",
]  # fmt: skip
_NAMES = ["out", "d1/one.txt", "../out", "d2/new", "link/k", "a b.txt", "1.txt"]  # in a patch
_VALUES = ["d1", "a.txt", "d2", "$PWD/d1", "..", "../out", "new", "'a.txt b.txt'"]
_ASSIGNS = [
    "V={v}", "V={v}", "export V={v}", "V='{v}'", 'V="{v}"', "V=", "unset V", "V=$V/{v}", "V=$W",
    "V=$(echo {v})", "local V={v}", "set -- {v} new", "shift", "W=$V",
    'A=({v} new); touch "${{A[@]}}"', "V=~/../d1", "cd() {{ :\n}}",
    "V+=/{v}", "V=${{V:-{v}}}", "V=${{N-$V/{v}}}", "a[1 << 2]={v}",
]  # fmt: skip
_CHANGES = [
    "mkdir -p made/here",
    "rm -r d2",
    "mv d1 moved",
    "mkdir nowhere",
    "rm -r nowhere",
    "rm a.txt",
]
_TESTS = ["true", "false", "[ -f a.txt ]", "[ -d d1 ]", "cd d1", "cd nowhere", "[[ a < b ]]"]


class Scripts:
    """One random script for each seed."""

    def __init__(self, seed: int) -> None:
        self._random = random.Random(seed)
        self._functions: list[str] = []
        self._loops = 0
        self._flat = [self._move, self._write, self._move, self._write, self._assign, self._change]
        self._nesting = [
            self._joined, self._joined, self._nested, self._branch, self._loop, self._handed,
            self._function, self._call,
        ]  # fmt: skip

    def script(self) -> str:
        """A few lines, the last of which is a write."""
        lines = [self._line(2) for _ in range(self._random.randint(1, 4))]
        return "\n".join(["V=d1 W=d2", *lines, self._write(0)])

    def _line(self, deep: int) -> str:
        choices = [*self._flat, *(self._nesting if deep else [])]
        return self._random.choice(choices)(deep - 1)

    def _move(self, _: int) -> str:
        if self._random.random() < 0.08:
            return "popd"
        verb = self._random.choice(
            [
                *["cd"] * 8,
                *["pushd"] * 3,
                *["command cd", "builtin cd", "V=x cd", "time cd", "env cd", "/usr/bin/cd"],
                "command eval cd",
            ]
        )
        ending = self._random.choice([""] * 6 + ["2>/dev/null", "> out", "# d1"])
        return f"{verb} {self._random.choice(_FOLDERS)} {ending}".rstrip()

    def _write(self, _: int) -> str:
        target, name = self._random.choice(_TARGETS), self._random.choice(_NAMES)
        return self._random.choice(_WRITES).format(t=target, n=name)

    def _assign(self, _: int) -> str:
        return self._random.choice(_ASSIGNS).format(v=self._random.choice(_VALUES))

    def _change(self, _: int) -> str:
        return self._random.choice(_CHANGES)

    def _joined(self, deep: int) -> str:
        operator = self._random.choice([" && ", " || ", "; ", " | ", " & wait; "])
        first, second = self._line(deep), self._line(deep)
        if first.endswith("\n"):  # a heredoc's end line stands alone
            return first + second
        return first + operator + second

    def _nested(self, deep: int) -> str:
        opened, closed = self._random.choice(
            [
                *[("{ ", "\n}"), ("( ", "\n)"), ("! ", ""), ("time ", ""), (': "$(', '\n)"')],
                *[("{ ", "\n} > $V"), ("( ", "\n) >> d1/o"), ("cat <<E\n$(", "\n)\nE\n")],
                *[("((", "\n); (true))"), (": $((", "\n); (true))")],
            ]
        )
        inner = self._line(deep)
        if "((" in opened and "<<" in inner:  # bash 3 loses a heredoc there
            return inner
        return opened + inner + closed

    def _branch(self, deep: int) -> str:
        yes, no = self._line(deep), self._line(deep)
        if self._random.random() < 0.3:
            if "\n" in yes + no or "#" in yes + no:
                return f"case $V in d1) {yes}\n;; *) {no}\n;; esac"
            return f"case $V in d1) {yes};; *) {no};; esac"
        test = self._random.choice(["", "", "! "]) + self._random.choice(_TESTS)
        return f"if {test}; then {yes}\nelse {no}\nfi"

    def _loop(self, deep: int) -> str:
        test = self._random.choice(_TESTS)
        self._loops += 1
        count = f"n{self._loops}"
        head = self._random.choice(
            [
                "for i in 1 2",
                "for V in d1 d2",
                "for V in d1 a.txt; do touch new-$V; done; for i in 1",
                "for V in d* n*",
                "for V in */",
                "for V in {1..3} a*",
                "for V in {1..40} d1",
                "for V in *.none",
                'for V in "$@"',
                "for V",
                f"{count}=0; while [ $(({count}+=1)) -lt 3 ] && {test}",
                f"{count}=0; until [ $(({count}+=1)) -gt 2 ] || {test}",
            ]
        )
        return f"{head}; do {self._line(deep)}\ndone"

    def _function(self, deep: int) -> str:
        body = self._line(deep)
        name = f"f{len(self._functions)}"
        self._functions.append(name)
        head = self._random.choice([f"{name}() {{", f"{name}() {{", f"function {name} {{"])
        return f"{head} {body}\n}}"

    def _call(self, _: int) -> str:
        calls = [f"{name}{args}" for name in self._functions for args in ("", " d1 out", " $V")]
        return self._random.choice([*calls, ":", "break", "continue", "return", "exit"])

    def _handed(self, deep: int) -> str:
        inner = self._line(deep)
        quoted = shlex.quote(inner)
        backquoted = inner.replace("\\", "\\\\").replace("`", "\\`")
        return self._random.choice(
            [
                f"eval {quoted}",
                f"bash -c {quoted}",
                f"bash -c {quoted} _ d2 out",
                f"bash <<'S'\n{inner}\nS\n",
                f"printf '%s\\n' {quoted} | bash",
                f"find . -maxdepth 0 -exec sh -c {quoted} \\;",
                f"env bash -c {quoted}",
                f"trap {quoted} EXIT",
                f"echo x | xargs -I% sh -c {quoted}",
                f": `{backquoted}\n`",
                f"cat <<'S' | sh\n{inner}\nS\n",
                f"sh <<< {quoted}",
                f"V={self._random.choice(_VALUES)} bash -c {quoted}",
                f"{{ echo {quoted}; }} | sh",
                f'bash -c "$(printf %s {quoted})"',
                f"source /dev/stdin <<'S'\n{inner}\nS\n",
                # bash 3 writes out a brace list before it looks at the <(...) around it
                f"bash <(cat <<'S'\n{inner}\nS\n)" if "{" not in inner else inner,
            ]
        )


def make_tree(base: str) -> str:
    """The tree, made afresh in an otherwise empty folder; returns where it is."""
    tree = os.path.join(os.path.realpath(base), _DEPTH)
    shutil.rmtree(os.path.join(base, "a"), ignore_errors=True)
    for folder in ("d1", "d2/deep", "home", "bin"):
        os.makedirs(os.path.join(tree, folder))
    for name in _FILES:
        with open(os.path.join(tree, name), "w", encoding="utf-8") as file:
            file.write(f"{name} as it was\n")
    os.symlink("d2/deep", os.path.join(tree, "link"))
    os.symlink("d1/two.txt", os.path.join(tree, "file-link"))
    with tarfile.open(os.path.join(tree, "x.tar"), "w") as archive:
        archive.add(os.path.join(tree, "b.txt"), "from-tar.txt")
    with open(os.path.join(tree, "bin", "apply_patch"), "w", encoding="utf-8") as file:
        file.write(_APPLY_PATCH)
    os.chmod(file.name, 0o755)
    return tree


def _state(base: str) -> dict[str, str]:
    """What every file under a folder holds; a link counts as a file that holds its target."""
    found = {}
    for folder, folders, files in os.walk(base):
        for name in [*files, *folders]:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                found[path] = "link to " + os.readlink(path)
            elif os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as file:
                    found[path] = file.read()
    return found


def _matched(script: str, base: str) -> set[str]:
    """Every file that a wildcard of the script matches, from whatever folder."""
    used = [pattern for sign, pattern in _WILDCARDS.items() if sign in script]
    folders = [folder for folder, _, _ in os.walk(base)] if used else []
    return {path for each in folders for name in used for path in glob.glob(f"{each}/{name}")}


class Outcome(NamedTuple):
    """What a script did when a shell ran it."""

    written: set[str]  # the files it left new or changed
    is_plain: bool  # its wildcards match the same files after it as before


def run_script(shell: list[str], script: str, base: str) -> Outcome:
    """Runs a script in a fresh tree.

    A write through a link that the script itself made is left out: `linked.txt` is the
    one file that a script links to.
    """
    tree = make_tree(base)
    real = os.path.realpath(base)
    before, matched = _state(real), _matched(script, real)
    _run([*shell, "-c", script], tree)
    written = {path for path, held in _state(real).items() if before.get(path) != held}
    written.discard(f"{tree}/linked.txt")
    return Outcome(written, is_plain=matched == _matched(script, real))


def _run(command: list[str], tree: str) -> None:
    """Runs a command to its end, and to that of every process it leaves in the background."""
    ended, held = os.pipe()  # each of those processes holds the second end
    process = subprocess.Popen(
        command,
        cwd=tree,
        env={
            "HOME": f"{tree}/home",
            "OLDPWD": tree,
            "PATH": f"{tree}/bin:/usr/bin:/bin",
            "PWD": tree,
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        pass_fds=[held],
        start_new_session=True,
    )
    os.close(held)
    all_ended, _, _ = select.select([ended], [], [], LONGEST)
    if not all_ended:
        with suppress(OSError):  # they may have ended just now
            os.killpg(process.pid, signal.SIGKILL)
        select.select([ended], [], [], 5)
    process.wait()
    os.close(ended)
