"""Which parts of a command are commands, in the grammar of bash and of zsh."""

from __future__ import annotations

import unittest

from shell_case import ShellCase


class TestHeredocs(ShellCase):
    def test_a_body_holds_no_commands(self) -> None:
        self.check(
            {
                "cat <<'END-1' > f\necho x > no\nEND-1\n": ["f"],
                "cat <<\\E > f\necho x > no\nE\n": ["f"],
                "cat <<E > f\necho x > no\n E\nE\necho x > g": ["f", "g"],
                "cat <<-E > f\n\techo x > no\n\tE\necho x > g": ["f", "g"],
                "cat <<A > f; cat <<B > g\nx > no\nA\nx > no\nB\necho x > h": ["f", "g", "h"],
                "cat <<E > f\necho x > no": ["f"],
                "cat <<'' > f\necho x > no\n\necho x > g": ["f", "g"],
            }
        )

    def test_the_shell_fills_in_a_body_whose_end_is_not_quoted(self) -> None:
        self.check(
            {
                "cat <<E\n$(echo x > f)\nE": ["f"],
                "cat <<'E'\n$(echo x > no)\nE": [],
                "cat <<E\n\\$(echo x > no) `echo x > f`\nE": ["f"],
            }
        )

    def test_one_may_stand_inside_a_substitution(self) -> None:
        self.check(
            {
                'echo "$(cat <<E\nx > no\nE\n)" > f': ["f"],
                "echo $(cat <<E\nx > no\nE) > f": ["f"],
            }
        )

    def test_a_shift_opens_no_heredoc(self) -> None:
        self.check(
            {
                "echo $((1 << 2))\necho x > f": ["f"],
                "((a = 1 << 2))\necho x > f": ["f"],
                "a[1 << 2]=x\necho x > f": ["f"],
                "a[$(echo 1 > f)<<2]=x\necho x > g": ["f", "g"],
            }
        )


class TestWhatWritesNothing(ShellCase):
    def test_a_comparison_is_no_redirect(self) -> None:
        self.check(
            {
                "[[ a > b ]]": [],
                "[[ (a < b) || b > c ]]": [],
                "(( a > b ))": [],
                "echo $(( 1 > 0 ))": [],
                "echo a \\> b": [],
                "echo 'a > b'": [],
                "[[ a > b": [],
            }
        )

    def test_a_comment_holds_no_commands(self) -> None:
        self.check(
            {
                "true # echo x > no": [],
                "echo a#b > f": ["f"],
                "# it's\necho x > f": ["f"],
            }
        )

    def test_copying_or_closing_a_handle_writes_nothing(self) -> None:
        self.check(
            {
                "echo x >&2": [],
                "echo x 2>&1": [],
                "exec 3>&-": [],
                "echo x > f 2>&1": ["f"],
                "echo x >& f": ["f"],
                "cat < a.txt": [],
                "exec {fd}> f": ["f"],
            }
        )


class TestCompoundCommands(ShellCase):
    def test_commands_are_found_in_every_compound_one(self) -> None:
        self.check(
            {
                "{ echo x > f; }": ["f"],
                "(echo x > f)": ["f"],
                "if true; then echo x > f; fi": ["f"],
                "if false; then :; elif true; then echo x > f; else echo x > g; fi": ["f"],
                "while true; do echo x > f; break; done": ["f"],
                "until false; do echo x > f; break; done": ["f"],
                "for i in 1; do echo x > f; done": ["f"],
                "for ((i = 0; i < 1; i++)); do echo x > f; done": ["f"],
                "case a in (b) :;; a|c) echo x > f;; esac": ["f"],
                "case a in a) echo x > f;& b) echo x > g; esac": ["f", "g"],
                "case a in a) :;; b) :;; esac; echo x > f": ["f"],
                "select i in a; do echo x > f; break; done < a.txt": ["f"],
                "! echo x > f": ["f"],
                "time -p echo x > f": ["f"],
                "a=1 && echo x > f || echo x > g": ["f", "g"],
                "echo x | tee f | tee g": ["f", "g"],
                "echo x |& tee f": ["f"],
                "echo x &> f": ["f"],
                "echo x >| f": ["f"],
                "echo x >> f": ["f"],
                "echo x <> f": ["f"],
                "> f": ["f"],
                "> f echo x": ["f"],
                "sleep 0 & echo x > f": ["f"],
            }
        )

    def test_their_own_redirects_write(self) -> None:
        self.check(
            {
                "{ echo x; } > f": ["f"],
                "(echo x) > f": ["f"],
                "for i in 1; do echo x; done > f": ["f"],
                "if true; then echo x; fi > f": ["f"],
                "f() { echo x; } > f; f": ["f"],
                "[[ a ]] > f": ["f"],
                "((1)) > f": ["f"],
                "while read -r l; do echo $l; done < a.txt > f": ["f"],
            }
        )

    def test_brackets_that_hold_groups_are_no_arithmetic(self) -> None:
        self.check(
            {
                "((echo x > f); (echo x > g))": ["f", "g"],
                "echo $((echo x > f); (echo x > g))": ["f", "g"],
                "((echo x > f) )": ["f"],
            }
        )

    def test_functions_are_read_however_they_are_written(self) -> None:
        self.check(
            {
                "f() { echo x > f; }; f": ["f"],
                "f () ( echo x > f ); f": ["f"],
                "function f { echo x > f; }; f": ["f"],
                "function f() { echo x > f; }; f": ["f"],
                "f()\n{\n echo x > f\n}\nf": ["f"],
                "f() echo x > f; f": ["f"],
            }
        )


class TestFormsOfZsh(ShellCase):
    def test_forms_that_only_zsh_takes_are_read(self) -> None:
        self.check(
            {
                "{echo x > f}": ["f"],
                "{ echo x > f }": ["f"],
                "echo x >! f": ["f"],
                "if [[ a ]] { echo x > f }": ["f"],
                "repeat 2 echo x > f": ["f"],
                "repeat 2 { echo x > f }": ["f"],
                "for i (a b) echo x > $i": ["a", "b"],
                "for i in a b; { echo x > $i }": ["a", "b"],
                "() { echo x > f }": ["f"],
                "function { echo x > f }": ["f"],
                "echo x > f &| echo x > g": ["f", "g"],
                "echo x > =(echo f)": ["=echo", "f"],
                "case a in (a) echo x > f ;| (b) echo x > g ;; esac": ["f", "g"],
                "touch a.(txt|md)": ["a.txt"],
            }
        )


class TestTextThatDoesNotFit(ShellCase):
    def test_what_closes_nothing_is_stepped_over(self) -> None:
        self.check(
            {
                ") echo x > f": ["f"],
                "fi; echo x > f": ["f"],
                "echo x > f ;; echo x > g": ["f", "g"],
                "} ; echo x > f": ["f"],
                "| echo x > f": ["f"],
                "echo x > f; done": ["f"],
                "case a": [],
                "for": [],
                "if": [],
                "! ": [],
                "time": [],
                "coproc": [],
                "function": [],
                "f(": [],
                "$(": [],
                "<<": [],
                "case a in b": [],
                "( echo x > f": ["f"],
                "for i in a; do echo x > f": ["f"],
                "{ echo x > f": ["f"],
            }
        )

    def test_a_quote_that_never_closes_hides_nothing(self) -> None:
        self.check(
            {
                'echo " ; echo x > f': ["f"],
                "echo ' ; echo x > f": ["f"],
                "echo ` ; echo x > f": ["f"],
                "echo ${ ; echo x > f": ["f"],
                "echo $( ; echo x > f": ["f"],
                "echo <( ; echo x > f": ["f"],
                "A=( ; echo x > f": ["f"],
                "echo \"$(echo ' ) ; echo x > f": ["f"],
            }
        )


if __name__ == "__main__":
    unittest.main()
