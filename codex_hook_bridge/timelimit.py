"""A limit on the time a piece of work may take."""

from __future__ import annotations

import signal
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NoReturn

LONGEST = 100_000_000.0  # seconds; macOS refuses to set a longer timer


class OutOfTime(BaseException):
    """The work took too long.

    Not an Exception, so that nothing inside the work can take it for a failure of its own.
    """


def _ring(*_: object) -> NoReturn:
    raise OutOfTime


@contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Raise OutOfTime in the block once it has run for this long. For the main thread only."""
    before = signal.signal(signal.SIGALRM, _ring)
    signal.setitimer(signal.ITIMER_REAL, min(max(seconds, 0.001), LONGEST))  # 0 would mean none
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
