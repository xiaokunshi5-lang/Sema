from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from app.audio.windows_microphone import WindowsMicrophoneBackend


class FakeRawInputStream:
    def __init__(
        self,
        module: "FakeSoundDevice",
        *,
        device: int,
        channels: int,
        samplerate: int,
        blocksize: int,
        dtype: str,
        callback,
    ) -> None:
        self.module = module
        self.device = device
        self.channels = channels
        self.samplerate = samplerate
        self.blocksize = blocksize
        self.dtype = dtype
        self.callback = callback
        self.active = False
        self.closed = False
        module.attempts.append(device)
        if device in module.fail_devices:
            raise RuntimeError(f"Invalid device {device}")

    def start(self) -> None:
        if self.device in self.module.fail_on_start:
            raise RuntimeError("stream start failed")
        self.active = True
        self.module.started.append(self.device)
        if self.module.emit_audio:
            pcm = b"\x10\x00\xf0\xff" * (self.blocksize * self.channels)
            self.callback(pcm, self.blocksize, None, None)

    def stop(self) -> None:
        self.active = False

    def close(self) -> None:
        self.active = False
        self.closed = True


class FakeSoundDevice:
    def __init__(self, *, fail_devices: set[int] | None = None) -> None:
        self.fail_devices = set(fail_devices or ())
        self.fail_on_start: set[int] = set()
        self.attempts: list[int] = []
        self.started: list[int] = []
        self.emit_audio = False
        self._hosts = [
            {
                "name": "Windows WASAPI",
                "default_input_device": 17,
            },
            {
                "name": "Windows WDM-KS",
                "default_input_device": 32,
            },
        ]
        rows: list[dict[str, object] | None] = [None] * 33
        rows[17] = {
            "name": "阵列麦克风 (AMD Audio Device)",
            "hostapi": 0,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        }
        rows[18] = {
            "name": "麦克风阵列 (UU远程虚拟音频设备)",
            "hostapi": 0,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        }
        rows[27] = {
            "name": "麦克风 (Realtek HD Audio Mic input)",
            "hostapi": 1,
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
        }
        rows[28] = {
            "name": "Microphone Array (UU远程虚拟麦克风阵列（前置）)",
            "hostapi": 1,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        }
        rows[32] = {
            "name": "阵列麦克风 (AMDAfdInstall Wave Microphone - 0)",
            "hostapi": 1,
            "max_input_channels": 2,
            "default_samplerate": 48000.0,
        }
        self._rows = rows
        self.RawInputStream = lambda **kwargs: FakeRawInputStream(self, **kwargs)

    def query_hostapis(self):
        return self._hosts

    def query_devices(self):
        return self._rows


class WindowsMicrophoneBackendTests(unittest.TestCase):
    def test_prefers_wdm_ks_microphone_and_maps_stale_wasapi_index(self) -> None:
        module = FakeSoundDevice(fail_devices={17})
        module.emit_audio = True
        backend = WindowsMicrophoneBackend(module=module)

        self.assertEqual(backend.preferred_input_device().index, 32)
        self.assertEqual(
            [device.index for device in backend.list_input_devices()],
            [27, 32, 28],
        )
        self.assertIn(
            17,
            {
                device.index
                for device in backend.list_input_devices(
                    include_legacy_aliases=True
                )
            },
        )
        backend.open_stream(device=17, callback=lambda _pcm: None)
        try:
            self.assertEqual(backend.device_index, 32)
            self.assertEqual(module.attempts, [17, 32])
            self.assertEqual(module.started, [32])
            self.assertTrue(backend.is_active())
        finally:
            backend.close()
        self.assertFalse(backend.is_active())

    def test_falls_back_when_default_wdm_ks_endpoint_is_invalid(self) -> None:
        module = FakeSoundDevice(fail_devices={32, 17})
        received: list[bytes] = []
        module.emit_audio = True
        backend = WindowsMicrophoneBackend(module=module)

        backend.open_stream(callback=received.append)
        try:
            self.assertEqual(backend.preferred_input_device().index, 32)
            self.assertEqual(backend.device_index, 27)
            self.assertEqual(module.attempts, [32, 27])
            self.assertIsNone(backend.last_error)
        finally:
            backend.close()

    def test_returns_structured_error_when_every_candidate_fails(self) -> None:
        module = FakeSoundDevice(fail_devices={17, 18, 27, 28, 32})
        backend = WindowsMicrophoneBackend(module=module)

        with self.assertRaises(Exception) as raised:
            backend.open_stream(callback=lambda _pcm: None)
        self.assertEqual(getattr(raised.exception, "code", None), "invalid_audio_device")
        self.assertFalse(backend.is_active())

    def test_watchdog_requests_refresh_when_callbacks_stop(self) -> None:
        module = FakeSoundDevice()
        module.emit_audio = True
        refreshes: list[WindowsMicrophoneBackend] = []
        backend = WindowsMicrophoneBackend(
            module=module,
            on_reenumeration_required=refreshes.append,
        )
        with (
            patch(
                "app.audio.windows_microphone.MICROPHONE_WATCHDOG_INTERVAL_SECONDS",
                0.01,
            ),
            patch(
                "app.audio.windows_microphone.MICROPHONE_CALLBACK_STALE_SECONDS",
                0.02,
            ),
        ):
            backend.open_stream(callback=lambda _pcm: None)
            try:
                deadline = time.monotonic() + 1.0
                while not refreshes and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(refreshes, [backend])
                self.assertEqual(
                    getattr(backend.last_error, "code", None),
                    "audio_device_reenumeration_required",
                )
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
