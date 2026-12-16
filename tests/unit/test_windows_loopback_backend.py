from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

import numpy as np

from app.audio.backend import AudioDeviceError, SoundCardLoopbackBackend


FAKE_SOUNDCARD_SOURCE = """
import json
import os
import time
from pathlib import Path

_STATE_DIR = Path(__STATE_DIR__)
_CONTROL_PATH = _STATE_DIR / "control.json"


def _control():
    try:
        return json.loads(_CONTROL_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _write_json(name, payload):
    target = _STATE_DIR / name
    temporary = target.with_name(target.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(temporary, target)


class _Recorder:
    def __init__(self, settings):
        self.settings = settings

    def __enter__(self):
        control = _control()
        label = str(control.get("label") or "normal")
        if control.get("mode") == "slow":
            _write_json("slow-started.json", {"pid": os.getpid()})
            deadline = time.monotonic() + 5.0
            while (
                not (_STATE_DIR / "release").exists()
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            raise RuntimeError("delayed startup failure")
        _write_json(
            label + "-settings.json",
            {"pid": os.getpid(), "settings": self.settings},
        )
        return self

    def __exit__(self, *_args):
        return False

    def record(self, numframes):
        time.sleep(0.005)
        return [[0.25, 0.25] for _ in range(numframes)]


class _Microphone:
    name = "Speakers (Test WASAPI)"
    channels = 2
    isloopback = True

    def recorder(self, **settings):
        return _Recorder(settings)


def default_speaker():
    control = _control()
    if control.get("missing_default_speaker"):
        return None
    return type(
        "_Speaker",
        (),
        {"id": "default", "name": "Speakers (Test WASAPI)"},
    )()


def get_microphone(device_id, include_loopback=False):
    if not include_loopback:
        raise RuntimeError("loopback_flag_required")
    if device_id != "default":
        raise RuntimeError("unexpected_device_id")
    return _Microphone()


def all_microphones(**_kwargs):
    raise AssertionError("all_microphones must not be called")
"""


def write_control(directory: Path, **control: object) -> None:
    temporary = directory / f"control-{os.getpid()}-{threading.get_ident()}.tmp"
    temporary.write_text(json.dumps(control), encoding="utf-8")
    os.replace(temporary, directory / "control.json")


def wait_for_json(path: Path, *, timeout: float = 3.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {path.name}")


@contextmanager
def fake_soundcard_child(directory: Path) -> Iterator[None]:
    source = textwrap.dedent(FAKE_SOUNDCARD_SOURCE).replace(
        "__STATE_DIR__",
        repr(str(directory)),
    )
    (directory / "soundcard.py").write_text(source, encoding="utf-8")
    existing_pythonpath = os.environ.get("PYTHONPATH")
    pythonpath_entries = [str(directory)]
    if existing_pythonpath:
        pythonpath_entries.append(existing_pythonpath)
    with (
        patch.object(sys, "path", [str(directory), *sys.path]),
        patch.dict(
            os.environ,
            {"PYTHONPATH": os.pathsep.join(pythonpath_entries)},
        ),
    ):
        yield


@unittest.skipUnless(sys.platform == "win32", "Windows SoundCard loopback backend")
class WindowsLoopbackBackendTests(unittest.TestCase):
    def test_opens_loopback_in_native_format_and_emits_16khz_mono_pcm(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            write_control(state_dir, mode="normal", label="capture")
            received: list[bytes] = []
            first_chunk = threading.Event()

            def capture(pcm: bytes) -> None:
                received.append(pcm)
                first_chunk.set()

            with fake_soundcard_child(state_dir):
                backend = SoundCardLoopbackBackend()
                backend.open_stream(callback=capture)
                try:
                    self.assertTrue(first_chunk.wait(4.0))
                    metadata = wait_for_json(
                        state_dir / "capture-settings.json"
                    )
                    self.assertNotEqual(metadata["pid"], os.getpid())
                    self.assertEqual(
                        metadata["settings"],
                        {
                            "samplerate": 48_000,
                            "channels": 2,
                            "blocksize": 2_400,
                        },
                    )
                    self.assertEqual(len(received[0]), 800 * 2)
                    samples = np.frombuffer(received[0], dtype=np.int16)
                    self.assertEqual(samples.size, 800)
                    self.assertTrue(np.any(samples != 0))
                finally:
                    backend.close()

    def test_downmix_and_resample_outputs_expected_pcm_length(self) -> None:
        samples = np.asarray([[0.2, 0.4] for _ in range(4_800)], dtype=np.float32)
        pcm = SoundCardLoopbackBackend._to_pcm16(samples, 48_000, 16_000, 2)
        self.assertEqual(len(pcm), 1_600 * 2)

    def test_default_device_skips_non_loopback_enumeration_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            write_control(state_dir, mode="normal", label="enumeration")
            first_chunk = threading.Event()
            with fake_soundcard_child(state_dir):
                backend = SoundCardLoopbackBackend()
                backend.open_stream(callback=lambda _pcm: first_chunk.set())
                try:
                    self.assertTrue(first_chunk.wait(4.0))
                    metadata = wait_for_json(
                        state_dir / "enumeration-settings.json"
                    )
                    self.assertNotEqual(metadata["pid"], os.getpid())
                    devices = backend.list_input_devices()
                    self.assertEqual([device.index for device in devices], [0])
                    self.assertEqual(devices[0].name, "Speakers (Test WASAPI)")
                    self.assertEqual(devices[0].max_input_channels, 2)
                    self.assertTrue(devices[0].is_loopback)
                finally:
                    backend.close()

    def test_default_device_reports_missing_loopback_when_only_microphones_exist(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            write_control(state_dir, missing_default_speaker=True)
            with fake_soundcard_child(state_dir):
                backend = SoundCardLoopbackBackend()
                with self.assertRaises(AudioDeviceError) as discovery_error:
                    backend.list_input_devices()
                self.assertEqual(
                    discovery_error.exception.code,
                    "loopback_missing",
                )

                with self.assertRaises(AudioDeviceError) as open_error:
                    backend.open_stream(callback=lambda _pcm: None)
                self.assertEqual(
                    open_error.exception.code,
                    "system_audio_worker_failed",
                )
                self.assertFalse(backend.is_active())

    def test_late_start_failure_does_not_close_replacement_stream(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            write_control(state_dir, mode="slow", label="slow")
            backend = SoundCardLoopbackBackend()
            first_open_errors: list[BaseException] = []
            release_path = state_dir / "release"

            def open_slow_stream() -> None:
                try:
                    backend.open_stream(device=0, callback=lambda _pcm: None)
                except BaseException as error:
                    first_open_errors.append(error)

            first_open = threading.Thread(
                target=open_slow_stream,
                name="slow-loopback-open",
            )
            with fake_soundcard_child(state_dir):
                first_open.start()
                try:
                    started = wait_for_json(
                        state_dir / "slow-started.json",
                        timeout=4.0,
                    )
                    self.assertNotEqual(started["pid"], os.getpid())
                    backend.close()
                    self.assertTrue(first_open.is_alive())

                    write_control(
                        state_dir,
                        mode="normal",
                        label="replacement",
                    )
                    replacement_chunk = threading.Event()
                    replacement_received: list[bytes] = []

                    def capture_replacement(pcm: bytes) -> None:
                        replacement_received.append(pcm)
                        replacement_chunk.set()

                    backend.open_stream(
                        device=0,
                        callback=capture_replacement,
                    )
                    self.assertTrue(first_open.is_alive())
                    self.assertTrue(replacement_chunk.wait(4.0))
                    self.assertTrue(backend.is_active())

                    release_path.write_text("release", encoding="utf-8")
                    first_open.join(4.0)
                    self.assertFalse(first_open.is_alive())
                    self.assertEqual(len(first_open_errors), 1)
                    self.assertIsInstance(
                        first_open_errors[0],
                        AudioDeviceError,
                    )
                    self.assertEqual(
                        first_open_errors[0].code,
                        "system_audio_worker_failed",
                    )
                    self.assertTrue(backend.is_active())

                    previous_chunks = len(replacement_received)
                    replacement_chunk.clear()
                    self.assertTrue(replacement_chunk.wait(4.0))
                    self.assertGreater(
                        len(replacement_received),
                        previous_chunks,
                    )
                finally:
                    release_path.write_text("release", encoding="utf-8")
                    backend.close()
                    first_open.join(4.0)


if __name__ == "__main__":
    unittest.main()
