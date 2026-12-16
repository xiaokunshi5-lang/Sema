from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import app.main as main_module
from app.audio import backend, pipeline
from app.audio.device_probe import SystemAudioProbe
from app.audio.dual_source import DEFAULT_CLOSE_TIMEOUT_SECONDS
from app.main import AudioRuntime, create_app
from app.session_manager import SUPPORTED_CHANNELS


class FakeClock:
    def __init__(self, start: float = 10.0, step: float = 1.0) -> None:
        self._next = start
        self._step = step

    def __call__(self) -> float:
        value = self._next
        self._next += self._step
        return value


class FakeFlags:
    def __init__(self, input_overflow: bool = False) -> None:
        self.input_overflow = input_overflow
        self.input_underflow = False
        self.output_underflow = False
        self.output_overflow = False
        self.priming_output = False


def pcm(fill_byte: int = 0) -> bytes:
    return bytes([fill_byte]) * pipeline.CHUNK_BYTES


async def asgi_get(
    application: object,
    path: str,
    query_string: bytes = b"",
) -> tuple[int, bytes]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 50000),
        "state": {},
    }
    sent = False
    messages: list[dict[str, object]] = []

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, object]) -> None:
        messages.append(message)

    await application(scope, receive, send)  # type: ignore[operator]
    status = next(
        int(message["status"])
        for message in messages
        if message["type"] == "http.response.start"
    )
    body = b"".join(
        message.get("body", b"")  # type: ignore[arg-type]
        for message in messages
        if message["type"] == "http.response.body"
    )
    return status, body


async def asgi_request(
    application: object,
    path: str,
    *,
    method: str,
    payload: dict[str, object] | None = None,
) -> tuple[int, bytes]:
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else b""
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 50000),
        "state": {},
    }
    sent = False
    messages: list[dict[str, object]] = []

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, object]) -> None:
        messages.append(message)

    await application(scope, receive, send)  # type: ignore[operator]
    status = next(
        int(message["status"])
        for message in messages
        if message["type"] == "http.response.start"
    )
    response_body = b"".join(
        message.get("body", b"")  # type: ignore[arg-type]
        for message in messages
        if message["type"] == "http.response.body"
    )
    return status, response_body


class AudioFlowDiagnosticsTests(unittest.TestCase):
    def test_pipeline_counts_generated_and_silent_frames_deterministically(self) -> None:
        clock = FakeClock(start=5.0)
        diagnostics = pipeline.AudioFlowDiagnostics(clock=clock)
        audio = pipeline.AudioPipeline(diagnostics=diagnostics)

        self.assertEqual(audio.slice_pcm_frames(pcm()[:800]), [])
        self.assertEqual(diagnostics.snapshot()["frames_generated"], 0)

        silent_frames = audio.slice_pcm_frames(pcm()[800:])
        voiced_frames = audio.slice_pcm_frames(pcm(1))
        self.assertEqual(len(silent_frames), 1)
        self.assertEqual(len(voiced_frames), 1)

        snapshot = diagnostics.snapshot()
        self.assertEqual(snapshot["frames_generated"], 2)
        self.assertEqual(snapshot["silent_frames"], 1)
        self.assertEqual(snapshot["last_frame_generated_monotonic"], 6.0)
        self.assertEqual(snapshot["last_event_monotonic"], 6.0)
        self.assertEqual(snapshot["callback_errors"], 0)
        self.assertIsNone(snapshot["last_error_code"])

        audio.record_capture_error(
            backend.AudioDeviceError(
                "invalid_audio_device",
                "private device serial SECRET-55",
                "hint",
            )
        )
        failed = diagnostics.snapshot()
        self.assertEqual(failed["capture_errors"], 1)
        self.assertEqual(failed["last_capture_error_monotonic"], 7.0)
        self.assertEqual(failed["last_error_code"], "invalid_audio_device")
        self.assertNotIn("SECRET-55", json.dumps(failed))

    def test_sounddevice_callback_is_bounded_and_surfaces_status_and_failure(
        self,
    ) -> None:
        class FakeRawInputStream:
            def __init__(self, **kwargs: object) -> None:
                self.callback = kwargs["callback"]
                self.active = False
                self.started = False
                self.stopped = False
                self.closed = False

            def start(self) -> None:
                self.started = True
                self.active = True

            def stop(self) -> None:
                self.stopped = True
                self.active = False

            def close(self) -> None:
                self.closed = True
                self.active = False

        diagnostics = pipeline.AudioFlowDiagnostics(clock=FakeClock(start=10.0))
        candidate = backend.SoundDeviceBackend()
        candidate.attach_diagnostics(diagnostics)
        seen: list[bytes] = []

        def handler(data: bytes) -> None:
            seen.append(data)
            if data == pcm(3):
                raise RuntimeError("SECRET-SERIAL-42")

        fake_module = types.SimpleNamespace(RawInputStream=FakeRawInputStream)
        with patch.dict(sys.modules, {"sounddevice": fake_module}):
            candidate.open_stream(callback=handler)

        stream = candidate._stream
        assert stream is not None
        stream.callback(pcm(1), 800, {}, FakeFlags())
        stream.callback(pcm(0), 800, {}, FakeFlags(input_overflow=True))
        stream.callback(pcm(3), 800, {}, FakeFlags())
        stream.callback(pcm(4), 800, {}, FakeFlags())

        snapshot = diagnostics.snapshot()
        self.assertEqual(len(seen), 4)
        self.assertEqual(snapshot["capture_callbacks"], 4)
        self.assertEqual(snapshot["capture_bytes"], 4 * pipeline.CHUNK_BYTES)
        self.assertEqual(snapshot["callback_status_events"], 1)
        self.assertEqual(snapshot["callback_overflows"], 1)
        self.assertEqual(snapshot["callback_errors"], 1)
        self.assertEqual(snapshot["capture_errors"], 1)
        self.assertEqual(snapshot["last_callback_monotonic"], 13.0)
        self.assertEqual(snapshot["last_status_monotonic"], 11.0)
        self.assertEqual(snapshot["last_overflow_monotonic"], 11.0)
        self.assertEqual(snapshot["last_capture_error_monotonic"], 12.0)
        self.assertEqual(snapshot["last_error_code"], "callback_handler_error")
        self.assertNotIn("SECRET-SERIAL-42", json.dumps(snapshot))
        self.assertTrue(stream.started)
        self.assertFalse(stream.stopped)
        self.assertTrue(candidate.is_active())

    def test_pyaudio_callback_overflow_and_failure_keep_stream_running(self) -> None:
        class FakeStream:
            def __init__(self, callback: object) -> None:
                self.callback = callback
                self.started = False
                self.active = False

            def start_stream(self) -> None:
                self.started = True
                self.active = True

            def stop_stream(self) -> None:
                self.active = False

            def close(self) -> None:
                self.active = False

            def is_active(self) -> bool:
                return self.active

        class FakeAudio:
            def __init__(self) -> None:
                self.stream: FakeStream | None = None
                self.terminated = False

            def open(self, **kwargs: object) -> FakeStream:
                self.stream = FakeStream(kwargs["stream_callback"])
                return self.stream

            def terminate(self) -> None:
                self.terminated = True

        fake_module = types.SimpleNamespace(
            PyAudio=FakeAudio,
            paInt16=8,
            paContinue=0,
            paInputOverflow=2,
        )
        diagnostics = pipeline.AudioFlowDiagnostics(clock=FakeClock(start=20.0))
        candidate = backend.PyAudioBackend()
        candidate.attach_diagnostics(diagnostics)
        fail_first = [True]
        seen: list[bytes] = []

        def handler(data: bytes) -> None:
            seen.append(data)
            if fail_first[0]:
                raise RuntimeError("SECRET-KEY-VALUE")

        with patch.dict(sys.modules, {"pyaudio": fake_module}):
            candidate.open_stream(callback=handler)

        stream = candidate._stream
        assert stream is not None
        first = stream.callback(
            pcm(2),
            800,
            {},
            fake_module.paInputOverflow,
        )
        fail_first[0] = False
        second = stream.callback(pcm(5), 800, {}, 0)

        self.assertEqual(first, (None, fake_module.paContinue))
        self.assertEqual(second, (None, fake_module.paContinue))
        self.assertEqual(len(seen), 2)
        snapshot = diagnostics.snapshot()
        self.assertEqual(snapshot["capture_callbacks"], 2)
        self.assertEqual(snapshot["capture_bytes"], 2 * pipeline.CHUNK_BYTES)
        self.assertEqual(snapshot["callback_status_events"], 1)
        self.assertEqual(snapshot["callback_overflows"], 1)
        self.assertEqual(snapshot["callback_errors"], 1)
        self.assertEqual(snapshot["capture_errors"], 1)
        self.assertEqual(snapshot["last_error_code"], "callback_handler_error")
        self.assertNotIn("SECRET-KEY-VALUE", json.dumps(snapshot))
        self.assertTrue(stream.started)
        self.assertTrue(candidate.is_active())

    def test_runtime_counts_routing_outcomes_and_sanitizes_errors(self) -> None:
        class FakeManager:
            def __init__(self) -> None:
                self.audio_source = "microphone"
                self.calls: list[tuple[str, int]] = []
                self.responses: list[bool | str] = [
                    True,
                    "raise",
                    False,
                    False,
                    False,
                    False,
                ]

            def route_audio_frame(self, channel: str, frame: bytes) -> bool:
                self.calls.append((channel, len(frame)))
                response = self.responses.pop(0)
                if response == "raise":
                    raise RuntimeError("device serial SECRET-99")
                return bool(response)

        manager = FakeManager()
        runtime = AudioRuntime(manager)  # type: ignore[arg-type]
        runtime._on_audio(pcm())
        runtime._on_audio(pcm())

        snapshot = runtime.diagnostics_snapshot()
        self.assertEqual(snapshot["capture_callbacks"], 2)
        self.assertEqual(snapshot["capture_bytes"], 2 * pipeline.CHUNK_BYTES)
        self.assertEqual(snapshot["frames_generated"], 2)
        self.assertEqual(snapshot["silent_frames"], 2)
        self.assertEqual(snapshot["frames_routed"], 2)
        self.assertEqual(snapshot["frames_accepted"], 1)
        self.assertEqual(snapshot["frames_dropped"], 1)
        self.assertEqual(snapshot["callback_errors"], 0)
        self.assertEqual(snapshot["capture_errors"], 1)
        self.assertEqual(snapshot["last_error_code"], "route_dispatch_error")
        self.assertEqual(
            [channel for channel, _size in manager.calls],
            list(SUPPORTED_CHANNELS) * 2,
        )
        self.assertTrue(
            all(size == pipeline.CHUNK_BYTES for _channel, size in manager.calls)
        )
        self.assertNotIn("SECRET-99", json.dumps(snapshot))

        runtime.diagnostics.record_capture_error(
            backend.AudioDeviceError(
                "mic_permission_denied",
                "private device name SECRET-99",
                "hint",
            )
        )
        updated = runtime.diagnostics_snapshot()
        self.assertEqual(updated["capture_errors"], 2)
        self.assertEqual(updated["last_error_code"], "mic_permission_denied")
        self.assertNotIn("SECRET-99", json.dumps(updated))

    def test_runtime_snapshot_surfaces_inactive_stream_and_callback_failure(
        self,
    ) -> None:
        class FakeBackend:
            name = "sounddevice"

            def __init__(self) -> None:
                self.diagnostics: pipeline.AudioFlowDiagnostics | None = None
                self.callback: object | None = None
                self.active = False
                self.start_count = 0
                self.close_count = 0

            def attach_diagnostics(
                self,
                diagnostics: pipeline.AudioFlowDiagnostics,
            ) -> None:
                self.diagnostics = diagnostics

            def open_stream(self, **kwargs: object) -> None:
                self.start_count += 1
                self.active = True
                self.callback = kwargs.get("callback")

            def is_active(self) -> bool:
                return self.active

            def close(self) -> None:
                self.close_count += 1
                self.active = False

            def emit(self, data: bytes) -> None:
                assert callable(self.callback)
                self.callback(data)
                assert self.diagnostics is not None
                self.diagnostics.record_callback(len(data))

        class FakeManager:
            audio_source = "microphone"

            @staticmethod
            def route_audio_frame(_channel: str, _frame: bytes) -> bool:
                return True

        fake_backend = FakeBackend()
        runtime = AudioRuntime(FakeManager())  # type: ignore[arg-type]
        with patch("app.main.create_audio_backend", return_value=fake_backend):
            self.assertTrue(runtime.start())

        fake_backend.emit(pcm())
        running = runtime.diagnostics_snapshot()
        self.assertEqual(running["status"], "running")
        self.assertTrue(running["running"])
        self.assertTrue(running["stream_active"])
        self.assertEqual(running["backend"], "sounddevice")
        self.assertEqual(running["capture_callbacks"], 1)
        self.assertEqual(running["capture_bytes"], pipeline.CHUNK_BYTES)
        self.assertEqual(running["frames_generated"], 1)
        self.assertEqual(running["frames_routed"], 1)
        self.assertEqual(running["frames_accepted"], 1)
        self.assertEqual(running["frames_dropped"], 0)

        fake_backend.active = False
        inactive = runtime.diagnostics_snapshot()
        self.assertEqual(inactive["status"], "stream_inactive")
        self.assertTrue(inactive["running"])
        self.assertFalse(inactive["stream_active"])
        self.assertEqual(fake_backend.start_count, 1)

        fake_backend.active = True
        assert fake_backend.diagnostics is not None
        fake_backend.diagnostics.record_callback(
            0,
            callback_failed=True,
            error_code="callback_handler_error",
        )
        degraded = runtime.diagnostics_snapshot()
        self.assertEqual(degraded["status"], "degraded")
        self.assertEqual(degraded["callback_errors"], 1)
        self.assertEqual(degraded["last_error_code"], "callback_handler_error")

        runtime.stop()
        stopped = runtime.diagnostics_snapshot()
        self.assertEqual(stopped["status"], "idle")
        self.assertFalse(stopped["running"])
        self.assertEqual(fake_backend.close_count, 1)

    def test_runtime_resets_diagnostics_between_capture_sessions(self) -> None:
        class FakeBackend:
            name = "sounddevice"

            def __init__(self) -> None:
                self.diagnostics: pipeline.AudioFlowDiagnostics | None = None
                self.callback: object | None = None
                self.active = False

            def attach_diagnostics(
                self,
                diagnostics: pipeline.AudioFlowDiagnostics,
            ) -> None:
                self.diagnostics = diagnostics

            def open_stream(self, **kwargs: object) -> None:
                self.active = True
                self.callback = kwargs.get("callback")

            def is_active(self) -> bool:
                return self.active

            def close(self) -> None:
                self.active = False

            def emit(self, data: bytes) -> None:
                assert callable(self.callback)
                self.callback(data)
                assert self.diagnostics is not None
                self.diagnostics.record_callback(len(data))

        class FakeManager:
            audio_source = "microphone"

            @staticmethod
            def route_audio_frame(_channel: str, _frame: bytes) -> bool:
                return True

        fake_backend = FakeBackend()
        runtime = AudioRuntime(FakeManager())  # type: ignore[arg-type]
        with patch("app.main.create_audio_backend", return_value=fake_backend):
            self.assertTrue(runtime.start())
            started = runtime.diagnostics_snapshot()
            self.assertEqual(started["session_generation"], 1)
            self.assertEqual(started["session_phase"], "running")
            self.assertEqual(started["capture_callbacks"], 0)

            fake_backend.emit(pcm())
            running = runtime.diagnostics_snapshot()
            self.assertEqual(running["session_generation"], 1)
            self.assertEqual(running["capture_callbacks"], 1)
            self.assertEqual(running["frames_generated"], 1)

            runtime.stop()
            stopped = runtime.diagnostics_snapshot()
            self.assertEqual(stopped["status"], "idle")
            self.assertFalse(stopped["running"])
            self.assertEqual(stopped["session_generation"], 2)
            self.assertEqual(stopped["session_phase"], "idle")
            self.assertEqual(stopped["capture_callbacks"], 0)
            self.assertEqual(stopped["capture_bytes"], 0)
            self.assertEqual(stopped["frames_generated"], 0)
            self.assertEqual(stopped["frames_routed"], 0)
            self.assertIsNone(stopped["last_callback_monotonic"])
            self.assertIsNone(stopped["last_error_code"])

            self.assertTrue(runtime.start())
            restarted = runtime.diagnostics_snapshot()
            self.assertEqual(restarted["session_generation"], 3)
            self.assertEqual(restarted["session_phase"], "running")
            self.assertEqual(restarted["capture_callbacks"], 0)
            fake_backend.emit(pcm())
            second_session = runtime.diagnostics_snapshot()
            self.assertEqual(second_session["session_generation"], 3)
            self.assertEqual(second_session["capture_callbacks"], 1)
            self.assertEqual(second_session["frames_generated"], 1)
            runtime.stop()

    def test_runtime_applies_selected_microphone_device(self) -> None:
        class FakeBackend:
            name = "sounddevice"

            def __init__(self) -> None:
                self.selected_device: int | None = None
                self.active = False

            def list_input_devices(self) -> list[backend.AudioDeviceInfo]:
                return [
                    backend.AudioDeviceInfo(2, "Built-in Mic", 1, 16_000),
                    backend.AudioDeviceInfo(7, "USB Conference Mic", 2, 48_000),
                ]

            def open_stream(self, **kwargs: object) -> None:
                self.selected_device = kwargs.get("device")  # type: ignore[assignment]
                self.active = True

            def is_active(self) -> bool:
                return self.active

            def close(self) -> None:
                self.active = False

        class FakeManager:
            audio_source = "microphone"

            @staticmethod
            def route_audio_frame(_channel: str, _frame: bytes) -> bool:
                return True

        fake_backend = FakeBackend()
        runtime = AudioRuntime(
            FakeManager(),  # type: ignore[arg-type]
            settings_provider=lambda: {"input_device": "USB Conference Mic"},
        )
        with patch("app.main.create_audio_backend", return_value=fake_backend):
            self.assertTrue(runtime.start())
        try:
            self.assertEqual(fake_backend.selected_device, 7)
        finally:
            runtime.stop()

    def test_runtime_starts_both_sources_with_selected_microphone(self) -> None:
        class FakeDualBackend:
            name = "dual-source"

            def __init__(self) -> None:
                self.active = False
                self.opened: dict[str, object] | None = None
                self.diagnostics: pipeline.AudioFlowDiagnostics | None = None

            def attach_diagnostics(
                self,
                diagnostics: pipeline.AudioFlowDiagnostics,
            ) -> None:
                self.diagnostics = diagnostics

            def list_microphone_devices(self) -> list[backend.AudioDeviceInfo]:
                return [backend.AudioDeviceInfo(5, "USB Conference Mic", 2, 48_000)]

            def list_system_devices(self) -> list[backend.AudioDeviceInfo]:
                raise AssertionError("loopback discovery belongs in the bounded source opener")

            def open_stream(self, **kwargs: object) -> None:
                self.opened = kwargs
                self.active = True

            def is_active(self) -> bool:
                return self.active

            def diagnostics_snapshot(self) -> dict[str, object]:
                return {
                    "state": "running",
                    "sources": {
                        "microphone": {"state": "active"},
                        "system": {"state": "active"},
                    },
                }

            def close(self) -> None:
                self.active = False

        class FakeManager:
            audio_source = "both"

            @staticmethod
            def route_audio_frame(_channel: str, _frame: bytes) -> bool:
                return True

        fake_backend = FakeDualBackend()
        runtime = AudioRuntime(
            FakeManager(),  # type: ignore[arg-type]
            settings_provider=lambda: {"input_device": "USB Conference Mic"},
        )
        with patch(
            "app.main.DualSourceAudioBackend",
            return_value=fake_backend,
        ) as dual_factory:
            self.assertTrue(runtime.start())
            dual_factory.assert_called_once()
            self.assertEqual(dual_factory.call_args.kwargs.get("mode"), "both")
        try:
            assert fake_backend.opened is not None
            self.assertEqual(fake_backend.opened.get("microphone_device"), 5)
            self.assertIsNone(fake_backend.opened.get("system_device"))
            self.assertEqual(runtime.diagnostics_snapshot()["backend"], "dual-source")
            self.assertEqual(
                runtime.diagnostics_snapshot()["backend_details"]["state"],
                "running",
            )
        finally:
            runtime.stop()

    def test_runtime_both_on_non_windows_captures_microphone_and_system(self) -> None:
        class FakePlatformBackend:
            name = "sounddevice"

            def __init__(
                self,
                label: str,
                devices: list[backend.AudioDeviceInfo],
                opened: list[tuple[str, object]],
            ) -> None:
                self.label = label
                self.devices = devices
                self.opened = opened
                self.active = False

            def list_input_devices(self) -> list[backend.AudioDeviceInfo]:
                return list(self.devices)

            def open_stream(self, **kwargs: object) -> None:
                self.opened.append((self.label, kwargs.get("device")))
                self.active = True

            def is_active(self) -> bool:
                return self.active

            def close(self) -> None:
                self.active = False

        class FakeManager:
            audio_source = "both"

            @staticmethod
            def route_audio_frame(_channel: str, _frame: bytes) -> bool:
                return True

        opened: list[tuple[str, object]] = []
        microphone_backend = FakePlatformBackend(
            "microphone",
            [
                backend.AudioDeviceInfo(2, "MacBook Microphone", 1, 48_000),
                backend.AudioDeviceInfo(9, "BlackHole 2ch", 2, 48_000, True),
            ],
            opened,
        )
        system_backend = FakePlatformBackend(
            "system",
            [
                backend.AudioDeviceInfo(2, "MacBook Microphone", 1, 48_000),
                backend.AudioDeviceInfo(9, "BlackHole 2ch", 2, 48_000, True),
            ],
            opened,
        )
        runtime = AudioRuntime(
            FakeManager(),  # type: ignore[arg-type]
            settings_provider=lambda: {"input_device": "MacBook Microphone"},
        )
        with (
            patch("app.main.sys.platform", "darwin"),
            patch(
                "app.main.create_audio_backend",
                side_effect=[microphone_backend, system_backend],
            ) as backend_factory,
        ):
            self.assertTrue(runtime.start())
            try:
                self.assertEqual(
                    [call.args for call in backend_factory.call_args_list],
                    [("auto",), ("auto",)],
                )
                self.assertEqual(
                    sorted(opened, key=lambda item: item[0]),
                    [("microphone", 2), ("system", 9)],
                )
                self.assertEqual(runtime.diagnostics_snapshot()["backend"], "dual-source")
            finally:
                runtime.stop()

    def test_runtime_both_on_non_windows_degrades_to_microphone_without_loopback(
        self,
    ) -> None:
        class FakePlatformBackend:
            name = "sounddevice"

            def __init__(self, opened: list[object]) -> None:
                self.opened = opened
                self.active = False

            def list_input_devices(self) -> list[backend.AudioDeviceInfo]:
                return [backend.AudioDeviceInfo(2, "MacBook Microphone", 1, 48_000)]

            def open_stream(self, **kwargs: object) -> None:
                self.opened.append(kwargs.get("device"))
                self.active = True

            def is_active(self) -> bool:
                return self.active

            def close(self) -> None:
                self.active = False

        class FakeManager:
            audio_source = "both"

            @staticmethod
            def route_audio_frame(_channel: str, _frame: bytes) -> bool:
                return True

        opened: list[object] = []
        microphone_backend = FakePlatformBackend(opened)
        system_backend = FakePlatformBackend(opened)
        runtime = AudioRuntime(FakeManager())  # type: ignore[arg-type]
        with (
            patch("app.main.sys.platform", "darwin"),
            patch(
                "app.main.create_audio_backend",
                side_effect=[microphone_backend, system_backend],
            ),
        ):
            self.assertTrue(runtime.start())
            try:
                snapshot = runtime.diagnostics_snapshot()
                self.assertEqual(snapshot["backend"], "dual-source")
                self.assertEqual(snapshot["status"], "degraded")
                details = snapshot["backend_details"]
                self.assertEqual(details["active_sources"], ["microphone"])
                self.assertEqual(details["failed_sources"], ["system"])
                self.assertEqual(
                    details["sources"]["system"]["error_code"],
                    "loopback_missing",
                )
                self.assertEqual(opened, [None])
            finally:
                runtime.stop()

    def test_runtime_rejects_missing_configured_microphone_with_clear_code(
        self,
    ) -> None:
        class FakeManager:
            audio_source = "microphone"

        class MissingMicrophoneBackend:
            name = "sounddevice"

            def __init__(self) -> None:
                self.open_count = 0
                self.close_count = 0

            def list_input_devices(self) -> list[backend.AudioDeviceInfo]:
                return [backend.AudioDeviceInfo(2, "Built-in Mic", 1, 48_000)]

            def open_stream(self, **_kwargs: object) -> None:
                self.open_count += 1

            def close(self) -> None:
                self.close_count += 1

        missing_backend = MissingMicrophoneBackend()
        runtime = AudioRuntime(
            FakeManager(),  # type: ignore[arg-type]
            settings_provider=lambda: {"input_device": "Disconnected USB Mic"},
        )
        with patch("app.main.create_audio_backend", return_value=missing_backend):
            with self.assertRaises(backend.AudioDeviceError) as raised:
                runtime.start()
        self.assertEqual(raised.exception.code, "configured_input_device_missing")
        self.assertEqual(missing_backend.open_count, 0)
        self.assertEqual(missing_backend.close_count, 1)
        self.assertEqual(
            runtime.diagnostics_snapshot()["last_error_code"],
            "configured_input_device_missing",
        )

        class FakeDualBackend:
            name = "dual-source"

            def __init__(self) -> None:
                self.open_count = 0
                self.close_count = 0

            def list_microphone_devices(self) -> list[backend.AudioDeviceInfo]:
                return [backend.AudioDeviceInfo(5, "Built-in Mic", 1, 48_000)]

            def open_stream(self, **_kwargs: object) -> None:
                self.open_count += 1

            def close(self) -> None:
                self.close_count += 1

        class BothManager:
            audio_source = "both"

        fake_dual = FakeDualBackend()
        dual_runtime = AudioRuntime(
            BothManager(),  # type: ignore[arg-type]
            settings_provider=lambda: {"input_device": "Disconnected USB Mic"},
        )
        with patch("app.main.DualSourceAudioBackend", return_value=fake_dual):
            with self.assertRaises(backend.AudioDeviceError) as dual_raised:
                dual_runtime.start()
        self.assertEqual(
            dual_raised.exception.code,
            "configured_input_device_missing",
        )
        self.assertEqual(fake_dual.open_count, 0)
        self.assertEqual(fake_dual.close_count, 1)

    def test_config_endpoints_serialize_source_restart_and_broadcast(self) -> None:
        async def no_op_async(*_args: object, **_kwargs: object) -> object:
            return None

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=placeholder\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                store = application.state.config_store
                manager = application.state.session_manager
                runtime = application.state.audio_runtime
                patch_worker = application.state.patch_worker
                controller = manager.controller("main")
                assert runtime is not None
                assert controller is not None
                store.update_settings({"audio_input": "microphone"})
                manager.set_audio_source("microphone")

                class FakeClient:
                    async def send_text(self, _message: str) -> None:
                        return None

                    async def close(self, **_kwargs: object) -> None:
                        return None

                manager.add_client("main", FakeClient())
                events: list[tuple[object, ...]] = []
                block_next_system_stop = [False]
                system_stop_entered = threading.Event()
                release_system_stop = threading.Event()
                original_set_audio_source = manager.set_audio_source

                def tracked_set_audio_source(mode: str) -> None:
                    events.append(
                        (
                            "source",
                            mode,
                            store.load_settings()["audio_input"],
                        )
                    )
                    original_set_audio_source(mode)

                def tracked_stop() -> None:
                    current = store.load_settings()["audio_input"]
                    events.append(("stop", current, manager.audio_source))
                    if current == "system" and block_next_system_stop[0]:
                        block_next_system_stop[0] = False
                        system_stop_entered.set()
                        release_system_stop.wait(timeout=3.0)
                    runtime._running = False

                def tracked_start() -> bool:
                    current = store.load_settings()["audio_input"]
                    events.append(("start", current, manager.audio_source))
                    runtime._running = True
                    return True

                async def tracked_broadcast(
                    channel: str,
                    event: dict[str, object],
                    **_kwargs: object,
                ) -> int:
                    if channel == "main" and event.get("type") == "config_updated":
                        settings = event["settings"]
                        assert isinstance(settings, dict)
                        events.append(
                            (
                                "broadcast",
                                settings["audio_input"],
                                manager.audio_source,
                            )
                        )
                    return 0

                async def tracked_reload() -> bool:
                    events.append(
                        (
                            "reload",
                            store.load_settings()["audio_input"],
                            manager.audio_source,
                        )
                    )
                    return True

                runtime._running = True
                available_probe = SystemAudioProbe(
                    backend="soundcard+sounddevice",
                    loopback_available=True,
                    loopback_devices=[{"index": 9, "name": "Speakers Loopback"}],
                    input_devices=[{"index": 2, "name": "USB Conference Mic"}],
                    status="available",
                )
                with (
                    patch.object(
                        manager,
                        "set_audio_source",
                        new=tracked_set_audio_source,
                    ),
                    patch.object(runtime, "stop", new=tracked_stop),
                    patch.object(runtime, "start", new=tracked_start),
                    patch.object(
                        manager,
                        "broadcast_to_channel",
                        new=tracked_broadcast,
                    ),
                    patch.object(
                        controller,
                        "reload_session",
                        new=tracked_reload,
                    ),
                    patch.object(
                        patch_worker,
                        "apply_settings",
                        new=no_op_async,
                    ),
                    patch.object(
                        manager,
                        "apply_summary_settings",
                        new=no_op_async,
                    ),
                    patch(
                        "app.main.probe_system_audio",
                        return_value=available_probe,
                    ),
                ):

                    async def run_flow() -> None:
                        events.clear()
                        status, body = await asgi_request(
                            application,
                            "/api/config",
                            method="PUT",
                            payload={"settings": {"audio_input": "system"}},
                        )
                        self.assertEqual(status, 200)
                        self.assertEqual(
                            json.loads(body)["audio_capture_restart"],
                            {"ok": True, "status": "restarted"},
                        )
                        self.assertEqual(
                            events,
                            [
                                ("source", "system", "system"),
                                ("stop", "system", "system"),
                                ("start", "system", "system"),
                                ("broadcast", "system", "system"),
                            ],
                        )

                        events.clear()
                        status, body = await asgi_request(
                            application,
                            "/api/audio/input",
                            method="POST",
                            payload={"mode": "both"},
                        )
                        self.assertEqual(status, 200)
                        self.assertEqual(
                            json.loads(body)["capture_restart"],
                            {"ok": True, "status": "restarted"},
                        )
                        self.assertEqual(
                            events,
                            [
                                ("source", "both", "both"),
                                ("stop", "both", "both"),
                                ("start", "both", "both"),
                                ("broadcast", "both", "both"),
                            ],
                        )

                        events.clear()
                        status, body = await asgi_request(
                            application,
                            "/api/session/switch",
                            method="POST",
                            payload={"audio_source": "microphone"},
                        )
                        self.assertEqual(status, 200)
                        self.assertEqual(
                            json.loads(body)["capture_restart"],
                            {"ok": True, "status": "restarted"},
                        )
                        self.assertEqual(
                            events,
                            [
                                ("source", "microphone", "microphone"),
                                ("stop", "microphone", "microphone"),
                                ("start", "microphone", "microphone"),
                                ("reload", "microphone", "microphone"),
                                ("broadcast", "microphone", "microphone"),
                            ],
                        )

                        store.update_settings({"audio_input": "microphone"})
                        original_set_audio_source("microphone")
                        runtime._running = True
                        events.clear()
                        block_next_system_stop[0] = True
                        first = asyncio.create_task(
                            asgi_request(
                                application,
                                "/api/config",
                                method="PUT",
                                payload={"settings": {"audio_input": "system"}},
                            )
                        )
                        for _ in range(200):
                            if system_stop_entered.is_set():
                                break
                            await asyncio.sleep(0.005)
                        self.assertTrue(system_stop_entered.is_set())
                        self.assertEqual(store.load_settings()["audio_input"], "system")
                        self.assertEqual(manager.audio_source, "system")

                        second = asyncio.create_task(
                            asgi_request(
                                application,
                                "/api/session/switch",
                                method="POST",
                                payload={"audio_input": "microphone"},
                            )
                        )
                        try:
                            await asyncio.sleep(0.05)
                            self.assertEqual(
                                store.load_settings()["audio_input"],
                                "system",
                            )
                            self.assertEqual(manager.audio_source, "system")
                            self.assertNotIn(
                                ("source", "microphone", "microphone"),
                                events,
                            )
                        finally:
                            release_system_stop.set()

                        first_response, second_response = await asyncio.gather(
                            first,
                            second,
                        )
                        self.assertEqual(first_response[0], 200)
                        self.assertEqual(second_response[0], 200)
                        self.assertEqual(
                            store.load_settings()["audio_input"],
                            "microphone",
                        )
                        self.assertEqual(manager.audio_source, "microphone")
                        self.assertEqual(
                            events,
                            [
                                ("source", "system", "system"),
                                ("stop", "system", "system"),
                                ("start", "system", "system"),
                                ("broadcast", "system", "system"),
                                ("source", "microphone", "microphone"),
                                ("stop", "microphone", "microphone"),
                                ("start", "microphone", "microphone"),
                                ("reload", "microphone", "microphone"),
                                ("broadcast", "microphone", "microphone"),
                            ],
                        )

                    asyncio.run(run_flow())

    def test_put_config_rejects_invalid_audio_input_without_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=sk-your-dashscope-api-key-here\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                store = application.state.config_store
                manager = application.state.session_manager
                store.update_settings({"audio_input": "microphone"})
                manager.set_audio_source("microphone")
                original_settings = store.settings_path.read_bytes()

                invalid_payloads: list[dict[str, object]] = [
                    {
                        "settings": {
                            "audio_input": "desktop",
                            "target_lang": "fr",
                        }
                    },
                    {"settings": {"audio_input": "SYSTEM"}},
                    {"settings": {"audio_input": "system "}},
                    {"settings": {"audio_input": ""}},
                    {"settings": {"audio_input": None}},
                    {"settings": {"audio_input": 1}},
                    {"audio_input": "speaker"},
                ]
                with (
                    patch.object(
                        store,
                        "update_settings",
                        wraps=store.update_settings,
                    ) as update_settings,
                    patch.object(
                        manager,
                        "set_audio_source",
                        wraps=manager.set_audio_source,
                    ) as set_audio_source,
                ):
                    for payload in invalid_payloads:
                        with self.subTest(payload=payload):
                            status, body = asyncio.run(
                                asgi_request(
                                    application,
                                    "/api/config",
                                    method="PUT",
                                    payload=payload,
                                )
                            )
                            self.assertEqual(status, 400)
                            self.assertEqual(
                                json.loads(body),
                                {"error": "invalid_audio_input"},
                            )
                    self.assertFalse(update_settings.called)
                    self.assertFalse(set_audio_source.called)

                self.assertEqual(store.settings_path.read_bytes(), original_settings)
                self.assertEqual(store.load_settings()["audio_input"], "microphone")
                self.assertEqual(store.load_settings()["target_lang"], "zh")
                self.assertEqual(manager.audio_source, "microphone")

    def test_audio_stop_wait_budget_covers_backend_close_budget(self) -> None:
        self.assertGreaterEqual(
            main_module.AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS,
            DEFAULT_CLOSE_TIMEOUT_SECONDS,
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=placeholder\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                runtime = application.state.audio_runtime
                assert runtime is not None

                def slow_stop() -> None:
                    time.sleep(0.12)

                with (
                    patch.object(runtime, "stop", new=slow_stop),
                    patch(
                        "app.main.AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS",
                        0.05,
                    ),
                ):
                    status, body = asyncio.run(
                        asgi_request(
                            application,
                            "/api/overlay/hide",
                            method="POST",
                        )
                    )
        self.assertEqual(status, 503)
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertIn("audio:TimeoutError", payload["stop_error"])

    def test_config_restart_reports_audio_stop_timeout_without_starting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=sk-your-dashscope-api-key-here\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                store = application.state.config_store
                manager = application.state.session_manager
                runtime = application.state.audio_runtime
                assert runtime is not None
                store.update_settings({"audio_input": "microphone"})
                manager.set_audio_source("microphone")
                runtime._running = True

                class FakeClient:
                    async def send_text(self, _message: str) -> None:
                        return None

                    async def close(self, **_kwargs: object) -> None:
                        return None

                manager.add_client("main", FakeClient())

                def slow_stop() -> None:
                    time.sleep(0.12)

                start_calls: list[bool] = []

                def tracked_start() -> bool:
                    start_calls.append(True)
                    return True

                async def scenario() -> tuple[int, dict[str, object], float]:
                    loop = asyncio.get_running_loop()
                    started = loop.time()
                    status, body = await asgi_request(
                        application,
                        "/api/config",
                        method="PUT",
                        payload={"settings": {"audio_input": "both"}},
                    )
                    elapsed = loop.time() - started
                    return status, json.loads(body), elapsed

                with (
                    patch.object(runtime, "stop", new=slow_stop),
                    patch.object(runtime, "start", new=tracked_start),
                    patch(
                        "app.main.AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS",
                        0.05,
                    ),
                ):
                    status, payload, elapsed = asyncio.run(scenario())

        self.assertEqual(status, 200)
        self.assertEqual(
            payload["audio_capture_restart"],
            {
                "ok": False,
                "status": "audio_restart_failed",
                "error": "audio:TimeoutError",
                "hint": "检查音频设备和权限后重试。",
            },
        )
        self.assertEqual(start_calls, [])
        self.assertLess(elapsed, 1.0)
        self.assertEqual(application.state.audio_stop_error, "audio:TimeoutError")

    def test_websocket_disconnect_bounds_audio_stop_and_records_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=sk-your-dashscope-api-key-here\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                manager = application.state.session_manager
                runtime = application.state.audio_runtime
                assert runtime is not None

                release_stop = threading.Event()

                def slow_stop() -> None:
                    release_stop.wait(timeout=5.0)

                websocket_step = 0

                async def receive() -> dict[str, object]:
                    nonlocal websocket_step
                    websocket_step += 1
                    if websocket_step == 1:
                        return {"type": "websocket.connect"}
                    return {"type": "websocket.disconnect", "code": 1000}

                websocket_messages: list[dict[str, object]] = []

                async def send(message: dict[str, object]) -> None:
                    websocket_messages.append(message)

                scope: dict[str, object] = {
                    "type": "websocket",
                    "asgi": {"version": "3.0", "spec_version": "2.3"},
                    "http_version": "1.1",
                    "scheme": "ws",
                    "path": "/ws/main",
                    "raw_path": b"/ws/main",
                    "query_string": b"",
                    "root_path": "",
                    "headers": [(b"host", b"testserver")],
                    "server": ("testserver", 80),
                    "client": ("127.0.0.1", 50000),
                    "subprotocols": [],
                    "state": {},
                }

                async def scenario() -> tuple[float, int, dict[str, object]]:
                    loop = asyncio.get_running_loop()
                    started = loop.time()
                    await application(scope, receive, send)  # type: ignore[arg-type]
                    elapsed = loop.time() - started
                    health_status, health_body = await asgi_get(
                        application,
                        "/api/health",
                        b"fast=1",
                    )
                    release_stop.set()
                    return elapsed, health_status, json.loads(health_body)

                try:
                    with (
                        patch.object(runtime, "stop", new=slow_stop),
                        patch(
                            "app.main.AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS",
                            0.05,
                        ),
                    ):
                        elapsed, health_status, health_payload = asyncio.run(
                            scenario()
                        )
                finally:
                    release_stop.set()

        self.assertEqual(manager.active_client_count("main"), 0)
        self.assertLess(elapsed, 1.0)
        self.assertEqual(health_status, 200)
        self.assertEqual(
            health_payload["audio_stop_error"],
            "audio:TimeoutError",
        )
        self.assertEqual(
            application.state.audio_stop_error,
            "audio:TimeoutError",
        )

    def test_lifespan_audio_stop_timeout_preserves_shutdown_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=sk-your-dashscope-api-key-here\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                manager = application.state.session_manager
                glossary_store = application.state.glossary_store
                runtime = application.state.audio_runtime
                assert runtime is not None
                events: list[str] = []
                original_stop_audio_runtime = main_module._stop_audio_runtime
                original_stop_all = manager.stop_all
                original_glossary_stop = glossary_store.stop_background_load

                async def tracked_stop_audio_runtime(
                    candidate: object,
                ) -> str | None:
                    events.append("runtime")
                    return await original_stop_audio_runtime(candidate)

                def slow_stop() -> None:
                    time.sleep(0.12)

                async def tracked_stop_all() -> None:
                    events.append("manager")
                    await original_stop_all()

                def tracked_glossary_stop() -> None:
                    events.append("glossary")
                    original_glossary_stop()

                def tracked_overlay_stop(_application: object) -> None:
                    events.append("overlay")

                async def scenario() -> float:
                    loop = asyncio.get_running_loop()
                    started = loop.time()
                    async with application.router.lifespan_context(application):
                        pass
                    return loop.time() - started

                with (
                    patch.object(runtime, "stop", new=slow_stop),
                    patch.object(
                        main_module,
                        "_stop_audio_runtime",
                        new=tracked_stop_audio_runtime,
                    ),
                    patch.object(manager, "stop_all", new=tracked_stop_all),
                    patch.object(
                        glossary_store,
                        "stop_background_load",
                        new=tracked_glossary_stop,
                    ),
                    patch(
                        "app.main._stop_overlay_process",
                        new=tracked_overlay_stop,
                    ),
                    patch(
                        "app.main.AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS",
                        0.05,
                    ),
                ):
                    elapsed = asyncio.run(scenario())

        self.assertLess(elapsed, 1.0)
        self.assertEqual(events, ["runtime", "overlay", "glossary", "manager"])
        self.assertEqual(
            application.state.audio_stop_error,
            "audio:TimeoutError",
        )

    def test_start_failure_is_visible_without_leaking_raw_error(self) -> None:
        class FailingBackend:
            name = "sounddevice"

            def attach_diagnostics(
                self,
                diagnostics: pipeline.AudioFlowDiagnostics,
            ) -> None:
                self.diagnostics = diagnostics

            def open_stream(self, **_kwargs: object) -> None:
                raise backend.AudioDeviceError(
                    "mic_permission_denied",
                    "failed private device SECRET-77",
                    "hint",
                )

            def close(self) -> None:
                return None

        class FakeManager:
            audio_source = "microphone"

        failing_backend = FailingBackend()
        runtime = AudioRuntime(FakeManager())  # type: ignore[arg-type]
        with patch("app.main.create_audio_backend", return_value=failing_backend):
            with self.assertRaises(backend.AudioDeviceError):
                runtime.start()

        snapshot = runtime.diagnostics_snapshot()
        self.assertEqual(snapshot["status"], "error")
        self.assertFalse(snapshot["running"])
        self.assertEqual(snapshot["backend"], "sounddevice")
        self.assertEqual(snapshot["capture_errors"], 1)
        self.assertEqual(snapshot["last_error_code"], "mic_permission_denied")
        self.assertNotIn("SECRET-77", json.dumps(snapshot))

    def test_fast_health_exposes_only_fixed_privacy_safe_audio_fields(self) -> None:
        expected_keys = {
            "available",
            "status",
            "running",
            "session_generation",
            "session_phase",
            "backend",
            "audio_source",
            "stream_active",
            "capture_callbacks",
            "capture_bytes",
            "silent_frames",
            "callback_status_events",
            "callback_overflows",
            "callback_errors",
            "capture_errors",
            "frames_generated",
            "frames_routed",
            "frames_accepted",
            "frames_dropped",
            "last_callback_monotonic",
            "last_status_monotonic",
            "last_overflow_monotonic",
            "last_capture_error_monotonic",
            "last_frame_generated_monotonic",
            "last_frame_routed_monotonic",
            "last_event_monotonic",
            "last_error_code",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=placeholder\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=True)
                runtime = application.state.audio_runtime
                runtime._on_audio(pcm())
                with patch(
                    "app.main._health_audio",
                    side_effect=AssertionError(
                        "fast health must not enumerate audio devices"
                    ),
                ):
                    status, body = asyncio.run(
                        asgi_get(application, "/api/health", b"fast=1")
                    )

                disabled = create_app(root, enable_audio_capture=False)
                disabled_status, disabled_body = asyncio.run(
                    asgi_get(disabled, "/api/health", b"fast=1")
                )

        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["fast"])
        self.assertEqual(payload["audio_backend"], "skipped")
        snapshot = payload["audio_diagnostics"]
        self.assertEqual(set(snapshot), expected_keys)
        self.assertTrue(snapshot["available"])
        self.assertEqual(snapshot["status"], "idle")
        self.assertEqual(snapshot["session_generation"], 0)
        self.assertEqual(snapshot["session_phase"], "idle")
        self.assertEqual(snapshot["capture_callbacks"], 1)
        self.assertEqual(snapshot["capture_bytes"], pipeline.CHUNK_BYTES)
        self.assertEqual(snapshot["frames_generated"], 1)
        self.assertEqual(snapshot["silent_frames"], 1)
        self.assertEqual(snapshot["frames_routed"], 1)
        self.assertEqual(snapshot["frames_dropped"], 1)
        for value in snapshot.values():
            self.assertIn(
                type(value),
                {str, int, float, bool, type(None)},
            )
        self.assertEqual(disabled_status, 200)
        disabled_snapshot = json.loads(disabled_body)["audio_diagnostics"]
        self.assertEqual(set(disabled_snapshot), expected_keys)
        self.assertFalse(disabled_snapshot["available"])
        self.assertEqual(disabled_snapshot["status"], "disabled")
        self.assertEqual(disabled_snapshot["session_generation"], 0)
        self.assertEqual(disabled_snapshot["session_phase"], "disabled")

    def test_health_reports_safe_correction_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=placeholder\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=False)
                worker = application.state.patch_worker
                worker.update_settings(
                    {
                        "correction_enabled": True,
                        "correction_mode": "llm",
                        "correction_model": "qwen-flash",
                    }
                )
                worker.llm_call_count = 4
                worker.network_request_count = 3
                worker.patches_emitted = 2
                status, body = asyncio.run(
                    asgi_get(application, "/api/health", b"fast=1")
                )

                worker.update_settings(
                    {
                        "correction_enabled": False,
                        "correction_mode": "rules",
                        "correction_model": "qwen-turbo",
                    }
                )
                worker.llm_call_count = 0
                worker.network_request_count = 0
                worker.patches_emitted = 0
                disabled_status, disabled_body = asyncio.run(
                    asgi_get(application, "/api/health", b"fast=1")
                )

        self.assertEqual(status, 200)
        payload = json.loads(body)
        diagnostics = payload["correction_diagnostics"]
        self.assertEqual(
            diagnostics,
            {
                "enabled": True,
                "mode": "llm",
                "model": "qwen-flash",
                "llm_call_count": 4,
                "network_request_count": 3,
                "patches_emitted": 2,
            },
        )
        self.assertEqual(disabled_status, 200)
        self.assertEqual(
            json.loads(disabled_body)["correction_diagnostics"],
            {
                "enabled": False,
                "mode": "rules",
                "model": "qwen-turbo",
                "llm_call_count": 0,
                "network_request_count": 0,
                "patches_emitted": 0,
            },
        )

    def test_health_reports_privacy_safe_engine_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                "DASHSCOPE_API_KEY=placeholder\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                application = create_app(root, enable_audio_capture=False)
                controller = application.state.session_manager.controller("main")
                assert controller is not None
                controller.diagnostics_snapshot = lambda: {  # type: ignore[method-assign]
                    "available": True,
                    "provider": "aidge_bidirectional",
                    "state": "ready",
                    "usage": {
                        "total_input_audio_seconds": 7,
                        "unique_records": 2,
                        "by_type": {"TEXT": 2},
                    },
                    "segments": {"pending": 0},
                }
                status, body = asyncio.run(
                    asgi_get(application, "/api/health", b"fast=1")
                )

        self.assertEqual(status, 200)
        diagnostics = json.loads(body)["engine_diagnostics"]["main"]
        self.assertTrue(diagnostics["available"])
        self.assertEqual(
            diagnostics["usage"]["total_input_audio_seconds"],
            7,
        )
        self.assertEqual(diagnostics["usage"]["by_type"], {"TEXT": 2})
        self.assertNotIn("PRIVATE_SOURCE_FRAGMENT", json.dumps(diagnostics))


if __name__ == "__main__":
    unittest.main()
