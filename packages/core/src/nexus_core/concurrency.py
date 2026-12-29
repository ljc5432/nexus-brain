"""Bounded admission shared by the two local sidecars.

OS advisory locks are released on process death: no expiring lease can admit a
replacement while the previous owner is still calling a provider or writing files.
Lock files contain no request text, credentials or identifiers. Keep them on a local
filesystem, and use the same capacity in API and Worker configuration.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import BinaryIO

from anyio import CancelScope

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


class CapacityError(Exception):
    """Local admission capacity or the finite waiting deadline was exhausted."""


async def run_sync_joined[T](operation: Callable[[], T]) -> T:
    """Join a non-cancellable thread before its request/session/owner can close."""
    task = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Cancelling an await cannot stop an OS thread. Keep its resources and
        # admission slot alive until it has finished, even on client disconnect.
        with CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not task.cancelled():
                task.exception()  # Retrieve any thread failure after the caller was cancelled.
        raise


class FileLease:
    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream

    def close(self) -> None:
        # Closing the handle also releases its OS lock. Idempotent for shutdown paths.
        self.stream.close()


class FileSlots:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def try_acquire(self, key: str, capacity: int = 1) -> FileLease | None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        name = hashlib.sha256(key.encode()).hexdigest()
        for slot in range(capacity):
            stream = (self.directory / f"{name}-{slot}.lock").open("a+b")
            try:
                if sys.platform == "win32":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                stream.close()
                if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
            else:
                return FileLease(stream)
        return None

    @contextmanager
    def hold(self, key: str, *, timeout: float = 0.0) -> Iterator[None]:
        """For synchronous worker threads / lifespan ownership, never long async waits."""
        deadline = time.monotonic() + timeout
        lease = self.try_acquire(key)
        while lease is None and time.monotonic() < deadline:
            time.sleep(0.01)
            lease = self.try_acquire(key)
        if lease is None:
            raise CapacityError(key)
        try:
            yield
        finally:
            lease.close()


class ModelAdmission:
    def __init__(
        self, directory: Path, *, capacity: int = 4, max_waiters: int = 16, timeout: float = 2.0
    ) -> None:
        self.files = FileSlots(directory)
        self.capacity = capacity
        self.max_waiters = max_waiters
        self.timeout = timeout
        self.admitted = 0
        self.waiting = 0

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        # This counter is local to one event loop. Shared OS slots bound active calls
        # across API and Worker; each process has its own explicitly bounded waiters.
        lease = self.files.try_acquire("model-calls", self.capacity)
        if lease is None and self.waiting >= self.max_waiters:
            raise CapacityError("model queue full")
        self.admitted += 1
        queued = lease is None
        self.waiting += int(queued)
        try:
            deadline = asyncio.get_running_loop().time() + self.timeout
            while lease is None:
                lease = self.files.try_acquire("model-calls", self.capacity)
                if lease is not None:
                    break
                if asyncio.get_running_loop().time() >= deadline:
                    raise CapacityError("model queue deadline exceeded")
                await asyncio.sleep(0.02)
            if queued:
                self.waiting -= 1
                queued = False
            yield
        finally:
            if queued:
                self.waiting -= 1
            if lease is not None:
                lease.close()
            self.admitted -= 1
