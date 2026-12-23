"""A limit on the time a piece of work may take."""

from __future__ import annotations

import signal
import time
import unittest

from codex_hook_bridge.timelimit import OutOfTime, time_limit


class TestTimeLimit(unittest.TestCase):
    def setUp(self) -> None:
        self.before = signal.getsignal(signal.SIGALRM)

    def tearDown(self) -> None:
        self.assertEqual(signal.getsignal(signal.SIGALRM), self.before)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_work_that_takes_longer_is_cut_short(self) -> None:
        for seconds in (0.1, 0, -5):
            with self.subTest(seconds=seconds):
                started = time.monotonic()
                with self.assertRaises(OutOfTime), time_limit(seconds):
                    time.sleep(10)
                self.assertLess(time.monotonic() - started, 5)

    def test_the_work_cannot_take_it_for_a_failure_of_its_own(self) -> None:
        def work() -> str:
            try:
                time.sleep(10)
            except Exception:
                return "carried on"
            return "slept"

        with self.assertRaises(OutOfTime), time_limit(0.1):
            self.fail(work())

    def test_work_inside_the_limit_is_left_alone(self) -> None:
        for seconds in (10, 1e300):
            with self.subTest(seconds=seconds), time_limit(seconds):
                time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
