"""The folder a file is written in, after every cd that the shell may have done."""

from __future__ import annotations

import unittest

from shell_case import ShellCase


class TestCd(ShellCase):
    def test_a_cd_that_works_leaves_only_the_new_folder(self) -> None:
        self.check(
            {
                "cd d1; echo x > f": ["d1/f"],
                "cd d1 && echo x > f": ["d1/f"],
                "mkdir -p new/in; cd new/in; echo x > f": ["new/in/f"],
                "mkdir -m 700 new; cd new; echo x > f": ["new/f"],
                "cd d1/deep/..; echo x > f": ["d1/f"],
                "cd -- d1; echo x > f": ["d1/f"],
                "cd ~/../d1; echo x > f": ["d1/f"],
                'cd "$PWD/d1"; echo x > f': ["d1/f"],
                "cd d1; cd ../d2; echo x > f": ["d2/f"],
                "{ cd d1; }; echo x > f": ["d1/f"],
                "chdir d1 && echo x > f": ["d1/f"],
            }
        )

    def test_one_that_may_fail_leaves_both(self) -> None:
        self.check(
            {
                "cd nowhere; echo x > f": ["nowhere/f", "f"],
                "cd nowhere && true; echo x > f": ["nowhere/f", "f"],
                "cd nowhere || true; echo x > f": ["nowhere/f", "f"],
                "cd $NAME; echo x > f": ["f"],
                "cd a.txt; echo x > f": ["f"],
                "cd nowhere/in; cd d1; echo x > f": ["nowhere/in/d1/f", "d1/f", "nowhere/in/f"],
            }
        )

    def test_what_follows_and_or_or_runs_where_that_leaves_it(self) -> None:
        self.check(
            {
                "cd nowhere && echo x > f": ["nowhere/f"],
                "cd nowhere || echo x > f": ["f"],
                "echo x > f && cd d1 && echo y > g || echo z > h": ["f", "d1/g", "d1/h", "h"],
                "! cd nowhere && echo x > f": ["f"],
                "false && cd d1; echo x > f": ["f"],
                "true || cd d1; echo x > f": ["f"],
            }
        )

    def test_home_and_the_last_folder_have_their_own_names(self) -> None:
        self.check(
            {
                "cd; echo x > f": ["home/f"],
                "cd ~; echo x > f": ["home/f"],
                "cd d1; cd -; echo x > f": ["f"],
                "cd -; echo x > f": ["f"],
                "cd ''; echo x > f": ["f"],
                "cd $NAME''; echo x > f": ["f"],
                "cd +1; echo x > f": ["f"],
            }
        )

    def test_a_link_is_followed_by_name_unless_told_otherwise(self) -> None:
        self.check(
            {
                "cd link; echo x > f": ["link/f"],
                "cd link/..; echo x > f": ["f"],
                "cd -P link; echo x > f": ["d1/deep/f"],
                "cd -P -L link; echo x > f": ["link/f"],
                "cd -P link/..; echo x > f": ["d1/f"],
                "rm -r d1/deep; cd link/..; echo x > f": ["f"],
                "rm -r d1/deep; cd link; echo x > f": ["link/f", "f"],
            }
        )

    def test_two_names_go_to_the_first_in_bash_and_put_in_the_second_in_zsh(self) -> None:
        self.check(
            {
                "cd one-way other-way; echo x > f": ["one-way/f", "f"],
                "cd one-way; cd one-way other-way; echo x > f": [
                    "one-way/one-way/f",
                    "other-way/f",
                    "one-way/f",
                ],
            }
        )

    def test_a_folder_the_command_took_away_is_gone(self) -> None:
        self.check(
            {
                "rm -r d1; cd d1; echo x > f": ["d1/f", "f"],
                "mv d1 d3; cd d1; echo x > f": ["d1/f", "f", "d3"],
                "mv d1 d3; cd d3; echo x > f": ["d3/f", "f", "d3"],
                "rm -r d1; mkdir d1; cd d1; echo x > f": ["d1/f"],
                "(rm -r d1); cd d1; echo x > f": ["d1/f", "f"],
                "rm -r d1 | cat; cd d1; echo x > f": ["d1/f", "f"],
                "x=$(rm -r d1); cd d1; echo x > f": ["d1/f", "f"],
                "bash -c 'rm -r d1'; cd d1; echo x > f": ["d1/f", "f"],
                "(mkdir new); cd new; echo x > f": ["new/f"],
                "if true; then (mkdir new); fi; cd new; echo x > f": ["new/f"],
                "mkdir a.txt; cd a.txt; echo x > f": ["f"],
                "mkdir none/in; cd none/in; echo x > f": ["none/in/f", "f"],
                "rm -f none; cd d1; echo x > f": ["d1/f"],
            }
        )


class TestPushdAndPopd(ShellCase):
    def test_popd_goes_back_to_where_pushd_was(self) -> None:
        self.check(
            {
                "pushd d1; echo x > f; popd; echo x > g": ["d1/f", "g"],
                "pushd d1; pushd ../d2; popd; popd; echo x > f": ["f"],
                "pushd d1; pushd; echo x > f; pushd; echo x > g": ["f", "d1/g"],
                "pushd nowhere; echo x > f": ["nowhere/f", "f"],
            }
        )

    def test_without_a_folder_to_go_to_any_one_may_come(self) -> None:
        self.check(
            {
                "pushd; echo x > f": ["home/f", "f"],
                "popd; echo x > f": ["f"],
                "pushd d1; popd +0; echo x > f": ["d1/f", "f"],
                "pushd d1; pushd +1; echo x > f": ["d1/f", "f"],
                "pushd -P d1; echo x > f": ["d1/f", "f"],
                "pushd ''; echo x > f": ["f"],
            }
        )


class TestShellsOfTheirOwn(ShellCase):
    def test_a_cd_in_another_shell_moves_only_that_one(self) -> None:
        self.check(
            {
                "(cd d1; echo x > f); echo x > g": ["d1/f", "g"],
                "echo $(cd d1; echo x > f); echo x > g": ["d1/f", "g"],
                "cd d1 & echo x > f": ["f"],
                "cd d1 | cat; echo x > f": ["f"],
                "bash -c 'cd d1; echo x > f'; echo x > g": ["g", "d1/f"],
                "cat <(cd d1; echo x > f); echo x > g": ["d1/f", "g"],
            }
        )

    def test_zsh_runs_more_in_the_shell_itself_than_bash(self) -> None:
        self.check(
            {
                "true | cd d1; echo x > f": ["f", "d1/f"],
                "true && cd d1 && true & wait; echo x > f": ["f", "d1/f"],
                "cd d1 && true & wait; echo x > f": ["f", "d1/f"],
            }
        )

    def test_some_programs_in_front_of_cd_start_another(self) -> None:
        self.check(
            {
                "builtin cd d1; echo x > f": ["d1/f"],
                "command cd d1; echo x > f": ["d1/f", "f"],
                "time cd d1; echo x > f": ["d1/f"],
                "! time cd d1; echo x > f": ["f", "d1/f"],
                "env cd d1; echo x > f": ["f"],
                "/usr/bin/cd d1; echo x > f": ["f"],
                "V=x cd d1; echo x > f": ["d1/f"],
                "true | time cd d1; echo x > f": ["f", "d1/f"],
                "noglob cd d1; echo x > f": ["d1/f", "f"],
                "nice cd d1; echo x > f": ["f"],
            }
        )


class TestBranches(ShellCase):
    def test_each_branch_runs_where_its_condition_leaves_it(self) -> None:
        self.check(
            {
                "if cd nowhere; then echo x > f; else echo x > g; fi": ["nowhere/f", "g"],
                "if false; then :; elif cd d1; then echo x > f; fi": ["d1/f"],
                "if true; then cd d1; fi; echo x > f": ["d1/f"],
                "if a; then cd d1; else cd d2; fi; echo x > f": ["d1/f", "d2/f"],
                "if cd d1; then :; fi; echo x > f": ["d1/f"],
            }
        )

    def test_any_clause_of_a_case_may_run(self) -> None:
        self.check(
            {
                "case $NAME in a) cd d1;; b) cd d2;; esac; echo x > f": ["d1/f", "d2/f", "f"],
                "case $NAME in a) cd d1;& b) echo x > f;; esac": ["f", "d1/f"],
            }
        )


class TestLoops(ShellCase):
    def test_a_loop_runs_once_for_each_word(self) -> None:
        self.check(
            {
                "for i in a b; do echo x > $i; done": ["a", "b"],
                "for i in d1 d2; do cd $i; echo x > f; cd ..; done": ["d1/f", "d2/f"],
                "for i in d1 d2; do (cd $i && echo x > f); done": ["d1/f", "d2/f"],
                "for i in *.txt; do echo x > $i.bak; done": ["a.txt.bak", "b.txt.bak"],
                "for i in; do echo x > f; done": ["f"],
                "set -- a b; for i; do echo x > $i; done": ["a", "b"],
                "set -- a b; for i do echo x > $i; done": ["a", "b"],
                "V=a; for i in 1 2 3; do V=$V$i; done; echo x > $V": ["a123"],
            }
        )

    def test_one_that_may_not_go_round_leaves_the_folder_as_it_was(self) -> None:
        self.check(
            {
                "for i in *.none; do cd d1; done; echo x > f": ["d1/f", "f"],
                "for i in $NAME; do cd d1; done; echo x > f": ["d1/f", "d1/d1/f", "f"],
                "while a; do cd d1; done; echo x > f": ["d1/f", "d1/d1/f", "f"],
                "until cd d1; do echo x > f; done; echo x > g": ["d1/g"],
            }
        )

    def test_a_loop_is_followed_until_it_brings_nothing_new(self) -> None:
        self.check(
            {
                "while a; do cd nowhere; done; echo x > f": ["nowhere/f", "nowhere/nowhere/f", "f"],
                "V=d; while a; do V=$V/x; done; echo x > $V": ["$V/x", "d", "d/x", "d/x/x", "$V"],
                "for i in $NAME; do V=$V$i; W=$V; done; echo x > f": ["f"],
                "for i in 1 2; do cd ../d1; cd nowhere; done; echo x > f": [
                    "../d1/nowhere/f",
                    "nowhere/f",
                    "d1/f",
                    "../d1/f",
                    "f",
                ],
                "for i in {1..200}; do echo x > $i; done": ["$i"],
                "for i in {1..50}; do cd d1; cd ..; done; echo x > f": ["f"],
            }
        )

    def test_break_and_continue_leave_the_round(self) -> None:
        self.check(
            {
                "for i in 1 2; do continue; echo x > no; done": [],
                "while true; do cd d1; break; done; echo x > f": ["d1/f"],
                "for i in 1; do for j in 1; do break 2; done; echo x > f; done": [],
                "for i in 1; do for j in 1; do break; done; echo x > f; done": ["f"],
                "for i in 1 2; do cd d1; continue; done; echo x > f": ["d1/f"],
                "break; echo x > f": ["f"],
                "for i in 1; do break 9; done; echo x > f": ["f"],
            }
        )


class TestFunctions(ShellCase):
    def test_a_function_runs_where_and_with_what_it_is_called(self) -> None:
        self.check(
            {
                "f() { echo x > $1; }; f a; f b": ["a", "b"],
                "f() { echo x > f; }; cd d1; f": ["d1/f"],
                "f() { cd d1; }; f; echo x > g": ["d1/g"],
                "f() { set -- b; }; set -- a; f; echo x > $1": ["a"],
                "f() { cd d1; return; echo x > no; }; f; echo x > g": ["d1/g"],
                "f() { cd d1 || return; echo x > f; }; f; echo x > g": ["d1/f", "d1/g"],
                "return; echo x > f": ["f"],
                "g() { f; }; f() { echo x > f; }; g": ["f"],
            }
        )

    def test_one_that_is_never_called_is_read_where_it_is_defined(self) -> None:
        self.check(
            {
                "f() { echo x > f; }": ["f"],
                "cd d1; f() { echo x > f; }": ["d1/f"],
            }
        )

    def test_one_that_may_not_be_defined_may_not_run(self) -> None:
        self.check(
            {
                "false && f() { cd d1; }; f; echo x > g": ["g"],
                "if a; then cd() { :; }; fi; cd d1; echo x > f": ["f", "d1/f"],
                "(cd() { :; }); cd d1; echo x > f": ["d1/f"],
                "cd() { :; } | cat; cd d1; echo x > f": ["f", "d1/f"],
                "cd() { :; }; bash -c 'cd d1; echo x > f'": ["f", "d1/f"],
            }
        )

    def test_one_may_take_the_place_of_a_builtin(self) -> None:
        self.check(
            {
                "cd() { :; }; cd d1; echo x > f": ["f"],
                "cd() { :; }; builtin cd d1; echo x > f": ["d1/f"],
                "cd() { builtin cd d2; }; cd d1; echo x > f": ["d2/f"],
            }
        )

    def test_one_that_calls_itself_is_followed_a_few_times(self) -> None:
        self.check(
            {
                "f() { if a; then f $1$1; fi; echo x > $1; }; f a": [
                    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "aaaaaaaaaaaaaaaa",
                    "aaaaaaaa",
                    "aaaa",
                    "aa",
                    "a",
                ],
            }
        )


class TestTheEndOfAShell(ShellCase):
    def test_nothing_runs_after_an_exit(self) -> None:
        self.check(
            {
                "exit; echo x > no": [],
                "(exit); echo x > f": ["f"],
                "exit || echo x > no": [],
                "cd d1; exit 1; echo x > no": [],
            }
        )

    def test_a_trap_runs_where_the_shell_ends(self) -> None:
        self.check(
            {
                "trap 'echo x > f' EXIT; cd d1": ["d1/f"],
                "trap -- 'echo x > f' EXIT; cd d1; exit; cd ../d2": ["d1/f"],
                "trap - EXIT": [],
                "(trap 'echo x > f' EXIT; cd d1); echo x > g": ["d1/f", "g"],
                "trap": [],
            }
        )

    def test_zsh_runs_the_trap_of_a_function_as_that_ends(self) -> None:
        self.check(
            {
                "f() { trap 'cd d1; echo x > f' EXIT; }; f; echo x > g": [
                    "d1/f",
                    "d1/d1/f",
                    "g",
                    "d1/g",
                ],
            }
        )


class TestFilesThatDoNotOpen(ShellCase):
    def test_the_command_before_such_a_file_may_not_run(self) -> None:
        self.check(
            {
                "cd d1 > nowhere/f; echo x > g": ["nowhere/f", "d1/g", "g"],
                "cd d1 > d2; echo x > g": ["d1/g", "g"],
                "cd d1 < none; echo x > g": ["d1/g", "g"],
                "cd d1 > f; echo x > g": ["f", "d1/g"],
                "cd d1 < a.txt; echo x > g": ["d1/g"],
                "cd d1 2>&1; echo x > g": ["d1/g"],
                "cd d1 <<< x; echo x > g": ["d1/g"],
                "> d2 || cd d1; echo x > g": ["g", "d1/g"],
                "cd d1 > $NAME; echo x > g": ["$NAME", "d1/g", "g"],
                "V='a b'; cd d1 > $V; echo x > g": ["a", "b", "a b", "d1/g", "g"],
                "cd d1 > *.none; echo x > g": ["*.none", "d1/g"],
            }
        )


if __name__ == "__main__":
    unittest.main()
