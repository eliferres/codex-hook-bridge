"""What a shell command comes to besides file names: contents, patches, and what is refused."""

from __future__ import annotations

import random
import unittest
from unittest import mock

from shell_case import ShellCase

from codex_hook_bridge.calls import Untranslatable
from codex_hook_bridge.shell import shell_calls, shell_targets
from codex_hook_bridge.shell_files import Files

PATCH = "*** Begin Patch\n*** Add File: f\n+x\n*** End Patch"
OTHER = PATCH.replace("File: f", "File: g")
# What the soup below is made of: whatever has a meaning to the shell or to the reader.
SOUP = r"""
cd pushd popd echo cat cp mv ln rm mkdir touch tee sed xargs find tar curl wget git restore patch
eval bash sh source . -c -i -I% -exec {} \\; + -C d1 trap EXIT export unset read set shift break
return exit time command env sudo a.txt * ? [ ] [z-a] d* ** {a,b} {1..3} { } , ( ) (( )) [[ ]] $ $(
${ ${V ${V:- $V $@ $1 $? $' $" ' " ` \\ # ~ ~root ~+ / .. // | |& & && || ; ;; ;& ! < > >> >& &> <<
<<- <<< <( >( =( 2>&1 E 'E' if then elif else fi for in do done while until case esac select repeat
function f f() V= V=x V+=y A=( a[1 a[1<<2]= --- 99999999999999999999
"""


class TestContents(ShellCase):
    """The text of a file as a hook gets it."""

    def shown(self, command: str) -> list[str]:
        return [each["tool_input"]["content"] for each in self.calls(command)]

    def check_shown(self, expected: dict[str, list[str]]) -> None:
        for command, contents in expected.items():
            with self.subTest(command=command):
                self.assertEqual(self.shown(command), contents)

    def test_what_the_command_prints_into_a_file_is_its_content(self) -> None:
        self.check_shown(
            {
                "echo a b > f": ["a b"],
                "echo KEY=1 > f": ["KEY=1"],
                "echo -e 'a\\nb' > f": ["a\nb"],
                "V=1; echo $V > f": ["1"],
                "printf '%s=%d\\n' K 1 L 2 > f": ["K=1\nL=2\n"],
                "printf 'a%%' > f": ["a%"],
                "printf > f": [""],
                "cat > f <<'E'\na $V\nE": ["a $V"],
                "V=1; cat > f <<E\na $V\nE": ["a 1"],
                "cat <<< a > f": ["a"],
                "echo a | tee f": ["a"],
                "echo a | cat | cat - > f": ["a"],
                "cat <(echo a) > f": ["a"],
                "{ echo a; echo b; } > f": ["a\nb"],
                "echo a > f; echo b >> f": ["a\nb"],
                "nice tee f <<< a": ["a"],
            }
        )

    def test_a_copy_has_the_content_of_its_source(self) -> None:
        self.check_shown(
            {
                "cp a.txt f": ["a.txt as it was\n"],
                "cp ./*.txt d1": ["a.txt as it was\n", "b.txt as it was\n"],
                "mv a.txt f": ["a.txt as it was\n"],
                "sudo cp d1/one.txt .": ["d1/one.txt as it was\n"],
                "cat a.txt > f": ["a.txt as it was\n"],
                "cat < a.txt > f": ["a.txt as it was\n"],
                "sed -i.bak s/a/b/ a.txt": ["", "a.txt as it was\n"],
            }
        )

    def test_without_it_a_hook_gets_every_heredoc_or_quoted_text(self) -> None:
        self.check_shown(
            {
                "date > f": [""],
                "python3 -c 'print(1)' > f": ["print(1)"],
                'awk "a\\"b" \'c\' > f': ['a\\"b\nc'],
                "python3 - > f <<'E'\nprint('a')\nE": ["print('a')"],
                "(echo 'a'; date) > f": ["a"],
                "cat a.txt none 'b' > f": ["b"],
                "echo $(date) 'a' > f": ["a"],
                f"printf '%s {'long ' * 20}' 1 2 > f": ["%s " + "long " * 20],
            }
        )

    def test_a_large_source_is_not_read(self) -> None:
        self.write("top/work/large", "x" * 200_001)
        self.assertEqual(self.shown("cp large f"), [""])

    def test_more_text_than_can_be_shown_is_left_out_and_no_reason_to_refuse(self) -> None:
        for number in range(20):
            self.write(f"top/work/large/{number}.log", "x" * 190_000)
        with mock.patch.object(
            Files, "text_of", autospec=True, side_effect=Files.text_of
        ) as read_one:
            self.assertEqual(self.shown("cat large/*.log > f"), [""])
        self.assertEqual(read_one.call_count, 16)  # and the last four of the 20 not at all
        shown = self.shown("for n in {1..30}; do cat large/0.log > f$n; done")
        self.assertEqual([len(text) for text in shown], [190_000] * 15 + [0] * 15)

    def test_a_restore_is_a_write_and_an_edit(self) -> None:
        tools = [(each["tool_name"], each["codex_derived"]) for each in self.calls("git restore a")]
        self.assertEqual(tools, [("Write", "shell-write"), ("Edit", "shell-edit")])
        self.assertEqual(shell_targets("tee a", "/w"), [("Write", "/w/a")])


class TestPatches(ShellCase):
    """An apply_patch that the shell runs."""

    def test_a_patch_is_read_however_the_command_is_given_it(self) -> None:
        self.check(
            {
                f"apply_patch <<'E'\n{PATCH}\nE": ["f"],
                f"apply_patch '{PATCH}'": ["f"],
                f"applypatch '{PATCH}'": ["f"],
                f"echo '{PATCH}' | apply_patch": ["f"],
                f"P='{PATCH}'; echo \"$P\" | apply_patch": ["f"],
                f"apply_patch \"$(cat <<'E'\n{PATCH}\nE\n)\"": ["f"],
                f"cat <<'E' | apply_patch\n{PATCH}\nE": ["f"],
                f"bash -c \"apply_patch '{PATCH}'\"": ["f"],
                f"apply_patch '{PATCH}'; apply_patch '{OTHER}'": ["f", "g"],
                "apply_patch < p.diff": [],
            }
        )

    def test_it_lands_in_the_folder_of_the_command_that_applies_it(self) -> None:
        self.check(
            {
                f"cd d1 && apply_patch '{PATCH}'": ["d1/f"],
                f"cd none; apply_patch '{PATCH}'": ["none/f", "f"],
                f"P='{PATCH}'; cd d1; echo \"$P\" | apply_patch": ["d1/f"],
                f"bash -lc \"cd d1 && apply_patch '{PATCH}'\"": ["d1/f"],
                f"(cd d1; apply_patch '{PATCH}'); apply_patch '{OTHER}'": ["d1/f", "g"],
            }
        )

    def test_one_that_is_not_shown_may_be_any_in_the_command(self) -> None:
        self.check(
            {
                f"echo '{PATCH}' > p; cd d1; apply_patch < p": ["p", "d1/f"],
                f"cat <<'E' > p\n{PATCH}\nE\n(cd d1; apply_patch \"$(cat p)\")": ["p", "d1/f"],
                f'python3 -c \'apply("""{PATCH}""")\'': ["f"],
                f"echo '{PATCH}'": ["f"],
                f"# {PATCH}": ["f"],
            }
        )


class TestWhatIsRefused(ShellCase):
    """A command that is not read is refused, as its hooks would not know what it does."""

    def refuses(self, reason: str, *commands: str) -> None:
        for command in commands:
            with self.subTest(command=command[:80]), self.assertRaisesRegex(Untranslatable, reason):
                shell_calls(command, self.work)

    def test_deep_nesting(self) -> None:
        self.refuses(
            "nests",
            "( " * 41 + ") " * 41,
            "echo " + '"$(' * 21 + ')"' * 21,
            "f() " * 41 + "{ :; }",
            "eval " * 17 + "true",
            "{ " * 30 + "eval '" + "{ " * 30 + "true; " + "}; " * 30 + "'; " + "}; " * 30,
        )
        self.assertEqual(self.files("eval " * 16 + "touch f"), ["f"])
        self.assertEqual(self.files("{ " * 38 + "touch f; " + "}; " * 38), ["f"])

    def test_many_quotes_that_never_close(self) -> None:
        self.refuses("quotes that never close", "echo " + '${a "}" ' * 4 + "; touch f")
        self.assertEqual(self.files("echo " + '${a "}" ' * 3 + "; touch f"), ["f"])

    def test_more_names_than_can_be_judged(self) -> None:
        many = "{1..9}" * 4
        braces = "{a," * 65 + "}" * 65
        self.refuses("more files at once", f"touch {many}", f"touch {braces}", "touch {1..2000}")
        self.refuses("more files at once", "f() { touch $1; }; f " + "a " * 1025)
        self.assertEqual(self.files("f() { touch g; }; f " + "a " * 1025), ["g"])
        patches = [f"apply_patch '{PATCH.replace('File: f', f'File: {n}')}'" for n in range(200)]
        self.refuses(
            "more files at once", "; ".join(["cd a; cd b; cd c", *patches, "apply_patch < p"])
        )

    def test_a_short_text_that_comes_to_a_lot_of_work(self) -> None:
        rounds = "for i in {1..100}; do for j in {1..100}; do V=$i$j; "
        long = "long " * 2000
        self.refuses(
            "more work than the bridge does",
            "for k in {1..100}; do " + rounds + "touch $V" + "; done" * 3,
            rounds + f"bash -c '# {long}'; done; done",
            rounds + f"bash <<E\n# {long}\nE\ndone; done",
            "f0() { touch a; }; "
            + "".join(f"f{n + 1}() {{ {f'f{n}; ' * 9}}}; " for n in range(6))
            + "f6",
            "touch {1..1000}\n" * 80,
            "find " + "a " * 1000 + "-exec touch {} \\; " * 200,
            "xargs -I% cp % " + "b " * 1000 + "<<E\n" + "a\n" * 200 + "E",
            "{ " + "echo a; " * 500 + "date; } | { " + "bash; " * 500 + "}",
            f"echo '{long}' | {{ " + "tee f; " * 500 + "}",
        )

    def test_wildcards_that_look_through_a_lot_of_files(self) -> None:
        for number in range(2000):
            self.write(f"top/work/many/{number}", "")
        self.refuses("more work", "touch " + "".join(f"many/*{number} " for number in range(400)))
        self.assertEqual(self.files("touch many/*199"), ["many/1199", "many/199"])

    def test_too_many_folders(self) -> None:
        moves = "; ".join(f"cd none{n}" for n in range(9))
        self.refuses("more than 16 folders", f"{moves}; touch f")
        self.refuses("over 4096 characters", f"cd {'a/' * 2100}; touch f")


class TestAnyText(ShellCase):
    """Text that no shell would be given, and text the reader does not follow to its end."""

    def test_no_text_makes_the_reader_fail(self) -> None:
        """An error would let the call pass, as Codex stops only for a refusal."""
        pieces = [*SOUP.split(), "\ud800", "\ufdd0", "\ufdef", "\u0663", "\0"]
        for seed in range(3000):
            chance = random.Random(seed)
            glue = chance.choice(["", " ", " ", "\n"])
            text = glue.join(chance.choices(pieces, k=chance.randint(1, 30)))
            with self.subTest(seed=seed, text=text):
                try:
                    calls = shell_calls(text, self.work)
                except Untranslatable:
                    continue
                self.assertEqual(calls[0].tool_input, {"command": text})

    def test_a_name_too_long_to_fill_in_stays_as_it_is_written(self) -> None:
        self.check(
            {
                "V=a; touch " + "$V" * 65: ["$V" * 65],
                f"V={'a' * 2049}; touch $V": ["$V"],
                f"V={'a' * 1500}; touch $V$V": ["$V$V"],
                f"V={'a' * 2048}; V+=b; V+=c; touch $V": ["$V"],
            }
        )

    def test_a_call_too_deep_to_follow_counts_where_the_function_is_defined(self) -> None:
        chain = "".join(f"f{n + 1}() {{ f{n}; }}; " for n in range(12))
        self.assertEqual(self.files("f0() { touch a; }; " + chain + "cd d1; f12"), ["a"])
        self.assertEqual(self.files("f0() { touch a; }; " + chain + "cd d1; f8"), ["d1/a"])

    def test_words_with_nothing_after_them_are_read(self) -> None:
        for text in ("time", "!", "coproc", "time;", "! | cat", "exec 3>", "cd", "env", "xargs"):
            with self.subTest(text=text):
                self.assertEqual(self.files(text), [])


if __name__ == "__main__":
    unittest.main()
