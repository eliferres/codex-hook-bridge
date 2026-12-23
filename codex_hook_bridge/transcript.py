"""Keep a Claude Code shaped copy of a Codex session log, for hooks that read `transcript_path`.

The copy grows with the log. A sidecar file remembers how far the log has been read, and each
refresh converts only the rows after that. An assistant row is final once the token count for its
response has arrived; rows still waiting for one are written again on the next refresh. A log that
was cut short or replaced is converted from the start.

The copies hold what was said in a session, so only their owner can read them. Those the bridge
wrote are removed, with their sidecars and locks, once they go 30 days unwritten.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any, BinaryIO, NamedTuple

from .jsontext import parse_json
from .rollout import Row, Session, convert

MAX_LINE = 1024 * 1024  # bytes; a longer row is skipped, never parsed
MAX_LOG = 200 * 1024 * 1024  # bytes; a larger log is not copied
MAX_WAIT = 5.0  # seconds a refresh may take, waiting for another one of the same log included
KEEP_FOR = 30 * 86400  # seconds a copy may go unwritten before a later write removes it
PROBE = 4096  # bytes before the place reached in a log, which tell whether it is still the same log
WRITER = "codex-hook-bridge"  # in every sidecar: proof that the bridge wrote the copy it names
SAFE_ID = re.compile(r"(?!\.+$)[A-Za-z0-9._-]{1,128}")  # all dots would be a way out of the folder
# Row types only a Claude Code transcript has: a log with one of them needs no copy.
CLAUDE_TYPES = ("user", "assistant", "system", "summary", "attachment", "file-history-snapshot")


class _Copy(NamedTuple):
    """The files the bridge keeps for one session log."""

    path: str
    sidecar: str
    lock: str


class _Progress(NamedTuple):
    """How far a copy has come."""

    session: Session
    offset: int = 0  # bytes of the log read for good
    size: int = 0  # bytes of the copy that are final
    probe: str = ""  # hash of the log's last bytes before the offset


def default_state_dir() -> str:
    """Return $XDG_STATE_HOME/codex-hook-bridge/transcripts, ~/.local/state when that is unset."""
    home = os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(
        os.environ.get("XDG_STATE_HOME") or home, "codex-hook-bridge", "transcripts"
    )


def _copy_files(state_dir: str, root: str, own: str, sub: bool) -> _Copy | None:
    """Return where the copy of a log goes, or None when an id is not safe in a file name.

    A subagent's copy sits where Claude Code puts a subagent's transcript.
    """
    if not (SAFE_ID.fullmatch(root) and SAFE_ID.fullmatch(own)):
        return None
    path, key = os.path.join(state_dir, f"{root}.jsonl"), root
    if sub:
        path = os.path.join(state_dir, root, "subagents", f"agent-{own}.jsonl")
        key = f"{root}.agent-{own}"
    sidecar = os.path.join(state_dir, ".state", f"{key}.json")
    return _Copy(path, sidecar, os.path.join(state_dir, ".state", f"{key}.lock"))


def _in_place(state_dir: str, copy: _Copy) -> bool:
    """Say whether a copy is really inside the state folder, with no link on the way to it.

    The state folder may be a link itself. A link inside it would have the bridge write to, or
    clean up, a file that is not its own.
    """
    own = os.path.join(os.path.realpath(state_dir), os.path.relpath(copy.path, state_dir))
    return os.path.realpath(copy.path) == own


def _first_rows(log: BinaryIO) -> list[Row]:
    rows = []
    for _ in range(5):
        with suppress(ValueError, RecursionError):
            rows.append(parse_json(log.readline(MAX_LINE + 1).decode("utf-8", "replace")))
    return [row for row in rows if isinstance(row, dict)]


def _is_claude(row: Row) -> bool:
    return "payload" not in row and ("sessionId" in row or row.get("type") in CLAUDE_TYPES)


def _identify(first: Row, state_dir: str) -> tuple[Session, _Copy] | None:
    """Read who a Codex log belongs to from its first row; None when it is not a Codex log.

    A subagent's session_id is its root's; its own id is `id`.
    """
    meta = first.get("payload")
    if first.get("type") != "session_meta" or not isinstance(meta, dict):
        return None
    own, parent = str(meta.get("id") or ""), str(meta.get("parent_thread_id") or "")
    root = str(meta.get("session_id") or parent or own)
    sub = bool(parent) and own != root
    copy = _copy_files(state_dir, root, own, sub)
    return (Session(root, sub, cwd=str(meta.get("cwd") or "")), copy) if copy else None


def _private(path: str, flags: int) -> int:
    """Open a file for its owner alone. A link in its place is not followed but refused."""
    descriptor = os.open(path, flags | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.fchmod(descriptor, 0o600)  # it may have been there already
    return descriptor


@contextmanager
def _locked(path: str, stop_at: float) -> Iterator[None]:
    """Hold a lock file; an OSError says it stayed taken, or that this disk has no locks."""
    with open(path, "ab", opener=_private) as file:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= stop_at:
                    raise
                time.sleep(0.02)
        if not os.path.samestat(os.fstat(file.fileno()), os.stat(path)):
            raise FileNotFoundError(path)  # removed with an old copy since this opened it
        yield


def _lines(log: BinaryIO, start: int) -> Iterator[tuple[bytes, int]]:
    """Yield each complete line and the offset after it; b"" stands for a line over MAX_LINE."""
    log.seek(start)
    while True:
        line = log.readline(MAX_LINE + 1)
        too_long = len(line) > MAX_LINE
        while len(line) > MAX_LINE and not line.endswith(b"\n"):
            line = log.readline(MAX_LINE + 1)
        if not line.endswith(b"\n"):
            return  # the end, or the row Codex is still writing: read it whole next time
        yield b"" if too_long else line, log.tell()


def _probe(log: BinaryIO, offset: int) -> str:
    log.seek(max(0, offset - PROBE))
    return hashlib.sha256(log.read(min(offset, PROBE))).hexdigest()


def _saved_progress(log: BinaryIO, copy: _Copy) -> _Progress | None:
    """Return how far a copy has come, or None when it has to be made from the start."""
    try:
        with open(copy.sidecar, encoding="utf-8") as file:
            saved = json.load(file)
        progress = _Progress(
            Session(**saved["st"]), int(saved["offset"]), int(saved["size"]), saved["probe"]
        )
        copied = os.path.getsize(copy.path)
        same_log = progress.probe == _probe(log, progress.offset)
    except Exception:  # missing, or damaged in any way at all: make the copy again
        return None
    known = saved.get("writer") == WRITER and saved.get("dest") == copy.path
    possible = progress.offset >= 0 and 0 <= progress.size <= copied
    return progress if known and same_log and possible else None


def _save_progress(copy: _Copy, progress: _Progress) -> None:
    fresh = f"{copy.sidecar}.new"
    with open(fresh, "w", encoding="utf-8", opener=_private) as file:
        state = {
            "writer": WRITER,
            "dest": copy.path,
            "offset": progress.offset,
            "size": progress.size,
            "probe": progress.probe,
            "st": progress.session._asdict(),
        }
        json.dump(state, file)
    os.replace(fresh, copy.sidecar)


class _Tail:
    """The rows to add to a copy: those that are final, and those that wait for a token count."""

    def __init__(self, start: _Progress) -> None:
        self.final = bytearray()
        self.offset = start.offset  # where the log goes on after the final rows
        self.session = start.session  # as it was there
        self._now = start.session
        self._waiting: list[Row] = []  # an assistant row first, when there are any

    def add(self, line: bytes, end: int) -> None:
        """Convert the log line that ends at this offset."""
        with suppress(ValueError, RecursionError):  # not JSON, so not a row
            entry = parse_json(line.decode("utf-8", "replace"))
            step = convert(entry if isinstance(entry, dict) else {}, self._now)
            self._now = step.session
            if step.row:
                self._waiting.append(step.row)
            if step.counted:
                self._count()
                self._settle(end)
        if not self._waiting or self._waiting[0]["type"] != "assistant":
            self._settle(end)

    def _count(self) -> None:
        for row in self._waiting:
            if row["type"] == "assistant":
                row["message"]["usage"] = self._now.usage

    def _settle(self, end: int) -> None:
        self.final += _encode(self._waiting)
        self._waiting = []
        self.offset, self.session = end, self._now

    def provisional(self) -> bytes:
        """Return the rows still waiting, with the last token count known."""
        if self._now.usage:
            self._count()
        return _encode(self._waiting)


def _encode(rows: list[Row]) -> bytes:
    lines = bytearray()
    for row in rows:
        with suppress(RecursionError):  # nested too deep to write
            # Half of a surrogate pair is not UTF-8; backslashreplace writes it as JSON's escape.
            lines += json.dumps(row, ensure_ascii=False).encode("utf-8", "backslashreplace") + b"\n"
    return bytes(lines)


def _refresh(log: BinaryIO, session: Session, copy: _Copy, stop_at: float) -> bool:
    """Bring a copy up to date, and say whether there was time to get to the end of the log."""
    start = _saved_progress(log, copy) or _Progress(session)
    tail, in_time = _Tail(start), True
    for line, end in _lines(log, start.offset):
        tail.add(line, end)
        in_time = time.monotonic() < stop_at
        if not in_time:
            break
    with open(copy.path, "r+b", opener=_private) as file:
        file.seek(start.size)
        # In one write, and cut to length after it: another hook may be reading the copy.
        file.write(tail.final + tail.provisional())
        file.truncate()
    size = start.size + len(tail.final)
    _save_progress(copy, _Progress(tail.session, tail.offset, size, _probe(log, tail.offset)))
    return in_time


def _refresh_alone(log: BinaryIO, session: Session, copy: _Copy, stop_at: float) -> bool:
    """Refresh a copy while no other run of the bridge does, and say whether it can be used."""
    marks = os.path.dirname(copy.sidecar)
    for folder in (os.path.dirname(marks), marks, os.path.dirname(copy.path)):
        os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        with _locked(copy.lock, stop_at):
            return _refresh(log, session, copy, stop_at)
    except BlockingIOError:
        # Another run is still at it. A copy without the last rows says more to a hook than a log
        # in a shape it cannot read.
        return os.path.isfile(copy.path)


def _written(path: str) -> float:
    """Return when a file was last written; one that is not there counts as very old."""
    try:
        return os.path.getmtime(path)
    except FileNotFoundError:
        return 0.0


def _is_old(*paths: str) -> bool:
    return max(map(_written, paths)) < time.time() - KEEP_FOR


def _is_open(path: str) -> bool:
    """Say whether others than its owner may read a file, as they may those that 0.1.0 wrote."""
    return bool(os.stat(path).st_mode & 0o077)


def _marked_copy(state_dir: str, sidecar: str) -> _Copy | None:
    """Return the copy a sidecar stands for, or None unless it proves the bridge wrote that copy.

    The copy's path is worked out again from the ids and has to be the one the sidecar names, so a
    sidecar somebody has changed cannot point the clean-up at another file.
    """
    try:
        with open(sidecar, encoding="utf-8") as file:
            saved = json.load(file)
        root, sub = saved["st"]["root"], saved["st"]["sub"]
        own = os.path.basename(saved["dest"])[len("agent-") : -len(".jsonl")] if sub else root
        copy = _copy_files(state_dir, root, own, sub)
        named = (saved["writer"], saved["dest"], sidecar)
    except Exception:  # not a sidecar of ours, or damaged: it proves nothing
        return None
    if copy is None or named != (WRITER, copy.path, copy.sidecar):
        return None
    return copy if _in_place(state_dir, copy) else None


def _tidy(state_dir: str) -> None:
    """Remove the copies the bridge wrote that are old, and close the others to everybody else."""
    folder = os.path.join(state_dir, ".state")
    for name in os.listdir(folder):
        sidecar = os.path.join(folder, name)
        copy = None
        if name.endswith(".json") and (_is_old(sidecar) or _is_open(sidecar)):
            copy = _marked_copy(state_dir, sidecar)
        if copy:
            with suppress(OSError), _locked(copy.lock, stop_at=0):  # in use, so in order as well
                _remove_or_close(state_dir, copy)


def _remove_or_close(state_dir: str, copy: _Copy) -> None:
    """Remove a copy whose lock is held or, unless it is old, close it to all but its owner."""
    if not _is_old(copy.sidecar, copy.path):
        os.chmod(copy.path, 0o600)
        os.chmod(copy.sidecar, 0o600)  # last, because it says whether the copy still has to be
        return
    for path in copy:
        with suppress(FileNotFoundError):
            os.remove(path)
    folder = os.path.dirname(copy.path)
    while folder != state_dir:  # a subagent's two folders, which go once they are empty
        os.rmdir(folder)
        folder = os.path.dirname(folder)


def _mirror(given: str, state_dir: str, stop_at: float) -> str:
    source = os.path.abspath(os.path.expanduser(given))
    if not os.path.isfile(source):
        return ""
    with open(source, "rb") as log:
        rows = _first_rows(log)
        found = _identify(rows[0], state_dir) if rows else None
        if found is None:
            return given if any(map(_is_claude, rows)) else ""
        if os.fstat(log.fileno()).st_size > MAX_LOG:
            return ""
        session, copy = found
        usable = _in_place(state_dir, copy) and _refresh_alone(log, session, copy, stop_at)
    with suppress(OSError):
        _tidy(state_dir)
    return copy.path if usable else ""


def mirror(payload: dict[str, Any], state_dir: str | None = None, seconds: float = MAX_WAIT) -> str:
    """Bring the copy of the log at a payload's transcript_path up to date, and return its path.

    A Claude Code transcript comes back as given. "" says there is no copy to use: there is no log,
    it is not a Codex log, or something failed. The hooks then get the original path.
    """
    given = payload.get("transcript_path")
    if not isinstance(given, str) or not given:
        return ""
    folder = state_dir or default_state_dir()
    try:
        return _mirror(given, os.path.abspath(folder), time.monotonic() + min(seconds, MAX_WAIT))
    except Exception:  # a problem with the copy must never break a tool call
        return ""
