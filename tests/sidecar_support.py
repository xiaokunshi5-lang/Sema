"""Helpers for process-level Sidecar tests on Windows and POSIX."""

from __future__ import annotations

import json
import queue
import subprocess
import threading
from typing import Any


def read_sidecar_ready(process: subprocess.Popen[str], timeout_sec: float = 12.0) -> dict[str, Any]:
    stdout = process.stdout
    assert stdout is not None
    result: queue.Queue[dict[str, Any] | Exception | None] = queue.Queue(maxsize=1)

    def read_until_ready() -> None:
        try:
            for line in stdout:
                if line.strip():
                    payload = json.loads(line)
                    if payload.get("event") == "sidecar_ready":
                        result.put(payload)
                        return
        except Exception as error:
            result.put(error)
        else:
            result.put(None)

    # select() only accepts sockets on Windows, and stdout is a pipe.
    threading.Thread(target=read_until_ready, daemon=True).start()
    try:
        ready = result.get(timeout=timeout_sec)
    except queue.Empty:
        ready = None
    if isinstance(ready, Exception):
        raise ready
    if ready is not None:
        return ready
    stderr = process.stderr.read() if process.stderr and process.poll() is not None else ""
    raise AssertionError(f"sidecar_ready not received before timeout: {stderr}")


def stop_sidecar(process: subprocess.Popen[str]) -> None:
    assert process.stdin is not None
    process.stdin.close()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
        raise
    finally:
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()
