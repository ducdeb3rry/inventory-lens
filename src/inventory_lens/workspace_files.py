"""How a Workspace's files are written safely: atomically, and under a write lock the engine
and the Weekly Check share (the Workspace is read and written by two programs since the
Weekly Check, ADR-0008).

Atomic: a file is written whole to a temporary file in the same folder and then replaces the
target with `os.replace`, which is atomic on Windows and POSIX. A reader sees the old file or
the new one, never half of one, and a crash mid-write leaves the old file.

The write lock: one lock per Workspace, around each read-modify-write of its files, so that
two programs updating the same file (the engine confirming something while the Weekly Check
records a measurement) never lose each other's write. It is an operating system lock on
`.workspace.lock`, taken with `fcntl.flock` on POSIX and `msvcrt.locking` on Windows, both in
the standard library. The operating system drops it when the program that holds it ends, however
it ends, so the lock file left behind is never a stale lock and there is no stale-lock rule to
get wrong. A writer that cannot get the lock within `LOCK_TIMEOUT` is refused plainly, and
never writes without it. Reading takes no lock: atomic replacement is enough for a reader.

One program holds the lock at a time, and within one program one thread: a thread that holds
it may take it again (a step that calls another step), and any other thread waits.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from inventory_lens.errors import EngineError

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

LOCK_FILE = ".workspace.lock"
# How long a writer waits for the lock, and how often it looks again, in seconds. A step that
# holds the lock reads and writes a few small files, so a wait this long means a stuck one.
LOCK_TIMEOUT = 15.0
LOCK_RETRY = 0.05
# Windows refuses to replace a file another program has open at that moment (a reader, a
# virus scanner): look again this many times, this many seconds apart, before giving up.
REPLACE_ATTEMPTS = 20
REPLACE_RETRY = 0.05


class WorkspaceBusy(EngineError):
    """The Workspace's write lock is held by another program."""


class _Lock:
    """The lock of one Workspace in this program: a thread lock that lets one thread take
    it again, and the operating system lock held while any thread holds it."""

    def __init__(self) -> None:
        self.threads = threading.RLock()
        self.depth = 0
        self.descriptor: int | None = None


_locks: dict[Path, _Lock] = {}
_registry = threading.Lock()


def _pause(seconds: float) -> None:
    time.sleep(seconds)


def _busy(root: Path) -> WorkspaceBusy:
    return WorkspaceBusy(
        f"The Workspace at {root} is busy, try again: another Inventory Lens program (the "
        "Weekly Check, or Inventory Lens in another window) is writing to it. Nothing "
        "changed. Try again in a moment."
    )


@contextmanager
def locked(root: Path, timeout: float | None = None) -> Iterator[None]:
    """Hold the write lock of the Workspace at `root`, waiting up to `timeout` seconds (by
    default `LOCK_TIMEOUT`) for another program to let go of it, and refuse with
    WorkspaceBusy if it does not."""
    wait = LOCK_TIMEOUT if timeout is None else timeout
    path = (root / LOCK_FILE).absolute()
    with _registry:
        lock = _locks.setdefault(path, _Lock())
    deadline = time.monotonic() + wait
    if not lock.threads.acquire(timeout=wait):
        raise _busy(root)
    try:
        if lock.depth == 0:
            lock.descriptor = _take(path, deadline, root)
        lock.depth += 1
    except BaseException:
        lock.threads.release()
        raise
    try:
        yield
    finally:
        lock.depth -= 1
        if lock.depth == 0:
            descriptor, lock.descriptor = lock.descriptor, None
            assert descriptor is not None
            _let_go(descriptor)
        lock.threads.release()


def _take(path: Path, deadline: float, root: Path) -> int:
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        while not _try(descriptor):
            if time.monotonic() >= deadline:
                raise _busy(root)
            _pause(LOCK_RETRY)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


if sys.platform == "win32":

    def _try(descriptor: int) -> bool:
        """Lock the first byte of the lock file, or say another program holds it."""
        os.lseek(descriptor, 0, os.SEEK_SET)
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EDEADLK):
                return False
            raise
        return True

    def _let_go(descriptor: int) -> None:
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)

else:

    def _try(descriptor: int) -> bool:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _let_go(descriptor: int) -> None:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


def write_atomically(path: Path, text: str) -> None:
    """Write `text` to `path` so that it is there whole or not at all: to a temporary file
    next to it, flushed to disk, which then replaces `path`. Nothing is left behind if it
    fails."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        _replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _replace(temporary: Path, path: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temporary, path)
            return
        except PermissionError as error:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise EngineError(
                    f"{path.name} could not be written because it is open in another "
                    "program. Nothing changed. Close it there and try again."
                ) from error
            _pause(REPLACE_RETRY)
