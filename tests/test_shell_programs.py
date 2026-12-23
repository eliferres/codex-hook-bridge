"""The program behind the spelling of a command, and the scripts that programs are handed."""

from __future__ import annotations

import unittest

from shell_case import ShellCase


class TestSpellings(ShellCase):
    def test_a_program_is_known_however_it_is_named(self) -> None:
        self.check(
            {
                "/usr/bin/touch f": ["f"],
                "t''ouch f": ["f"],
                "\\touch f": ["f"],
                "X=1 touch f": ["f"],
                "{touch,f}": ["f"],
                "V=touch; $V f": ["f"],
                "V='cp -f'; $V a.txt f": ["f"],
                "$NAME f": [],
                "V=; $V touch f": ["f"],
                "$(echo touch) f": ["f"],
                'X=1 "$V" f': [],
                "~/bin/touch f": ["f"],
            }
        )

    def test_one_is_found_behind_those_that_start_it(self) -> None:
        self.check(
            {
                "nice -n 5 touch f": ["f"],
                "nice -5 touch f": ["f"],
                "command touch f": ["f"],
                "command -- touch f": ["f"],
                "nohup touch f": ["f"],
                "env -i V=x /usr/bin/touch f": ["f"],
                "env -u V touch f": ["f"],
                "exec touch f": ["f"],
                "exec -a x touch f": ["f"],
                "arch -arm64 touch f": ["f"],
                "caffeinate -t 5 touch f": ["f"],
                "sudo -u bob touch f": ["f"],
                "sudo -iu bob touch f": ["f"],
                "sudo -ubob touch f": ["f"],
                "sudo --user bob touch f": ["f"],
                "sudo --user=bob touch f": ["f"],
                "timeout -k 1 5 touch f": ["f"],
                "stdbuf -oL tee f": ["f"],
                "setsid touch f": ["f"],
                "ionice -c 3 touch f": ["f"],
                "busybox touch f": ["f"],
                "doas -u bob touch f": ["f"],
                "time touch f": ["f"],
            }
        )

    def test_it_may_start_in_another_folder(self) -> None:
        self.check(
            {
                "env -C d1 touch f": ["d1/f"],
                "env -Cd1 touch f": ["d1/f"],
                "env --chdir=d1 touch f": ["d1/f"],
                "env --chdir d1 touch f": ["d1/f"],
                "sudo -D d1 touch f": ["d1/f"],
                "env -C d1 sh -c 'echo x > f'; echo x > g": ["g", "d1/f"],
                "env -C nowhere sh -c 'echo x > f'": ["nowhere/f"],
            }
        )


class TestScriptsAsArguments(ShellCase):
    def test_a_script_after_c_runs_in_a_shell_of_its_own(self) -> None:
        self.check(
            {
                "bash -c 'echo x > f'": ["f"],
                "sh -ec 'cd d1; echo x > f'; echo x > g": ["g", "d1/f"],
                "bash -o errexit -c 'echo x > f'": ["f"],
                "bash --norc -c 'echo x > f'": ["f"],
                "bash -c": [],
                "bash -c 'bash -c \"echo x > f\"'": ["f"],
            }
        )

    def test_it_gets_the_words_after_it(self) -> None:
        self.check(
            {
                "bash -c 'echo x > $1' _ f": ["f"],
                "bash -c 'touch \"$@\"' _ f g": ["f", "g"],
            }
        )

    def test_it_gets_only_exported_variables(self) -> None:
        self.check(
            {
                "V=f; bash -c 'echo x > ${V-g}'": ["g"],
                "export V=f; bash -c 'echo x > ${V-g}'": ["f"],
                "V=f bash -c 'echo x > ${V-g}'": ["f"],
                "V=g; export V; V=f; bash -c 'echo x > $V'": ["f"],
                "declare V=f; bash -c 'echo x > ${V-g}'": ["g"],
                "cd d1; bash -c 'echo x > ${OLDPWD:-.}/f'": ["f", "d1/f"],
            }
        )

    def test_eval_and_source_run_theirs_in_this_shell(self) -> None:
        self.check(
            {
                "eval 'cd d1'; echo x > f": ["d1/f"],
                "eval echo x '>' f": ["f"],
                "eval cd d1 '&&' echo x '>' f": ["d1/f"],
                "command eval 'cd d1'; echo x > f": ["d1/f", "f"],
                "source /dev/stdin <<< 'cd d1'; echo x > f": ["d1/f"],
                ". /dev/stdin <<'E'\ncd d1\nE\necho x > f": ["d1/f"],
                "source": [],
                "source ./a.txt; echo x > f": ["f"],
            }
        )

    def test_what_the_shell_fills_in_first_is_filled_in_first(self) -> None:
        self.check(
            {
                'V=d1; find $V $(echo d2) "`echo d1/deep`" -maxdepth 0 -exec touch f \\;': ["f"],
                "find $(echo d1) -name none -exec touch {} \\;": ["d1/$(...)"],
                "C=source; $C <(echo touch f)": ["f"],
                "C=bash; $C <(echo touch f) x": ["f"],
                "C=cat; $C <(echo touch f) > g": ["g"],
                "echo <(echo a) | xargs bash": [],
                "set -- <(echo touch f); C=bash; $C $1": [],
            }
        )

    def test_find_runs_what_follows_exec(self) -> None:
        self.check(
            {
                "find . -maxdepth 0 -exec touch f \\;": ["f"],
                "find d1 -name one.txt -exec touch {} \\;": ["d1/$(...)"],
                "find -L d1 d2 -name one.txt -exec touch {} +": ["d1/$(...)", "d2/$(...)"],
                "find -maxdepth 0 -exec sh -c 'echo x > f' ';' -exec touch g \\;": ["f", "g"],
                "find . -maxdepth 0 -exec touch f": ["f"],
                "find -HL d1 d2 -maxdepth 0 -exec touch f \\;": ["f"],
            }
        )


class TestScriptsOnTheInput(ShellCase):
    def test_a_shell_runs_what_the_command_shows_on_its_input(self) -> None:
        self.check(
            {
                "echo 'echo x > f' | bash": ["f"],
                "printf '%s\\n' 'cd d1' 'echo x > f' | sh": ["d1/f"],
                "printf 'cd d1\\necho x > f' | sh": ["d1/f"],
                "bash <<'E'\necho x > f\nE": ["f"],
                "V=f; bash <<E\necho x > $V\nE": ["f"],
                "bash <<< 'echo x > f'": ["f"],
                "bash -s f <<< 'echo x > $1'": ["f"],
                "cat <<'E' | bash\necho x > f\nE": ["f"],
                "{ echo 'cd d1'; echo 'echo x > f'; } | bash": ["d1/f"],
                "(echo 'echo x > f') | bash": ["f"],
                "echo 'echo x > f' | cat | bash": ["f"],
                "echo 'echo x > f' | cat - | bash": ["f"],
                "echo 'echo x > f' | { bash; }": ["f"],
                "{ bash; } <<< 'echo x > f'": ["f"],
                "bash - <<< 'echo x > f'": ["f"],
                "bash /dev/stdin f <<< 'echo x > $1'": ["f"],
            }
        )

    def test_it_runs_the_file_that_a_substitution_is(self) -> None:
        self.check(
            {
                "bash <(echo 'echo x > f')": ["f"],
                "bash <(echo 'echo x > $1') f": ["f"],
                "source <(echo 'cd d1'); echo x > f": ["d1/f", "f"],
                "bash < <(echo 'echo x > f')": ["f"],
                "cat <(echo 'echo x > f') | sh": ["f"],
            }
        )

    def test_the_input_reaches_a_shell_inside_a_script(self) -> None:
        self.check(
            {
                "echo 'echo x > f' | bash -c 'cd d1; sh'": ["d1/f"],
                "f() { bash; }; echo 'echo x > f' | f": ["f"],
                "bash <<'E'\nbash\necho x > f\nE": ["f"],
            }
        )

    def test_what_is_not_shown_is_not_run(self) -> None:
        self.check(
            {
                "bash a.txt": [],
                "cat a.txt | bash": [],
                "bash < a.txt": [],
                "date | bash": [],
                "bash <(date)": [],
                "bash -s": [],
                "bash <&3": [],
                "bash <<< $NAME": [],
            }
        )


class TestXargs(ShellCase):
    def test_xargs_adds_the_words_on_its_input(self) -> None:
        self.check(
            {
                "echo f g | xargs touch": ["f", "g"],
                "printf 'f\\ng' | xargs -n 1 touch": ["f", "g"],
                "echo \"'a b' c\" | xargs touch": ["a b", "c"],
                'echo "it\'s" | xargs touch': [],
                "echo 'a\\ b' | xargs touch": ["a b"],
                "xargs touch <<< f": ["f"],
                "echo f | xargs": [],
            }
        )

    def test_or_puts_each_in_the_place_of_a_sign(self) -> None:
        self.check(
            {
                "echo f | xargs -I% cp a.txt %": ["f"],
                "printf 'f\\ng' | xargs -I{} cp a.txt {}.txt": ["f.txt", "g.txt"],
                "echo f | xargs -I % sh -c 'echo x > %'": ["f"],
                "echo f g | xargs -J % touch %": ["f", "g"],
                "echo 'f  g' | xargs -I% touch %": ["f g"],
                "printf '%s\\n' f \"'a b' c\" | xargs -I% touch %": ["f", "a b c"],
            }
        )

    def test_words_that_are_not_shown_are_left_open(self) -> None:
        self.check(
            {
                "ls none | xargs touch": ["$(...)"],
                "xargs -0 touch < /dev/null": ["$(...)"],
                "set -- f g; xargs touch <<E\n$@\nE": ["f", "g"],
            }
        )


if __name__ == "__main__":
    unittest.main()
