"""The files that programs write, as their arguments name them."""

from __future__ import annotations

import unittest

from shell_case import ShellCase


class TestCopies(ShellCase):
    def test_a_copy_onto_a_file_or_into_a_folder(self) -> None:
        self.check(
            {
                "cp a.txt f": ["f"],
                "cp a.txt d1": ["d1/a.txt"],
                "cp a.txt d1/": ["d1/a.txt"],
                "cp a.txt b.txt d1": ["d1/a.txt", "d1/b.txt"],
                "cp -R d1 d3": ["d3"],
                "cp -R d1 new/": ["new/", "new/d1"],
                "cp a.txt $NAME": ["$NAME", "$NAME/a.txt"],
                "cp a.txt .": ["a.txt"],
                "cp a.txt": [],
                "mv a.txt f": ["f"],
                "mv a.txt d1": ["d1/a.txt"],
                "cp -p -f a.txt f": ["f"],
                "cp a.txt ''": ["a.txt"],
            }
        )

    def test_the_folder_may_come_first(self) -> None:
        self.check(
            {
                "cp -t d1 a.txt b.txt": ["d1/a.txt", "d1/b.txt"],
                "cp -td1 a.txt": ["d1/a.txt"],
                "cp --target-directory=d1 a.txt": ["d1/a.txt"],
                "cp --target-directory d1 a.txt": ["d1/a.txt"],
                "mv -vt d1 a.txt": ["d1/a.txt"],
            }
        )

    def test_a_link_is_a_file_too(self) -> None:
        self.check(
            {
                "ln -s a.txt f": ["f"],
                "ln -s a.txt d1": ["d1/a.txt"],
                "ln -s d1/one.txt": ["one.txt"],
                "ln -t d1 a.txt": ["d1/a.txt"],
                "echo x > file-link": ["file-link"],
            }
        )

    def test_install_and_rsync_have_options_with_values(self) -> None:
        self.check(
            {
                "install a.txt f": ["f"],
                "install -m 644 a.txt f": ["f"],
                "install -d new": [],
                "rsync a.txt f": ["f"],
                "rsync -a --exclude b a.txt f": ["f"],
                "rsync -a a.txt d1 --exclude b": ["d1/a.txt"],
                "rsync -a d1/ d2": ["d2", "d2/d1"],
                "rsync -a a.txt host:dir": [],
                "rsync a.txt": [],
                "ditto d1 d3": ["d3"],
                "ditto a.txt d1/f": ["d1/f"],
            }
        )


class TestChangesInPlace(ShellCase):
    def test_sed_perl_and_ruby_change_files_with_i(self) -> None:
        self.check(
            {
                "sed -i '' s/a/b/ a.txt": ["a.txt"],
                "sed -i.bak s/a/b/ a.txt b.txt": ["a.txt", "a.txt.bak", "b.txt", "b.txt.bak"],
                "sed -i '' -e s/a/b/ a.txt": ["a.txt"],
                "sed -i .bak -e s/a/b/ a.txt": ["a.txt", "a.txt.bak"],
                "sed -i -e s/a/b/ a.txt": ["a.txt"],
                "sed -i s/a/b/ a.txt": ["a.txt"],
                "sed --in-place=.bak s/a/b/ a.txt": ["a.txt", "a.txt.bak"],
                "gsed -i s/a/b/ a.txt": ["a.txt"],
                "sed s/a/b/ a.txt": [],
                "sed -i": [],
                "perl -pi -e s/a/b/ a.txt": ["a.txt"],
                "perl -i.bak -pe s/a/b/ a.txt": ["a.txt", "a.txt.bak"],
                "ruby -i -pe '$_.upcase!' a.txt": ["a.txt"],
                "perl -pe s/a/b/ a.txt": [],
            }
        )

    def test_git_puts_files_back(self) -> None:
        self.check(
            {
                "git restore a.txt": ["a.txt"],
                "git restore .": ["."],
                "git restore --staged a.txt": [],
                "git restore -SW a.txt": ["a.txt"],
                "git restore -s HEAD~1 a.txt": ["a.txt"],
                "git -C d1 restore one.txt": ["d1/one.txt"],
                "git -c a=b -C d1 checkout -- one.txt": ["d1/one.txt"],
                "git checkout main -- a.txt b.txt": ["a.txt", "b.txt"],
                "git checkout main": [],
                "git status": [],
                "git": [],
            }
        )

    def test_patch_changes_its_file_or_writes_another(self) -> None:
        self.check(
            {
                "patch a.txt < f.diff": ["a.txt"],
                "patch a.txt f.diff": ["a.txt"],
                "patch -o f a.txt f.diff": ["f"],
                "patch -d d1 one.txt": ["d1/one.txt"],
                "patch -p1 < f.diff": [],
            }
        )


class TestOtherWriters(ShellCase):
    def test_programs_that_write_the_files_they_are_given(self) -> None:
        self.check(
            {
                "tee f g < a.txt": ["f", "g"],
                "echo x | tee -a f": ["f"],
                "touch f": ["f"],
                "touch -t 202001010000 f": ["f"],
                "touch -- -f": ["-f"],
                "touch 1.txt": ["1.txt"],
                "truncate -s 3 f": ["f"],
                "shred -n 1 f": ["f"],
                "echo x | sponge f": ["f"],
                "dd if=a.txt of=f": ["f"],
                "sort -o f a.txt": ["f"],
                "sort a.txt -of": ["f"],
                "sort --output=f a.txt": ["f"],
                "sort a.txt": [],
            }
        )

    def test_an_archive_fills_a_folder(self) -> None:
        self.check(
            {
                "tar -xf x.tar -C d1": ["d1", "d1/"],
                "tar xfC x.tar d1": ["d1", "d1/"],
                "tar -xf x.tar": [],
                "tar -cf f a.txt": ["f"],
                "tar -czf f a.txt": ["f"],
                "tar cf f a.txt": ["f"],
                "tar -tf x.tar -C d1": [],
                "tar -cf - a.txt": [],
                "unzip a.zip -d out": ["out", "out/"],
                "unzip a.zip -d /": ["/"],
                "tar": [],
            }
        )

    def test_curl_and_wget_save_what_they_fetch(self) -> None:
        self.check(
            {
                "curl -o f https://x/y": ["f"],
                "curl -so f https://x/y": ["f"],
                "curl --output f https://x/y": ["f"],
                "curl -O https://x/a/b.txt?c=d": ["b.txt"],
                "curl --output-dir d1 -O https://x/b.txt": ["d1/b.txt"],
                "curl --remote-name-all https://x/b https://x/c": ["b", "c"],
                "curl -D head -c jar https://x/y": ["head", "jar"],
                "curl https://x/y": [],
                "curl -o - https://x/y": [],
                "curl -O https://x/": [],
                "wget https://x/a/b.txt?c=d": ["b.txt?c=d"],
                "wget https://x": ["index.html"],
                "wget x.org/f": ["f"],
                "wget -O f https://x/y": ["f"],
                "wget -O - https://x/y": [],
                "wget -P d1 https://x/y": ["d1/y"],
                "wget -o log https://x/y": ["log", "y"],
                "wget -a log -i list": ["log"],
            }
        )

    def test_what_is_no_file_is_left_out(self) -> None:
        self.check(
            {
                "echo x > /dev/null": [],
                "echo x > /dev/fd/2": [],
                "echo x > d1": [],
                "touch d1": [],
                "echo x > ''": [],
                "echo x > d1/../f": ["f"],
                "echo x > file:///nowhere/f": ["file:/nowhere/f"],
            }
        )


if __name__ == "__main__":
    unittest.main()
