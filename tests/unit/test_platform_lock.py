from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.platform_lock import exclusive_file_lock


class PlatformLockTests(unittest.TestCase):
    def test_exclusive_lock_can_be_reacquired_without_writing_a_lock_byte(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock_path = Path(temporary) / "resource.lock"
            for _ in range(2):
                with lock_path.open("a+b") as handle:
                    with exclusive_file_lock(handle):
                        self.assertEqual(handle.read(1), b"")
            self.assertEqual(lock_path.read_bytes(), b"")

    def test_child_process_cannot_recover_stale_state_until_parent_releases(self) -> None:
        probe = """import sys
from pathlib import Path

with Path(sys.argv[1]).open('a+b') as handle:
    try:
        if sys.platform == 'win32':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        import errno
        if error.errno not in (errno.EACCES, errno.EAGAIN):
            raise
        print('busy')
    else:
        print('acquired')
"""
        with tempfile.TemporaryDirectory(prefix="harry lock ") as temporary:
            lock_path = Path(temporary) / "resource.lock"
            command = [sys.executable, "-c", probe, str(lock_path)]
            with lock_path.open("a+b") as handle:
                with exclusive_file_lock(handle):
                    blocked = subprocess.check_output(command, text=True, timeout=5)
                released = subprocess.check_output(command, text=True, timeout=5)
            self.assertEqual(blocked.strip(), "busy")
            self.assertEqual(released.strip(), "acquired")
            self.assertEqual(lock_path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
