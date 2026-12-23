"""The copy of a Codex session log that hooks read as a Claude Code transcript."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from scratch import ScratchCase
from session_log import Row, assistant, brief, call, meta, output, row, usage, user

from codex_hook_bridge import transcript
from codex_hook_bridge.transcript import mirror

MONTH_AGO = time.time() - 31 * 86400


def words(entry: Row) -> str:
    """What a transcript row says, for a message in either direction."""
    content = entry["message"]["content"]
    return str(content if isinstance(content, str) else content[0].get("text"))


class CopyCase(ScratchCase):
    def setUp(self) -> None:
        super().setUp()
        self.state = self.folder / "state"
        self.log = self.folder / "rollout.jsonl"

    def add(self, *lines: Row | str | bytes, log: Path | None = None) -> None:
        """Write lines at the end of a log; text and bytes go in as they are."""
        with (log or self.log).open("ab") as file:
            for line in lines:
                text = json.dumps(line) if isinstance(line, dict) else line
                file.write((text if isinstance(text, bytes) else text.encode()) + b"\n")

    def replace(self, *lines: Row | str | bytes) -> None:
        """Write a log anew in the file it was in."""
        self.log.write_bytes(b"")
        self.add(*lines)

    def copy(self, log: Path | None = None, seconds: float = 5) -> str:
        return mirror({"transcript_path": str(log or self.log)}, str(self.state), seconds)

    def rows(self) -> list[Row]:
        """The rows of the copy, once it is up to date."""
        return [json.loads(line) for line in Path(self.copy()).read_bytes().splitlines()]

    def said(self) -> list[str]:
        return [words(entry) for entry in self.rows()]

    def mark(self, name: str) -> Path:
        """A file the bridge keeps beside the copies."""
        return self.state / ".state" / name


class TestContent(CopyCase):
    def test_rows_come_out_in_the_claude_code_shape(self) -> None:
        self.add(
            meta("root-1"),
            user("instructions", "agents_md.instructions"),
            user("Fix the parser."),
            call("exec_command", {"cmd": "cat parser.py"}),
            usage(40000, 30000),
            output("c1", "exit 0"),
            assistant("Fixed."),
            usage(42000, 40000),
        )
        self.assertEqual(self.copy(), str(self.state / "root-1.jsonl"))
        rows = self.rows()
        self.assertEqual(
            [(entry["type"], entry.get("isMeta", False)) for entry in rows],
            [
                ("user", True),
                ("user", False),
                ("assistant", False),
                ("user", False),
                ("assistant", False),
            ],
        )
        tool_use = rows[2]["message"]["content"][0]
        self.assertEqual(
            (tool_use["name"], tool_use["input"]["command"]), ("Bash", "cat parser.py")
        )
        self.assertEqual(rows[3]["message"]["content"][0]["tool_use_id"], "c1")
        self.assertEqual(rows[4]["message"]["content"], [{"type": "text", "text": "Fixed."}])

    def test_usage_sums_to_codex_input_with_the_cache_split_out(self) -> None:
        self.add(meta("root-1"), assistant("Hi."), usage(40000, 30000))
        self.assertEqual(
            self.rows()[0]["message"]["usage"],
            {
                "input_tokens": 10000,
                "cache_read_input_tokens": 30000,
                "cache_creation_input_tokens": 0,
                "output_tokens": 100,
            },
        )

    def test_a_token_count_belongs_to_the_answers_before_it_alone(self) -> None:
        self.add(meta("root-1"), call("tool", {}), output("c1", "ok"), usage(10))
        tool_use, result = self.rows()
        self.assertEqual(tool_use["message"]["usage"]["input_tokens"], 10)
        self.assertNotIn("usage", result["message"])

    def test_a_subagent_log_lands_under_its_root_and_its_brief_is_its_prompt(self) -> None:
        self.add(meta("sub-2", "root-1", "root-1"), brief("Check."), assistant("Green."), usage(10))
        self.assertEqual(
            self.copy(), str(self.state / "root-1" / "subagents" / "agent-sub-2.jsonl")
        )
        first = self.rows()[0]
        self.assertEqual((words(first), first.get("isMeta", False)), ("Check.", False))

    def test_a_claude_code_transcript_is_returned_as_given(self) -> None:
        for entry in ({"type": "user", "sessionId": "x"}, {"type": "summary", "summary": "x"}):
            with self.subTest(entry=entry):
                self.replace(entry)
                self.assertEqual(self.copy(), str(self.log))

    def test_no_log_or_an_unknown_file_gives_an_empty_path(self) -> None:
        self.assertEqual(self.copy(self.folder / "missing.jsonl"), "")
        self.assertEqual(self.copy(self.folder), "")
        for lines in (("not json", "{}"), (), ("[" * 100_000,), ({"type": "session_meta"},)):
            with self.subTest(lines=lines):
                self.replace(*lines)
                self.assertEqual(self.copy(), "")
        for path in (None, "", 5):
            with self.subTest(path=path):
                self.assertEqual(mirror({"transcript_path": path}, str(self.state)), "")


class TestRefresh(CopyCase):
    def test_appended_rows_are_added_without_rewriting_earlier_ones(self) -> None:
        self.add(meta("root-1"), user("One."), assistant("A."), usage(10))
        before = Path(self.copy()).read_bytes()
        self.add(user("Two."), assistant("B."))
        last = self.rows()[-1]
        self.assertTrue(Path(self.copy()).read_bytes().startswith(before))
        # waiting for its own count, it carries the last one known
        self.assertEqual((words(last), last["message"]["usage"]["input_tokens"]), ("B.", 10))
        self.add(usage(50))
        self.assertEqual(self.rows()[-1]["message"]["usage"]["input_tokens"], 50)
        self.assertEqual(self.said(), ["One.", "A.", "Two.", "B."])

    def test_a_row_refreshed_twice_while_waiting_is_not_written_twice(self) -> None:
        self.add(meta("root-1"), user("One."), assistant("A."), usage(10))
        self.copy()
        self.add(user("Two."), assistant("B."))
        self.copy()
        self.copy()
        self.add(usage(50))
        self.assertEqual(self.said().count("B."), 1)

    def test_a_replaced_log_is_rebuilt_from_the_start(self) -> None:
        self.add(meta("root-1"), user("Old."), assistant("A."), usage(10))
        self.copy()
        self.replace(meta("root-1"), user("New."))
        self.assertEqual(self.said(), ["New."])

    def test_a_log_that_changed_far_from_its_start_is_rebuilt_even_when_it_grew(self) -> None:
        start = [meta("root-1"), *(user(f"Kept {n}. {'x' * 200}") for n in range(30))]
        self.add(*start, *(user(f"Old {n}.") for n in range(10)))
        self.copy()
        self.replace(*start, *(user(f"New {n}. {'y' * 200}") for n in range(20)))
        said = self.said()
        self.assertEqual([text.split()[0] for text in said], ["Kept"] * 30 + ["New"] * 20)

    def test_a_row_still_being_written_is_read_once_it_is_whole(self) -> None:
        line = json.dumps(user("Two é."), ensure_ascii=False).encode() + b"\n"
        for cut in (1, len(line) // 2, line.index("é".encode()) + 1, len(line) - 1):
            with self.subTest(cut=cut):
                self.replace(meta("root-1"), user("One."))
                with self.log.open("ab") as log:
                    log.write(line[:cut])
                self.assertEqual(self.said(), ["One."])
                with self.log.open("ab") as log:
                    log.write(line[cut:])
                self.assertEqual(self.said(), ["One.", "Two é."])

    def test_a_log_there_was_no_time_to_finish_is_continued_by_the_next_call(self) -> None:
        self.add(meta("root-1"), user("One."), user("Two."))
        copies = [self.copy(seconds=0) for _ in range(4)]  # one row each, then the end
        self.assertEqual(copies, ["", "", "", str(self.state / "root-1.jsonl")])
        self.assertEqual(self.said(), ["One.", "Two."])

    def test_a_hook_reading_the_copy_never_finds_rows_gone(self) -> None:
        self.add(meta("root-1"), *(assistant(f"{n} {'x' * 2000}") for n in range(100)))
        path, counts, done = Path(self.copy()), [], threading.Event()

        def read() -> None:
            while not done.is_set():
                counts.append(path.read_bytes().count(b"\n"))

        reader = threading.Thread(target=read)
        reader.start()
        for n in range(50):
            self.add(assistant(str(n)))
            self.copy()
        done.set()
        reader.join()
        self.assertGreaterEqual(min(counts), 100)


class TestOddLogs(CopyCase):
    def test_a_line_that_cannot_be_read_costs_only_itself(self) -> None:
        odd = row("response_item", {"type": "message", "role": "user", "content": 5})
        count = row("event_msg", {"type": "token_count", "info": 5})
        texts = ("not json", "5", "[1]", "null", "", "[" * 100_000, b"\xff\xfe\x00")
        for line in (*texts, row("response_item", None), odd, count):
            with self.subTest(line=line[:20] if isinstance(line, (str, bytes)) else line):
                self.replace(meta("root-1"), user("One."), line, user("Two."))
                self.assertEqual(self.said(), ["One.", "Two."])

    def test_a_row_may_be_nested_as_deep_as_it_likes(self) -> None:
        """Somewhere here lies a row that Python can read but not write again."""
        for depth in range(900, 1010):
            with self.subTest(depth=depth):
                nested = f'{{"a": {"[" * depth}{"]" * depth}}}'
                self.replace(meta("root-1"), user("One."), call("tool", nested), user("Two."))
                said = self.said()
                self.assertEqual((said[0], said[-1]), ("One.", "Two."))

    def test_text_that_is_not_utf_8_is_kept_as_far_as_it_goes(self) -> None:
        latin = json.dumps(user("caf~")).encode().replace(b"~", b"\xe9")
        self.add(meta("root-1"), latin, user("half \ud83d"))
        self.assertEqual(self.said(), ["caf\ufffd", "half \ud83d"])

    def test_a_row_longer_than_the_limit_is_left_out(self) -> None:
        with mock.patch.object(transcript, "MAX_LINE", 1000):
            for length in (1000, 5000):
                with self.subTest(length=length):
                    self.replace(meta("root-1"), user("One."), user("x" * length), user("Two."))
                    self.assertEqual(self.said(), ["One.", "Two."])

    def test_a_log_larger_than_the_limit_is_not_copied(self) -> None:
        self.add(meta("root-1"), user("One."))
        with mock.patch.object(transcript, "MAX_LOG", 100):
            self.assertEqual(self.copy(), "")

    def test_an_unsafe_session_id_is_not_used_as_a_file_name(self) -> None:
        for own in ("..", ".", "", "a/b", "/etc/x", "a\n", "a\0b", "x" * 129):
            with self.subTest(own=own):
                self.replace(meta(own), user("x"))
                self.assertEqual(self.copy(), "")
                self.replace(meta(own, "root-1", "root-1"), brief("x"))
                self.assertEqual(self.copy(), "")
        self.assertFalse(self.state.exists())


class TestTheFilesItKeeps(CopyCase):
    def setUp(self) -> None:
        super().setUp()
        self.add(meta("root-1"), user("One."))

    def test_they_are_for_their_owner_alone(self) -> None:
        sub = self.folder / "sub.jsonl"
        self.add(meta("sub-2", "root-1", "root-1"), brief("go"), log=sub)
        self.copy(sub)
        copy = Path(self.copy())
        copy.chmod(0o644)  # as a copy may be that was made some other way
        self.copy()
        kept = [path for path in self.state.rglob("*") if path.is_file()]
        self.assertEqual(len(kept), 6)
        self.assertEqual({path.stat().st_mode & 0o777 for path in kept}, {0o600})
        folders = (self.state, self.state / ".state", self.state / "root-1" / "subagents")
        self.assertEqual({path.stat().st_mode & 0o777 for path in folders}, {0o700})

    def test_a_damaged_sidecar_means_a_new_copy_not_none(self) -> None:
        self.copy()
        good = json.loads(self.mark("root-1.json").read_text())
        odd: list[object] = [None, "x", -1, float("inf"), [], {"root": "x"}]
        damaged = [json.dumps({**good, field: value}) for field in good for value in odd]
        damaged += [json.dumps({**good, field: None}).replace(field, "other") for field in good]
        for text in ("", "[]", "null", "{}", "[" * 100_000, "\ufeff{}", *damaged):
            with self.subTest(text=text[:200]):
                self.mark("root-1.json").write_text(text)
                self.assertEqual(self.said(), ["One."])

    def test_a_copy_that_is_gone_or_cut_short_is_made_again(self) -> None:
        copy = Path(self.copy())
        copy.write_bytes(copy.read_bytes()[:10])
        self.assertEqual(self.said(), ["One."])
        copy.unlink()
        self.assertEqual(self.said(), ["One."])

    def test_a_link_in_the_place_of_a_file_is_not_followed(self) -> None:
        theirs = Path(self.write("theirs.txt", "keep me"))
        self.mark("").mkdir(parents=True)
        for link in (
            self.state / "root-1.jsonl",
            self.mark("root-1.lock"),
            self.mark("root-1.json.new"),
        ):
            with self.subTest(link=link.name):
                link.unlink(missing_ok=True)
                link.symlink_to(theirs)
                self.assertEqual(self.copy(), "")
                self.assertEqual(theirs.read_text(), "keep me")
                link.unlink()

    def test_a_folder_behind_a_link_is_not_written_to(self) -> None:
        theirs = self.folder / "theirs" / "subagents"
        theirs.mkdir(parents=True)
        self.state.mkdir()
        (self.state / "root-1").symlink_to(theirs.parent)
        self.replace(meta("sub-2", "root-1", "root-1"), brief("go"))
        self.assertEqual(self.copy(), "")
        self.assertEqual(list(theirs.iterdir()), [])

    def test_the_state_folder_itself_may_be_a_link(self) -> None:
        disk = self.folder / "disk"
        disk.mkdir()
        self.state.symlink_to(disk)
        self.assertEqual(self.copy(), str(self.state / "root-1.jsonl"))
        self.assertTrue((disk / "root-1.jsonl").exists())

    @unittest.skipIf(os.geteuid() == 0, "root may write everywhere")
    def test_a_state_folder_that_cannot_be_written_gives_no_copy(self) -> None:
        self.state.mkdir(mode=0o500)
        self.assertEqual(self.copy(), "")

    def test_hooks_get_a_full_path_whatever_the_state_folder_is_called(self) -> None:
        before = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, before)
        payload = {"transcript_path": "rollout.jsonl"}
        self.assertEqual(mirror(payload, "state"), str(self.state / "root-1.jsonl"))

    def test_without_a_state_folder_they_go_where_state_belongs(self) -> None:
        payload = {"transcript_path": str(self.log)}
        for env, folder in (
            ({"XDG_STATE_HOME": str(self.folder / "xdg")}, self.folder / "xdg"),
            ({"XDG_STATE_HOME": "", "HOME": str(self.folder)}, self.folder / ".local" / "state"),
        ):
            with self.subTest(env=env), mock.patch.dict(os.environ, env):
                own = folder / "codex-hook-bridge" / "transcripts"
                self.assertEqual(mirror(payload), str(own / "root-1.jsonl"))


class TestLocks(CopyCase):
    def setUp(self) -> None:
        super().setUp()
        self.add(meta("root-1"), user("One."))
        self.copy()

    def test_a_copy_another_run_is_refreshing_is_waited_for_and_then_used_as_it_is(self) -> None:
        self.add(user("Two."))
        copy = self.state / "root-1.jsonl"
        with self.mark("root-1.lock").open("ab") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            started = time.monotonic()
            self.assertEqual(self.copy(seconds=0.3), str(copy))
            self.assertLess(time.monotonic() - started, 3)
            self.assertNotIn(b"Two.", copy.read_bytes())
            threading.Timer(0.2, fcntl.flock, (held, fcntl.LOCK_UN)).start()
            self.assertEqual(self.said(), ["One.", "Two."])
            fcntl.flock(held, fcntl.LOCK_EX)
            copy.unlink()
            self.assertEqual(self.copy(seconds=0), "")

    def test_a_disk_without_locks_gives_no_copy_and_costs_no_time(self) -> None:
        started = time.monotonic()
        with mock.patch.object(fcntl, "flock", side_effect=OSError(errno.ENOTSUP, "no locks")):
            self.assertEqual(self.copy(), "")
        self.assertLess(time.monotonic() - started, 2)

    def test_a_lock_on_a_file_that_was_just_cleaned_up_holds_nothing(self) -> None:
        lock, real = self.mark("root-1.lock"), fcntl.flock

        def flock(file: int, how: int) -> None:
            lock.unlink()
            lock.touch()
            real(file, how)

        with mock.patch.object(fcntl, "flock", flock):
            self.assertEqual(self.copy(), "")


class TestCleanUp(CopyCase):
    """Copies go once they have not been written for 30 days, and nothing else ever does."""

    def setUp(self) -> None:
        super().setUp()
        old, sub = self.folder / "old.jsonl", self.folder / "sub.jsonl"
        self.add(meta("old-1"), user("hi"), log=old)
        self.add(meta("sub-2", "old-1", "old-1"), brief("go"), log=sub)
        self.old, self.sub = Path(self.copy(old)), Path(self.copy(sub))
        self.sidecar = self.mark("old-1.json")
        self.add(meta("root-1"), user("hi"))

    def files(self) -> set[str]:
        return {str(path) for path in self.folder.rglob("*")}

    def age(self, *paths: Path) -> None:
        """Make files, or everything kept so far, look a month old."""
        for path in paths or (self.old, self.sub, *self.mark("").iterdir()):
            os.utime(path, (MONTH_AGO, MONTH_AGO))

    def assert_kept(self) -> None:
        """Refresh another copy, which cleans up, and fail if a file has gone."""
        before = self.files()
        self.assertTrue(self.copy())
        self.assertEqual(before - self.files(), set())

    def test_copies_the_bridge_wrote_go_after_30_days_untouched(self) -> None:
        self.age()
        self.copy()
        self.assertFalse(self.old.exists())
        self.assertFalse((self.state / "old-1").exists())
        kept = sorted(path.name for path in self.mark("").iterdir())
        self.assertEqual(kept, ["root-1.json", "root-1.lock"])
        self.assertTrue((self.state / "root-1.jsonl").exists())

    def test_copies_that_others_may_read_are_closed_to_them(self) -> None:
        theirs = Path(self.write("state/.state/theirs.json", {"writer": "another"}))
        kept = [self.old, self.sub, *self.mark("").iterdir()]
        for path in kept:
            path.chmod(0o644)  # as 0.1.0 left them
        self.copy()
        modes = {path.name: path.stat().st_mode & 0o777 for path in kept}
        self.assertEqual(modes.pop(theirs.name), 0o644)
        self.assertEqual(set(modes.values()), {0o600})

    def test_files_the_bridge_did_not_write_stay(self) -> None:
        for name in (
            "state/notes/old.json",
            "state/journal.jsonl",
            "state/.state/keep.json",
            "state/proj/subagents/agent-a.jsonl",
        ):
            self.age(Path(self.write(name, "{}\n")))
        self.assert_kept()

    def test_a_copy_written_less_than_30_days_ago_stays(self) -> None:
        self.age(*self.mark("").iterdir())
        self.assert_kept()

    def test_a_copy_another_run_is_using_stays(self) -> None:
        self.age()
        with self.mark("old-1.lock").open("ab") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.copy()
        self.assertTrue(self.old.exists())
        self.assertFalse(self.sub.exists())

    def test_a_sidecar_that_was_changed_cannot_name_another_file(self) -> None:
        theirs = Path(self.write("theirs/agent-x.jsonl", "keep me"))
        beside = Path(self.write("state/journal.jsonl", "keep me"))
        good = json.loads(self.sidecar.read_text())
        changes: list[dict[str, object]] = [
            {"writer": "someone else"},
            {"dest": str(theirs)},
            {"dest": str(beside)},
            {"dest": f"{self.state}/x/../old-1.jsonl"},
            {"dest": 5},
            {"st": None},
            {"st": {**good["st"], "root": "journal"}},
            {"st": {**good["st"], "root": "journal"}, "dest": str(beside)},
            {"st": {**good["st"], "root": "../theirs"}, "dest": str(theirs)},
            {"st": {**good["st"], "sub": True}, "dest": str(theirs)},
        ]
        for change in changes:
            with self.subTest(change=change):
                self.sidecar.write_text(json.dumps({**good, **change}))
                self.age(self.old, self.sidecar, theirs, beside)
                self.assert_kept()

    def test_a_file_behind_a_linked_folder_stays(self) -> None:
        theirs = self.folder / "theirs"
        (self.state / "old-1").rename(theirs)
        (self.state / "old-1").symlink_to(theirs)
        self.age()
        self.copy()
        self.assertTrue((theirs / "subagents" / self.sub.name).exists())

    def test_a_folder_with_another_file_in_it_stays(self) -> None:
        note = Path(self.write("state/old-1/subagents/note.txt", "keep me"))
        self.age()
        self.copy()
        self.assertFalse(self.sub.exists())
        self.assertTrue(note.exists())

    def test_what_is_kept_beside_a_copy_goes_even_when_the_copy_has_gone(self) -> None:
        self.old.unlink()
        self.age(*self.mark("").iterdir())
        self.copy()
        self.assertFalse(self.sidecar.exists())


if __name__ == "__main__":
    unittest.main()
