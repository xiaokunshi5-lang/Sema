"""AudioRuntime source selection, mixing, and Mac/WASAPI ownership tests."""

from __future__ import annotations

import threading
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from app.audio.backend import AudioDeviceError, AudioDeviceInfo
from app.main import WINDOWS_REFRESH_MAX_ATTEMPTS, AudioRuntime


class FakeManager:
    def __init__(self, mode: str = "both") -> None:
        self.audio_source = mode
        self.frames: list[tuple[str, bytes]] = []

    def route_audio_frame(self, channel: str, frame: bytes) -> None:
        self.frames.append((channel, frame))


MIC = AudioDeviceInfo(20, "阵列麦克风", 2, 48_000.0, False)
STUDIO_MIC = AudioDeviceInfo(21, "Studio Mic", 1, 48_000.0, False)
LOOPBACK = AudioDeviceInfo(22, "Speaker [Loopback]", 2, 48_000.0, True)
HEADPHONES = AudioDeviceInfo(23, "Headphones [Loopback]", 2, 48_000.0, True)


class FakeWasapiBackend:
    instances: list["FakeWasapiBackend"] = []
    devices: list[AudioDeviceInfo] = [MIC, STUDIO_MIC, LOOPBACK]
    loopback_device: AudioDeviceInfo = LOOPBACK
    fail_loopback = False
    fail_microphone = False
    fail_all = False

    def __init__(
        self,
        on_reenumeration_required=None,
        device_selector=None,
        strict_device: bool = False,
    ) -> None:
        self.device: int | None = None
        self.callback = None
        self.closed = False
        self._device_name = ""
        self._is_loopback = False
        self.reenumeration_error = None
        self.input_reenumeration_error = None
        self.last_error = None
        self.rebuild_count = 0
        self.default_output_change_count = 0
        self._on_reenumeration_required = on_reenumeration_required
        self._device_selector = device_selector
        self._strict_device = bool(strict_device)
        FakeWasapiBackend.instances.append(self)

    @property
    def device_index(self) -> int | None:
        return self.device

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def is_loopback(self) -> bool:
        return self._is_loopback

    @property
    def device_selector(self):
        return self._device_selector

    @staticmethod
    def list_input_devices(
        *,
        include_legacy_aliases: bool = False,
    ) -> list[AudioDeviceInfo]:
        del include_legacy_aliases
        return list(FakeWasapiBackend.devices)

    @staticmethod
    def default_input_device() -> AudioDeviceInfo:
        return MIC

    @staticmethod
    def preferred_input_device() -> AudioDeviceInfo:
        physical = [
            device
            for device in FakeWasapiBackend.devices
            if not device.is_loopback
        ]
        wanted = MIC
        if wanted.index in {device.index for device in physical}:
            return wanted
        return physical[0] if physical else MIC

    @staticmethod
    def default_loopback_device() -> AudioDeviceInfo:
        return FakeWasapiBackend.loopback_device

    def open_stream(self, device=None, callback=None, **_kwargs) -> None:
        if FakeWasapiBackend.fail_all:
            raise RuntimeError("no audio device")
        if device == LOOPBACK.index and FakeWasapiBackend.fail_loopback:
            raise RuntimeError("loopback disappeared")
        if device in {MIC.index, STUDIO_MIC.index} and FakeWasapiBackend.fail_microphone:
            raise RuntimeError("microphone disappeared")
        self.device = device
        self.callback = callback
        device_info = next(
            item for item in FakeWasapiBackend.devices if item.index == device
        )
        self._device_name = device_info.name
        self._is_loopback = device_info.is_loopback

    def signal_reenumeration(self, name: str) -> None:
        self.reenumeration_error = AudioDeviceError(
            "audio_device_reenumeration_required",
            f"Windows 默认播放设备已切换到 {name}，但音频库尚未枚举该端点",
            "需要重新初始化 Windows 音频设备列表后重试。",
        )
        callback = self._on_reenumeration_required
        if callback is not None:
            callback(self)

    def close(self) -> None:
        self.closed = True


class FakeMacBackend:
    def __init__(self) -> None:
        self.callback = None
        self.closed = False

    def open_stream(self, callback=None, **_kwargs) -> None:
        self.callback = callback

    def close(self) -> None:
        self.closed = True


@contextmanager
def patched_windows_backends():
    """Route both Windows capture backends through the same deterministic fake."""

    with (
        patch("app.audio.wasapi.WasapiBackend", FakeWasapiBackend),
        patch(
            "app.audio.windows_microphone.WindowsMicrophoneBackend",
            FakeWasapiBackend,
        ),
    ):
        yield


class AudioRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeWasapiBackend.instances = []
        FakeWasapiBackend.devices = [MIC, STUDIO_MIC, LOOPBACK]
        FakeWasapiBackend.loopback_device = LOOPBACK
        FakeWasapiBackend.fail_loopback = False
        FakeWasapiBackend.fail_microphone = False
        FakeWasapiBackend.fail_all = False

    def start_runtime(self, manager: FakeManager, settings: dict | None = None):
        runtime = AudioRuntime(
            manager,  # type: ignore[arg-type]
            settings_provider=(lambda: settings) if settings is not None else None,
        )
        with (
            patch("app.main.IS_WINDOWS", True),
            patched_windows_backends(),
        ):
            self.assertTrue(runtime.start())
        return runtime

    def refresh_runtime(self, runtime: AudioRuntime, native_name: str) -> None:
        with (
            patched_windows_backends(),
            patch(
                "app.audio.wasapi_native.native_default_render_friendly_name",
                return_value=native_name,
            ),
        ):
            runtime._refresh_windows_streams()

    def test_both_mode_mixes_microphone_and_system_into_one_frame_per_channel(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)

        self.assertEqual(len(FakeWasapiBackend.instances), 2)
        microphone = next(item for item in FakeWasapiBackend.instances if item.device == 20)
        system = next(item for item in FakeWasapiBackend.instances if item.device == 22)
        self.assertIsNotNone(runtime.mixer)

        manager.frames.clear()
        quiet = b"\x90\x01" * 800
        microphone.callback(b"\x00\x00" * 800)
        self.assertEqual(manager.frames, [])
        system.callback(quiet)
        self.assertEqual(len(manager.frames), 3)
        self.assertTrue(all(len(frame) == 1_600 for _channel, frame in manager.frames))
        self.assertTrue(all(frame == quiet for _channel, frame in manager.frames))
        self.assertEqual(runtime.mixer.stats().mixed_frames, 1)

        manager.frames.clear()
        microphone.callback(quiet)
        system.callback(b"\x00\x00" * 800)
        mixed = [frame for _channel, frame in manager.frames]
        self.assertEqual(len(mixed), 3)
        self.assertTrue(all(frame == mixed[0] for frame in mixed))
        self.assertNotEqual(mixed[0], quiet)
        self.assertEqual(runtime.mixer.stats().mixed_frames, 2)

        runtime.stop()
        self.assertFalse(runtime.is_running)
        self.assertIsNone(runtime.mixer)
        self.assertTrue(microphone.closed)
        self.assertTrue(system.closed)

    def test_mic_only_refresh_recovers_without_render_endpoint(self) -> None:
        manager = FakeManager("microphone")
        runtime = self.start_runtime(manager, {"input_device": "Studio Mic"})
        old_microphone = next(
            item for item in FakeWasapiBackend.instances if item.device == 21
        )
        old_microphone.input_reenumeration_error = AudioDeviceError(
            "input_device_missing",
            "stale",
        )
        FakeWasapiBackend.devices = [
            AudioDeviceInfo(25, "Studio Mic", 1, 48_000.0, False),
        ]
        with patched_windows_backends():
            runtime._refresh_windows_streams(sources={"microphone"})

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.last_microphone_error)
        self.assertEqual([item.device for item in runtime.backends], [25])
        self.assertIsNone(runtime.mixer)
        self.assertEqual(runtime._refresh_retry_sources, set())
        runtime.stop()

    def test_mic_refresh_does_not_accept_other_device_at_old_index(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "Studio Mic"})
        old_microphone = next(
            item for item in FakeWasapiBackend.instances if item.device == 21
        )
        old_microphone.input_reenumeration_error = AudioDeviceError(
            "input_device_missing",
            "stale",
        )
        FakeWasapiBackend.devices = [
            MIC,
            AudioDeviceInfo(21, "Other Mic", 1, 48_000.0, False),
            LOOPBACK,
            HEADPHONES,
        ]
        FakeWasapiBackend.loopback_device = HEADPHONES
        with (
            patched_windows_backends(),
            patch(
                "app.audio.wasapi_native.native_default_render_friendly_name",
                return_value="Headphones",
            ),
        ):
            runtime._refresh_windows_streams(sources={"microphone"})

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        self.assertEqual([item.device for item in runtime.backends], [23])
        self.assertIsNone(runtime.mixer)
        self.assertEqual(runtime._refresh_retry_sources, {"microphone"})
        runtime.stop()

    def test_mic_retry_still_rejects_other_device_at_old_numeric_index(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "21"})
        old_microphone = next(
            item for item in FakeWasapiBackend.instances if item.device == 21
        )
        old_microphone.input_reenumeration_error = AudioDeviceError(
            "input_device_missing",
            "stale",
        )
        FakeWasapiBackend.devices = [
            MIC,
            AudioDeviceInfo(21, "Other Mic", 1, 48_000.0, False),
            LOOPBACK,
            HEADPHONES,
        ]
        FakeWasapiBackend.loopback_device = HEADPHONES
        with (
            patched_windows_backends(),
            patch(
                "app.audio.wasapi_native.native_default_render_friendly_name",
                return_value="Headphones",
            ),
        ):
            runtime._refresh_windows_streams(sources={"microphone"})
            self.assertEqual(runtime._session_microphone_name, "Studio Mic")
            self.assertEqual(runtime._session_microphone_selector, "21")
            self.assertEqual(runtime._refresh_retry_sources, {"microphone"})
            runtime._refresh_windows_streams(sources={"microphone"})

        self.assertEqual([item.device for item in runtime.backends], [23])
        self.assertIsNone(runtime.mixer)
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        self.assertEqual(runtime._refresh_retry_sources, {"microphone"})
        runtime.stop()

    def test_mic_only_required_refresh_keeps_existing_loopback(self) -> None:
        manager = FakeManager("microphone")
        runtime = self.start_runtime(manager, {"input_device": "Studio Mic"})
        manager.audio_source = "both"
        old_microphone = next(
            item for item in FakeWasapiBackend.instances if item.device == 21
        )
        old_microphone.input_reenumeration_error = AudioDeviceError(
            "input_device_missing",
            "stale",
        )
        FakeWasapiBackend.devices = [LOOPBACK]
        FakeWasapiBackend.loopback_device = LOOPBACK
        with patched_windows_backends():
            runtime._refresh_windows_streams(sources={"microphone"})

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        self.assertEqual([item.device for item in runtime.backends], [22])
        self.assertIsNone(runtime.mixer)
        self.assertEqual(runtime._refresh_retry_sources, {"microphone"})
        runtime.stop()

    def test_system_retry_recovers_after_endpoint_returns(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)
        self.refresh_runtime(runtime, "Headset Earphone (New USB)")
        self.assertEqual(runtime._refresh_retry_sources, {"system"})
        FakeWasapiBackend.devices = [MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = HEADPHONES
        with (
            patched_windows_backends(),
            patch(
                "app.audio.wasapi_native.native_default_render_friendly_name",
                return_value="Headphones",
            ),
        ):
            runtime._refresh_windows_streams(sources=runtime._refresh_retry_sources)

        self.assertIsNone(runtime._refresh_error)
        self.assertEqual(sorted(item.device for item in runtime.backends), [20, 23])
        self.assertIsNotNone(runtime.mixer)
        self.assertEqual(runtime._refresh_retry_sources, set())
        runtime.stop()

    def test_system_low_frequency_retry_recovers_without_restart(self) -> None:
        manager = FakeManager("both")
        FakeWasapiBackend.devices = [MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = LOOPBACK
        calls = {"count": 0}

        def native_name() -> str:
            calls["count"] += 1
            if calls["count"] <= 4:
                return "Headset Earphone"
            FakeWasapiBackend.loopback_device = HEADPHONES
            return "Headphones"

        with (
            patch("app.main.WINDOWS_REFRESH_RECHECK_SECONDS", 0.05),
            patched_windows_backends(),
            patch(
                "app.audio.wasapi_native.native_default_render_friendly_name",
                side_effect=native_name,
            ),
        ):
            runtime = self.start_runtime(manager)
            system = next(
                item for item in FakeWasapiBackend.instances if item.device == 22
            )
            system.signal_reenumeration("Headset Earphone")
            deadline = time.monotonic() + 2.0
            recovered = False
            while time.monotonic() < deadline:
                with runtime._lock:
                    recovered = runtime._refresh_error is None and any(
                        getattr(backend, "device_index", None) == 23
                        and bool(getattr(backend, "is_loopback", False))
                        for backend in runtime.backends
                    )
                if recovered:
                    break
                time.sleep(0.01)
            self.assertTrue(recovered)
            self.assertGreaterEqual(calls["count"], 5)
            runtime.stop()

    def test_stop_cancels_pending_system_retry(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)
        self.refresh_runtime(runtime, "Headset Earphone (New USB)")
        self.assertEqual(runtime._refresh_retry_sources, {"system"})
        runtime.stop()
        instances = len(FakeWasapiBackend.instances)
        time.sleep(0.05)

        self.assertFalse(runtime.is_running)
        self.assertEqual(runtime._refresh_retry_sources, set())
        self.assertEqual(len(FakeWasapiBackend.instances), instances)

    def test_same_named_default_switch_reopens_the_windows_audio_session(self) -> None:
        runtime = self.start_runtime(FakeManager("system"))
        self.addCleanup(runtime.stop)
        prior = runtime.backends[0]
        prior.reenumeration_error = AudioDeviceError("audio_device_reenumeration_required", "refresh")
        replacement = AudioDeviceInfo(24, LOOPBACK.name, 2, 48_000.0, True)
        FakeWasapiBackend.devices.append(replacement)
        FakeWasapiBackend.loopback_device = replacement

        self.refresh_runtime(runtime, "Speaker")

        self.assertTrue(prior.closed)
        self.assertEqual(runtime.backends[0].device, replacement.index)
        self.assertEqual(runtime.diagnostics()["refresh_count"], 1)

    def test_system_mode_opens_only_loopback(self) -> None:
        manager = FakeManager("system")
        runtime = self.start_runtime(manager)
        self.assertEqual(len(FakeWasapiBackend.instances), 1)
        self.assertEqual(FakeWasapiBackend.instances[0].device, 22)
        self.assertIsNone(runtime.mixer)
        runtime.stop()

    def test_microphone_mode_opens_only_physical_input(self) -> None:
        manager = FakeManager("microphone")
        runtime = self.start_runtime(manager)
        self.assertEqual(len(FakeWasapiBackend.instances), 1)
        self.assertEqual(FakeWasapiBackend.instances[0].device, 20)
        self.assertIsNone(runtime.mixer)
        runtime.stop()

    def test_input_device_setting_selects_configured_microphone(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "Studio Mic"})
        microphone = next(item for item in FakeWasapiBackend.instances if item.device == 21)
        self.assertEqual(microphone.device_name, "Studio Mic")
        self.assertEqual(
            next(item for item in FakeWasapiBackend.instances if item.device == 22).device,
            22,
        )
        self.assertIsNone(runtime.last_microphone_error)
        runtime.stop()

    def test_missing_input_device_surfaces_error_and_keeps_system_audio(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "Missing Mic"})

        self.assertTrue(runtime.is_running)
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(runtime.last_microphone_error.code, "input_device_missing")
        self.assertIsNone(runtime.last_system_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual([item.device for item in runtime.backends], [22])
        warnings = runtime.audio_warnings()
        self.assertEqual(warnings[0]["source"], "microphone")
        self.assertEqual(warnings[0]["code"], "input_device_missing")
        self.assertEqual(
            runtime.diagnostics()["last_microphone_error"]["code"],
            "input_device_missing",
        )
        runtime.stop()

    def test_both_mode_degrades_to_microphone_when_loopback_fails(self) -> None:
        FakeWasapiBackend.fail_loopback = True
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)

        self.assertTrue(runtime.is_running)
        self.assertIsNotNone(runtime.last_system_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual(len(runtime.backends), 1)
        self.assertEqual(runtime.backends[0].device, 20)
        failed = next(item for item in FakeWasapiBackend.instances if item.device is None)
        self.assertTrue(failed.closed)
        runtime.stop()

    def test_both_mode_degrades_to_system_when_microphone_fails(self) -> None:
        FakeWasapiBackend.fail_microphone = True
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)

        self.assertTrue(runtime.is_running)
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertIsNone(runtime.last_system_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual(runtime.audio_warnings()[0]["source"], "microphone")
        self.assertEqual(len(runtime.backends), 1)
        self.assertEqual(runtime.backends[0].device, 22)
        failed = next(item for item in FakeWasapiBackend.instances if item.device is None)
        self.assertTrue(failed.closed)
        runtime.stop()

    def test_all_stream_failures_raise_structured_error(self) -> None:
        FakeWasapiBackend.fail_all = True
        manager = FakeManager("both")
        runtime = AudioRuntime(manager)  # type: ignore[arg-type]
        with (
            patch("app.main.IS_WINDOWS", True),
            patched_windows_backends(),
        ):
            with self.assertRaises(AudioDeviceError):
                runtime.start()
        self.assertFalse(runtime.is_running)
        self.assertIsNone(runtime.mixer)
        self.assertTrue(all(item.closed for item in FakeWasapiBackend.instances))

    def test_refresh_callback_only_signals_and_runs_on_runtime_worker(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)
        system = next(item for item in FakeWasapiBackend.instances if item.device == 22)
        refreshed = threading.Event()

        with patch.object(
            runtime,
            "_refresh_windows_streams",
            side_effect=lambda *_args, **_kwargs: refreshed.set(),
        ):
            system.signal_reenumeration("Headphones")
            self.assertTrue(refreshed.wait(2.0))

        self.assertFalse(system.closed)
        self.assertIsNotNone(runtime._refresh_thread)
        self.assertIsNot(runtime._refresh_thread, threading.current_thread())
        runtime.stop()

    def test_refresh_reopens_explicit_mic_and_new_loopback(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "Studio Mic"})
        old_microphone = next(
            item for item in FakeWasapiBackend.instances if item.device == 21
        )
        old_system = next(item for item in FakeWasapiBackend.instances if item.device == 22)
        FakeWasapiBackend.devices = [MIC, STUDIO_MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = HEADPHONES
        instances_before = len(FakeWasapiBackend.instances)

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(old_microphone.closed)
        self.assertTrue(old_system.closed)
        self.assertEqual(runtime._refresh_count, 1)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNotNone(runtime.mixer)
        self.assertEqual(
            sorted(item.device for item in runtime.backends),
            [21, 23],
        )
        self.assertEqual(len(FakeWasapiBackend.instances) - instances_before, 2)
        runtime.stop()

    def test_refresh_degrades_to_mic_after_bounded_stale_retries(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)
        instances_before = len(FakeWasapiBackend.instances)

        self.refresh_runtime(runtime, "Headset Earphone (New USB)")

        self.assertIsNotNone(runtime._refresh_error)
        self.assertEqual(
            runtime._refresh_error.code,
            "audio_device_reenumeration_required",
        )
        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime.mixer)
        self.assertEqual([item.device for item in runtime.backends], [20])
        self.assertLessEqual(
            len(FakeWasapiBackend.instances) - instances_before,
            WINDOWS_REFRESH_MAX_ATTEMPTS * 2 + 2,
        )
        self.assertEqual(runtime._refresh_retry_sources, {"system"})
        self.assertGreater(runtime._refresh_retry_at, 0.0)
        runtime._on_microphone_audio(b"\x00\x00" * 800)
        warnings = runtime.audio_warnings()
        self.assertEqual(warnings[0]["source"], "system")
        self.assertEqual(
            warnings[0]["code"],
            "audio_device_reenumeration_required",
        )
        runtime.stop()

    def test_refresh_does_not_restart_an_ended_session(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)
        runtime.stop()
        instances_before = len(FakeWasapiBackend.instances)

        self.refresh_runtime(runtime, "Headphones")

        self.assertFalse(runtime.is_running)
        self.assertEqual(runtime.backends, [])
        self.assertEqual(len(FakeWasapiBackend.instances), instances_before)

    def test_refresh_keeps_missing_explicit_mic_error_and_follows_system(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "Missing Mic"})
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        FakeWasapiBackend.devices = [MIC, STUDIO_MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual([item.device for item in runtime.backends], [23])
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        runtime.stop()

    def test_refresh_does_not_fall_back_when_explicit_mic_disappears(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "Studio Mic"})
        self.assertEqual(
            next(item for item in FakeWasapiBackend.instances if item.device == 21).device,
            21,
        )
        FakeWasapiBackend.devices = [MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual([item.device for item in runtime.backends], [23])
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        runtime.stop()

    def test_refresh_recovers_renumbered_explicit_numeric_mic(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "21"})
        self.assertEqual(
            next(item for item in FakeWasapiBackend.instances if item.device == 21).device,
            21,
        )
        FakeWasapiBackend.devices = [
            MIC,
            AudioDeviceInfo(25, "Studio Mic", 1, 48_000.0, False),
            LOOPBACK,
            HEADPHONES,
        ]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.last_microphone_error)
        self.assertIsNotNone(runtime.mixer)
        self.assertEqual(sorted(item.device for item in runtime.backends), [23, 25])
        runtime.stop()

    def test_refresh_does_not_reopen_previous_mic_when_selector_changed(self) -> None:
        settings = {"input_device": "21"}
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, settings)
        settings["input_device"] = "99"
        FakeWasapiBackend.devices = [MIC, STUDIO_MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual([item.device for item in runtime.backends], [23])
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        runtime.stop()

    def test_refresh_reopens_microphone_on_selector_change_with_same_output(self) -> None:
        settings = {"input_device": "21"}
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, settings)
        old_microphone = next(
            item for item in FakeWasapiBackend.instances if item.device == 21
        )
        self.assertEqual(runtime._session_microphone_selector, "21")

        settings["input_device"] = "20"
        with (
            patched_windows_backends(),
            patch(
                "app.audio.wasapi_native.native_default_render_friendly_name",
                return_value=LOOPBACK.name,
            ),
        ):
            runtime._refresh_windows_streams(sources={"microphone"})

        self.assertTrue(old_microphone.closed)
        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.last_microphone_error)
        self.assertIsNotNone(runtime.mixer)
        self.assertEqual(sorted(item.device for item in runtime.backends), [20, 22])
        self.assertEqual(runtime._session_microphone_selector, "20")
        self.assertEqual(runtime._session_microphone_name, MIC.name)
        self.assertEqual(runtime.diagnostics()["refresh_count"], 1)
        runtime.stop()

    def test_refresh_keeps_default_microphone_fallback_when_no_selector(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager)
        FakeWasapiBackend.devices = [STUDIO_MIC, LOOPBACK, HEADPHONES]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNotNone(runtime.mixer)
        self.assertEqual(sorted(item.device for item in runtime.backends), [21, 23])
        self.assertIsNone(runtime.last_microphone_error)
        runtime.stop()

    def test_refresh_ignores_other_device_at_old_numeric_index(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "21"})
        self.assertEqual(
            next(item for item in FakeWasapiBackend.instances if item.device == 21).device,
            21,
        )
        FakeWasapiBackend.devices = [
            MIC,
            AudioDeviceInfo(21, "Other Mic", 1, 48_000.0, False),
            LOOPBACK,
            HEADPHONES,
        ]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.mixer)
        self.assertEqual([item.device for item in runtime.backends], [23])
        self.assertIsNotNone(runtime.last_microphone_error)
        self.assertEqual(
            runtime.last_microphone_error.code,
            "input_device_missing",
        )
        runtime.stop()

    def test_refresh_recovers_original_numeric_mic_at_new_index(self) -> None:
        manager = FakeManager("both")
        runtime = self.start_runtime(manager, {"input_device": "21"})
        FakeWasapiBackend.devices = [
            MIC,
            AudioDeviceInfo(21, "Other Mic", 1, 48_000.0, False),
            LOOPBACK,
            HEADPHONES,
            AudioDeviceInfo(25, "Studio Mic", 1, 48_000.0, False),
        ]
        FakeWasapiBackend.loopback_device = HEADPHONES

        self.refresh_runtime(runtime, "Headphones")

        self.assertTrue(runtime.is_running)
        self.assertIsNone(runtime._refresh_error)
        self.assertIsNone(runtime.last_microphone_error)
        self.assertIsNotNone(runtime.mixer)
        self.assertEqual(sorted(item.device for item in runtime.backends), [23, 25])
        runtime.stop()

    def test_macos_path_keeps_single_default_stream(self) -> None:
        manager = FakeManager("both")
        runtime = AudioRuntime(manager)  # type: ignore[arg-type]
        mac_backend = FakeMacBackend()
        with (
            patch("app.main.IS_WINDOWS", False),
            patch("app.main.create_audio_backend", return_value=mac_backend),
        ):
            self.assertTrue(runtime.start())
        self.assertEqual(mac_backend.callback, runtime._on_audio)
        self.assertIsNone(runtime.mixer)
        runtime.stop()
        self.assertTrue(mac_backend.closed)


if __name__ == "__main__":
    unittest.main()
