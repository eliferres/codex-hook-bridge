"""Hooks as processes: what goes in, what comes out, and what happens to the ones that misbehave."""

from __future__ import annotations

import os
import resource
import signal
import sys
import time
import unittest
from contextlib import suppress
from unittest import mock

from scratch import ScratchCase

from codex_hook_bridge import runner
from codex_hook_bridge.runner import Ending, HookRunner, Job


def shell(command: str, payload: bytes = b"", timeout: float = 60) -> Job:
    return Job(["/bin/sh", "-c", command], payload, timeout)


def run(*jobs: Job, budget: float = 20) -> dict[int, Ending]:
    return HookRunner(dict(os.environ), time.monotonic() + budget).run(jobs)


class TestInputAndOutput(ScratchCase):
    def test_a_hook_ends_with_its_exit_code_and_both_streams(self) -> None:
        endings = run(shell("cat; echo why >&2; exit 3", b"payload"))
        self.assertEqual(endings, {0: Ending(3, "payload", "why\n")})

    def test_a_payload_larger_than_a_pipe_arrives_whole(self) -> None:
        self.assertEqual(run(shell("wc -c", b"x" * 1_000_000))[0].stdout.strip(), "1000000")

    def test_a_hook_need_not_read_its_payload(self) -> None:
        for command in ("exit 2", "exec <&-; sleep 0.2; exit 2"):
            with self.subTest(command=command):
                self.assertEqual(run(shell(command, b"x" * 1_000_000))[0].exit_code, 2)

    def test_a_pipe_that_is_not_ready_after_all_is_tried_again(self) -> None:
        real, busy = os.write, [BlockingIOError(), None]

        def write(pipe: int, data: bytes) -> int:
            error = busy.pop() if busy else None
            if error:
                raise error
            return real(pipe, data)

        with mock.patch.object(os, "write", write):
            self.assertEqual(run(shell("cat", b"x" * 300_000))[0].stdout, "x" * 300_000)
        self.assertEqual(busy, [])

    def test_output_past_the_limit_is_dropped_and_said_to_be(self) -> None:
        with mock.patch.object(runner, "MAX_OUTPUT", 10):
            endings = run(
                shell("printf 0123456789"), shell("printf 0123456789a; echo 12345678901 >&2")
            )
        self.assertEqual(endings[0], Ending(0, "0123456789"))
        self.assertEqual(endings[1], Ending(0, "0123456789", "1234567890", cut=True))

    def test_output_need_not_be_utf_8(self) -> None:
        self.assertEqual(run(shell(r"printf '\377ok'"))[0].stdout, "\ufffdok")

    def test_a_byte_order_mark_is_not_part_of_the_output(self) -> None:
        self.assertEqual(run(shell(r"printf '\357\273\277{}'"))[0].stdout, "{}")


class TestChildrenLeftBehind(ScratchCase):
    def test_what_one_says_after_the_hook_has_ended_is_heard(self) -> None:
        endings = run(
            Job(["bash", "-c", f"exec > >(tee -a {self.folder}/log); echo said"], b"", 60),
            shell("(sleep 0.3; echo said) &"),
            shell("(sleep 0.3; echo why >&2) & exit 2"),
        )
        said = Ending(0, "said\n")
        self.assertEqual(endings, {0: said, 1: said, 2: Ending(2, "", "why\n")})

    def check_not_waited_for_long(self, child: str, timeout: float) -> None:
        pid = self.folder / "pid"
        started = time.monotonic()
        ending = run(shell(f"{child} & echo $! >{pid}; echo said; exit 2", timeout=timeout))[0]
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual((ending.exit_code, ending.left_open), (2, True))
        self.assertIn("said\n", ending.stdout)
        with suppress(ProcessLookupError):  # it is left alone, but may have ended by itself
            os.kill(int(pid.read_text()), signal.SIGKILL)

    def test_one_that_stays_with_the_output_open_is_not_waited_for_long(self) -> None:
        with mock.patch.object(runner, "LINGER", 0.2):
            for child in ("sleep 20", "yes"):
                with self.subTest(child=child):
                    self.check_not_waited_for_long(child, timeout=60)

    def test_nor_past_the_timeout_of_the_hook(self) -> None:
        self.check_not_waited_for_long("sleep 20", timeout=2)


class TestHooksThatDoNotEnd(ScratchCase):
    def assert_gone(self, name: str) -> None:
        """Fail if the process whose id a hook wrote down is still running."""
        pid = int((self.folder / name).read_text())
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.02)
        self.fail(f"process {pid} is still running")

    def test_a_hook_past_its_timeout_is_stopped_with_what_it_started(self) -> None:
        own, child = self.folder / "own", self.folder / "child"
        command = f"trap '' TERM; echo $$ >{own}; sleep 20 & echo $! >{child}; wait"
        started = time.monotonic()
        endings = run(shell(command, timeout=0.5), shell("exit 2"))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(endings, {0: Ending(problem="timed out"), 1: Ending(2)})
        self.assert_gone("own")
        self.assert_gone("child")

    def test_a_child_that_left_the_hook_s_group_cannot_hold_up_its_end(self) -> None:
        away = f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(4)'"
        started = time.monotonic()
        endings = run(shell(f"{away} & sleep 20", timeout=0.5))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(endings, {0: Ending(problem="timed out")})

    def test_a_hook_still_running_at_the_deadline_has_timed_out(self) -> None:
        started = time.monotonic()
        self.assertEqual(run(shell("yes"), budget=0.5), {0: Ending(problem="timed out")})
        self.assertLess(time.monotonic() - started, 5)

    def test_a_hook_that_closes_its_output_is_still_waited_for(self) -> None:
        self.assertEqual(run(shell("exec >&- 2>&-; sleep 0.3; exit 2"))[0].exit_code, 2)

    def test_an_interrupt_stops_the_hooks_and_keeps_the_answers_so_far(self) -> None:
        for name in ("INT", "TERM", "HUP"):
            with self.subTest(signal=name):
                number = signal.Signals[f"SIG{name}"]
                before = signal.getsignal(number)
                hooks = HookRunner(dict(os.environ), time.monotonic() + 20)
                stopper = f"echo $$ >{self.folder}/own; sleep 0.5; kill -{name} $PPID; sleep 20"
                self.assertEqual(hooks.run([shell("exit 2"), shell(stopper)]), {0: Ending(2)})
                self.assertTrue(hooks.interrupted)
                self.assertEqual(signal.getsignal(number), before)
                self.assert_gone("own")


class TestHooksThatDoNotStart(unittest.TestCase):
    def test_a_program_that_cannot_run_is_named_and_the_others_still_run(self) -> None:
        endings = run(
            Job(["/no/such/program"], b"", 60),
            Job(["/bin/sh", "-c", "a\0b"], b"", 60),
            shell("exit 2"),
        )
        self.assertEqual(endings[0].problem, "could not start: No such file or directory")
        self.assertEqual(endings[1].problem, "could not start: embedded null byte")
        self.assertEqual(endings[2], Ending(2))

    def test_more_hooks_than_there_are_descriptors_take_turns(self) -> None:
        used = len(os.listdir("/dev/fd"))
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (used + 20, hard))
        try:
            endings = run(*[shell(f"exit {code}") for code in range(40)])
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        self.assertEqual([endings[place].exit_code for place in range(40)], list(range(40)))


class TestTurns(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(runner, "MAX_RUNNING", 2)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_hooks_past_the_limit_start_as_others_end(self) -> None:
        endings = run(*[shell(f"exit {code}") for code in range(7)])
        self.assertEqual([endings[place].exit_code for place in range(7)], list(range(7)))

    def test_a_hook_whose_turn_never_came_is_missing(self) -> None:
        endings = run(shell("sleep 20"), shell("sleep 20"), shell("exit 2"), budget=0.5)
        self.assertEqual(sorted(endings), [0, 1])

    def test_a_hook_cut_short_because_it_had_to_wait_is_missing_not_timed_out(self) -> None:
        endings = run(shell("exit 0"), shell("exit 0"), shell("sleep 20; exit 2"), budget=0.7)
        self.assertEqual(sorted(endings), [0, 1])

    def test_a_hook_that_had_to_wait_still_has_a_timeout_of_its_own(self) -> None:
        endings = run(shell("exit 0"), shell("exit 0"), shell("sleep 20", timeout=0.2))
        self.assertEqual(endings[2], Ending(problem="timed out"))


if __name__ == "__main__":
    unittest.main()
