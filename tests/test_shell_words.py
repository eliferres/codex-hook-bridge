"""The words of a command, written out the way the shell does it."""

from __future__ import annotations

import unittest

from shell_case import ShellCase


class TestQuotes(ShellCase):
    def test_quotes_and_backslashes_only_hold_a_name_together(self) -> None:
        self.check(
            {
                "echo x > 'a b'": ["a b"],
                'echo x > "a b"': ["a b"],
                "echo x > a\\ b": ["a b"],
                "echo x > o'u'\"t\"": ["out"],
                "echo x > ' f'": [" f"],
                "echo x > '~/f'": ["~/f"],
                "echo x > f\\\ng": ["fg"],
                "echo x > f\\": ["f"],
                'echo x > "a\\$b"': ["a$b"],
                'echo x > "a\\b"': ["a\\b"],
            }
        )

    def test_escapes_in_an_ansi_c_string_are_read(self) -> None:
        self.check(
            {
                "echo x > $'a\\x62\\143\\u0064'": ["abcd"],
                "echo x > $'it\\'s'": ["it's"],
                "echo x > $'a\\tb\\qc'": ["a\tb\\qc"],
                "echo x > $'a\\cAb'": ["a\u0001b"],
                "echo x > $'a\\0b'": ["a"],
                'echo x > $"f"': ["f"],
                "echo x > $'open": ["$'open"],
            }
        )


class TestWildcards(ShellCase):
    def test_a_wildcard_stands_for_the_files_it_matches(self) -> None:
        self.check(
            {
                "touch *.txt": ["a.txt", "b.txt"],
                "touch d?/*.txt": ["d1/one.txt", "d2/one.txt"],
                "touch [ab].txt": ["a.txt", "b.txt"],
                "touch [!b].txt": ["a.txt"],
                "touch [^b].txt": ["a.txt"],
                "touch .h*": [".hidden"],
                "touch d1/*/two.txt": ["d1/deep/two.txt"],
                "touch d*/": [],
            }
        )

    def test_one_that_matches_nothing_or_is_quoted_is_a_name(self) -> None:
        self.check(
            {
                "touch *.none": ["*.none"],
                "touch '*.txt'": ["*.txt"],
                "touch \\*.txt": ["*.txt"],
                "touch [z-a]": ["[z-a]"],
                "touch [a": ["[a"],
                "touch none/*.txt": ["none/*.txt"],
                "touch a.txt/*": ["a.txt/*"],
                "cd d1; sort -o **/*.txt ../a.txt": ["d1/deep/two.txt"],
                "sort -o **/*.txt a.txt": ["a.txt", "d1/one.txt"],
                "cd d1; cp ../a.txt **/*.txt": ["d1/one.txt", "d1/deep/two.txt"],
            }
        )

    def test_zsh_looks_for_two_stars_in_every_folder_below(self) -> None:
        self.check(
            {
                "touch **/*.txt": [
                    "a.txt",
                    "b.txt",
                    "d1/deep/two.txt",
                    "d1/one.txt",
                    "d2/one.txt",
                    "link/two.txt",
                ],
                "touch d1/**/two.txt": ["d1/deep/two.txt"],
            }
        )

    def test_sh_takes_a_wildcard_after_a_redirect_as_a_character(self) -> None:
        self.check(
            {
                "echo x > a*.txt": ["a.txt", "a*.txt"],
            }
        )


class TestBraceLists(ShellCase):
    def test_a_brace_list_is_several_words(self) -> None:
        self.check(
            {
                "touch {a,b}c": ["ac", "bc"],
                "touch {a,{b,c}}": ["a", "b", "c"],
                "touch x{1..3}": ["x1", "x2", "x3"],
                "touch {03..1..2}": ["03", "01"],
                "touch {a..c}": ["a", "b", "c"],
                "touch {c..a..2}": ["c", "a"],
                "touch {a,}": ["a"],
                "touch p}{b,c}": ["p}b", "p}c"],
                "touch {x{a,b}": ["{xa", "{xb"],
                "touch x{-1..1}": ["x-1", "x0", "x1"],
            }
        )

    def test_other_braces_are_only_characters(self) -> None:
        self.check(
            {
                "touch {}": ["{}"],
                "touch {a}": ["{a}"],
                "touch {a,b": ["{a,b"],
                "touch '{a,b}'": ["{a,b}"],
                "touch {1...3}": ["{1...3}"],
                "touch a{,b": ["a{,b"],
            }
        )


class TestValues(ShellCase):
    def test_a_variable_the_command_sets_is_filled_in(self) -> None:
        self.check(
            {
                "V=f; echo x > $V": ["f"],
                'V=f; echo x > "$V"': ["f"],
                "V=f; echo x > ${V}g": ["fg"],
                "V=a V=f; echo x > $V": ["f"],
                "export V=f; echo x > $V": ["f"],
                "declare -x V=f; echo x > $V": ["f"],
                "V=~/f; echo x > $V": ["home/f"],
                "V=a; V+=b; echo x > $V": ["ab"],
                "V+=b; echo x > $V": ["b"],
                "V=d1/one.txt; W=$V; echo x > $W": ["d1/one.txt"],
            }
        )

    def test_bash_cuts_a_value_at_its_blanks_and_zsh_does_not(self) -> None:
        self.check(
            {
                "V='a b'; touch $V": ["a", "b", "a b"],
                "V='*.txt'; touch $V": ["a.txt", "b.txt", "*.txt"],
                "V='a b'; touch \"$V\"": ["a b"],
                "V=; touch $V f": ["f"],
                'V=; touch "$V" f': ["f"],
            }
        )

    def test_an_array_is_all_its_words(self) -> None:
        self.check(
            {
                'A=(a b); touch "${A[@]}"': ["a", "b"],
                'A=(a); A+=(b c); touch "${A[@]}"': ["a", "b", "c"],
                "A=(\n a\n # no\n b\n); touch ${A[*]}": ["a", "b"],
            }
        )

    def test_a_default_stands_in_for_what_is_not_set(self) -> None:
        self.check(
            {
                "echo x > ${V:-f}": ["f"],
                "echo x > ${V-f}": ["f"],
                "V=; echo x > ${V:-f}": ["f"],
                "V=; echo x > ${V-f}": [],
                "V=g; echo x > ${V:-f}": ["g"],
                "echo x > ${V:=f}": ["f"],
                'W=f; echo x > "${V:-$W}"': ["f"],
                "echo x > ${V:-~/f}": ["home/f"],
                "echo x > ${V:-'a b'}": ["a", "b", "a b"],
                "V=g; unset V; echo x > ${V-f}": ["f"],
                "echo x > ${V:-$(echo f)}": ["f"],
            }
        )

    def test_the_output_of_an_echo_or_a_pwd_is_filled_in(self) -> None:
        self.check(
            {
                "echo x > $(echo f)": ["f"],
                "echo x > `echo f`": ["f"],
                'echo x > "$(printf %s.txt f)"': ["f.txt"],
                "echo x > $(pwd)/f": ["f"],
                "echo x > $(echo f; echo g)": ["$(...)"],
                "echo x > $(echo f | tr f g)": ["$(...)"],
                "echo x > $(cat <<< f)": ["f"],
                "echo x > `echo \\`echo f\\``": ["f"],
                'echo x > "`echo \\"a b\\"`"': ["a b"],
                "echo x > f$()g": ["fg"],
            }
        )

    def test_the_folders_of_the_shell_are_known(self) -> None:
        self.check(
            {
                "echo x > $PWD/f": ["f"],
                "echo x > $HOME/f": ["home/f"],
                "echo x > ~/f": ["home/f"],
                "echo x > ~+/f": ["f"],
                "cd d1; echo x > $OLDPWD/f": ["f"],
                "cd d1; echo x > ~-/f": ["f"],
                "echo x > ~nobody-here/f": ["~nobody-here/f"],
            }
        )

    def test_arguments_are_filled_in(self) -> None:
        self.check(
            {
                "set -- f g; echo x > $1": ["f"],
                'set -- f g; touch "$@"': ["f", "g"],
                "set -- f g; touch $*": ["f", "g"],
                "set -- f g h; shift 2; echo x > $1": ["h"],
                "set -- f g; shift; echo x > ${1}": ["g"],
                "set -- f; echo x > $2": [],
                "set -e; echo x > f": ["f"],
                "shift; echo x > f": ["f"],
                "set f; echo x > f": ["f"],
            }
        )

    def test_what_only_the_run_can_tell_stays_as_it_is_written(self) -> None:
        self.check(
            {
                "echo x > $NAME": ["$NAME"],
                "echo x > ${NAME%/*}/f": ["${NAME%/*}/f"],
                "echo x > $(date)": ["$(...)"],
                "echo x > $((1 + 1))": ["$(...)"],
                "echo x > f$#": ["f$#"],
                "echo x > $": ["$"],
                "read V < a.txt; echo x > $V": ["$V"],
                "A[0]=x; echo x > $A": ["$A"],
                "echo x > $(echo $NAME)": ["$(...)"],
                'echo x > "${NAME': ['"${NAME'],
                "echo x > ${NAME/a/$(echo x > g)}": ["g", "${NAME/a/$(echo x > g)}"],
                "echo x > `open": ["`open"],
                "echo x > $(echo x > g; echo f)": ["g", "$(...)"],
            }
        )


if __name__ == "__main__":
    unittest.main()
