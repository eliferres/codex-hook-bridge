"""Run hooks side by side and tell how each one ended.

One thread moves all the bytes, so a hook that never reads its input, writes without end or leaves
a child holding its output cannot keep the others' answers from arriving.
"""

from __future__ import annotations

import errno
import math
import os
import selectors
import signal
import subprocess
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from functools import partial
from typing import Callable, NamedTuple

MAX_RUNNING = 64  # hooks at once; each holds three descriptors, and macOS allows a process 256
MAX_OUTPUT = 16 * 1024 * 1024  # bytes kept of each stream; a hook may write without end
PIPE_SIZE = 1024 * 1024  # bytes; no pipe holds more, so one read empties it
LINGER = 10.0  # seconds that a child may keep a hook's output open after it, as in Claude Code
SHORTEST_PAUSE, LONGEST_PAUSE = 0.001, 0.05  # seconds between two looks at which hooks have ended
INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
# The machine is short of something for now; the same start may work once a hook has ended.
SHORTAGES = (errno.EMFILE, errno.ENFILE, errno.EAGAIN, errno.ENOMEM)
TIMED_OUT = "timed out"


class Job(NamedTuple):
    """One hook to run."""

    argv: list[str]
    payload: bytes  # what it reads on stdin
    timeout: float  # seconds it may take once started


class Ending(NamedTuple):
    """How one hook ended."""

    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    cut: bool = False  # stdout is only the first MAX_OUTPUT bytes of what it wrote
    left_open: bool = False  # a child still held its output when the wait for that was over
    problem: str = ""  # it timed out or could not start, so the rest says nothing


def _spawn(
    argv: list[str], env: dict[str, str]
) -> tuple[subprocess.Popen[bytes], tuple[int, int, int]]:
    """Start a program; return it with the bridge's ends of its stdin, stdout and stderr."""
    pipes: list[int] = []
    try:
        for _ in range(3):
            pipes += os.pipe()
        its_stdin, stdin, stdout, its_stdout, stderr, its_stderr = pipes
        process = subprocess.Popen(
            argv,
            stdin=its_stdin,
            stdout=its_stdout,
            stderr=its_stderr,
            env=env,
            start_new_session=True,  # a process group of its own, so that all of it can be stopped
        )
    except (OSError, ValueError):
        for pipe in pipes:
            os.close(pipe)
        raise
    for pipe in (its_stdin, its_stdout, its_stderr):
        os.close(pipe)
    for pipe in (stdin, stdout, stderr):
        os.set_blocking(pipe, False)
    return process, (stdin, stdout, stderr)


class _Hook:
    """A hook that is running."""

    def __init__(
        self, job: Job, env: dict[str, str], deadline: float, selector: selectors.BaseSelector
    ) -> None:
        self._process, (stdin, stdout, stderr) = _spawn(job.argv, env)
        self._deadline = min(deadline, time.monotonic() + job.timeout)
        self._heard_until = self._deadline  # sooner, once it has ended
        self._selector = selector
        self._unsent = memoryview(job.payload)
        self._stdout, self._stderr = bytearray(), bytearray()
        self._receivers = {
            stdout: partial(self._receive, stdout, self._stdout),
            stderr: partial(self._receive, stderr, self._stderr),
        }
        self._open: set[int] = set()
        self._watch(stdin, selectors.EVENT_WRITE, partial(self._send, stdin))
        for pipe, receive in self._receivers.items():
            self._watch(pipe, selectors.EVENT_READ, receive)

    def _watch(self, pipe: int, event: int, when_ready: Callable[[], None]) -> None:
        self._selector.register(pipe, event, when_ready)
        self._open.add(pipe)

    def _close(self, *pipes: int) -> None:
        for pipe in pipes:
            self._selector.unregister(pipe)
            self._open.remove(pipe)
            os.close(pipe)

    def _send(self, pipe: int) -> None:
        try:
            sent = os.write(pipe, self._unsent)
        except BlockingIOError:
            return
        except OSError:  # the hook has closed its stdin; it need not read any of this
            sent = len(self._unsent)
        self._unsent = self._unsent[sent:]
        if not self._unsent:
            self._close(pipe)

    def _receive(self, pipe: int, kept: bytearray) -> None:
        try:
            data = os.read(pipe, PIPE_SIZE)
        except BlockingIOError:
            return
        kept += data[: MAX_OUTPUT + 1 - len(kept)]
        if not data:
            self._close(pipe)

    def ending(self, now: float) -> Ending | None:
        """Return how the hook ended, or None while it may go on."""
        exit_code = self._process.poll()
        if exit_code is None and now < self._deadline:
            return None
        if exit_code is None:
            self.stop()
            return Ending(problem=TIMED_OUT)
        # A child may still have to pass its answer on, as the tee of `exec > >(tee -a log)` does.
        # One that stays holds the output open for as long as it likes, so the wait has an end.
        self._heard_until = min(self._heard_until, now + LINGER)
        for pipe, receive in self._receivers.items():
            if pipe in self._open:
                receive()
        left_open = not self._open.isdisjoint(self._receivers)
        if left_open and now < self._heard_until:
            return None
        self._close(*self._open)
        return Ending(
            exit_code,
            # A byte order mark in front would hide that the output is JSON.
            self._stdout[:MAX_OUTPUT].decode("utf-8-sig", "replace"),
            self._stderr[:MAX_OUTPUT].decode("utf-8", "replace"),
            cut=len(self._stdout) > MAX_OUTPUT,
            left_open=left_open,
        )

    def stop(self) -> None:
        """Kill the hook and what it started."""
        with suppress(OSError):
            os.killpg(self._process.pid, signal.SIGKILL)
        with suppress(subprocess.TimeoutExpired):
            self._process.wait(1)
        self._close(*self._open)


class HookRunner:
    """Runs the hooks of one call. For the main thread only, because it handles signals."""

    def __init__(self, env: dict[str, str], deadline: float) -> None:
        """Prepare to run hooks in this environment until the deadline, a time.monotonic() value."""
        self.interrupted = False
        self._env = env
        self._deadline = deadline
        self._selector = selectors.PollSelector()  # unlike kqueue, it needs no descriptor
        self._running: dict[int, _Hook] = {}
        self._endings: dict[int, Ending] = {}
        self._queueing = False  # whether the jobs still to start had to wait for a turn

    def run(self, jobs: Iterable[Job]) -> dict[int, Ending]:
        """Run the jobs, and return how each one ended by its place among them.

        A job is missing from the result when it did not get to answer: the deadline came before
        its turn or soon after it, or an interrupt cut it short. A signal that would end the bridge
        ends the run instead, because the refusals so far still have to get out and no hook may be
        left running.
        """
        with self._noting_interrupts():
            try:
                self._work(enumerate(jobs))
            finally:
                for hook in self._running.values():
                    hook.stop()
        return self._endings

    @contextmanager
    def _noting_interrupts(self) -> Iterator[None]:
        def note(*_: object) -> None:
            self.interrupted = True

        before = {number: signal.signal(number, note) for number in INTERRUPTS}
        try:
            yield
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)

    def _work(self, waiting: Iterator[tuple[int, Job]]) -> None:
        up_next = next(waiting, None)
        pause = SHORTEST_PAUSE
        while up_next or self._running:
            now = time.monotonic()
            self._collect(now)
            if self.interrupted or now >= self._deadline:
                return
            while up_next and len(self._running) < MAX_RUNNING and self._start(*up_next):
                up_next = next(waiting, None)
            self._queueing = True
            ready = self._selector.select(pause)
            for key, _ in ready:
                key.data()
            pause = SHORTEST_PAUSE if ready else min(2 * pause, LONGEST_PAUSE)

    def _collect(self, now: float) -> None:
        for index, hook in list(self._running.items()):
            ending = hook.ending(now)
            if ending:
                self._endings[index] = ending
                del self._running[index]

    def _start(self, index: int, job: Job) -> bool:
        """Start a job, and return False when it has to wait for another to end."""
        # One that had to wait has less than its time when the deadline comes. To call it timed
        # out then would be to let the call go ahead because the bridge was busy.
        deadline = math.inf if self._queueing else self._deadline
        try:
            self._running[index] = _Hook(job, self._env, deadline, self._selector)
        except (OSError, ValueError) as error:
            if isinstance(error, OSError) and error.errno in SHORTAGES:
                return False
            reason = error.strerror if isinstance(error, OSError) else error
            self._endings[index] = Ending(problem=f"could not start: {reason}")
        return True
