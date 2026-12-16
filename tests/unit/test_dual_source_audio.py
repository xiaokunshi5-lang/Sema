from __future__ import annotations

import array
import json
import threading
import time
import unittest
from typing import Any

from app.audio.backend import (
    AudioCaptureBackend,
    AudioDataCallback,
    AudioDeviceError,
    AudioDeviceInfo,
)
from app.audio.dual_source import (
    SOURCE_MICROPHONE,
    SOURCE_SYSTEM,
    AudioSourceMode,
    DualSourceAudioBackend,
)
from app.audio.pipeline import (
    AudioFlowDiagnostics,
    CHUNK_BYTES,
    CHUNK_SAMPLES,
    SAMPLE_RATE,
)


def make_pcm(value: int, samples: int = CHUNK_SAMPLES) -> bytes:
    return (array.array("h", [value]) * samples).tobytes()


def pcm_samples(raw: bytes) -> list[int]:
    samples = array.array("h")
    samples.frombytes(raw)
    return list(samples)


def make_device(
    index: int,
    name: str,
    *,
    channels: int = 1,
    samplerate: float = 16_000.0,
    loopback: bool = False,
) -> AudioDeviceInfo:
    return AudioDeviceInfo(
        index=index,
        name=name,
        max_input_channels=channels,
        default_samplerate=samplerate,
        is_loopback=loopback,
    )


def wait_until(
    predicate: Any,
    *,
    timeout: float = 2.0,
    interval: float = 0.005,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("condition was not satisfied before timeout")


class ControlClock:
    """Monotonic-like clock that continues advancing but can be shifted."""

    def __init__(self, now: float = 100.0) -> None:
        self._base = float(now)
        self._started = time.monotonic()

    def __call__(self) -> float:
        return self._base + (time.monotonic() - self._started)

    def advance(self, seconds: float) -> None:
        self._base += float(seconds)


class ManualClock:
    """Fully deterministic clock for single-source reassembly tests."""

    def __init__(self, now: float = 100.0) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


class FakeBackend(AudioCaptureBackend):
    name = "fake"

    def __init__(
        self,
        devices: list[AudioDeviceInfo] | None = None,
        *,
        open_error: Exception | None = None,
    ) -> None:
        self.devices = list(devices or [])
        self.open_error = open_error
        self.active = False
        self.callback: AudioDataCallback | None = None
        self.open_calls: list[dict[str, Any]] = []
        self.close_calls = 0

    def list_input_devices(self) -> list[AudioDeviceInfo]:
        return list(self.devices)

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        self.open_calls.append(
            {
                "samplerate": samplerate,
                "blocksize": blocksize,
                "channels": channels,
                "device": device,
                "callback": callback,
            }
        )
        if self.open_error is not None:
            raise self.open_error
        self.callback = callback
        self.active = True

    def emit(self, data: Any) -> None:
        callback = self.callback
        if callback is not None:
            callback(data)

    def read(self, frames: int) -> bytes:
        del frames
        return b""

    def close(self) -> None:
        self.close_calls += 1
        self.active = False
        self.callback = None

    def is_active(self) -> bool:
        return self.active


class ModeAndDiscoveryTests(unittest.TestCase):
    def test_mode_parsing_and_source_sets(self) -> None:
        self.assertEqual(AudioSourceMode.parse("microphone"), AudioSourceMode.MICROPHONE)
        self.assertEqual(AudioSourceMode.parse(" SYSTEM "), AudioSourceMode.SYSTEM)
        self.assertEqual(AudioSourceMode.parse(AudioSourceMode.BOTH), AudioSourceMode.BOTH)
        self.assertEqual(AudioSourceMode.MICROPHONE.sources, (SOURCE_MICROPHONE,))
        self.assertEqual(AudioSourceMode.SYSTEM.sources, (SOURCE_SYSTEM,))
        self.assertEqual(
            AudioSourceMode.BOTH.sources,
            (SOURCE_MICROPHONE, SOURCE_SYSTEM),
        )
        with self.assertRaises(ValueError):
            AudioSourceMode.parse("speaker-only")

    def test_slow_loopback_discovery_times_out_and_microphone_keeps_running(self) -> None:
        discovery_started = threading.Event()
        release_discovery = threading.Event()

        class SlowDiscoveryBackend(FakeBackend):
            def list_input_devices(self) -> list[AudioDeviceInfo]:
                discovery_started.set()
                release_discovery.wait(2.0)
                return self.devices

        microphone = FakeBackend([make_device(0, "Conference microphone")])
        system = SlowDiscoveryBackend([make_device(0, "Speakers loopback", loopback=True)])
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
            source_open_timeout_seconds=0.05,
        )
        callback_frames: list[bytes] = []
        started_at = time.monotonic()
        try:
            backend.open_stream(callback=callback_frames.append)
            elapsed = time.monotonic() - started_at
            self.assertTrue(discovery_started.is_set())
            self.assertLess(elapsed, 0.5)
            self.assertTrue(microphone.is_active())
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["sources"][SOURCE_MICROPHONE]["state"], "active")
            self.assertEqual(snapshot["sources"][SOURCE_SYSTEM]["state"], "failed")
            self.assertEqual(
                snapshot["sources"][SOURCE_SYSTEM]["error_code"],
                "audio_source_open_timeout",
            )

            microphone.emit(make_pcm(700))
            wait_until(lambda: bool(callback_frames))
        finally:
            release_discovery.set()
            wait_until(lambda: system.close_calls > 0, timeout=1.0)
            backend.close()

    def test_lists_source_specific_devices_and_auto_selects_loopback(self) -> None:
        microphone_backend = FakeBackend(
            [
                make_device(0, "Default Microphone"),
                make_device(1, "USB Microphone", channels=2, samplerate=48_000),
            ]
        )
        system_backend = FakeBackend(
            [
                make_device(0, "Speakers (Realtek)", channels=2, samplerate=48_000),
                make_device(1, "Speakers Loopback", channels=2, samplerate=48_000),
                make_device(
                    2,
                    "Headphones",
                    channels=2,
                    samplerate=48_000,
                    loopback=True,
                ),
            ]
        )
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone_backend,
            system_backend=system_backend,
        )

        self.assertEqual(
            [device.name for device in backend.list_microphone_devices()],
            ["Default Microphone", "USB Microphone"],
        )
        system_devices = backend.list_input_devices()
        self.assertEqual([device.index for device in system_devices], [1, 2])
        self.assertTrue(all(device.is_loopback for device in system_devices))

        outputs: list[bytes] = []
        backend.open_stream(callback=outputs.append)
        try:
            self.assertEqual(len(microphone_backend.open_calls), 1)
            mic_call = microphone_backend.open_calls[0]
            self.assertEqual(mic_call["samplerate"], SAMPLE_RATE)
            self.assertEqual(mic_call["blocksize"], CHUNK_SAMPLES)
            self.assertEqual(mic_call["channels"], 1)
            self.assertIsNone(mic_call["device"])

            self.assertEqual(len(system_backend.open_calls), 1)
            system_call = system_backend.open_calls[0]
            self.assertEqual(system_call["device"], 1)
            self.assertTrue(backend.is_active())

            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["mode"], "both")
            self.assertEqual(snapshot["state"], "running")
            self.assertEqual(
                snapshot["active_sources"],
                [SOURCE_MICROPHONE, SOURCE_SYSTEM],
            )
            self.assertEqual(outputs, [])
        finally:
            backend.close()

    def test_explicit_and_legacy_device_selection(self) -> None:
        microphone_backend = FakeBackend([make_device(0, "Mic")])
        system_backend = FakeBackend(
            [make_device(2, "Speakers Loopback", loopback=True)]
        )
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone_backend,
            system_backend=system_backend,
        )

        backend.open_stream(
            device=3,
            microphone_device=7,
            callback=lambda _pcm: None,
        )
        try:
            self.assertEqual(microphone_backend.open_calls[-1]["device"], 7)
            self.assertEqual(system_backend.open_calls[-1]["device"], 3)
        finally:
            backend.close()

        backend.open_stream(device=5, callback=lambda _pcm: None)
        try:
            self.assertIsNone(microphone_backend.open_calls[-1]["device"])
            self.assertEqual(system_backend.open_calls[-1]["device"], 5)
        finally:
            backend.close()

        microphone_only = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone_backend,
        )
        microphone_only.open_stream(device=4, callback=lambda _pcm: None)
        try:
            self.assertEqual(microphone_backend.open_calls[-1]["device"], 4)
            self.assertEqual(len(system_backend.open_calls), 2)
        finally:
            microphone_only.close()


class MixingAndAlignmentTests(unittest.TestCase):
    def _open_dual(
        self,
        outputs: list[bytes],
        *,
        clock: ControlClock | None = None,
        **kwargs: Any,
    ) -> tuple[
        DualSourceAudioBackend,
        FakeBackend,
        FakeBackend,
    ]:
        microphone = FakeBackend([make_device(0, "Mic")])
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)]
        )
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
            clock=clock,
            **kwargs,
        )
        backend.open_stream(callback=outputs.append)
        return backend, microphone, system

    def test_weighted_mix_silence_passthrough_and_saturation(self) -> None:
        outputs: list[bytes] = []
        backend, microphone, system = self._open_dual(
            outputs,
            clock=ControlClock(),
            alignment_tolerance_seconds=0.1,
            alignment_grace_seconds=0.1,
        )
        try:
            pairs = [
                (1_000, 2_000, 1_500),
                (0, 12_000, 12_000),
                (-16_000, 0, -16_000),
                (0, 0, 0),
            ]
            for microphone_value, system_value, _expected in pairs:
                microphone.emit(make_pcm(microphone_value))
                system.emit(make_pcm(system_value))

            wait_until(lambda: len(outputs) == len(pairs))
            for output, (_mic, _sys, expected) in zip(outputs, pairs, strict=True):
                self.assertEqual(len(output), CHUNK_BYTES)
                self.assertEqual(pcm_samples(output), [expected] * CHUNK_SAMPLES)

            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["frames_mixed"], len(pairs))
            self.assertEqual(snapshot["frames_single_microphone"], 0)
            self.assertEqual(snapshot["frames_single_system"], 0)
            self.assertLess(
                float(snapshot["max_mix_skew_ms"]),
                float(snapshot["alignment_tolerance_ms"]),
            )
        finally:
            backend.close()

        saturated_outputs: list[bytes] = []
        saturated, microphone, system = self._open_dual(
            saturated_outputs,
            microphone_weight=0.75,
            system_weight=0.75,
            alignment_tolerance_seconds=0.1,
            alignment_grace_seconds=0.1,
        )
        try:
            microphone.emit(make_pcm(30_000))
            system.emit(make_pcm(30_000))
            microphone.emit(make_pcm(-30_000))
            system.emit(make_pcm(-30_000))
            wait_until(lambda: len(saturated_outputs) == 2)
            self.assertEqual(
                pcm_samples(saturated_outputs[0]),
                [32_767] * CHUNK_SAMPLES,
            )
            self.assertEqual(
                pcm_samples(saturated_outputs[1]),
                [-32_768] * CHUNK_SAMPLES,
            )
        finally:
            saturated.close()

    def test_pairs_frames_within_alignment_tolerance(self) -> None:
        outputs: list[bytes] = []
        clock = ControlClock(100.0)
        backend, microphone, system = self._open_dual(
            outputs,
            clock=clock,
            alignment_tolerance_seconds=0.06,
            alignment_grace_seconds=0.15,
        )
        try:
            microphone.emit(make_pcm(1_000))
            clock.advance(0.03)
            system.emit(make_pcm(2_000))
            wait_until(lambda: len(outputs) == 1)
            self.assertEqual(pcm_samples(outputs[0]), [1_500] * CHUNK_SAMPLES)
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["frames_mixed"], 1)
            self.assertEqual(snapshot["frames_single_microphone"], 0)
            self.assertEqual(snapshot["frames_single_system"], 0)
            self.assertAlmostEqual(
                float(snapshot["last_mix_skew_ms"]),
                30.0,
                delta=10.0,
            )
        finally:
            backend.close()

    def test_skew_outside_tolerance_emits_both_sources_without_dropping(self) -> None:
        outputs: list[bytes] = []
        clock = ControlClock(100.0)
        backend, microphone, system = self._open_dual(
            outputs,
            clock=clock,
            alignment_tolerance_seconds=0.05,
            alignment_grace_seconds=0.01,
        )
        try:
            microphone.emit(make_pcm(1_000))
            clock.advance(0.20)
            system.emit(make_pcm(2_000))
            wait_until(lambda: len(outputs) == 2)
            self.assertEqual(pcm_samples(outputs[0]), [1_000] * CHUNK_SAMPLES)
            self.assertEqual(pcm_samples(outputs[1]), [2_000] * CHUNK_SAMPLES)
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["frames_mixed"], 0)
            self.assertEqual(snapshot["frames_single_microphone"], 1)
            self.assertEqual(snapshot["frames_single_system"], 1)
        finally:
            backend.close()

    def test_monitor_backend_cannot_receive_hardware_synchronized_mix_contract(self) -> None:
        outputs: list[bytes] = []
        backend, microphone, system = self._open_dual(
            outputs,
            alignment_tolerance_seconds=0.06,
            alignment_grace_seconds=0.1,
        )
        try:
            microphone.emit(make_pcm(1_000))
            system.emit(make_pcm(2_000))
            wait_until(lambda: len(outputs) == 1)
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(
                snapshot["alignment_limitation"],
                "callback_receipt_time_without_hardware_timestamps",
            )
            self.assertIn("alignment_tolerance_ms", snapshot)
            self.assertTrue(
                all(
                    value is None or isinstance(value, (str, int, float, bool, list, dict))
                    for value in snapshot.values()
                )
            )
        finally:
            backend.close()


class FailureAndLifecycleTests(unittest.TestCase):
    def test_system_open_failure_degrades_to_microphone(self) -> None:
        microphone = FakeBackend([make_device(0, "Mic")])
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)],
            open_error=AudioDeviceError(
                "loopback_missing",
                "private device SECRET-SYSTEM-NAME",
                "SECRET-SYSTEM-HINT",
            ),
        )
        diagnostics = AudioFlowDiagnostics()
        outputs: list[bytes] = []
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
        )
        backend.attach_diagnostics(diagnostics)

        backend.open_stream(callback=outputs.append)
        try:
            self.assertTrue(backend.is_active())
            microphone.emit(make_pcm(4_321))
            wait_until(lambda: len(outputs) == 1)
            self.assertEqual(pcm_samples(outputs[0]), [4_321] * CHUNK_SAMPLES)

            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["state"], "degraded")
            self.assertEqual(snapshot["failed_sources"], [SOURCE_SYSTEM])
            self.assertEqual(snapshot["frames_single_microphone"], 1)
            self.assertEqual(snapshot["sources"][SOURCE_SYSTEM]["error_code"], "loopback_missing")
            self.assertEqual(snapshot["sources"][SOURCE_MICROPHONE]["state"], "active")
            serialized = json.dumps(snapshot)
            self.assertNotIn("SECRET-SYSTEM-NAME", serialized)
            self.assertNotIn("SECRET-SYSTEM-HINT", serialized)

            flow = diagnostics.snapshot()
            self.assertEqual(flow["capture_callbacks"], 1)
            self.assertEqual(flow["capture_bytes"], CHUNK_BYTES)
            self.assertEqual(flow["capture_errors"], 1)
            self.assertEqual(flow["last_error_code"], "loopback_missing")
            self.assertNotIn("SECRET-SYSTEM", json.dumps(flow))
            self.assertEqual(system.close_calls, 1)
        finally:
            backend.close()
        self.assertEqual(microphone.close_calls, 1)

    def test_microphone_open_failure_degrades_to_system_audio(self) -> None:
        microphone = FakeBackend(
            [make_device(0, "Mic")],
            open_error=AudioDeviceError(
                "mic_permission_denied",
                "private microphone SECRET-MIC",
            ),
        )
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)]
        )
        outputs: list[bytes] = []
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
        )
        backend.open_stream(callback=outputs.append)
        try:
            system.emit(make_pcm(2_345))
            wait_until(lambda: len(outputs) == 1)
            self.assertEqual(pcm_samples(outputs[0]), [2_345] * CHUNK_SAMPLES)
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["state"], "degraded")
            self.assertEqual(snapshot["failed_sources"], [SOURCE_MICROPHONE])
            self.assertEqual(
                snapshot["sources"][SOURCE_MICROPHONE]["error_code"],
                "mic_permission_denied",
            )
            self.assertEqual(snapshot["frames_single_system"], 1)
        finally:
            backend.close()

    def test_both_open_failures_raise_redacted_structured_error(self) -> None:
        microphone = FakeBackend(
            [make_device(0, "Mic")],
            open_error=AudioDeviceError(
                "mic_permission_denied",
                "SECRET-MIC-NAME",
                "SECRET-MIC-HINT",
            ),
        )
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)],
            open_error=AudioDeviceError(
                "loopback_missing",
                "SECRET-LOOPBACK-NAME",
                "SECRET-LOOPBACK-HINT",
            ),
        )
        diagnostics = AudioFlowDiagnostics()
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
        )
        backend.attach_diagnostics(diagnostics)

        with self.assertRaises(AudioDeviceError) as raised:
            backend.open_stream(callback=lambda _pcm: None)
        self.assertEqual(raised.exception.code, "dual_audio_open_failed")
        self.assertIn("mic_permission_denied", raised.exception.message)
        self.assertIn("loopback_missing", raised.exception.message)
        self.assertNotIn("SECRET", str(raised.exception))
        self.assertFalse(backend.is_active())

        snapshot = backend.diagnostics_snapshot()
        self.assertEqual(snapshot["state"], "closed")
        self.assertEqual(snapshot["failed_sources"], [SOURCE_MICROPHONE, SOURCE_SYSTEM])
        self.assertNotIn("SECRET", json.dumps(snapshot))
        flow = diagnostics.snapshot()
        self.assertEqual(flow["capture_errors"], 2)
        self.assertNotIn("SECRET", json.dumps(flow))
        with self.assertRaises(AudioDeviceError) as read_error:
            backend.read(CHUNK_SAMPLES)
        self.assertEqual(read_error.exception.code, "audio_stream_closed")

    def test_single_mode_preserves_original_open_failure(self) -> None:
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)],
            open_error=AudioDeviceError("loopback_missing", "missing"),
        )
        backend = DualSourceAudioBackend(mode="system", system_backend=system)
        with self.assertRaises(AudioDeviceError) as raised:
            backend.open_stream(callback=lambda _pcm: None)
        self.assertEqual(raised.exception.code, "loopback_missing")

    def test_runtime_inactive_source_fails_over_and_both_inactive_stops_health(self) -> None:
        outputs: list[bytes] = []
        microphone = FakeBackend([make_device(0, "Mic")])
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)]
        )
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
            health_poll_seconds=0.005,
        )
        backend.open_stream(callback=outputs.append)
        try:
            system.active = False
            wait_until(
                lambda: backend.diagnostics_snapshot()["sources"][SOURCE_SYSTEM]["state"]
                == "failed"
            )
            microphone.emit(make_pcm(4_321))
            wait_until(lambda: len(outputs) == 1)
            self.assertEqual(pcm_samples(outputs[0]), [4_321] * CHUNK_SAMPLES)
            self.assertTrue(backend.is_active())

            microphone.active = False
            wait_until(lambda: not backend.is_active())
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["state"], "failed")
            self.assertEqual(
                snapshot["failed_sources"],
                [SOURCE_MICROPHONE, SOURCE_SYSTEM],
            )
        finally:
            backend.close()

    def test_stalled_source_is_bypassed_and_recovers_when_callbacks_resume(self) -> None:
        outputs: list[bytes] = []
        microphone = FakeBackend([make_device(0, "Mic")])
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)]
        )
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
            source_stall_seconds=0.08,
            health_poll_seconds=0.005,
            alignment_tolerance_seconds=0.1,
            alignment_grace_seconds=0.25,
        )
        backend.open_stream(callback=outputs.append)
        try:
            microphone.emit(make_pcm(1_000))
            wait_until(lambda: len(outputs) == 1, timeout=1.0)
            self.assertEqual(pcm_samples(outputs[0]), [1_000] * CHUNK_SAMPLES)
            self.assertEqual(
                backend.diagnostics_snapshot()["sources"][SOURCE_SYSTEM]["state"],
                "stalled",
            )

            system.emit(make_pcm(2_000))
            microphone.emit(make_pcm(1_000))
            wait_until(lambda: len(outputs) == 2, timeout=1.0)
            self.assertEqual(pcm_samples(outputs[1]), [1_500] * CHUNK_SAMPLES)
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["sources"][SOURCE_SYSTEM]["state"], "active")
            self.assertEqual(snapshot["frames_mixed"], 1)
        finally:
            backend.close()

    def test_recovered_source_clears_stale_error_codes_atomically(self) -> None:
        clock = ManualClock(100.0)
        outputs: list[bytes] = []
        microphone = FakeBackend([make_device(0, "Mic")])
        system = FakeBackend(
            [make_device(1, "Speakers Loopback", loopback=True)]
        )
        backend = DualSourceAudioBackend(
            mode="both",
            microphone_backend=microphone,
            system_backend=system,
            clock=clock,
            source_stall_seconds=0.05,
            health_poll_seconds=0.005,
        )
        backend.open_stream(callback=outputs.append)
        try:
            clock.advance(0.1)
            wait_until(
                lambda: {
                    source: backend.diagnostics_snapshot()["sources"][source][
                        "state"
                    ]
                    for source in (SOURCE_MICROPHONE, SOURCE_SYSTEM)
                }
                == {
                    SOURCE_MICROPHONE: "stalled",
                    SOURCE_SYSTEM: "stalled",
                }
            )

            system.emit(make_pcm(2_000))
            recovered_from_stall = backend.diagnostics_snapshot()
            self.assertEqual(
                recovered_from_stall["sources"][SOURCE_SYSTEM]["state"],
                "active",
            )
            self.assertIsNone(
                recovered_from_stall["sources"][SOURCE_SYSTEM]["error_code"]
            )
            self.assertIsNone(recovered_from_stall["last_error_code"])

            microphone.emit(make_pcm(1_000))
            clock.advance(0.1)
            system.active = False
            wait_until(
                lambda: backend.diagnostics_snapshot()["sources"][SOURCE_SYSTEM][
                    "state"
                ]
                == "failed"
            )
            failed = backend.diagnostics_snapshot()
            self.assertEqual(
                failed["sources"][SOURCE_SYSTEM]["error_code"],
                "system_capture_inactive",
            )
            self.assertEqual(
                failed["last_error_code"],
                "system_capture_inactive",
            )

            system.active = True
            system.emit(make_pcm(2_000))
            recovered_from_failure = backend.diagnostics_snapshot()
            self.assertEqual(
                recovered_from_failure["sources"][SOURCE_SYSTEM]["state"],
                "active",
            )
            self.assertIsNone(
                recovered_from_failure["sources"][SOURCE_SYSTEM]["error_code"]
            )
            self.assertIsNone(recovered_from_failure["last_error_code"])
        finally:
            backend.close()

    def test_close_is_idempotent_and_stale_callbacks_are_ignored_after_reopen(self) -> None:
        outputs: list[bytes] = []
        microphone = FakeBackend([make_device(0, "Mic")])
        backend = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone,
        )
        backend.open_stream(callback=outputs.append)
        old_callback = microphone.callback
        self.assertIsNotNone(old_callback)
        microphone.emit(make_pcm(111))
        wait_until(lambda: len(outputs) == 1)

        backend.close()
        backend.close()
        self.assertEqual(microphone.close_calls, 1)
        self.assertFalse(backend.is_active())
        with self.assertRaises(AudioDeviceError) as closed_error:
            backend.read(CHUNK_SAMPLES)
        self.assertEqual(closed_error.exception.code, "audio_stream_closed")

        assert old_callback is not None
        old_callback(make_pcm(222))
        time.sleep(0.02)
        self.assertEqual(len(outputs), 1)

        reopened_outputs: list[bytes] = []
        backend.open_stream(callback=reopened_outputs.append)
        try:
            old_callback(make_pcm(333))
            microphone.emit(make_pcm(444))
            wait_until(lambda: len(reopened_outputs) == 1)
            self.assertEqual(pcm_samples(reopened_outputs[0]), [444] * CHUNK_SAMPLES)
            self.assertEqual(len(outputs), 1)
            self.assertEqual(backend.diagnostics_snapshot()["frames_output"], 1)
        finally:
            backend.close()


class BufferAndOverloadTests(unittest.TestCase):
    def test_slow_output_callback_never_blocks_input_callback_and_queue_is_bounded(self) -> None:
        microphone = FakeBackend([make_device(0, "Mic")])
        entered = threading.Event()
        release = threading.Event()
        outputs: list[bytes] = []

        def output_callback(pcm: bytes) -> None:
            outputs.append(pcm)
            if len(outputs) == 1:
                entered.set()
                release.wait(timeout=2.0)

        backend = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone,
            max_input_frames=2,
        )
        backend.open_stream(callback=output_callback)
        try:
            started = time.monotonic()
            microphone.emit(make_pcm(1))
            first_duration = time.monotonic() - started
            self.assertLess(first_duration, 0.5)
            self.assertTrue(entered.wait(timeout=1.0))

            started = time.monotonic()
            for value in range(2, 12):
                microphone.emit(make_pcm(value))
            burst_duration = time.monotonic() - started
            self.assertLess(burst_duration, 0.5)

            snapshot = backend.diagnostics_snapshot()
            source = snapshot["sources"][SOURCE_MICROPHONE]
            self.assertEqual(source["callbacks"], 11)
            self.assertEqual(source["raw_queue_depth"], 2)
            self.assertLessEqual(source["queue_depth"], 2)
            self.assertEqual(source["input_overflows"], 8)
            self.assertEqual(source["dropped_input_chunks"], 8)
            self.assertEqual(source["dropped_input_bytes"], 8 * CHUNK_BYTES)
            self.assertEqual(snapshot["overload_drops"], 8)
            self.assertEqual(source["error_code"], "input_queue_overflow")

            release.set()
            wait_until(lambda: len(outputs) == 3)
            self.assertEqual(pcm_samples(outputs[0]), [1] * CHUNK_SAMPLES)
            self.assertEqual(pcm_samples(outputs[1]), [10] * CHUNK_SAMPLES)
            self.assertEqual(pcm_samples(outputs[2]), [11] * CHUNK_SAMPLES)
        finally:
            release.set()
            backend.close()

    def test_output_queue_is_bounded_and_read_drains_latest_frames(self) -> None:
        microphone = FakeBackend([make_device(0, "Mic")])
        backend = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone,
            max_output_frames=2,
            read_timeout_seconds=0.03,
        )
        with self.assertRaises(AudioDeviceError) as not_open:
            backend.read(CHUNK_SAMPLES)
        self.assertEqual(not_open.exception.code, "audio_stream_not_open")

        backend.open_stream(callback=None)
        try:
            for value in range(1, 11):
                microphone.emit(make_pcm(value))
                wait_until(
                    lambda expected=value: backend.diagnostics_snapshot()[
                        "frames_output"
                    ]
                    >= expected
                )

            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["output_queue_depth"], 2)
            self.assertEqual(snapshot["output_overflows"], 8)
            self.assertEqual(snapshot["overload_drops"], 8)
            self.assertEqual(snapshot["input_overflows"], 0)

            self.assertEqual(
                pcm_samples(backend.read(CHUNK_SAMPLES)),
                [9] * CHUNK_SAMPLES,
            )
            self.assertEqual(
                pcm_samples(backend.read(CHUNK_SAMPLES)),
                [10] * CHUNK_SAMPLES,
            )
            with self.assertRaises(AudioDeviceError) as timed_out:
                backend.read(CHUNK_SAMPLES)
            self.assertEqual(timed_out.exception.code, "audio_stream_timeout")
        finally:
            backend.close()

    def test_read_can_return_partial_frames_from_buffered_block(self) -> None:
        microphone = FakeBackend([make_device(0, "Mic")])
        backend = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone,
        )
        backend.open_stream(callback=None)
        try:
            microphone.emit(make_pcm(777))
            wait_until(lambda: backend.diagnostics_snapshot()["frames_output"] == 1)
            first_half = backend.read(CHUNK_SAMPLES // 2)
            second_half = backend.read(CHUNK_SAMPLES // 2)
            self.assertEqual(len(first_half), CHUNK_BYTES // 2)
            self.assertEqual(len(second_half), CHUNK_BYTES // 2)
            self.assertEqual(
                pcm_samples(first_half + second_half),
                [777] * CHUNK_SAMPLES,
            )
            with self.assertRaises(ValueError):
                backend.read(0)
        finally:
            backend.close()

    def test_reassembles_chunks_trims_odd_bytes_rejects_oversize_and_resyncs_gap(self) -> None:
        outputs: list[bytes] = []
        clock = ManualClock(100.0)
        microphone = FakeBackend([make_device(0, "Mic")])
        backend = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone,
            max_callback_bytes=2_048,
            discontinuity_gap_seconds=0.05,
            clock=clock,
        )
        backend.open_stream(callback=outputs.append)
        try:
            half = make_pcm(1_234, CHUNK_SAMPLES // 2)
            microphone.emit(half)
            wait_until(
                lambda: backend.diagnostics_snapshot()["sources"][SOURCE_MICROPHONE][
                    "partial_bytes"
                ]
                == len(half)
            )
            clock.advance(0.025)
            microphone.emit(half)
            wait_until(lambda: len(outputs) == 1)
            self.assertEqual(pcm_samples(outputs[0]), [1_234] * CHUNK_SAMPLES)

            clock.advance(0.05)
            microphone.emit(make_pcm(222) + b"\x7f")
            wait_until(lambda: len(outputs) == 2)
            self.assertEqual(pcm_samples(outputs[1]), [222] * CHUNK_SAMPLES)
            self.assertEqual(
                backend.diagnostics_snapshot()["sources"][SOURCE_MICROPHONE][
                    "odd_bytes_discarded"
                ],
                1,
            )

            microphone.emit(bytes(3_000))
            wait_until(
                lambda: backend.diagnostics_snapshot()["sources"][SOURCE_MICROPHONE][
                    "rejected_chunks"
                ]
                == 1
            )
            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(
                snapshot["sources"][SOURCE_MICROPHONE]["error_code"],
                "input_chunk_too_large",
            )
            self.assertEqual(len(outputs), 2)

            clock.advance(0.025)
            microphone.emit(make_pcm(333, 200))
            wait_until(
                lambda: backend.diagnostics_snapshot()["sources"][SOURCE_MICROPHONE][
                    "partial_bytes"
                ]
                == 400
            )
            clock.advance(2.0)
            microphone.emit(make_pcm(444))
            wait_until(lambda: len(outputs) == 3)
            self.assertEqual(pcm_samples(outputs[2]), [444] * CHUNK_SAMPLES)
            snapshot = backend.diagnostics_snapshot()
            source = snapshot["sources"][SOURCE_MICROPHONE]
            self.assertGreaterEqual(source["discarded_partial_bytes"], 400)
            self.assertGreaterEqual(source["discontinuities"], 1)
        finally:
            backend.close()

    def test_output_callback_exception_is_counted_and_stream_continues(self) -> None:
        microphone = FakeBackend([make_device(0, "Mic")])
        attempts = 0
        outputs: list[bytes] = []

        def output_callback(pcm: bytes) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("SECRET-HANDLER-TOKEN")
            outputs.append(pcm)

        diagnostics = AudioFlowDiagnostics()
        backend = DualSourceAudioBackend(
            mode="microphone",
            microphone_backend=microphone,
        )
        backend.attach_diagnostics(diagnostics)
        backend.open_stream(callback=output_callback)
        try:
            microphone.emit(make_pcm(555))
            wait_until(
                lambda: backend.diagnostics_snapshot()["output_callback_errors"] == 1
            )
            self.assertTrue(backend.is_active())

            microphone.emit(make_pcm(666))
            wait_until(lambda: len(outputs) == 1)
            self.assertEqual(pcm_samples(outputs[0]), [666] * CHUNK_SAMPLES)

            snapshot = backend.diagnostics_snapshot()
            self.assertEqual(snapshot["output_callback_errors"], 1)
            self.assertEqual(snapshot["last_error_code"], "callback_handler_error")
            self.assertNotIn("SECRET-HANDLER-TOKEN", json.dumps(snapshot))
            flow = diagnostics.snapshot()
            self.assertEqual(flow["capture_callbacks"], 2)
            self.assertEqual(flow["capture_errors"], 1)
            self.assertEqual(flow["last_error_code"], "callback_handler_error")
            self.assertNotIn("SECRET-HANDLER-TOKEN", json.dumps(flow))
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
