"""R11 AC-R11-01: system-audio probes degrade instead of crashing."""

from __future__ import annotations

import asyncio
import json
import threading
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.audio.backend import AudioDeviceError, AudioDeviceInfo, SystemLoopbackBackend
from app.audio.device_probe import SystemAudioProbe, probe_system_audio
from app.config_store import ConfigStore
from app.main import create_app
from tests.unit.test_bootstrap_config import PLACEHOLDER, asgi_request


def json_request(application, path, method="GET", payload=None):
    response = asyncio.run(asgi_request(application, path, method=method, payload=payload))
    return response, json.loads(response.body)


def make_probe(status: str, loopback_available: bool) -> SystemAudioProbe:
    return SystemAudioProbe(
        backend="sounddevice",
        loopback_available=loopback_available,
        loopback_devices=[{"index": 2, "name": "BlackHole 2ch"}] if loopback_available else [],
        input_devices=[{"index": 0, "name": "MacBook Pro Microphone"}],
        status=status,
        hint="install blackhole" if not loopback_available else "",
    )


class SystemAudioProbeTests(unittest.TestCase):
    def test_probe_result_has_required_contract_fields(self) -> None:
        probe = make_probe("loopback_missing", False)
        self.assertEqual(probe.status, "loopback_missing")
        self.assertFalse(probe.loopback_available)
        self.assertEqual(probe.input_devices[0]["name"], "MacBook Pro Microphone")

    def test_audio_devices_http_probe_timeout_returns_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\\nWORKSPACE_ID=\\n",
                encoding="utf-8",
            )
            app = create_app(root, enable_audio_capture=False)
            probe_started = threading.Event()
            release_probe = threading.Event()

            def slow_probe() -> SystemAudioProbe:
                probe_started.set()
                release_probe.wait(2.0)
                return make_probe("available", True)

            with (
                patch("app.main.AUDIO_DEVICE_PROBE_TIMEOUT_SECONDS", 0.05),
                patch("app.main.probe_system_audio", side_effect=slow_probe),
            ):
                loop = asyncio.new_event_loop()
                try:
                    started_at = time.monotonic()
                    response = loop.run_until_complete(
                        asgi_request(app, "/api/audio/devices")
                    )
                    elapsed = time.monotonic() - started_at
                    payload = json.loads(response.body)
                finally:
                    release_probe.set()
                    loop.run_until_complete(loop.shutdown_default_executor())
                    loop.close()
            self.assertTrue(probe_started.is_set())
            self.assertLess(elapsed, 0.5)
            self.assertEqual(response.status, 200)
            self.assertEqual(payload["status"], "probe_timeout")
            self.assertFalse(payload["loopback_available"])

    def test_api_preserves_selected_mode_when_loopback_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n"
            )
            app = create_app(root, enable_audio_capture=False)
            probe = make_probe("loopback_missing", False)
            with patch("app.main.probe_system_audio", return_value=probe):
                response, payload = json_request(
                    app,
                    "/api/audio/input",
                    method="POST",
                    payload={"mode": "both"},
                )
            self.assertEqual(response.status, 200)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["status"], "loopback_missing")
            self.assertTrue(payload["system_audio_idle"])
            self.assertEqual(payload["settings"]["audio_input"], "both")
            self.assertEqual(payload["channel_b_status"], "loopback_missing")

    def test_api_probe_timeout_does_not_downgrade_selected_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n"
            )
            app = create_app(root, enable_audio_capture=False)
            release_probe = threading.Event()

            def slow_probe() -> SystemAudioProbe:
                release_probe.wait(1.0)
                return make_probe("available", True)

            with (
                patch("app.main.AUDIO_DEVICE_PROBE_TIMEOUT_SECONDS", 0.05),
                patch("app.main.probe_system_audio", side_effect=slow_probe),
            ):
                try:
                    response, payload = json_request(
                        app,
                        "/api/audio/input",
                        method="POST",
                        payload={"mode": "system"},
                    )
                finally:
                    release_probe.set()
            self.assertEqual(response.status, 200)
            self.assertEqual(payload["status"], "probe_timeout")
            self.assertEqual(payload["settings"]["audio_input"], "system")
            self.assertTrue(payload["system_audio_idle"])

    def test_api_accepts_available_loopback_for_both(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n"
            )
            app = create_app(root, enable_audio_capture=False)
            probe = make_probe("available", True)
            with patch("app.main.probe_system_audio", return_value=probe):
                response, payload = json_request(
                    app,
                    "/api/audio/input",
                    method="POST",
                    payload={"mode": "both"},
                )
            self.assertEqual(response.status, 200)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["status"], "available")
            self.assertEqual(payload["settings"]["audio_input"], "both")

    def test_session_switch_preserves_system_mode_without_probe_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n"
            )
            app = create_app(root, enable_audio_capture=False)
            response, payload = json_request(
                app,
                "/api/session/switch",
                method="POST",
                payload={"audio_input": "system"},
            )
            self.assertEqual(response.status, 200)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["user_settings"]["audio_input"], "system")
            self.assertEqual(payload["channel_b_status"], "configured")

    def test_config_store_repairs_invalid_audio_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n"
            )
            store = ConfigStore(root)
            settings = store.update_settings({"audio_input": "speaker"})
            self.assertEqual(settings["audio_input"], "both")

    def test_windows_probe_lists_microphones_separately_from_loopbacks(self) -> None:
        class FakeBackend:
            def __init__(self, name: str, devices: list[AudioDeviceInfo]) -> None:
                self.name = name
                self.devices = devices

            def list_input_devices(self) -> list[AudioDeviceInfo]:
                return self.devices

            def close(self) -> None:
                return None

        loopback_backend = FakeBackend(
            "soundcard",
            [
                AudioDeviceInfo(0, "Conference Mic", 1, 48_000),
                AudioDeviceInfo(1, "Speakers (WASAPI)", 2, 48_000, True),
            ],
        )
        microphone_backend = FakeBackend(
            "sounddevice",
            [AudioDeviceInfo(7, "Conference Mic", 2, 48_000)],
        )
        with (
            patch("app.audio.device_probe.sys.platform", "win32"),
            patch(
                "app.audio.device_probe.create_system_loopback_backend",
                return_value=loopback_backend,
            ),
            patch(
                "app.audio.device_probe.create_audio_backend",
                return_value=microphone_backend,
            ),
        ):
            probe = probe_system_audio()

        self.assertTrue(probe.loopback_available)
        self.assertEqual([item["name"] for item in probe.loopback_devices], ["Speakers (WASAPI)"])
        self.assertEqual([item["name"] for item in probe.input_devices], ["Conference Mic"])
        self.assertEqual(probe.input_devices[0]["index"], 7)

    def test_system_loopback_prefers_stereo_mix_when_available(self) -> None:
        class FakeBackend:
            def __init__(
                self,
                name: str,
                devices: list[AudioDeviceInfo] | None = None,
                error: AudioDeviceError | None = None,
            ) -> None:
                self.name = name
                self.devices = devices or []
                self.error = error
                self.opened: list[int | None] = []
                self.close_calls = 0
                self.list_calls = 0

            def list_input_devices(self) -> list[AudioDeviceInfo]:
                self.list_calls += 1
                if self.error is not None:
                    raise self.error
                return list(self.devices)

            def open_stream(self, **kwargs: object) -> None:
                self.opened.append(kwargs.get("device"))  # type: ignore[arg-type]
                callback = kwargs.get("callback")
                if callable(callback):
                    callback(b"\x00\x00")

            def is_active(self) -> bool:
                return bool(self.opened)

            def close(self) -> None:
                self.close_calls += 1

        primary = FakeBackend(
            "soundcard-worker",
            error=AudioDeviceError(
                "loopback_probe_timeout",
                "WASAPI worker failed",
                "检查默认扬声器输出。",
            ),
        )
        fallback = FakeBackend(
            "sounddevice",
            [
                AudioDeviceInfo(12, "USB Microphone", 2, 48_000),
                AudioDeviceInfo(29, "立体声混音 (Realtek)", 2, 48_000, True),
            ],
        )
        backend = SystemLoopbackBackend(
            primary_backend=primary,
            fallback_backend=fallback,
        )

        devices = backend.list_input_devices()
        self.assertEqual([device.index for device in devices], [29])
        self.assertTrue(devices[0].is_loopback)

        backend.open_stream(device=29, callback=lambda _pcm: None)
        self.assertEqual(fallback.opened, [29])
        self.assertEqual(primary.list_calls, 0)
        self.assertTrue(backend.is_active())
        backend.close()
        self.assertGreaterEqual(fallback.close_calls, 1)

    def test_system_loopback_uses_wasapi_when_stereo_mix_is_absent(self) -> None:
        class FakeBackend:
            def __init__(
                self,
                name: str,
                devices: list[AudioDeviceInfo],
            ) -> None:
                self.name = name
                self.devices = devices
                self.opened: list[int | None] = []

            def list_input_devices(self) -> list[AudioDeviceInfo]:
                return list(self.devices)

            def open_stream(self, **kwargs: object) -> None:
                self.opened.append(kwargs.get("device"))  # type: ignore[arg-type]
                callback = kwargs.get("callback")
                if callable(callback):
                    callback(b"\x00\x00")

            def is_active(self) -> bool:
                return bool(self.opened)

            def close(self) -> None:
                return None

        fallback = FakeBackend(
            "sounddevice",
            [AudioDeviceInfo(12, "USB Microphone", 2, 48_000)],
        )
        primary = FakeBackend(
            "soundcard-worker",
            [AudioDeviceInfo(0, "Speakers (WASAPI)", 2, 48_000, True)],
        )
        backend = SystemLoopbackBackend(
            primary_backend=primary,
            fallback_backend=fallback,
        )

        devices = backend.list_input_devices()
        self.assertEqual([device.index for device in devices], [0])
        backend.open_stream(device=0, callback=lambda _pcm: None)
        self.assertEqual(primary.opened, [0])
        backend.close()

    def test_system_loopback_health_poll_stays_non_blocking_during_open(self) -> None:
        entered_open = threading.Event()
        release_open = threading.Event()

        class SlowOpenBackend:
            name = "sounddevice"

            def list_input_devices(self) -> list[AudioDeviceInfo]:
                return [
                    AudioDeviceInfo(
                        29,
                        "立体声混音 (Realtek)",
                        2,
                        48_000,
                        True,
                    )
                ]

            def open_stream(self, **_kwargs: object) -> None:
                entered_open.set()
                release_open.wait(2.0)

            def is_active(self) -> bool:
                return True

            def close(self) -> None:
                return None

        backend = SystemLoopbackBackend(
            primary_backend=SlowOpenBackend(),
            fallback_backend=SlowOpenBackend(),
        )
        backend.list_input_devices()
        open_thread = threading.Thread(
            target=backend.open_stream,
            kwargs={"device": 29, "callback": lambda _pcm: None},
        )
        open_thread.start()
        try:
            self.assertTrue(entered_open.wait(1.0))
            started_at = time.monotonic()
            self.assertFalse(backend.is_active())
            self.assertLess(time.monotonic() - started_at, 0.05)
        finally:
            release_open.set()
            open_thread.join(1.0)
            backend.close()


if __name__ == "__main__":
    unittest.main()
