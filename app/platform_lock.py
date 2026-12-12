"""Cross-platform advisory locks for dedicated lock files."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import BinaryIO, Iterator


@contextmanager
def exclusive_file_lock(handle: BinaryIO) -> Iterator[None]:
    """Hold an exclusive process-level lock on the first byte of a lock file."""

    if sys.platform == "win32":
        import msvcrt

        # Windows can lock past EOF, so nobody writes before acquiring the lock.
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    try:
        yield
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
